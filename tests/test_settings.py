"""Tests for ha_antigravity_app.settings."""

from __future__ import annotations

import json
import stat
from typing import TYPE_CHECKING

import pytest

from ha_antigravity_app.config import AppConfig
from ha_antigravity_app.settings import agent_mode_to_setting, sync_settings

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.parametrize(
    ("mode", "expected"),
    [
        ("default", ""),
        ("accept-edits", "accept-edits"),
        ("plan", "plan"),
    ],
)
def test_agent_mode_to_setting(mode: str, expected: str) -> None:
    assert agent_mode_to_setting(mode) == expected


def test_sync_settings_creates_file_with_0600_mode(tmp_path: Path) -> None:
    settings_path = tmp_path / ".gemini" / "antigravity-cli" / "settings.json"
    cfg = AppConfig(
        instance_name="ha-pi5",
        agent_mode="default",
        tool_permission="request-review",
    )
    result = sync_settings(cfg, settings_path)
    assert result == {
        "agentMode": "",
        "cliRemoteControlHostname": "ha-pi5",
        "toolPermission": "request-review",
    }
    assert settings_path.exists()
    assert json.loads(settings_path.read_text(encoding="utf-8")) == result
    file_mode = stat.S_IMODE(settings_path.stat().st_mode)
    assert file_mode == 0o600


def test_sync_settings_preserves_model_and_unknown_keys(tmp_path: Path) -> None:
    settings_path = tmp_path / "settings.json"
    settings_path.write_text(
        json.dumps(
            {
                "model": "gemini-4-neon",
                "customKey": {"nested": True},
                "agentMode": "accept-edits",
                "cliRemoteControlHostname": "old-host",
            }
        ),
        encoding="utf-8",
    )
    cfg = AppConfig(
        instance_name="new-host",
        agent_mode="plan",
        tool_permission="strict",
    )
    result = sync_settings(cfg, settings_path)
    assert result == {
        "agentMode": "plan",
        "cliRemoteControlHostname": "new-host",
        "customKey": {"nested": True},
        "model": "gemini-4-neon",
        "toolPermission": "strict",
    }
    assert json.loads(settings_path.read_text(encoding="utf-8")) == result


@pytest.mark.parametrize(
    "raw_content",
    [
        "   ",
        "{broken json",
        '["list", "not", "object"]',
    ],
)
def test_sync_settings_backs_up_invalid_file(tmp_path: Path, raw_content: str) -> None:
    settings_path = tmp_path / "settings.json"
    settings_path.write_text(raw_content, encoding="utf-8")

    cfg = AppConfig(instance_name="recovered")
    result = sync_settings(cfg, settings_path, now_fn=lambda: "20261226T120000Z")

    backup_path = tmp_path / "settings.json.bak.20261226T120000Z"
    assert backup_path.exists()
    assert backup_path.read_text(encoding="utf-8") == raw_content
    assert stat.S_IMODE(backup_path.stat().st_mode) == 0o600
    assert result["cliRemoteControlHostname"] == "recovered"
    assert json.loads(settings_path.read_text(encoding="utf-8")) == result


def test_sync_settings_cleans_up_temp_file_on_replace_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings_path = tmp_path / "settings.json"

    def fail_replace(self: Path, target: Path) -> Path:
        raise OSError("replace failed")

    monkeypatch.setattr("pathlib.Path.replace", fail_replace)

    with pytest.raises(OSError, match="replace failed"):
        sync_settings(AppConfig(), settings_path)

    leftovers = list(tmp_path.glob(".settings.*.tmp"))
    assert leftovers == []
