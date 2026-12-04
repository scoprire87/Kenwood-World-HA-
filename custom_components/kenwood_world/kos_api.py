"""Async client for the Kenwood Me cloud (Adaptics KitchenOS / "Fresco").

Values extracted from the Kenwood Me Android app (com.kenwood.kos,
version k3.83.2.35239). See docs/API.md.
"""

from __future__ import annotations

import json
import logging
import time
from typing import Any

import aiohttp

from .api import KenwoodWorldAuthError, KenwoodWorldError, _json, _redact
from .const import KOS_API_URL, KOS_CLIENT_ID, KOS_COGNITO_URL, KOS_WEBSOCKET_URL

_LOGGER = logging.getLogger(__name__)

TIMEOUT = aiohttp.ClientTimeout(total=30)


class KenwoodMeApi:
    """Minimal client reproducing the calls made by Kenwood Me."""

    def __init__(
        self, session: aiohttp.ClientSession, refresh_token: str | None = None
    ) -> None:
        self._session = session
        self.refresh_token = refresh_token
        self.id_token: str | None = None
        self.access_token: str | None = None
        self._expires_at = 0.0
        self.user: dict[str, Any] | None = None

    # ------------------------------------------------------------------ auth
    async def login(self, email: str, password: str) -> dict[str, Any]:
        """Cognito InitiateAuth with USER_PASSWORD_AUTH."""
        return await self._initiate_auth(
            "USER_PASSWORD_AUTH", {"USERNAME": email, "PASSWORD": password}
        )

    async def refresh(self) -> dict[str, Any]:
        """Cognito InitiateAuth with REFRESH_TOKEN_AUTH."""
        if not self.refresh_token:
            raise KenwoodWorldAuthError("No refresh token")
        return await self._initiate_auth(
            "REFRESH_TOKEN_AUTH", {"REFRESH_TOKEN": self.refresh_token}
        )

    async def _initiate_auth(self, flow: str, params: dict[str, str]) -> dict[str, Any]:
        headers = {
            "Content-Type": "application/x-amz-json-1.1",
            "X-Amz-Target": "AWSCognitoIdentityProviderService.InitiateAuth",
        }
        payload = {"ClientId": KOS_CLIENT_ID, "AuthFlow": flow, "AuthParameters": params}
        try:
            async with self._session.post(
                KOS_COGNITO_URL, data=json.dumps(payload), headers=headers, timeout=TIMEOUT
            ) as resp:
                body = await _json(resp)
        except aiohttp.ClientError as err:
            raise KenwoodWorldError(f"Connection error: {err}") from err

        if resp.status >= 400 or not isinstance(body, dict):
            error_type = str((body or {}).get("__type", "")) if isinstance(body, dict) else ""
            message = (body or {}).get("message") if isinstance(body, dict) else None
            if resp.status == 400 and (
                "NotAuthorized" in error_type or "UserNotFound" in error_type
            ):
                raise KenwoodWorldAuthError(message or error_type)
            raise KenwoodWorldError(f"Cognito error {resp.status}: {error_type} {message}")

        result = body.get("AuthenticationResult")
        if not isinstance(result, dict):
            # e.g. a challenge (NEW_PASSWORD_REQUIRED, MFA) we cannot answer
            raise KenwoodWorldAuthError(f"Unsupported challenge: {body.get('ChallengeName')}")
        self.id_token = result.get("IdToken")
        self.access_token = result.get("AccessToken")
        self._expires_at = time.time() + float(result.get("ExpiresIn") or 3600) - 60
        if result.get("RefreshToken"):  # not returned on refresh
            self.refresh_token = result["RefreshToken"]
        return result

    async def ensure_token(self) -> None:
        """Refresh the tokens when they are about to expire."""
        if self.id_token and time.time() < self._expires_at:
            return
        await self.refresh()

    # --------------------------------------------------------------- requests
    async def request(self, method: str, path: str, *, retry: bool = True, **kwargs: Any) -> Any:
        """Authenticated request to api.fresco-kitchenos.com."""
        await self.ensure_token()
        headers = {
            "Authorization": f"Bearer {self.id_token}",
            "Accept": "application/json",
        }
        url = KOS_API_URL + path.lstrip("/")
        try:
            async with self._session.request(
                method, url, headers=headers, timeout=TIMEOUT, **kwargs
            ) as resp:
                body = await _json(resp)
                if resp.status == 401 and retry:
                    self._expires_at = 0
                    return await self.request(method, path, retry=False, **kwargs)
                if resp.status in (401, 403):
                    raise KenwoodWorldAuthError(f"HTTP {resp.status} on {path}")
                if resp.status >= 400:
                    raise KenwoodWorldError(f"HTTP {resp.status} on {path}: {_redact(body)}")
                return body
        except aiohttp.ClientError as err:
            raise KenwoodWorldError(f"Connection error: {err}") from err

    async def get_user(self) -> dict[str, Any]:
        """User profile, including the paired devices."""
        self.user = await self.request("GET", "user/")
        return self.user

    def devices(self) -> list[dict[str, Any]]:
        """Connected devices from the profile: [{device_id, appliance{...}}]."""
        return list((self.user or {}).get("devices") or [])

    async def execute(self, body: dict[str, Any]) -> Any:
        """POST cooking/execute (Start, Pause, Resume, Cancel...)."""
        return await self.request("POST", "cooking/execute", json=body)

    def websocket_url(self) -> str:
        """URL of the notifications WebSocket."""
        return f"{KOS_WEBSOCKET_URL}?idToken={self.id_token}"
