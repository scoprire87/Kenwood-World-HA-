"""Async client for the Kenwood World (Drop Kitchen) cloud API."""

from __future__ import annotations

from dataclasses import dataclass
import logging
import re
import time
from typing import Any
from urllib.parse import urljoin

import aiohttp

from .const import (
    DEFAULT_BASE_URL,
    EVENTS_CHANNEL_TYPES,
    EVENTS_TYPE_WS,
    OAUTH_CLIENT_ID,
    OAUTH_CLIENT_SECRET,
    TOKEN_PATH,
    USER_ME_PATH,
)

_LOGGER = logging.getLogger(__name__)

TIMEOUT = aiohttp.ClientTimeout(total=30)


class KenwoodWorldError(Exception):
    """Generic API error."""


class KenwoodWorldAuthError(KenwoodWorldError):
    """Invalid credentials or expired session."""


@dataclass
class MqttChannel:
    """Connection details returned by GET {user_uri}/events."""

    host: str
    port: int
    username: str | None
    password: str | None
    client_id: str | None
    keep_alive: int
    scheme: str  # "WSS" or "MQTTS"
    events_topic: str | None
    control_topic: str | None
    raw: dict[str, Any]

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> MqttChannel:
        """Build from the MqttEventsChannelDetails JSON."""
        conn = data.get("connection") or {}
        if not conn.get("host"):
            raise KenwoodWorldError(f"Events channel without MQTT host: {list(data)}")
        scheme = str(conn.get("scheme") or "WSS").upper()
        default_port = 443 if scheme == "WSS" else 8883
        return cls(
            host=conn["host"],
            port=int(conn.get("port") or default_port),
            username=conn.get("username"),
            password=conn.get("password"),
            client_id=conn.get("client_id"),
            keep_alive=int(conn.get("keep_alive") or 60),
            scheme=scheme,
            events_topic=_topic(data.get("events")),
            control_topic=_topic(data.get("control")),
            raw=data,
        )


def _topic(value: Any) -> str | None:
    # The live server returns a list: "events": [{"topic": "..."}]
    if isinstance(value, list):
        for item in value:
            topic = _topic(item)
            if topic:
                return topic
        return None
    if isinstance(value, dict):
        return value.get("topic")
    if isinstance(value, str):
        return value
    return None


class KenwoodWorldApi:
    """Minimal client reproducing the calls made by the Android app."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        base_url: str = DEFAULT_BASE_URL,
        refresh_token: str | None = None,
    ) -> None:
        self._session = session
        self._base_url = base_url if base_url.endswith("/") else base_url + "/"
        self.refresh_token = refresh_token
        self._access_token: str | None = None
        self._token_type = "Bearer"
        self._expires_at = 0.0
        self.user: dict[str, Any] | None = None

    # ------------------------------------------------------------------ auth
    async def login(self, email: str, password: str) -> dict[str, Any]:
        """OAuth2 password grant. Returns the token response."""
        return await self._token_request(
            {"grant_type": "password", "username": email, "password": password}
        )

    async def refresh(self) -> dict[str, Any]:
        """Exchange the refresh token for a new access token."""
        if not self.refresh_token:
            raise KenwoodWorldAuthError("No refresh token")
        return await self._token_request(
            {"grant_type": "refresh_token", "refresh_token": self.refresh_token}
        )

    async def _token_request(self, form: dict[str, str]) -> dict[str, Any]:
        form = {
            **form,
            "client_id": OAUTH_CLIENT_ID,
            "client_secret": OAUTH_CLIENT_SECRET,
        }
        url = urljoin(self._base_url, TOKEN_PATH)
        try:
            async with self._session.post(url, data=form, timeout=TIMEOUT) as resp:
                body = await _json(resp)
                if resp.status in (400, 401, 403):
                    raise KenwoodWorldAuthError(
                        (body or {}).get("error_description")
                        or (body or {}).get("error")
                        or f"HTTP {resp.status}"
                    )
                if resp.status >= 400 or not isinstance(body, dict):
                    raise KenwoodWorldError(f"Token request failed: HTTP {resp.status}")
        except aiohttp.ClientError as err:
            raise KenwoodWorldError(f"Connection error: {err}") from err

        self._access_token = body.get("access_token")
        if not self._access_token:
            raise KenwoodWorldAuthError("No access_token in response")
        self._token_type = body.get("token_type") or "Bearer"
        self._expires_at = time.time() + float(body.get("expires_in") or 3600) - 60
        if body.get("refresh_token"):
            self.refresh_token = body["refresh_token"]
        user = body.get("user")
        if isinstance(user, dict):
            self.user = user
        elif isinstance(user, (str, int)):  # just a URI or an id
            user_id = str(user).rstrip("/").rsplit("/", 1)[-1]
            uri = str(user) if "/" in str(user) else None
            self.user = {"id": user_id, "uri": uri}
        return body

    async def _ensure_token(self) -> None:
        if self._access_token and time.time() < self._expires_at:
            return
        await self.refresh()

    # --------------------------------------------------------------- requests
    async def request(
        self, method: str, path: str, *, retry: bool = True, **kwargs: Any
    ) -> Any:
        """Authenticated request; ``path`` may be relative or absolute."""
        await self._ensure_token()
        url = urljoin(self._base_url, path.lstrip("/") if not path.startswith("http") else path)
        headers = {
            "Authorization": f"{self._token_type} {self._access_token}",
            "Accept": "application/json",
        }
        try:
            async with self._session.request(
                method, url, headers=headers, timeout=TIMEOUT, **kwargs
            ) as resp:
                body = await _json(resp)
                if resp.status == 401 and retry:
                    self._access_token = None
                    return await self.request(method, path, retry=False, **kwargs)
                if resp.status in (401, 403):
                    raise KenwoodWorldAuthError(f"HTTP {resp.status} on {path}")
                if resp.status >= 400:
                    raise KenwoodWorldError(f"HTTP {resp.status} on {path}: {body}")
                return body
        except aiohttp.ClientError as err:
            raise KenwoodWorldError(f"Connection error: {err}") from err

    async def get_user(self) -> dict[str, Any]:
        """Current user (id, uri, email...).

        The token response already carries the user; the "me" endpoint is only
        used when it does not. ``api/v1/users/me/`` answers 404 on the live
        server, so several spellings are tried.
        """
        token_user = self.user if isinstance(self.user, dict) else None
        candidates: list[str] = []
        if token_user and token_user.get("id"):
            candidates.append(token_user.get("uri") or f"api/v1/users/{token_user['id']}")
        candidates += ["api/v1/users/me", USER_ME_PATH]

        last_err: KenwoodWorldError | None = None
        for path in candidates:
            try:
                body = await self.request("GET", path)
            except KenwoodWorldAuthError:
                raise
            except KenwoodWorldError as err:
                _LOGGER.debug("User lookup via %s failed: %s", path, err)
                last_err = err
                continue
            if isinstance(body, dict) and body.get("id"):
                self.user = body
                return body
        if token_user and token_user.get("id"):
            return token_user
        raise last_err or KenwoodWorldError("Cannot load the user profile")

    @property
    def user_uri(self) -> str:
        """URI of the logged in user, e.g. /api/v1/users/12345."""
        if not self.user:
            raise KenwoodWorldError("User not loaded")
        uri = self.user.get("uri") or f"api/v1/users/{self.user['id']}"
        return uri.rstrip("/")

    async def get_user_appliances(self) -> list[dict[str, Any]]:
        """Appliances paired with the account (UserAppliancesHolder.results)."""
        body = await self.request("GET", f"{self.user_uri}/appliances")
        if isinstance(body, dict):
            return list(body.get("results") or [])
        if isinstance(body, list):
            return body
        return []

    async def get_events_details(self, channel_type: str, client_id: str) -> Any:
        """GET {user_uri}/events?type=<ws|mqtt|mqtt5>&client_id=<uuid>."""
        body = await self.request(
            "GET",
            f"{self.user_uri}/events",
            params={"type": channel_type, "client_id": client_id},
        )
        _LOGGER.debug("Events channel (%s): %s", channel_type, _redact(body))
        return body

    async def get_events_channel(self, client_id: str) -> MqttChannel:
        """Ask the backend for MQTT broker credentials and topics."""
        last_err: Exception | None = None
        for channel_type in EVENTS_CHANNEL_TYPES:
            try:
                body = await self.get_events_details(channel_type, client_id)
            except KenwoodWorldAuthError:
                raise
            except KenwoodWorldError as err:
                last_err = err
                continue
            if isinstance(body, dict) and body.get("connection"):
                return MqttChannel.from_json(body)
            last_err = KenwoodWorldError(f"Unsupported events channel: {_redact(body)}")
        raise last_err or KenwoodWorldError("No events channel available")

    async def get_web_events_url(self, client_id: str) -> str:
        """URL of the plain WebSocket events channel (socket_type "ws")."""
        body = await self.get_events_details(EVENTS_TYPE_WS, client_id)
        url = None
        if isinstance(body, dict):
            url = body.get("events_url") or body.get("url")
            if not url and isinstance(body.get("events"), (dict, list)):
                url = _topic(body["events"])  # defensive: unknown shape
        if not url:
            raise KenwoodWorldError(f"No events_url in ws channel: {_redact(body)}")
        return url

    async def get_catalogue_appliance(self, catalogue_id: str) -> dict[str, Any]:
        """GET api/v1/appliances/{id}: model definition (settings and values)."""
        body = await self.request("GET", f"api/v1/appliances/{catalogue_id}")
        return body if isinstance(body, dict) else {}

    async def subscribe_appliance(self, appliance_uri: str, *, subscribe: bool = True) -> None:
        """Ask the cloud to stream an appliance's events ({uri}/subscribe).

        The app calls this when an appliance screen opens (and ``unsubscribe``
        when it closes); without it the appliance may send nothing.
        """
        path = f"{appliance_uri.rstrip('/')}/{'subscribe' if subscribe else 'unsubscribe'}"
        try:
            await self.request("POST", path)
        except KenwoodWorldAuthError:
            raise
        except KenwoodWorldError as err:
            if "HTTP 405" not in str(err):
                raise
            await self.request("PUT", path)

    def auth_header(self) -> dict[str, str]:
        """Authorization header with the current access token."""
        return {"Authorization": f"{self._token_type} {self._access_token}"}

    async def ensure_token(self) -> None:
        """Public wrapper used by the WebSocket loop."""
        await self._ensure_token()

    async def operate(self, appliance_id: str, command: str, value: Any) -> Any:
        """POST {user_uri}/appliances/{id}/operate (ApplianceOperateBody)."""
        return await self.request(
            "POST",
            f"{self.user_uri}/appliances/{appliance_id}/operate",
            json={"command": command, "value": value},
        )


async def _json(resp: aiohttp.ClientResponse) -> Any:
    try:
        return await resp.json(content_type=None)
    except (ValueError, aiohttp.ContentTypeError):
        return None


_SECRET_KEYS = {
    "password",
    "access_token",
    "refresh_token",
    "id_token",
    "accesstoken",
    "refreshtoken",
    "idtoken",
}


_JWT_RE = re.compile(r"eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+")


def _mask_query(url: str) -> str:
    """Hide tokens in a URL: JWTs anywhere and every query value."""
    url = _JWT_RE.sub("***", url)
    if "?" not in url:
        return url
    base, query = url.split("?", 1)
    parts = [p.split("=", 1)[0] + "=***" for p in query.split("&") if p]
    return f"{base}?{'&'.join(parts)}"


def _redact(data: Any) -> Any:
    """Hide secrets in debug logs."""
    if isinstance(data, dict):
        return {
            k: (
                "***"
                if k.lower() in _SECRET_KEYS
                else _mask_query(v)
                if isinstance(v, str) and "://" in v
                else _redact(v)
            )
            for k, v in data.items()
        }
    if isinstance(data, list):
        return [_redact(v) for v in data]
    return data


def setting_value_names(definition: Any) -> dict[str, str]:
    """Map raw setting values to labels from an appliance definition.

    A ``Setting`` holds ``values: [{"name": ..., "value": ...}]``; they are
    collected wherever they appear.
    """
    names: dict[str, str] = {}

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            values = node.get("values")
            if isinstance(values, list):
                for item in values:
                    if isinstance(item, dict) and item.get("value") is not None and item.get("name"):
                        names.setdefault(str(item["value"]), str(item["name"]))
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(definition)
    return names
