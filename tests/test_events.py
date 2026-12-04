"""Tests for the HA-independent event parser."""

import importlib.util
import pathlib
import sys

_PATH = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "kenwood_world" / "events.py"
_spec = importlib.util.spec_from_file_location("kw_events", _PATH)
ev = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = ev
_spec.loader.exec_module(ev)


def test_normalize_type():
    assert ev.normalize_type("RemainingTime") == "remaining_time"
    assert ev.normalize_type("remaining_time") == "remaining_time"
    assert ev.normalize_type("TemperatureSetpointReached") == "temperature_setpoint_reached"
    assert ev.normalize_type("PM25") == "pm25"
    assert ev.normalize_type(None) == "unknown"


def test_parse_holder_and_state():
    payload = (
        b'{"appliance_id": 42, "event": {"type": "Temperature", '
        b'"value": {"value": 80, "unit": "c"}, "timestamp": 1}}'
    )
    [event] = ev.parse_payload(payload)
    assert event.appliance_id == "42"
    assert event.type == "temperature"

    state = ev.ApplianceState()
    state.apply(event)
    assert state.number("temperature") == 80
    assert state.connected


def test_parse_list_and_bare_event():
    payload = [
        {"appliance_id": "1", "event": [{"type": "Status", "value": "running"}]},
        {"type": "Heating", "value": True},
        "garbage",
    ]
    events = ev.parse_payload(payload)
    assert [e.type for e in events] == ["status", "heating"]
    assert events[1].appliance_id is None


def test_status_and_implied_status():
    state = ev.ApplianceState()
    state.apply(ev.ParsedEvent("1", "status", "Running"))
    assert state.status == "running"
    state.apply(ev.ParsedEvent("1", "program_finished", None))
    assert state.status == "ready"
    state.apply(ev.ParsedEvent("1", "status", "weird"))
    assert state.status == "unknown"


def test_converters():
    assert ev.to_bool("on") is True
    assert ev.to_bool({"value": 0}) is False
    assert ev.to_bool("maybe") is None
    assert ev.to_number("12.5") == 12.5
    assert ev.to_number(True) is None
    assert ev.parse_payload(b"not json") == []
