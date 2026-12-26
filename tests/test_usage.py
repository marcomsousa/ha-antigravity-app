"""Tests for ha_antigravity_app.usage (agy usage --json & HA discovery)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from ha_antigravity_app.config import AppConfig, MqttConfig
from ha_antigravity_app.usage import (
    QuotaBucket,
    QuotaResetEvent,
    UsageSnapshot,
    build_discovery_and_state_messages,
    detect_quota_resets,
    extract_json_dict,
    has_due_reset_time,
    load_usage_state,
    normalize_reset_time,
    parse_usage_output,
    save_usage_state,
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


def _bucket(
    bucket_id: str,
    remaining: float,
    reset_time: str | None = "2027-01-01T16:00:00+00:00",
    *,
    group_name: str = "Gemini Models",
    window: str = "weekly",
    bucket_name: str = "Weekly Limit Remaining",
) -> QuotaBucket:
    return QuotaBucket(
        bucket_id=bucket_id,
        group_name=group_name,
        group_description="Gemini models",
        window=window,
        bucket_name=bucket_name,
        remaining_percent=remaining,
        reset_time=reset_time,
        description="",
    )


def test_detect_quota_resets_scenarios() -> None:
    prev_snap = UsageSnapshot(buckets=(_bucket("gemini_weekly", 40.0),))
    curr_full = UsageSnapshot(
        buckets=(_bucket("gemini_weekly", 100.0, "2027-01-08T16:00:00+00:00"),)
    )

    # First baseline never fires fake resets
    assert detect_quota_resets(None, curr_full) == ()

    # Scheduled weekly reset within 120s grace window
    at_deadline = datetime(2027, 1, 1, 15, 58, 30, tzinfo=UTC)
    events = detect_quota_resets(prev_snap, curr_full, now=at_deadline)
    assert len(events) == 1
    assert events[0].event_type == "weekly_reset"
    assert events[0].previous_remaining == 40.0
    assert events[0].remaining == 100.0

    # Scheduled weekly reset with rapid reuse (lower remaining, new window > 5m later)
    curr_reused = UsageSnapshot(
        buckets=(_bucket("gemini_weekly", 30.0, "2027-01-08T16:00:00+00:00"),)
    )
    after_deadline = datetime(2027, 1, 1, 16, 1, 0, tzinfo=UTC)
    events = detect_quota_resets(prev_snap, curr_reused, now=after_deadline)
    assert len(events) == 1
    assert events[0].event_type == "weekly_reset"

    # Scheduled 5h reset at deadline
    prev_5h = UsageSnapshot(buckets=(_bucket("gemini_5h", 20.0, window="5h"),))
    curr_5h = UsageSnapshot(
        buckets=(_bucket("gemini_5h", 100.0, "2027-01-01T21:00:00+00:00", window="5h"),)
    )
    events_5h = detect_quota_resets(prev_5h, curr_5h, now=after_deadline)
    assert len(events_5h) == 1
    assert events_5h[0].event_type == "5h_reset"

    # Google free/bonus reset before scheduled deadline (restored to 100.0%)
    before_deadline = datetime(2026, 12, 30, 12, 0, 0, tzinfo=UTC)
    curr_bonus = UsageSnapshot(buckets=(_bucket("gemini_weekly", 100.0, None),))
    events = detect_quota_resets(prev_snap, curr_bonus, now=before_deadline)
    assert len(events) == 1
    assert events[0].event_type == "bonus_reset"

    # Google bonus reset with immediate usage before next poll (new window > 5m later)
    curr_bonus_used = UsageSnapshot(
        buckets=(_bucket("gemini_weekly", 95.0, "2027-01-06T12:00:00+00:00"),)
    )
    events = detect_quota_resets(prev_snap, curr_bonus_used, now=before_deadline)
    assert len(events) == 1
    assert events[0].event_type == "bonus_reset"

    # Mid-window bump NOT reaching 100.0% with same window -> no trigger
    curr_bump = UsageSnapshot(buckets=(_bucket("gemini_weekly", 60.0),))
    assert detect_quota_resets(prev_snap, curr_bump, now=before_deadline) == ()

    # Idle 100% -> 100%, decrease, tiny timestamp jitter, and new unknown bucket
    full_prev = UsageSnapshot(buckets=(_bucket("gemini_weekly", 100.0, None),))
    assert detect_quota_resets(full_prev, curr_bonus, now=before_deadline) == ()

    curr_decrease = UsageSnapshot(buckets=(_bucket("gemini_weekly", 35.0),))
    assert detect_quota_resets(prev_snap, curr_decrease, now=before_deadline) == ()

    curr_jitter = UsageSnapshot(
        buckets=(_bucket("gemini_weekly", 40.0, "2027-01-01T16:00:04+00:00"),)
    )
    assert detect_quota_resets(prev_snap, curr_jitter, now=after_deadline) == ()

    curr_new_bucket = UsageSnapshot(
        buckets=(
            _bucket("gemini_weekly", 40.0),
            _bucket("new_bucket", 100.0, None),
        )
    )
    assert detect_quota_resets(prev_snap, curr_new_bucket, now=before_deadline) == ()


def test_has_due_reset_time() -> None:
    snap = UsageSnapshot(
        buckets=(
            _bucket("no_reset", 100.0, None),
            _bucket("gemini_5h", 50.0, "2026-12-26T20:00:00+00:00"),
        )
    )
    assert has_due_reset_time(None, now=datetime.now(UTC), last_poll_utc=None) is False
    assert (
        has_due_reset_time(
            snap,
            now=datetime(2026, 12, 26, 19, 59, 0, tzinfo=UTC),
            last_poll_utc=None,
        )
        is False
    )
    assert (
        has_due_reset_time(
            snap,
            now=datetime(2026, 12, 26, 20, 0, 5, tzinfo=UTC),
            last_poll_utc=None,
        )
        is True
    )
    assert (
        has_due_reset_time(
            snap,
            now=datetime(2026, 12, 26, 20, 5, 0, tzinfo=UTC),
            last_poll_utc=datetime(2026, 12, 26, 20, 1, 0, tzinfo=UTC),
        )
        is False
    )


def test_usage_state_persistence_and_errors(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    state_path = tmp_path / "nested" / "usage-state.json"
    assert load_usage_state(state_path) is None

    snap = UsageSnapshot(buckets=(_bucket("gemini_weekly", 79.2),))
    save_usage_state(snap, state_path)
    loaded = load_usage_state(state_path)
    assert loaded == snap

    # Invalid JSON / wrong top-level type / invalid buckets
    state_path.write_text("{bad", encoding="utf-8")
    assert load_usage_state(state_path) is None

    state_path.write_text("[]", encoding="utf-8")
    assert load_usage_state(state_path) is None

    state_path.write_text('{"buckets": "nope"}', encoding="utf-8")
    assert load_usage_state(state_path) is None

    state_path.write_text(
        json.dumps(
            {
                "buckets": [
                    "skip",
                    {"bucket_id": "", "remaining_percent": 50},
                    {"bucket_id": "bad_bool", "remaining_percent": True},
                    {"bucket_id": "valid", "remaining_percent": 120},
                ]
            }
        ),
        encoding="utf-8",
    )
    partial = load_usage_state(state_path)
    assert partial is not None
    assert len(partial.buckets) == 1
    assert partial.buckets[0].bucket_id == "valid"
    assert partial.buckets[0].remaining_percent == 100.0

    # Temp file cleanup on replace error
    def fail_replace(_self: Path, _dst: object) -> Path:
        raise OSError("disk full")

    monkeypatch.setattr(Path, "replace", fail_replace)
    with pytest.raises(OSError, match="disk full"):
        save_usage_state(snap, state_path)
    assert list(state_path.parent.glob("*.tmp")) == []


def test_build_discovery_and_state_messages() -> None:
    snap = parse_usage_output(SAMPLE_USAGE_JSON)
    cfg = AppConfig(
        instance_name="home-assistant",
        mqtt=MqttConfig(server="mqtt://core-mosquitto", base_topic="antigravity"),
    )
    reset_ev_weekly = QuotaResetEvent(
        bucket_id="gemini_weekly",
        group_name="Gemini Models",
        window="weekly",
        bucket_name="Weekly Limit Remaining",
        event_type="bonus_reset",
        previous_remaining=79.2,
        remaining=100.0,
        previous_reset_time="2027-01-01T16:38:24+00:00",
        reset_time=None,
    )
    reset_ev_5h = QuotaResetEvent(
        bucket_id="gemini_5h",
        group_name="Gemini Models",
        window="5h",
        bucket_name="Five Hour Limit Remaining",
        event_type="5h_reset",
        previous_remaining=49.1,
        remaining=100.0,
        previous_reset_time="2026-12-26T21:03:51+00:00",
        reset_time=None,
    )
    reset_ev_weekly_sched = QuotaResetEvent(
        bucket_id="gemini_weekly",
        group_name="Gemini Models",
        window="weekly",
        bucket_name="Weekly Limit Remaining",
        event_type="weekly_reset",
        previous_remaining=79.2,
        remaining=100.0,
        previous_reset_time="2027-01-01T16:38:24+00:00",
        reset_time=None,
    )
    messages = build_discovery_and_state_messages(
        config=cfg,
        snapshot=snap,
        running=True,
        logged_in=True,
        agy_version="1.6.4",
        reset_events=(reset_ev_weekly, reset_ev_5h),
    )
    by_topic = {topic: (payload, retain) for topic, payload, retain in messages}

    bin_topic = (
        "homeassistant/binary_sensor/antigravity_home_assistant/remote_control/config"
    )
    assert bin_topic in by_topic
    bin_cfg = json.loads(by_topic[bin_topic][0])
    assert bin_cfg["default_entity_id"] == "binary_sensor.antigravity_remote_control"
    assert bin_cfg["device_class"] == "connectivity"
    assert by_topic[bin_topic][1] is True

    # Single device-wide event & device_automation discovery configs (retained)
    summary_evt_cfg_topic = (
        "homeassistant/event/antigravity_home_assistant/quota_reset/config"
    )
    summary_trg_cfg_topic = (
        "homeassistant/device_automation/antigravity_home_assistant/quota_reset/config"
    )
    assert by_topic[summary_evt_cfg_topic][1] is True
    assert by_topic[summary_trg_cfg_topic][1] is True

    # No per-bucket event or device_automation configs should be emitted
    assert not any("_quota_reset/config" in t for t in by_topic)

    summary_evt_cfg = json.loads(by_topic[summary_evt_cfg_topic][0])
    assert summary_evt_cfg["default_entity_id"] == "event.antigravity_quota_reset"
    assert summary_evt_cfg["event_types"] == [
        "weekly_reset",
        "5h_reset",
        "bonus_reset",
    ]

    summary_trg_cfg = json.loads(by_topic[summary_trg_cfg_topic][0])
    assert summary_trg_cfg["automation_type"] == "trigger"
    assert summary_trg_cfg["type"] == "action"
    assert summary_trg_cfg["subtype"] == "quota_reset"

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

    # Exactly one aggregated non-retained event message on quota_reset
    evt_messages = [(t, p, r) for t, p, r in messages if "/events/" in t]
    assert len(evt_messages) == 1
    evt_topic, payload_str, retain = evt_messages[0]
    assert evt_topic == "antigravity/home_assistant/events/quota_reset"
    assert retain is False
    evt_payload = json.loads(payload_str)
    assert evt_payload["event_type"] == "bonus_reset"
    assert evt_payload["count"] == 2
    assert evt_payload["buckets"] == ["gemini_weekly", "gemini_5h"]
    assert evt_payload["groups"] == ["Gemini Models"]
    assert evt_payload["windows"] == ["weekly", "5h"]
    assert len(evt_payload["resets"]) == 2
    assert evt_payload["resets"][0]["previous_remaining"] == 79.2
    assert evt_payload["resets"][0]["remaining"] == 100.0
    assert evt_payload["resets"][0]["reset_time"] is None
    assert "title" not in evt_payload
    assert "summary" not in evt_payload

    # weekly_reset + 5h_reset -> top-level event_type is weekly_reset
    weekly_messages = build_discovery_and_state_messages(
        config=cfg,
        snapshot=snap,
        running=True,
        logged_in=True,
        reset_events=(reset_ev_weekly_sched, reset_ev_5h),
    )
    weekly_evts = [json.loads(p) for t, p, r in weekly_messages if "/events/" in t]
    assert len(weekly_evts) == 1
    assert weekly_evts[0]["event_type"] == "weekly_reset"
    assert weekly_evts[0]["count"] == 2

    # Only 5h_reset event -> top-level event_type is 5h_reset
    h5_messages = build_discovery_and_state_messages(
        config=cfg,
        snapshot=snap,
        running=True,
        logged_in=True,
        reset_events=(reset_ev_5h,),
    )
    h5_evts = [json.loads(p) for t, p, r in h5_messages if "/events/" in t]
    assert len(h5_evts) == 1
    assert h5_evts[0]["event_type"] == "5h_reset"
    assert h5_evts[0]["count"] == 1
