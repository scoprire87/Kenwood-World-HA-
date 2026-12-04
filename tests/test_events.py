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


def test_kos_message():
    msg = {
        "type": "device_state_event",
        "device_id": "d1",
        "state": "kitchenos:DeviceState:Paused",
        "context": {"code": "lid", "message": "Chiudi il coperchio", "severity": "warn"},
        "capability": {
            "state": {
                "id": "kitchenos:CapabilityState:Cooking",
                "progress": {
                    "type": "track",
                    "reference_unit_id": "kitchenos:Unit:Celsius",
                    "current": 63,
                    "target": {"amount": 90},
                },
            }
        },
    }
    events = {e.type: e.value for e in ev.parse_kos_message(msg)}
    assert events["status"] == "paused"
    assert events["temperature"] == 63
    assert events["temperature_setpoint"] == 90
    assert events["heating"] is False
    assert events["action_required_message"] == "Chiudi il coperchio"
    assert ev.parse_kos_message({"type": "ephemeral_event", "title": "x"}) == []


def test_parse_duration():
    assert ev.parse_duration("PT1H2M3S") == 3723
    assert ev.parse_duration("00:05:00") == 300
    assert ev.parse_duration(90) == 90
    assert ev.parse_duration({"amount": 30}) == 30
    assert ev.parse_duration("soon") is None


def test_idle_status_clears_timers():
    state = ev.ApplianceState()
    state.apply(ev.ParsedEvent("1", "remaining_time", 60))
    state.apply(ev.ParsedEvent("1", "status", "kitchenos:DeviceState:Ready"))
    assert state.number("remaining_time") is None


def test_mqtt_channel_topics_as_lists():
    """The live server wraps topics in lists."""
    import importlib, sys, types
    from unittest import mock
    # api.py imports aiohttp and const relatively; load through the package path
    root = _PATH.parents[0]
    pkg = types.ModuleType("kwpkg"); pkg.__path__ = [str(root)]
    sys.modules["kwpkg"] = pkg
    try:
        api = importlib.import_module("kwpkg.api")
    except ImportError:  # aiohttp missing in a bare environment
        return
    ch = api.MqttChannel.from_json({
        "connection": {"host": "mqtt.getdrop.io", "port": 443, "scheme": "wss",
                       "username": "user-1", "password": "x", "client_id": "1-abc", "keep_alive": 60},
        "control": [{"topic": "drop/users/1/cmds"}],
        "events": [{"topic": "drop/users/1/clients/1-abc/events"}],
    })
    assert ch.scheme == "WSS"
    assert ch.events_topic == "drop/users/1/clients/1-abc/events"
    assert ch.control_topic == "drop/users/1/cmds"


def _ws(type_, value):
    return (
        '{"user_id":1,"appliance_id":"01a24253-0000-0000-0000-000000000001",'
        '"native_id":"AABBCCDDEEFF","step_id":null,"preset_id":null,'
        f'"event":{{"type":"{type_}","value":{value},"timestamp":1}}}}'
    ).encode()


def test_real_ws_messages():
    state = ev.ApplianceState()
    for payload in (_ws("Status", '"ready"'), _ws("Temperature", 91), _ws("TemperatureSetpoint", 60)):
        [event] = ev.parse_payload(payload)
        assert event.appliance_id == "01a24253-0000-0000-0000-000000000001"
        state.apply(event)
    assert state.values[ev.STATUS] == "ready"
    assert state.values[ev.TEMPERATURE] == 91


def test_remaining_time_counting_up_is_elapsed():
    state = ev.ApplianceState()
    for value in (538, 539, 540):
        [event] = ev.parse_payload(_ws("RemainingTime", value))
        state.apply(event)
    assert ev.REMAINING_TIME not in state.values
    assert state.values[ev.ELAPSED_TIME] == 540


def test_remaining_time_counting_down():
    state = ev.ApplianceState()
    for value in (600, 599, 598):
        [event] = ev.parse_payload(_ws("RemainingTime", value))
        state.apply(event)
    assert state.values[ev.REMAINING_TIME] == 598
    assert ev.ELAPSED_TIME not in state.values


def test_kcook_speed_from_setting():
    assert ev.setting_to_speed("168", 482) == 1
    assert ev.setting_to_speed("168", 483) == 2
    assert ev.setting_to_speed("168", 493) == 12
    assert ev.setting_to_speed("209", 483) is None


def test_timers_never_both_set():
    state = ev.ApplianceState()
    for value in (83, 84, 85):
        [event] = ev.parse_payload(_ws("RemainingTime", value))
        state.apply(event)
    [event] = ev.parse_payload(_ws("RemainingTime", 39))
    state.apply(event)
    assert state.values[ev.REMAINING_TIME] == 39
    assert ev.ELAPSED_TIME not in state.values


def test_kcook_heating_from_setpoint():
    assert ev.heating_from_setpoint("168", 29) is False
    assert ev.heating_from_setpoint("168", 30) is True
    assert ev.heating_from_setpoint("209", 29) is None


def test_action_required_message_with_code():
    state = ev.ApplianceState()
    [event] = ev.parse_payload(_ws("ActionRequiredMessage", '{"message":"Chiudere il coperchio","code":"E12"}'))
    state.apply(event)
    assert state.text(ev.ACTION_REQUIRED_MESSAGE) == "Chiudere il coperchio"
    assert state.text(ev.ERROR_CODE) == "E12"
    assert state.problem is True
    [event] = ev.parse_payload(_ws("Status", '"ready"'))
    state.apply(event)
    assert ev.ACTION_REQUIRED_MESSAGE not in state.values
    assert ev.ERROR_CODE not in state.values
    assert state.problem is False


def test_error_status_with_description():
    state = ev.ApplianceState()
    [event] = ev.parse_payload(
        b'{"appliance_id":"a","event":{"type":"Status","value":"error","description":"Motore surriscaldato"}}'
    )
    state.apply(event)
    assert state.status == "error"
    assert state.text(ev.ACTION_REQUIRED_MESSAGE) == "Motore surriscaldato"
    assert state.problem is True
