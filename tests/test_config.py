"""Tests for ha_antigravity_app.config."""

from __future__ import annotations

import json
import logging
import stat
from typing import TYPE_CHECKING, Any

import pytest

from ha_antigravity_app.config import (
    AppConfig,
    ConfigError,
    MqttConfig,
    configure_logging,
    load_config,
    write_runtime_config,
)

if TYPE_CHECKING:
    from pathlib import Path


def test_default_config_values() -> None:
    cfg = AppConfig()
    assert cfg.instance_name == "home-assistant"
    assert cfg.agent_mode == "default"
    assert cfg.tool_permission == "request-review"
    assert cfg.retention_days == 0
    assert cfg.log_level == "info"


@pytest.mark.parametrize(
    ("kwargs", "match"),
    [
        ({"instance_name": ""}, "Invalid instance_name"),
        ({"instance_name": "-leading-dash"}, "Invalid instance_name"),
        ({"instance_name": "bad name with spaces"}, "Invalid instance_name"),
        ({"instance_name": "a" * 64}, "Invalid instance_name"),
        ({"instance_name": 123}, "Invalid instance_name"),
        ({"agent_mode": "turbo"}, "Invalid agent_mode"),
        ({"agent_mode": None}, "Invalid agent_mode"),
        ({"tool_permission": "unsafe"}, "Invalid tool_permission"),
        ({"tool_permission": 42}, "Invalid tool_permission"),
        ({"retention_days": -1}, "Invalid retention_days"),
        ({"retention_days": 366}, "Invalid retention_days"),
        ({"retention_days": True}, "Invalid retention_days"),
        ({"retention_days": "30"}, "Invalid retention_days"),
        ({"usage_poll_interval": -1}, "Invalid usage_poll_interval"),
        ({"usage_poll_interval": 86401}, "Invalid usage_poll_interval"),
        ({"usage_poll_interval": True}, "Invalid usage_poll_interval"),
        ({"log_level": "trace"}, "Invalid log_level"),
        ({"log_level": 10}, "Invalid log_level"),
        ({"mqtt": "not-a-config"}, "Invalid mqtt configuration"),
    ],
)
def test_invalid_config_raises(kwargs: dict[str, Any], match: str) -> None:
    with pytest.raises(ConfigError, match=match):
        AppConfig(**kwargs)


def test_load_config_missing_file_returns_defaults(tmp_path: Path) -> None:
    cfg = load_config(tmp_path / "does-not-exist.json")
    assert cfg == AppConfig()


def test_load_config_partial_and_null_keys_use_defaults(tmp_path: Path) -> None:
    options = tmp_path / "options.json"
    options.write_text(
        json.dumps(
            {
                "instance_name": "pi5-home.local_1",
                "agent_mode": "plan",
                "tool_permission": None,
                "retention_days": 14,
            }
        ),
        encoding="utf-8",
    )
    cfg = load_config(options)
    assert cfg == AppConfig(
        instance_name="pi5-home.local_1",
        agent_mode="plan",
        tool_permission="request-review",
        retention_days=14,
        log_level="info",
    )


def test_load_config_invalid_json_raises(tmp_path: Path) -> None:
    options = tmp_path / "options.json"
    options.write_text("{not valid json", encoding="utf-8")
    with pytest.raises(ConfigError, match="Failed to read options"):
        load_config(options)


def test_load_config_non_dict_json_raises(tmp_path: Path) -> None:
    options = tmp_path / "options.json"
    options.write_text('["not", "a", "dict"]', encoding="utf-8")
    with pytest.raises(ConfigError, match="expected a JSON object"):
        load_config(options)


def test_configure_logging_sets_level_and_rejects_invalid() -> None:
    configure_logging("debug")
    assert logging.getLogger().level == logging.DEBUG
    configure_logging("warning")
    assert logging.getLogger().level == logging.WARNING
    with pytest.raises(ConfigError, match="Invalid log_level"):
        configure_logging("verbose")


def test_write_runtime_config_roundtrip_and_mode(tmp_path: Path) -> None:
    target = tmp_path / "cli" / "app-options.json"
    cfg = AppConfig(
        instance_name="pi5-runtime",
        agent_mode="plan",
        tool_permission="strict",
        retention_days=7,
        log_level="debug",
    )
    write_runtime_config(cfg, target)
    assert target.exists()
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    assert load_config(target) == cfg


def test_write_runtime_config_cleans_up_temp_file_on_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = tmp_path / "app-options.json"

    def fail_replace(self: Path, dst: Path) -> Path:
        raise OSError("replace failed")

    monkeypatch.setattr("pathlib.Path.replace", fail_replace)
    with pytest.raises(OSError, match="replace failed"):
        write_runtime_config(AppConfig(), target)
    assert list(tmp_path.glob(".app-options.*.tmp")) == []


def test_mqtt_config_validation_and_endpoints() -> None:
    disabled = MqttConfig()
    assert disabled.enabled is False
    assert disabled.is_active is False
    with pytest.raises(ConfigError, match="not configured"):
        _ = disabled.endpoint

    server_only = MqttConfig(server="mqtt://core-mosquitto")
    assert server_only.enabled is False
    assert server_only.is_active is False
    assert server_only.endpoint == ("mqtt", "core-mosquitto", 1883)

    active = MqttConfig(enabled=True, server="mqtt://core-mosquitto")
    assert active.is_active is True

    enabled_no_server = MqttConfig(enabled=True, server="")
    assert enabled_no_server.is_active is False

    tls = MqttConfig(enabled=True, server="mqtts://broker.example.com")
    assert tls.endpoint == ("mqtts", "broker.example.com", 8883)

    custom = MqttConfig(enabled=True, server="mqtt://127.0.0.1:1884", password="secret")
    assert custom.endpoint == ("mqtt", "127.0.0.1", 1884)
    assert "secret" not in repr(custom)

    for kwargs, match in (
        ({"enabled": "yes"}, "expected a boolean"),
        ({"server": "http://core-mosquitto"}, "scheme must be"),
        ({"server": "mqtt://"}, "missing hostname"),
        ({"server": "mqtt://host:notaport"}, "invalid port"),
        ({"server": "mqtt://host:70000"}, "invalid port"),
        ({"server": "mqtt://host:0"}, "between 1 and 65535"),
        ({"base_topic": ""}, "Invalid mqtt.base_topic"),
        ({"base_topic": "/leading"}, "Invalid mqtt.base_topic"),
        ({"base_topic": "bad/+"}, "Invalid mqtt.base_topic"),
        ({"user": 123}, "Invalid mqtt.user"),
    ):
        with pytest.raises(ConfigError, match=match):
            MqttConfig(**kwargs)


def test_load_and_roundtrip_nested_mqtt_config(tmp_path: Path) -> None:
    options = tmp_path / "options.json"
    options.write_text(
        json.dumps(
            {
                "usage_poll_interval": 120,
                "mqtt": {
                    "enabled": True,
                    "server": "mqtt://core-mosquitto",
                    "user": "mqtt_user",
                    "password": "mqtt_password",
                    "base_topic": "custom_agy",
                },
            }
        ),
        encoding="utf-8",
    )
    cfg = load_config(options)
    assert cfg.usage_poll_interval == 120
    assert cfg.mqtt.enabled is True
    assert cfg.mqtt.is_active is True
    assert cfg.mqtt.server == "mqtt://core-mosquitto"
    assert cfg.mqtt.user == "mqtt_user"
    assert cfg.mqtt.password == "mqtt_password"
    assert cfg.mqtt.base_topic == "custom_agy"

    runtime = tmp_path / "app-options.json"
    write_runtime_config(cfg, runtime)
    assert load_config(runtime) == cfg

    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"mqtt": ["nope"]}), encoding="utf-8")
    with pytest.raises(ConfigError, match="expected a JSON object"):
        load_config(bad)
