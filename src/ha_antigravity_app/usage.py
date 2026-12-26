"""Parser for ``agy usage --json`` and Home Assistant MQTT Discovery builder."""

from __future__ import annotations

import json
import re
import tempfile
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

if TYPE_CHECKING:
    from collections.abc import Sequence

    from ha_antigravity_app.config import AppConfig

_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")

RESET_INCREASE_THRESHOLD = 0.5
SCHEDULED_GRACE_SECONDS = 120.0
WINDOW_ROLLOVER_MIN_SECONDS = 300.0

QuotaResetType = Literal["scheduled_reset", "bonus_reset"]
QUOTA_RESET_EVENT_TYPES: tuple[str, ...] = ("scheduled_reset", "bonus_reset")


@dataclass(frozen=True, slots=True)
class QuotaBucket:
    """Single quota limit bucket returned by ``agy usage --json``."""

    bucket_id: str
    group_name: str
    group_description: str
    window: str
    bucket_name: str
    remaining_percent: float
    reset_time: str | None
    description: str


@dataclass(frozen=True, slots=True)
class UsageSnapshot:
    """Parsed quota snapshot from official ``agy usage --json``."""

    buckets: tuple[QuotaBucket, ...]


@dataclass(frozen=True, slots=True)
class QuotaResetEvent:
    """Detected quota reset for a single bucket (scheduled or bonus/early)."""

    bucket_id: str
    group_name: str
    window: str
    bucket_name: str
    event_type: QuotaResetType
    previous_remaining: float
    remaining: float
    previous_reset_time: str | None
    reset_time: str | None


def slugify(value: str) -> str:
    """Normalize an arbitrary label into a safe lowercase MQTT/entity slug."""
    cleaned = _NON_ALNUM_RE.sub("_", value.lower()).strip("_")
    return cleaned or "unknown"


def extract_json_dict(raw_output: str) -> dict[str, Any] | None:
    """Extract a JSON object from CLI stdout, tolerating leading warning lines."""
    text = raw_output.strip()
    if not text:
        return None
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass
    for line in reversed(text.splitlines()):
        candidate = line.strip()
        if not candidate.startswith("{"):
            continue
        try:
            parsed = json.loads(candidate)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            continue
    return None


def normalize_reset_time(raw: object) -> str | None:
    """Normalize an ISO-8601 reset timestamp string to UTC ``+00:00`` format."""
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC).isoformat()


def _extract_groups(payload: dict[str, Any]) -> list[dict[str, Any]] | None:
    command = payload.get("command")
    if isinstance(command, dict):
        data = command.get("data")
        if isinstance(data, dict) and isinstance(data.get("groups"), list):
            return [g for g in data["groups"] if isinstance(g, dict)]
    if isinstance(payload.get("groups"), list):
        return [g for g in payload["groups"] if isinstance(g, dict)]
    return None


def parse_usage_output(raw_output: str) -> UsageSnapshot | None:
    """Parse ``agy usage --json`` stdout into a structured ``UsageSnapshot``."""
    payload = extract_json_dict(raw_output)
    if payload is None:
        return None
    groups = _extract_groups(payload)
    if groups is None:
        return None

    buckets: list[QuotaBucket] = []
    for group in groups:
        group_name = str(group.get("name") or "Unknown")
        group_desc = str(group.get("description") or "")
        raw_buckets = group.get("buckets")
        if not isinstance(raw_buckets, list):
            continue
        for item in raw_buckets:
            if not isinstance(item, dict):
                continue
            raw_frac = item.get("remaining_fraction")
            if isinstance(raw_frac, bool) or not isinstance(raw_frac, (int, float)):
                continue
            clamped = max(0.0, min(1.0, float(raw_frac)))
            window = str(item.get("window") or "limit")
            bucket_name = str(item.get("name") or window)
            raw_id = item.get("id")
            bucket_id = (
                slugify(str(raw_id)) if raw_id else slugify(f"{group_name}_{window}")
            )
            buckets.append(
                QuotaBucket(
                    bucket_id=bucket_id,
                    group_name=group_name,
                    group_description=group_desc,
                    window=window,
                    bucket_name=bucket_name,
                    remaining_percent=round(clamped * 100.0, 1),
                    reset_time=normalize_reset_time(item.get("reset_time")),
                    description=str(item.get("description") or ""),
                )
            )
    return UsageSnapshot(buckets=tuple(buckets))


def _parse_utc_timestamp(value: str | None) -> datetime | None:
    normalized = normalize_reset_time(value)
    if normalized is None:
        return None
    return datetime.fromisoformat(normalized).astimezone(UTC)


def detect_quota_resets(
    previous: UsageSnapshot | None,
    current: UsageSnapshot,
    *,
    now: datetime | None = None,
) -> tuple[QuotaResetEvent, ...]:
    """Detect scheduled or early/bonus quota resets between two usage snapshots."""
    if previous is None:
        return ()
    now_utc = datetime.now(UTC) if now is None else now.astimezone(UTC)
    prev_by_id = {bucket.bucket_id: bucket for bucket in previous.buckets}
    events: list[QuotaResetEvent] = []

    for curr in current.buckets:
        prev = prev_by_id.get(curr.bucket_id)
        if prev is None:
            continue
        prev_reset_dt = _parse_utc_timestamp(prev.reset_time)
        curr_reset_dt = _parse_utc_timestamp(curr.reset_time)
        restored_to_full = (
            prev.remaining_percent < 100.0 and curr.remaining_percent >= 100.0
        )
        deadline_passed = prev_reset_dt is not None and now_utc >= (
            prev_reset_dt - timedelta(seconds=SCHEDULED_GRACE_SECONDS)
        )
        new_window = prev_reset_dt is not None and (
            curr_reset_dt is None
            or curr_reset_dt
            > prev_reset_dt + timedelta(seconds=WINDOW_ROLLOVER_MIN_SECONDS)
        )
        scheduled_rollover = deadline_passed and new_window
        early_reset_with_usage = (
            curr.remaining_percent >= prev.remaining_percent + RESET_INCREASE_THRESHOLD
            and new_window
        )
        if not (restored_to_full or scheduled_rollover or early_reset_with_usage):
            continue
        event_type: QuotaResetType = (
            "scheduled_reset" if deadline_passed else "bonus_reset"
        )
        events.append(
            QuotaResetEvent(
                bucket_id=curr.bucket_id,
                group_name=curr.group_name,
                window=curr.window,
                bucket_name=curr.bucket_name,
                event_type=event_type,
                previous_remaining=prev.remaining_percent,
                remaining=curr.remaining_percent,
                previous_reset_time=prev.reset_time,
                reset_time=curr.reset_time,
            )
        )
    return tuple(events)


def has_due_reset_time(
    snapshot: UsageSnapshot | None,
    *,
    now: datetime,
    last_poll_utc: datetime | None,
) -> bool:
    """Return True if any bucket reset timestamp passed since the last poll."""
    if snapshot is None:
        return False
    now_utc = now.astimezone(UTC)
    last_utc = None if last_poll_utc is None else last_poll_utc.astimezone(UTC)
    for bucket in snapshot.buckets:
        reset_dt = _parse_utc_timestamp(bucket.reset_time)
        if reset_dt is None or reset_dt > now_utc:
            continue
        if last_utc is None or last_utc < reset_dt:
            return True
    return False


def load_usage_state(path: Path) -> UsageSnapshot | None:
    """Load persisted baseline ``UsageSnapshot`` from JSON, returning None on error."""
    try:
        raw_text = path.read_text(encoding="utf-8")
        payload = json.loads(raw_text)
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(payload, dict):
        return None
    raw_buckets = payload.get("buckets")
    if not isinstance(raw_buckets, list):
        return None
    buckets: list[QuotaBucket] = []
    for item in raw_buckets:
        if not isinstance(item, dict):
            continue
        bucket_id = item.get("bucket_id")
        remaining = item.get("remaining_percent")
        if not isinstance(bucket_id, str) or not bucket_id:
            continue
        if isinstance(remaining, bool) or not isinstance(remaining, (int, float)):
            continue
        clamped = max(0.0, min(100.0, float(remaining)))
        buckets.append(
            QuotaBucket(
                bucket_id=bucket_id,
                group_name=str(item.get("group_name") or "Unknown"),
                group_description=str(item.get("group_description") or ""),
                window=str(item.get("window") or "limit"),
                bucket_name=str(item.get("bucket_name") or "limit"),
                remaining_percent=round(clamped, 1),
                reset_time=normalize_reset_time(item.get("reset_time")),
                description=str(item.get("description") or ""),
            )
        )
    return UsageSnapshot(buckets=tuple(buckets))


def save_usage_state(snapshot: UsageSnapshot, path: Path) -> None:
    """Persist ``snapshot`` atomically with ``0600`` permissions."""
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(
        {
            "buckets": [
                {
                    "bucket_id": bucket.bucket_id,
                    "group_name": bucket.group_name,
                    "group_description": bucket.group_description,
                    "window": bucket.window,
                    "bucket_name": bucket.bucket_name,
                    "remaining_percent": bucket.remaining_percent,
                    "reset_time": bucket.reset_time,
                    "description": bucket.description,
                }
                for bucket in snapshot.buckets
            ]
        },
        sort_keys=True,
    )
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            tmp_path = Path(handle.name)
            handle.write(payload)
        tmp_path.chmod(0o600)
        tmp_path.replace(path)
        tmp_path = None
    finally:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)


def _window_label(window: str) -> str:
    if window == "weekly":
        return "Weekly"
    if window == "5h":
        return "5-Hour"
    return window.replace("_", " ").title()


def build_discovery_and_state_messages(
    *,
    config: AppConfig,
    snapshot: UsageSnapshot | None,
    running: bool,
    logged_in: bool,
    agy_version: str = "unknown",
    availability: str = "online",
    reset_events: Sequence[QuotaResetEvent] = (),
) -> list[tuple[str, str, bool]]:
    """Build retained MQTT Auto-Discovery configs and state payloads."""
    instance_slug = slugify(config.instance_name)
    base = config.mqtt.base_topic.strip("/")
    avail_topic = f"{base}/{instance_slug}/availability"
    daemon_topic = f"{base}/{instance_slug}/daemon"
    usage_topic = f"{base}/{instance_slug}/usage"
    events_prefix = f"{base}/{instance_slug}/events"
    summary_event_topic = f"{events_prefix}/quota_reset"

    device: dict[str, Any] = {
        "identifiers": [f"antigravity_remote_{instance_slug}"],
        "name": f"Antigravity Remote Control ({config.instance_name})",
        "manufacturer": "Google",
        "model": "Antigravity CLI (agy)",
        "sw_version": agy_version,
    }

    messages: list[tuple[str, str, bool]] = []

    binary_config: dict[str, Any] = {
        "name": "Remote Control",
        "unique_id": f"antigravity_{instance_slug}_remote_control",
        "default_entity_id": "binary_sensor.antigravity_remote_control",
        "device_class": "connectivity",
        "availability_topic": avail_topic,
        "state_topic": daemon_topic,
        "value_template": "{{ 'ON' if value_json.running else 'OFF' }}",
        "json_attributes_topic": daemon_topic,
        "device": device,
    }
    messages.append(
        (
            f"homeassistant/binary_sensor/antigravity_{instance_slug}"
            "/remote_control/config",
            json.dumps(binary_config, sort_keys=True),
            True,
        )
    )

    summary_event_cfg: dict[str, Any] = {
        "name": "Quota Reset",
        "unique_id": f"antigravity_{instance_slug}_quota_reset",
        "default_entity_id": "event.antigravity_quota_reset",
        "event_types": list(QUOTA_RESET_EVENT_TYPES),
        "icon": "mdi:refresh",
        "availability_topic": avail_topic,
        "state_topic": summary_event_topic,
        "device": device,
    }
    messages.append(
        (
            f"homeassistant/event/antigravity_{instance_slug}/quota_reset/config",
            json.dumps(summary_event_cfg, sort_keys=True),
            True,
        )
    )

    summary_trigger_cfg: dict[str, Any] = {
        "automation_type": "trigger",
        "type": "action",
        "subtype": "quota_reset",
        "topic": summary_event_topic,
        "device": device,
    }
    messages.append(
        (
            f"homeassistant/device_automation/antigravity_{instance_slug}"
            "/quota_reset/config",
            json.dumps(summary_trigger_cfg, sort_keys=True),
            True,
        )
    )

    daemon_payload = {
        "instance_name": config.instance_name,
        "logged_in": logged_in,
        "running": running,
        "version": agy_version,
    }
    messages.append((avail_topic, availability, True))
    messages.append((daemon_topic, json.dumps(daemon_payload, sort_keys=True), True))

    if snapshot is not None and snapshot.buckets:
        usage_payload: dict[str, Any] = {}
        for bucket in snapshot.buckets:
            label = _window_label(bucket.window)
            remaining_cfg: dict[str, Any] = {
                "name": f"{bucket.group_name} {label} Remaining",
                "unique_id": (
                    f"antigravity_{instance_slug}_{bucket.bucket_id}_remaining"
                ),
                "default_entity_id": f"sensor.antigravity_{bucket.bucket_id}_remaining",
                "unit_of_measurement": "%",
                "state_class": "measurement",
                "suggested_display_precision": 1,
                "icon": "mdi:gauge",
                "availability_topic": avail_topic,
                "state_topic": usage_topic,
                "value_template": (
                    f"{{{{ value_json['{bucket.bucket_id}'].remaining }}}}"
                ),
                "json_attributes_topic": usage_topic,
                "json_attributes_template": (
                    f"{{{{ value_json['{bucket.bucket_id}'] | tojson }}}}"
                ),
                "device": device,
            }
            messages.append(
                (
                    f"homeassistant/sensor/antigravity_{instance_slug}"
                    f"/{bucket.bucket_id}_remaining/config",
                    json.dumps(remaining_cfg, sort_keys=True),
                    True,
                )
            )

            reset_cfg: dict[str, Any] = {
                "name": f"{bucket.group_name} {label} Reset",
                "unique_id": f"antigravity_{instance_slug}_{bucket.bucket_id}_reset",
                "default_entity_id": f"sensor.antigravity_{bucket.bucket_id}_reset",
                "device_class": "timestamp",
                "icon": "mdi:clock-outline",
                "availability_topic": avail_topic,
                "state_topic": usage_topic,
                "value_template": (
                    f"{{{{ value_json['{bucket.bucket_id}'].reset_time "
                    f"if value_json['{bucket.bucket_id}'].reset_time else 'None' }}}}"
                ),
                "device": device,
            }
            messages.append(
                (
                    f"homeassistant/sensor/antigravity_{instance_slug}"
                    f"/{bucket.bucket_id}_reset/config",
                    json.dumps(reset_cfg, sort_keys=True),
                    True,
                )
            )

            bucket_event_topic = f"{events_prefix}/{bucket.bucket_id}_reset"
            bucket_event_cfg: dict[str, Any] = {
                "name": f"{bucket.group_name} {label} Quota Reset",
                "unique_id": (
                    f"antigravity_{instance_slug}_{bucket.bucket_id}_quota_reset"
                ),
                "default_entity_id": (
                    f"event.antigravity_{bucket.bucket_id}_quota_reset"
                ),
                "event_types": list(QUOTA_RESET_EVENT_TYPES),
                "icon": "mdi:refresh",
                "availability_topic": avail_topic,
                "state_topic": bucket_event_topic,
                "device": device,
            }
            messages.append(
                (
                    f"homeassistant/event/antigravity_{instance_slug}"
                    f"/{bucket.bucket_id}_quota_reset/config",
                    json.dumps(bucket_event_cfg, sort_keys=True),
                    True,
                )
            )

            bucket_trigger_cfg: dict[str, Any] = {
                "automation_type": "trigger",
                "type": "action",
                "subtype": f"{bucket.bucket_id}_quota_reset",
                "topic": bucket_event_topic,
                "device": device,
            }
            messages.append(
                (
                    f"homeassistant/device_automation/antigravity_{instance_slug}"
                    f"/{bucket.bucket_id}_quota_reset/config",
                    json.dumps(bucket_trigger_cfg, sort_keys=True),
                    True,
                )
            )

            usage_payload[bucket.bucket_id] = {
                "remaining": bucket.remaining_percent,
                "reset_time": bucket.reset_time,
                "group": bucket.group_name,
                "window": bucket.window,
                "bucket_name": bucket.bucket_name,
                "models": bucket.group_description,
                "description": bucket.description,
            }

        messages.append((usage_topic, json.dumps(usage_payload, sort_keys=True), True))

    for event in reset_events:
        event_payload = json.dumps(
            {
                "event_type": event.event_type,
                "bucket_id": event.bucket_id,
                "group": event.group_name,
                "window": event.window,
                "bucket_name": event.bucket_name,
                "previous_remaining": event.previous_remaining,
                "remaining": event.remaining,
                "previous_reset_time": event.previous_reset_time,
                "reset_time": event.reset_time,
            },
            sort_keys=True,
        )
        messages.append(
            (f"{events_prefix}/{event.bucket_id}_reset", event_payload, False)
        )
        messages.append((summary_event_topic, event_payload, False))

    return messages
