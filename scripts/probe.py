#!/usr/bin/env python3
"""Probe the Kenwood World / Kenwood Me cloud with your own account.

It logs in, lists your appliances, fetches the realtime channels (WebSocket and
MQTT) and prints the messages it receives. Secrets are masked in the output, so you can paste
it in an issue to help map the event format.

    pip install aiohttp paho-mqtt
    python3 scripts/probe.py you@example.com            # asks for the password
    python3 scripts/probe.py you@example.com --listen 600
    python3 scripts/probe.py you@example.com --app me    # Kenwood Me account

Use the appliance (start a program, change the temperature) while it listens.
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import json
import pathlib
import sys
import uuid

import aiohttp

ROOT = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "kenwood_world"
sys.path.insert(0, str(ROOT.parent))

# Import the integration modules without Home Assistant.
import importlib.util  # noqa: E402
import types  # noqa: E402

pkg = types.ModuleType("kenwood_world")
pkg.__path__ = [str(ROOT)]
sys.modules["kenwood_world"] = pkg


def _load(name: str):
    spec = importlib.util.spec_from_file_location(f"kenwood_world.{name}", ROOT / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


const = _load("const")
api_mod = _load("api")
events = _load("events")
mqtt_mod = _load("mqtt_client")
kos_api = _load("kos_api")


def show(title: str, data) -> None:
    print(f"\n=== {title}")
    print(json.dumps(api_mod._redact(data), indent=2, ensure_ascii=False, default=str))


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("email")
    parser.add_argument("--app", choices=("world", "me"), default="world")
    parser.add_argument("--base-url", default=const.DEFAULT_BASE_URL)
    parser.add_argument("--listen", type=int, default=300, help="seconds to listen to MQTT")
    parser.add_argument(
        "--subscribe",
        action="store_true",
        help="ask the cloud to stream every appliance's events, as the app does when opened",
    )
    parser.add_argument(
        "--explore",
        action="store_true",
        help="only read (GET) the endpoints that may describe presets and commands, then stop",
    )
    args = parser.parse_args()
    password = getpass.getpass(f"Kenwood {args.app.title()} password: ")

    async with aiohttp.ClientSession() as session:
        if args.app == "me":
            await probe_me(session, args.email, password, args.listen)
            return
        api = api_mod.KenwoodWorldApi(session, args.base_url)
        token = await api.login(args.email, password)
        show("token response", token)

        for path in ("api/v1/users/me", "api/v1/users/me/", f"{_safe_uri(api)}"):
            await try_get(api, path)

        try:
            show("user (used)", await api.get_user())
        except Exception as err:  # noqa: BLE001
            print(f"\n!!! get_user failed: {err}")
            return

        appliances_body = await try_get(api, f"{api.user_uri}/appliances")
        if appliances_body is None:
            await try_get(api, "api/v1/users/me/appliances")

        results = (appliances_body or {}).get("results") if isinstance(appliances_body, dict) else None
        if args.explore:
            await explore(api, results or [])
            return
        for item in results or []:
            catalogue = item.get("appliance") if isinstance(item, dict) else None
            if isinstance(catalogue, dict) and catalogue.get("id") is not None:
                definition = await try_get(api, f"api/v1/appliances/{catalogue['id']}")
                print(f"    setting values: {api_mod.setting_value_names(definition)}")

        if args.subscribe:
            for item in results or []:
                if not isinstance(item, dict) or (item.get("appliance") or {}).get("type") == "local":
                    continue
                uri = item.get("uri") or f"{api.user_uri}/appliances/{item.get('id')}"
                name = (item.get("appliance") or {}).get("name")
                try:
                    await api.subscribe_appliance(uri)
                    print(f"\n=== subscribe {name}: OK")
                except Exception as err:  # noqa: BLE001
                    print(f"\n!!! subscribe {name} failed: {err}")

        client_id = str(uuid.uuid4())
        ws_body = await try_get(
            api, f"{api.user_uri}/events", params={"type": "ws", "client_id": client_id}
        )
        channel = None
        for channel_type in const.EVENTS_CHANNEL_TYPES:
            body = await try_get(
                api, f"{api.user_uri}/events", params={"type": channel_type, "client_id": client_id}
            )
            if isinstance(body, dict) and body.get("connection") and channel is None:
                channel = api_mod.MqttChannel.from_json(body)

        print(f"\nListening for {args.listen}s on every channel... use the appliance now.")
        tasks = []
        ws_url = None
        if isinstance(ws_body, dict):
            ws_url = ws_body.get("events_url") or ws_body.get("url")
        if ws_url:
            tasks.append(listen_ws(session, ws_url, api.auth_header(), args.listen))
        else:
            print("!!! No events_url for the ws channel")
        if channel is not None:
            tasks.append(listen_mqtt(channel, client_id, args.listen))
        else:
            print("!!! No MQTT channel")
        await asyncio.gather(*tasks, return_exceptions=False)
        print("\n=== done")


async def listen_ws(session: aiohttp.ClientSession, url: str, headers: dict, seconds: int) -> None:
    """Listen to the plain WebSocket events channel (socket_type "ws")."""
    shown = api_mod._mask_query(url)  # noqa: SLF001
    print(f"--- WS connecting to {shown}")
    try:
        async with session.ws_connect(url, headers=headers, heartbeat=60) as ws:
            print("--- WS connected")
            try:
                async with asyncio.timeout(seconds):
                    async for msg in ws:
                        if msg.type == aiohttp.WSMsgType.TEXT:
                            print(f"\n<<< WS\n{msg.data}", flush=True)
                            for event in events.parse_payload(msg.data):
                                print(f"    parsed: appliance={event.appliance_id} type={event.type} value={event.value!r}")
                        else:
                            print(f"--- WS {msg.type} {msg.data!r}", flush=True)
            except TimeoutError:
                pass
            print(f"--- WS closed (code={ws.close_code})")
    except Exception as err:  # noqa: BLE001
        print(f"!!! WS error: {type(err).__name__}: {api_mod._mask_query(str(err))}")  # noqa: SLF001


async def listen_mqtt(channel, client_id: str, seconds: int) -> None:  # noqa: ANN001
    """Listen to the MQTT events channel."""
    loop = asyncio.get_running_loop()

    def on_message(topic: str, payload: bytes) -> None:
        print(f"\n<<< MQTT {topic}\n{payload.decode('utf-8', 'replace')}", flush=True)
        for event in events.parse_payload(payload):
            print(f"    parsed: appliance={event.appliance_id} type={event.type} value={event.value!r}")

    def on_conn(ok: bool, rc: int) -> None:
        print(f"--- MQTT connected={ok} rc={rc} (topic {channel.events_topic})", flush=True)

    listener = mqtt_mod.EventsListener(loop, channel, client_id, on_message, on_conn)

    def on_log(client, userdata, level, buf) -> None:  # noqa: ANN001
        if level <= 16:  # paho: ERR=8, WARNING=16
            loop.call_soon_threadsafe(print, f"--- MQTT log: {buf}")

    listener._client.on_log = on_log  # noqa: SLF001
    try:
        await listener.async_start()
        await asyncio.sleep(seconds)
    except Exception as err:  # noqa: BLE001
        print(f"!!! MQTT error: {type(err).__name__}: {err}")
    finally:
        await listener.async_stop()


def _safe_uri(api) -> str:  # noqa: ANN001
    user = api.user or {}
    return user.get("uri") or f"api/v1/users/{user.get('id')}"


def api_mod_results(body) -> list:  # noqa: ANN001
    if isinstance(body, dict):
        return [r for r in body.get("results") or [] if isinstance(r, dict)]
    if isinstance(body, list):
        return [r for r in body if isinstance(r, dict)]
    return []


async def explore(api, appliances) -> None:  # noqa: ANN001
    """Read-only look for presets and command links. Sends no command."""
    user = api.user_uri
    for item in appliances:
        if not isinstance(item, dict):
            continue
        catalogue = item.get("appliance") or {}
        cat_id = catalogue.get("id") if isinstance(catalogue, dict) else None
        if isinstance(catalogue, dict) and catalogue.get("type") == "local":
            continue
        print(f"\n##### {catalogue.get('name') if isinstance(catalogue, dict) else cat_id}")
        paths = [
            item.get("uri") or f"{user}/appliances/{item.get('id')}",
            f"{user}/appliances/{item.get('id')}/presets",
            f"{user}/appliances/{item.get('id')}/programs",
            f"api/v1/appliances/{cat_id}/presets",
            f"api/v1/appliances/{cat_id}/programs",
            f"api/v1/appliances/{cat_id}/profile",
            f"api/v1/appliances/{cat_id}/capabilities",
        ]
        for path in paths:
            await try_get(api, path)
        for params in (
            {"expand": "profile,capabilities"},
            {"fields": "profile,capabilities,presets"},
        ):
            await try_get(api, f"api/v1/appliances/{cat_id}", params=params)
        for path, params in (
            ("api/v1/presets", {"appliance": cat_id}),
            ("api/v1/programs", {"appliance": cat_id}),
        ):
            await try_get(api, path, params=params)
    print("\n=== explore done (nothing was sent to the appliances)")


async def try_get(api, path: str, **kwargs):  # noqa: ANN001, ANN201
    """GET a path and print the result or the error, never raising."""
    try:
        body = await api.request("GET", path, **kwargs)
    except Exception as err:  # noqa: BLE001
        print(f"\n--- GET {path} {kwargs.get('params') or ''} -> ERROR {err}")
        return None
    show(f"GET {path} {kwargs.get('params') or ''}", body)
    return body


async def probe_me(session: aiohttp.ClientSession, email: str, password: str, listen: int) -> None:
    api = kos_api.KenwoodMeApi(session)
    await api.login(email, password)
    print("\n=== Cognito login OK")
    show("user profile", await api.get_user())
    print(f"\nConnecting WebSocket, listening for {listen}s... use the appliance now.")
    async with session.ws_connect(api.websocket_url(), heartbeat=60) as ws:
        print("--- WebSocket connected")
        try:
            async with asyncio.timeout(listen):
                async for msg in ws:
                    if msg.type == aiohttp.WSMsgType.TEXT:
                        print(f"\n<<< {msg.data}")
                        for event in events.parse_kos_message(msg.data):
                            print(f"    parsed: device={event.appliance_id} type={event.type} value={event.value!r}")
                    else:
                        print(f"--- {msg.type}")
        except TimeoutError:
            pass


if __name__ == "__main__":
    asyncio.run(main())
