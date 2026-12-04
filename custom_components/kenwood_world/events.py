"""Parsing of realtime appliance events (no Home Assistant dependency).

Messages published on the MQTT "events" topic are JSON. The app models them as

    SocketEventHolder {appliance_id, event, step_id, preset_id}
    SocketEvent       {type, timestamp, value, description}

The exact spelling of ``type`` on the wire (``RemainingTime`` vs
``remaining_time``) is not visible in the APK, so every type is normalised to
snake_case and values are unwrapped defensively.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import re
from typing import Any

_CAMEL_RE = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")

# Known event types (snake_case), from SocketEvent$Type in the app.
TEMPERATURE = "temperature"
TEMPERATURE_SETPOINT = "temperature_setpoint"
TEMPERATURE_SETPOINT_REACHED = "temperature_setpoint_reached"
ELAPSED_TIME = "elapsed_time"
REMAINING_TIME = "remaining_time"
DURATION = "duration"
WEIGHT = "weight"
STATUS = "status"
PROGRAM = "program"
PROGRAM_PROGRESS = "program_progress"
PROGRESS = "progress"
HEATING = "heating"
TIME_PROGRESSING = "time_progressing"
REMOTE_CONTROL_ENABLED = "remote_control_enabled"
LOCAL_CONTROL_ENABLED = "local_control_enabled"
SETTING = "setting"
ACTION_REQUIRED_MESSAGE = "action_required_message"
PROGRAM_FINISHED = "program_finished"
PROGRAM_ABORTED = "program_aborted"
PROGRAM_PAUSED = "program_paused"

# Values of the Status event (SocketEvent$SocketEventStatusValue).
STATUS_VALUES = [
    "busy",
    "error",
    "local",
    "off",
    "on",
    "paused",
    "ready",
    "running",
    "programmed",
    "action_required",
    "keep_warm",
    "delay_start",
    "operating",
    "unknown",
]

# One-shot events that imply a status.
_IMPLIED_STATUS = {
    PROGRAM_FINISHED: "ready",
    PROGRAM_ABORTED: "ready",
    PROGRAM_PAUSED: "paused",
}


def normalize_type(raw: Any) -> str:
    """Return a snake_case event type ("RemainingTime" -> "remaining_time")."""
    text = str(raw or "unknown").strip()
    text = _CAMEL_RE.sub("_", text)
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_") or "unknown"


def unwrap_value(value: Any) -> Any:
    """Unwrap nested ``{"value": ...}`` objects (e.g. temperature, weight)."""
    depth = 0
    while isinstance(value, dict) and "value" in value and depth < 5:
        value = value["value"]
        depth += 1
    return value


def to_bool(value: Any) -> bool | None:
    """Interpret an event value as a boolean."""
    value = unwrap_value(value)
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        low = value.strip().lower()
        if low in ("true", "on", "yes", "1", "enabled"):
            return True
        if low in ("false", "off", "no", "0", "disabled"):
            return False
    return None


def to_number(value: Any) -> float | None:
    """Interpret an event value as a number."""
    value = unwrap_value(value)
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return value
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return None
    return None


@dataclass
class ParsedEvent:
    """One appliance event."""

    appliance_id: str | None
    type: str
    value: Any
    timestamp: Any = None
    description: Any = None
    raw: Any = None


def parse_payload(payload: bytes | str | dict | list) -> list[ParsedEvent]:
    """Parse an MQTT payload into zero or more events."""
    if isinstance(payload, (bytes, bytearray)):
        payload = payload.decode("utf-8", "replace")
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except ValueError:
            return []
    items = payload if isinstance(payload, list) else [payload]
    events: list[ParsedEvent] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        appliance_id = item.get("appliance_id", item.get("applianceId"))
        event = item.get("event", item)
        if isinstance(event, list):
            sub = [{"appliance_id": appliance_id, "event": e} for e in event]
            events.extend(parse_payload(sub))
            continue
        if not isinstance(event, dict) or "type" not in event:
            continue
        events.append(
            ParsedEvent(
                appliance_id=str(appliance_id) if appliance_id is not None else None,
                type=normalize_type(event.get("type")),
                value=event.get("value"),
                timestamp=event.get("timestamp"),
                description=event.get("description"),
                raw=item,
            )
        )
    return events


@dataclass
class ApplianceState:
    """Last known values of one appliance, keyed by event type."""

    values: dict[str, Any] = field(default_factory=dict)
    last_event: dict[str, Any] | None = None
    connected: bool = False

    def apply(self, event: ParsedEvent) -> None:
        """Merge an event into the state."""
        self.values[event.type] = event.value
        if event.type in _IMPLIED_STATUS:
            self.values[STATUS] = _IMPLIED_STATUS[event.type]
        self.last_event = {
            "type": event.type,
            "value": event.value,
            "timestamp": event.timestamp,
            "description": event.description,
        }
        self.connected = True

    @property
    def status(self) -> str | None:
        """Normalised status string."""
        value = unwrap_value(self.values.get(STATUS))
        if value is None:
            return None
        status = normalize_type(value)
        return status if status in STATUS_VALUES else "unknown"

    def number(self, key: str) -> float | None:
        """Numeric value of an event type."""
        return to_number(self.values.get(key))

    def boolean(self, key: str) -> bool | None:
        """Boolean value of an event type."""
        return to_bool(self.values.get(key))

    def text(self, key: str) -> str | None:
        """Text value of an event type (dicts rendered by name/title)."""
        value = self.values.get(key)
        if isinstance(value, dict):
            for name_key in ("name", "title", "id", "value"):
                if name_key in value and not isinstance(value[name_key], dict):
                    return str(value[name_key])
            return None
        if value is None:
            return None
        return str(value)
