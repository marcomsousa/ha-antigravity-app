"""Tests for ha_antigravity_app.init."""

from __future__ import annotations

import json
import stat
from typing import TYPE_CHECKING

from ha_antigravity_app import init as init_mod
from ha_antigravity_app.config import ConfigError
from ha_antigravity_app.init import initialize_environment, main

if TYPE_CHECKING:
    from pathlib import Path

    import pytest


def test_initialize_environment_creates_layout_and_applies_ownership(
    tmp_path: Path,
) -> None:
    options = tmp_path / "options.json"
    options.write_text(
        json.dumps(
            {
                "instance_name": "ha-init-test",
                "agent_mode": "accept-edits",
                "tool_permission": "request-review",
            }
        ),
        encoding="utf-8",
    )

    chowned: list[tuple[Path, int, int]] = []

    def fake_chown(path: Path, uid: int, gid: int) -> None:
        chowned.append((path, uid, gid))

    cfg = initialize_environment(
        data_dir=tmp_path,
        uid=1000,
        gid=1000,
        chown_fn=fake_chown,
    )
    assert cfg.instance_name == "ha-init-test"

    home = tmp_path / "home"
    gemini = home / ".gemini"
    cli = gemini / "antigravity-cli"
    ssh = home / ".ssh"
    workspace = tmp_path / "workspace"
    settings = cli / "settings.json"
    runtime_options = cli / "app-options.json"

    for path, expected_mode in (
        (home, 0o755),
        (gemini, 0o700),
        (cli, 0o700),
        (ssh, 0o700),
        (workspace, 0o755),
        (settings, 0o600),
        (runtime_options, 0o600),
    ):
        assert path.exists()
        assert stat.S_IMODE(path.stat().st_mode) == expected_mode

    data = json.loads(settings.read_text(encoding="utf-8"))
    assert data == {
        "agentMode": "accept-edits",
        "cliRemoteControlHostname": "ha-init-test",
        "toolPermission": "request-review",
    }

    chowned_paths = {path for path, uid, gid in chowned if (uid, gid) == (1000, 1000)}
    assert home in chowned_paths
    assert gemini in chowned_paths
    assert cli in chowned_paths
    assert ssh in chowned_paths
    assert workspace in chowned_paths
    assert settings in chowned_paths
    assert runtime_options in chowned_paths
    assert options not in chowned_paths
    assert json.loads(runtime_options.read_text(encoding="utf-8")) == {
        "agent_mode": "accept-edits",
        "instance_name": "ha-init-test",
        "log_level": "info",
        "mqtt": {
            "base_topic": "antigravity",
            "ca": "",
            "cert": "",
            "enabled": False,
            "key": "",
            "password": "",
            "server": "",
            "user": "",
        },
        "retention_days": 0,
        "tool_permission": "request-review",
        "usage_poll_interval": 300,
    }

    # Idempotency check: re-running preserves settings and does not fail
    initialize_environment(data_dir=tmp_path, uid=1000, gid=1000, chown_fn=fake_chown)
    assert json.loads(settings.read_text(encoding="utf-8")) == data


def test_initialize_environment_handles_symlinks_without_following(
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("external", encoding="utf-8")
    link_dir = workspace / "linked_dir"
    link_dir.symlink_to(tmp_path)

    chowned: list[Path] = []
    initialize_environment(
        data_dir=tmp_path,
        chown_fn=lambda path, _uid, _gid: chowned.append(path),
    )
    assert link_dir in chowned
    assert outside not in chowned


def test_initialize_environment_uses_lchown_when_root(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[Path, int, int]] = []
    monkeypatch.setattr("os.geteuid", lambda: 0)
    monkeypatch.setattr(
        "os.lchown",
        lambda path, uid, gid: calls.append((path, uid, gid)),
    )
    initialize_environment(data_dir=tmp_path, uid=1000, gid=1000)
    assert any(path == tmp_path / "home" for path, _, _ in calls)


def test_main_returns_zero_on_success_and_one_on_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(init_mod, "initialize_environment", lambda: None)
    assert main() == 0

    def fail() -> None:
        raise ConfigError("bad options")

    monkeypatch.setattr(init_mod, "initialize_environment", fail)
    assert main() == 1
