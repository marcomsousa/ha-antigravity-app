"""Tests for ha_antigravity_app.usage (agy usage --json & HA discovery)."""

from __future__ import annotations

import json

from ha_antigravity_app.config import AppConfig, MqttConfig
from ha_antigravity_app.usage import (
    build_discovery_and_state_messages,
    extract_json_dict,
    normalize_reset_time,
    parse_usage_output,
    slugify,
)

SAMPLE_USAGE_JSON = json.dumps(
    {
        "conversation_id": "",
        "status": "SUCCESS",
        "command": {
            "name": "usage",
            "data": {
                "groups": [
                    {
                        "name": "Gemini Models",
                        "description": "Gemini Neon, Gemini Helium",
                        "buckets": [
                            {
                                "id": "gemini-weekly",
                                "name": "Weekly Limit Remaining",
                                "description": "Refreshes in 5 days",
                                "window": "weekly",
                                "remaining_fraction": 0.792333,
                                "reset_time": "2027-01-01T16:38:24Z",
                            },
                            {
                                "id": "gemini-5h",
                                "name": "Five Hour Limit Remaining",
                                "window": "5h",
                                "remaining_fraction": 0.490818,
                                "reset_time": "2026-12-26T21:03:51Z",
                            },
                        ],
                    },
                    {
                        "name": "Claude and GPT models",
                        "description": "Claude Opus 5.5, Claude Sonnet 5.5",
                        "buckets": [
                            {
                                "id": "3p-weekly",
                                "name": "Weekly Limit Remaining",
                                "window": "weekly",
                                "remaining_fraction": 0.949412,
                                "reset_time": "2027-01-01T10:46:00Z",
                            },
                            {
                                "id": "3p-5h",
                                "name": "Five Hour Limit Remaining",
                                "window": "5h",
                                "remaining_fraction": 1,
                            },
                        ],
                    },
                ]
            },
        },
    }
)


def test_slugify_and_normalize_reset_time() -> None:
    assert slugify("Gemini-Models 5h!") == "gemini_models_5h"
    assert slugify("!!!") == "unknown"
    assert normalize_reset_time("2027-01-01T16:38:24Z") == "2027-01-01T16:38:24+00:00"
    assert normalize_reset_time("2027-01-01T16:38:24") == "2027-01-01T16:38:24+00:00"
    assert normalize_reset_time("  ") is None
    assert normalize_reset_time("not-a-date") is None
    assert normalize_reset_time(None) is None


def test_extract_json_dict_handles_warnings_and_garbage() -> None:
    assert extract_json_dict("") is None
    assert extract_json_dict("not json") is None
    assert extract_json_dict("WARNING: notice\n" + '{"a": 1}\n') == {"a": 1}
    assert extract_json_dict("{broken\nplain text") is None


def test_parse_usage_output_real_and_edge_cases() -> None:
    snap = parse_usage_output("WARNING: startup\n" + SAMPLE_USAGE_JSON)
    assert snap is not None
    assert len(snap.buckets) == 4
    by_id = {b.bucket_id: b for b in snap.buckets}
    assert by_id["gemini_weekly"].remaining_percent == 79.2
    assert by_id["gemini_weekly"].reset_time == "2027-01-01T16:38:24+00:00"
    assert by_id["gemini_5h"].remaining_percent == 49.1
    assert by_id["3p_weekly"].remaining_percent == 94.9
    assert by_id["3p_5h"].remaining_percent == 100.0
    assert by_id["3p_5h"].reset_time is None

    # Fallback top-level groups + non-dict/invalid buckets skipped
    alt = parse_usage_output(
        json.dumps(
            {
                "groups": [
                    {
                        "name": "Custom Group",
                        "buckets": [
                            "skip-me",
                            {"remaining_fraction": True},
                            {"window": "daily", "remaining_fraction": 1.5},
                        ],
                    },
                    {"name": "No Buckets", "buckets": "bad"},
                ]
            }
        )
    )
    assert alt is not None
    assert len(alt.buckets) == 1
    assert alt.buckets[0].bucket_id == "custom_group_daily"
    assert alt.buckets[0].remaining_percent == 100.0

    assert parse_usage_output("invalid") is None
    assert parse_usage_output('{"ok": true}') is None


def test_build_discovery_and_state_messages() -> None:
    snap = parse_usage_output(SAMPLE_USAGE_JSON)
    cfg = AppConfig(
        instance_name="home-assistant",
        mqtt=MqttConfig(server="mqtt://core-mosquitto", base_topic="antigravity"),
    )
    messages = build_discovery_and_state_messages(
        config=cfg,
        snapshot=snap,
        running=True,
        logged_in=True,
        agy_version="1.6.4",
    )
    by_topic = {topic: (payload, retain) for topic, payload, retain in messages}
    assert all(retain for _, retain in by_topic.values())

    bin_topic = (
        "homeassistant/binary_sensor/antigravity_home_assistant/remote_control/config"
    )
    assert bin_topic in by_topic
    bin_cfg = json.loads(by_topic[bin_topic][0])
    assert bin_cfg["default_entity_id"] == "binary_sensor.antigravity_remote_control"
    assert bin_cfg["device_class"] == "connectivity"

    assert by_topic["antigravity/home_assistant/availability"][0] == "online"
    daemon_state = json.loads(by_topic["antigravity/home_assistant/daemon"][0])
    assert daemon_state["running"] is True
    assert daemon_state["version"] == "1.6.4"

    rem_topic = (
        "homeassistant/sensor/antigravity_home_assistant/gemini_weekly_remaining/config"
    )
    reset_topic = "homeassistant/sensor/antigravity_home_assistant/3p_5h_reset/config"
    rem_cfg = json.loads(by_topic[rem_topic][0])
    assert rem_cfg["unit_of_measurement"] == "%"
    assert rem_cfg["state_class"] == "measurement"
    assert rem_cfg["default_entity_id"] == "sensor.antigravity_gemini_weekly_remaining"

    reset_cfg = json.loads(by_topic[reset_topic][0])
    assert reset_cfg["device_class"] == "timestamp"
    assert "value_json['3p_5h'].reset_time" in reset_cfg["value_template"]
    assert "else 'None'" in reset_cfg["value_template"]
    assert "value_json['gemini_weekly'].remaining" in rem_cfg["value_template"]
    assert "value_json['gemini_weekly'] | tojson" in rem_cfg["json_attributes_template"]

    usage_state = json.loads(by_topic["antigravity/home_assistant/usage"][0])
    assert usage_state["gemini_weekly"]["remaining"] == 79.2
    assert usage_state["3p_5h"]["remaining"] == 100.0
    assert usage_state["3p_5h"]["reset_time"] is None
