#!/usr/bin/env python3
"""Probe the Kenwood World cloud with your own account, outside Home Assistant.

It logs in, lists your appliances, fetches the realtime channel and prints the
MQTT messages it receives. Secrets are masked in the output, so you can paste
it in an issue to help map the event format.

    pip install aiohttp paho-mqtt
    python3 scripts/probe.py you@example.com            # asks for the password
    python3 scripts/probe.py you@example.com --listen 600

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


def show(title: str, data) -> None:
    print(f"\n=== {title}")
    print(json.dumps(api_mod._redact(data), indent=2, ensure_ascii=False, default=str))


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("email")
    parser.add_argument("--base-url", default=const.DEFAULT_BASE_URL)
    parser.add_argument("--listen", type=int, default=300, help="seconds to listen to MQTT")
    args = parser.parse_args()
    password = getpass.getpass("Kenwood World password: ")

    async with aiohttp.ClientSession() as session:
        api = api_mod.KenwoodWorldApi(session, args.base_url)
        token = await api.login(args.email, password)
        show("token response", token)
        show("user", await api.get_user())
        show("appliances", await api.get_user_appliances())

        client_id = str(uuid.uuid4())
        channel = await api.get_events_channel(client_id)
        show("events channel", channel.raw)

        loop = asyncio.get_running_loop()

        def on_message(topic: str, payload: bytes) -> None:
            print(f"\n<<< {topic}\n{payload.decode('utf-8', 'replace')}")
            for event in events.parse_payload(payload):
                print(f"    parsed: appliance={event.appliance_id} type={event.type} value={event.value!r}")

        def on_conn(ok: bool, rc: int) -> None:
            print(f"--- MQTT connected={ok} rc={rc}")

        listener = mqtt_mod.EventsListener(loop, channel, client_id, on_message, on_conn)
        await listener.async_start()
        print(f"\nListening for {args.listen}s... use the appliance now.")
        try:
            await asyncio.sleep(args.listen)
        finally:
            await listener.async_stop()


if __name__ == "__main__":
    asyncio.run(main())
