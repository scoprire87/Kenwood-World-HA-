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
APPLIANCE_EXECUTION_ERROR = "appliance_execution_error"
ERROR_CODE = "error_code"
# Statuses in which the appliance needs attention.
PROBLEM_STATUS = ("error", "action_required")
PROGRAM_FINISHED = "program_finished"
PROGRAM_ABORTED = "program_aborted"
PROGRAM_PAUSED = "program_paused"
SPEED = "speed"
CAPABILITY_STATE = "capability_state"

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
    # Kenwood Me (kitchenos:DeviceState:*)
    "blocked",
    "updating",
    "offline",
    "restoring",
    "unknown",
]

# Status values after which timers/progress are meaningless.
_IDLE_STATUS = ("ready", "off", "offline")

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
    _last_remaining: float | None = None
    _count_up: bool = False

    def apply(self, event: ParsedEvent) -> None:
        """Merge an event into the state."""
        if event.type == REMAINING_TIME and self._is_counting_up(event.value):
            # Without a timer the kCook sends "RemainingTime" that grows by one
            # every second: it is really the elapsed time.
            self.values.pop(REMAINING_TIME, None)
            self.values[ELAPSED_TIME] = event.value
            self._last_remaining = to_number(event.value)
            self._record(event)
            return
        if event.type in (ACTION_REQUIRED_MESSAGE, APPLIANCE_EXECUTION_ERROR):
            # Value is {"message": "...", "code": ...} (ActionRequiredMessageValue).
            self._set_problem(event.value, event.description)
            self._record(event)
            return
        if event.type == STATUS:
            raw_status = last_segment(unwrap_value(event.value))
            status = normalize_type(raw_status) if raw_status else None
            if status in PROBLEM_STATUS:
                if event.description and not self.values.get(ACTION_REQUIRED_MESSAGE):
                    self.values[ACTION_REQUIRED_MESSAGE] = str(event.description)
            elif status:
                # Back to a normal state: the previous message is over.
                self.values.pop(ACTION_REQUIRED_MESSAGE, None)
                self.values.pop(ERROR_CODE, None)
        if event.type == REMAINING_TIME:
            self._last_remaining = to_number(event.value)
            # Only one of the two timers is meaningful at a time.
            self.values.pop(ELAPSED_TIME, None)
        self.values[event.type] = event.value
        if event.type == STATUS and last_segment(event.value) in _IDLE_STATUS:
            for key in (REMAINING_TIME, ELAPSED_TIME, PROGRESS, PROGRAM_PROGRESS):
                self.values.pop(key, None)
            self._last_remaining = None
            self._count_up = False
        if event.type in _IMPLIED_STATUS:
            self.values[STATUS] = _IMPLIED_STATUS[event.type]
        self._record(event)

    def _set_problem(self, value: Any, description: Any = None) -> None:
        message = code = None
        if isinstance(value, dict):
            message = value.get("message") or value.get("title") or value.get("text")
            code = value.get("code")
        elif value not in (None, ""):
            message = value
        message = message or description
        if message in (None, "") and code in (None, ""):
            self.values.pop(ACTION_REQUIRED_MESSAGE, None)
            self.values.pop(ERROR_CODE, None)
            return
        if message not in (None, ""):
            self.values[ACTION_REQUIRED_MESSAGE] = str(message)
        if code not in (None, ""):
            self.values[ERROR_CODE] = code
        else:
            self.values.pop(ERROR_CODE, None)

    @property
    def problem(self) -> bool | None:
        """True when the appliance reports an error or needs attention."""
        if self.values.get(ACTION_REQUIRED_MESSAGE) or self.values.get(ERROR_CODE) is not None:
            return True
        status = self.status
        if status is None:
            return None
        return status in PROBLEM_STATUS

    def _record(self, event: ParsedEvent) -> None:
        self.last_event = {
            "type": event.type,
            "value": event.value,
            "timestamp": event.timestamp,
            "description": event.description,
        }
        self.connected = True

    def _is_counting_up(self, value: Any) -> bool:
        """True when RemainingTime grows by a few seconds since the last one."""
        new = to_number(value)
        old = self._last_remaining
        if new is None or old is None:
            return False
        if 0 <= new - old <= 5 and new != old:
            self._count_up = True
        elif new < old:
            self._count_up = False
        return self._count_up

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


# ---------------------------------------------------------------------------
# Kenwood Me (KitchenOS) WebSocket messages
#
#   {"type": "device_state_event", "message_id": ..., "device_id": ...,
#    "appliance_module_idx": 0, "state": "kitchenos:DeviceState:Running",
#    "execution": {"origin": "manual"|"guided-cooking"|...},
#    "context": {"code", "message", "severity"},
#    "capability": {"reference_capability_id": ..., "settings": [...],
#                   "state": {"id": "kitchenos:CapabilityState:Heating",
#                             "text", "name", "progress": {...}}}}
#
# The discriminator key is not visible in the APK ("type" is assumed), so any
# object carrying "device_id" is treated as a device state event.

_ISO_DURATION_RE = re.compile(
    r"^P(?:(?P<d>\d+(?:\.\d+)?)D)?(?:T(?:(?P<h>\d+(?:\.\d+)?)H)?"
    r"(?:(?P<m>\d+(?:\.\d+)?)M)?(?:(?P<s>\d+(?:\.\d+)?)S)?)?$"
)


def last_segment(value: Any) -> str | None:
    """'kitchenos:DeviceState:Running' -> 'running' (snake_case)."""
    if value is None:
        return None
    if isinstance(value, dict):
        value = value.get("id") or value.get("name")
        if value is None:
            return None
    return normalize_type(str(value).rsplit(":", 1)[-1])


def parse_duration(value: Any) -> float | None:
    """Seconds from a number, a numeric string, ISO 8601 or HH:MM:SS."""
    value = unwrap_value(value)
    if isinstance(value, dict):
        value = value.get("amount", value.get("seconds"))
    number = to_number(value)
    if number is not None:
        return number
    if not isinstance(value, str):
        return None
    text = value.strip().upper()
    match = _ISO_DURATION_RE.match(text)
    if match and text != "P":
        parts = {k: float(v) for k, v in match.groupdict().items() if v}
        return (
            parts.get("d", 0) * 86400
            + parts.get("h", 0) * 3600
            + parts.get("m", 0) * 60
            + parts.get("s", 0)
        )
    if ":" in text:
        try:
            nums = [float(x) for x in text.split(":")]
        except ValueError:
            return None
        total = 0.0
        for num in nums:
            total = total * 60 + num
        return total
    return None


def _amount(value: Any) -> Any:
    """Numeric amount of a KitchenOS setting value."""
    if isinstance(value, dict):
        if "metric" in value and isinstance(value["metric"], dict):
            return value["metric"].get("amount")
        if "amount" in value:
            return value["amount"]
        if "reference_value_id" in value:
            return last_segment(value["reference_value_id"])
        if "value" in value:
            return value["value"]
    return value


def _kind(ref: Any) -> str | None:
    """Guess what a setting/unit reference is about."""
    text = str(ref or "").lower()
    if "temp" in text or "celsius" in text or "fahrenheit" in text or "degree" in text:
        return "temperature"
    if "speed" in text:
        return "speed"
    if "weight" in text or "gram" in text or "mass" in text:
        return "weight"
    if "time" in text or "duration" in text or "second" in text or "minute" in text:
        return "time"
    return None


def parse_kos_message(message: Any) -> list[ParsedEvent]:
    """Convert a Kenwood Me WebSocket message into events."""
    if isinstance(message, (bytes, bytearray, str)):
        try:
            message = json.loads(message)
        except ValueError:
            return []
    if isinstance(message, list):
        return [e for m in message for e in parse_kos_message(m)]
    if not isinstance(message, dict):
        return []
    if "device_id" not in message:
        return []
    device_id = str(message["device_id"])
    out: list[ParsedEvent] = []

    def add(kind: str, value: Any) -> None:
        if value is not None:
            out.append(ParsedEvent(device_id, kind, value, raw=message))

    add(STATUS, last_segment(message.get("state")))

    context = message.get("context")
    if isinstance(context, dict) and context.get("message"):
        add(ACTION_REQUIRED_MESSAGE, context.get("message"))

    capability = message.get("capability")
    if isinstance(capability, dict):
        cap_id = capability.get("reference_capability_id")
        cap_state = capability.get("state") or {}
        if isinstance(cap_state, dict):
            add(PROGRAM, cap_state.get("name") or cap_state.get("text") or last_segment(cap_id))
            state_id = last_segment(cap_state.get("id"))
            add(CAPABILITY_STATE, state_id)
            if state_id:
                add(HEATING, state_id == "heating")
            progress = cap_state.get("progress")
            if isinstance(progress, dict):
                _parse_progress(progress, add)
        elif cap_id:
            add(PROGRAM, last_segment(cap_id))

        for setting in capability.get("settings") or []:
            if not isinstance(setting, dict):
                continue
            value = setting.get("value")
            ref = setting.get("reference_setting_id")
            unit = value.get("reference_unit_id") if isinstance(value, dict) else None
            kind = _kind(ref) or _kind(unit)
            if kind == "temperature":
                add(TEMPERATURE_SETPOINT, to_number(_amount(value)))
            elif kind == "speed":
                add(SPEED, _amount(value))
            elif kind == "time":
                add(DURATION, parse_duration(_amount(value)))
    return out


def _parse_progress(progress: dict[str, Any], add) -> None:  # noqa: ANN001
    ptype = str(progress.get("type", "")).lower()
    if ptype == "percentage" or (not ptype and "value" in progress):
        add(PROGRESS, to_number(progress.get("value")))
    if ptype == "timed" or "timer" in progress:
        add(DURATION, parse_duration(progress.get("duration")))
        add(REMAINING_TIME, parse_duration(progress.get("time_remaining")))
        add(ELAPSED_TIME, parse_duration(progress.get("time_elapsed")))
    if ptype == "track" or "current" in progress:
        kind = _kind(progress.get("reference_unit_id"))
        if kind == "temperature":
            add(TEMPERATURE, to_number(_amount(progress.get("current"))))
            add(TEMPERATURE_SETPOINT, to_number(_amount(progress.get("target"))))
        elif kind == "weight":
            add(WEIGHT, to_number(_amount(progress.get("current"))))


# The kCook Multi Smart (catalogue 168) reports its speed as a "Setting"
# event: 482 = speed 1, 483 = speed 2, ... (seen live, 482-493).
SPEED_SETTING_OFFSET = {"168": 481}

# Lowest settable temperature: a setpoint below it means heating off
# (the kCook Multi Smart sends 29 when set to 0).
MIN_SETPOINT = {"168": 30}


def heating_from_setpoint(catalogue_id: str | None, value: Any) -> bool | None:
    """False when the setpoint means "heating off", True when it is set."""
    minimum = MIN_SETPOINT.get(catalogue_id or "")
    number = to_number(value)
    if minimum is None or number is None:
        return None
    return number >= minimum


def setting_to_speed(catalogue_id: str | None, value: Any) -> int | None:
    """Speed encoded in a "Setting" event value, when the model is known."""
    offset = SPEED_SETTING_OFFSET.get(catalogue_id or "")
    number = to_number(value)
    if offset is None or number is None:
        return None
    speed = int(number) - offset
    return speed if 0 <= speed <= 20 else None
