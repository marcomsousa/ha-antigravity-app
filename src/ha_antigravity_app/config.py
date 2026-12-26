"""Typed configuration loader and validator for Home Assistant App options."""

from __future__ import annotations

import json
import logging
import os
import re
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

DEFAULT_OPTIONS_PATH = Path("/data/options.json")
DEFAULT_RUNTIME_OPTIONS_PATH = Path(
    "/data/home/.gemini/antigravity-cli/app-options.json"
)
RUNTIME_OPTIONS_FILE_MODE = 0o600

VALID_AGENT_MODES = frozenset({"default", "accept-edits", "plan"})
VALID_TOOL_PERMISSIONS = frozenset(
    {"strict", "request-review", "proceed-in-sandbox", "always-proceed"}
)
VALID_LOG_LEVELS = frozenset({"debug", "info", "warning", "error"})
MIN_RETENTION_DAYS = 0
MAX_RETENTION_DAYS = 365
MIN_USAGE_POLL_INTERVAL = 0
MAX_USAGE_POLL_INTERVAL = 86400
DEFAULT_USAGE_POLL_INTERVAL = 300
DEFAULT_MQTT_BASE_TOPIC = "antigravity"
DEFAULT_MQTT_PORT = 1883
DEFAULT_MQTTS_PORT = 8883
INSTANCE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,62}$")

_LOG_LEVEL_MAP: dict[str, int] = {
    "debug": logging.DEBUG,
    "info": logging.INFO,
    "warning": logging.WARNING,
    "error": logging.ERROR,
}


class ConfigError(ValueError):
    """Raised when Home Assistant App options are invalid."""


def _parse_mqtt_server(server: str) -> tuple[str, str, int]:
    """Validate and parse an ``mqtt://`` or ``mqtts://`` server URL."""
    parsed = urlsplit(server)
    scheme = parsed.scheme.lower()
    if scheme not in {"mqtt", "mqtts"}:
        raise ConfigError(
            f"Invalid mqtt.server {server!r}: scheme must be 'mqtt' or 'mqtts'."
        )
    hostname = parsed.hostname
    if not hostname:
        raise ConfigError(f"Invalid mqtt.server {server!r}: missing hostname.")
    try:
        explicit_port = parsed.port
    except ValueError as exc:
        raise ConfigError(f"Invalid mqtt.server {server!r}: invalid port.") from exc
    if explicit_port is None:
        port = DEFAULT_MQTTS_PORT if scheme == "mqtts" else DEFAULT_MQTT_PORT
    elif 1 <= explicit_port <= 65535:
        port = explicit_port
    else:
        raise ConfigError(
            f"Invalid mqtt.server {server!r}: port must be between 1 and 65535."
        )
    return scheme, hostname, port


@dataclass(frozen=True, slots=True)
class MqttConfig:
    """Validated outbound-only MQTT broker settings matching standard HA format."""

    enabled: bool = False
    server: str = ""
    ca: str = ""
    key: str = ""
    cert: str = ""
    user: str = ""
    password: str = field(default="", repr=False)
    base_topic: str = DEFAULT_MQTT_BASE_TOPIC

    def __post_init__(self) -> None:
        if not isinstance(self.enabled, bool):
            raise ConfigError(
                f"Invalid mqtt.enabled {self.enabled!r}: expected a boolean."
            )
        for field_name in (
            "server",
            "ca",
            "key",
            "cert",
            "user",
            "password",
            "base_topic",
        ):
            value = getattr(self, field_name)
            if not isinstance(value, str):
                raise ConfigError(
                    f"Invalid mqtt.{field_name} {value!r}: expected a string."
                )

        topic = self.base_topic.strip()
        if (
            not topic
            or topic.startswith("/")
            or topic.endswith("/")
            or any(ch in topic for ch in ("#", "+", " ", "\t", "\r", "\n"))
        ):
            raise ConfigError(
                f"Invalid mqtt.base_topic {self.base_topic!r}: must be non-empty, "
                "without wildcards, whitespace, or leading/trailing slashes."
            )

        server = self.server.strip()
        if server:
            _parse_mqtt_server(server)

    @property
    def is_active(self) -> bool:
        """Return True when MQTT publishing is enabled and a server URL is set."""
        return self.enabled and bool(self.server.strip())

    @property
    def endpoint(self) -> tuple[str, str, int]:
        """Return ``(scheme, hostname, port)`` for the configured MQTT server."""
        server = self.server.strip()
        if not server:
            raise ConfigError("MQTT server URL is not configured.")
        return _parse_mqtt_server(server)


@dataclass(frozen=True, slots=True)
class AppConfig:
    """Validated runtime options for the Antigravity Remote Control App."""

    instance_name: str = "home-assistant"
    agent_mode: str = "default"
    tool_permission: str = "request-review"
    retention_days: int = 0
    usage_poll_interval: int = DEFAULT_USAGE_POLL_INTERVAL
    log_level: str = "info"
    mqtt: MqttConfig = field(default_factory=MqttConfig)

    def __post_init__(self) -> None:
        if not isinstance(self.instance_name, str) or not INSTANCE_NAME_RE.fullmatch(
            self.instance_name
        ):
            raise ConfigError(
                f"Invalid instance_name {self.instance_name!r}: must match "
                f"{INSTANCE_NAME_RE.pattern}."
            )
        if not isinstance(self.agent_mode, str) or (
            self.agent_mode not in VALID_AGENT_MODES
        ):
            valid = ", ".join(sorted(VALID_AGENT_MODES))
            raise ConfigError(
                f"Invalid agent_mode {self.agent_mode!r}: expected one of {valid}."
            )
        if not isinstance(self.tool_permission, str) or (
            self.tool_permission not in VALID_TOOL_PERMISSIONS
        ):
            valid = ", ".join(sorted(VALID_TOOL_PERMISSIONS))
            raise ConfigError(
                f"Invalid tool_permission {self.tool_permission!r}: "
                f"expected one of {valid}."
            )
        if (
            isinstance(self.retention_days, bool)
            or not isinstance(self.retention_days, int)
            or not (MIN_RETENTION_DAYS <= self.retention_days <= MAX_RETENTION_DAYS)
        ):
            raise ConfigError(
                f"Invalid retention_days {self.retention_days!r}: expected an integer "
                f"between {MIN_RETENTION_DAYS} and {MAX_RETENTION_DAYS}."
            )
        if (
            isinstance(self.usage_poll_interval, bool)
            or not isinstance(self.usage_poll_interval, int)
            or not (
                MIN_USAGE_POLL_INTERVAL
                <= self.usage_poll_interval
                <= MAX_USAGE_POLL_INTERVAL
            )
        ):
            raise ConfigError(
                f"Invalid usage_poll_interval {self.usage_poll_interval!r}: "
                f"expected an integer between {MIN_USAGE_POLL_INTERVAL} "
                f"and {MAX_USAGE_POLL_INTERVAL}."
            )
        if (
            not isinstance(self.log_level, str)
            or self.log_level not in VALID_LOG_LEVELS
        ):
            valid = ", ".join(sorted(VALID_LOG_LEVELS))
            raise ConfigError(
                f"Invalid log_level {self.log_level!r}: expected one of {valid}."
            )
        if not isinstance(self.mqtt, MqttConfig):
            raise ConfigError("Invalid mqtt configuration: expected MqttConfig.")


def _load_mqtt_config(raw: object) -> MqttConfig:
    if raw is None:
        return MqttConfig()
    if not isinstance(raw, dict):
        raise ConfigError("Invalid mqtt option: expected a JSON object.")
    defaults = MqttConfig()
    return MqttConfig(
        enabled=defaults.enabled if raw.get("enabled") is None else raw["enabled"],
        server=defaults.server if raw.get("server") is None else raw["server"],
        ca=defaults.ca if raw.get("ca") is None else raw["ca"],
        key=defaults.key if raw.get("key") is None else raw["key"],
        cert=defaults.cert if raw.get("cert") is None else raw["cert"],
        user=defaults.user if raw.get("user") is None else raw["user"],
        password=defaults.password if raw.get("password") is None else raw["password"],
        base_topic=(
            defaults.base_topic if raw.get("base_topic") is None else raw["base_topic"]
        ),
    )


def load_config(path: Path = DEFAULT_OPTIONS_PATH) -> AppConfig:
    """Load and validate App options from a JSON file.

    Returns safe default options when ``path`` does not exist (for example,
    during local development or smoke tests).
    """
    if not path.exists():
        return AppConfig()

    try:
        raw_text = path.read_text(encoding="utf-8")
        data = json.loads(raw_text)
    except (OSError, json.JSONDecodeError) as exc:
        raise ConfigError(f"Failed to read options from {path}: {exc}") from exc

    if not isinstance(data, dict):
        raise ConfigError(
            f"Invalid options format in {path}: expected a JSON object at top level."
        )

    defaults = AppConfig()
    return AppConfig(
        instance_name=(
            defaults.instance_name
            if data.get("instance_name") is None
            else data["instance_name"]
        ),
        agent_mode=(
            defaults.agent_mode
            if data.get("agent_mode") is None
            else data["agent_mode"]
        ),
        tool_permission=(
            defaults.tool_permission
            if data.get("tool_permission") is None
            else data["tool_permission"]
        ),
        retention_days=(
            defaults.retention_days
            if data.get("retention_days") is None
            else data["retention_days"]
        ),
        usage_poll_interval=(
            defaults.usage_poll_interval
            if data.get("usage_poll_interval") is None
            else data["usage_poll_interval"]
        ),
        log_level=(
            defaults.log_level if data.get("log_level") is None else data["log_level"]
        ),
        mqtt=_load_mqtt_config(data.get("mqtt")),
    )


def write_runtime_config(
    config: AppConfig,
    path: Path = DEFAULT_RUNTIME_OPTIONS_PATH,
) -> None:
    """Atomically write validated options for the unprivileged runtime user."""
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(asdict(config), indent=2, sort_keys=True) + "\n"
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=".app-options.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            tmp_path = Path(handle.name)
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        tmp_path.chmod(RUNTIME_OPTIONS_FILE_MODE)
        tmp_path.replace(path)
        tmp_path = None
    finally:
        if tmp_path is not None and tmp_path.exists():
            tmp_path.unlink(missing_ok=True)


def configure_logging(level_name: str) -> None:
    """Configure root logging with the validated App log level."""
    level = _LOG_LEVEL_MAP.get(level_name)
    if level is None:
        valid = ", ".join(sorted(VALID_LOG_LEVELS))
        raise ConfigError(f"Invalid log_level {level_name!r}: expected one of {valid}.")
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        force=True,
    )
