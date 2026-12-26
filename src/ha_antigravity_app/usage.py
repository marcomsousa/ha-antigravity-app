"""Parser for ``agy usage --json`` and Home Assistant MQTT Discovery builder."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from ha_antigravity_app.config import AppConfig

_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")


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
) -> list[tuple[str, str, bool]]:
    """Build retained MQTT Auto-Discovery configs and state payloads."""
    instance_slug = slugify(config.instance_name)
    base = config.mqtt.base_topic.strip("/")
    avail_topic = f"{base}/{instance_slug}/availability"
    daemon_topic = f"{base}/{instance_slug}/daemon"
    usage_topic = f"{base}/{instance_slug}/usage"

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

    return messages
