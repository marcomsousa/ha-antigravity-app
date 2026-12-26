"""Tests for ha_antigravity_app.console."""

from __future__ import annotations

import json
import subprocess
from typing import TYPE_CHECKING

import pytest

from ha_antigravity_app import console as console_mod
from ha_antigravity_app.console import main, run_console, run_interactive

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path


def _completed(
    args: Sequence[str],
    returncode: int = 0,
    stdout: str = "",
    stderr: str = "",
) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(
        args=["agy", *args],
        returncode=returncode,
        stdout=stdout,
        stderr=stderr,
    )


def test_run_console_menu_actions_and_post_login_start(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    options_path = tmp_path / "options.json"
    options_path.write_text(
        json.dumps({"instance_name": "ha-console-test"}),
        encoding="utf-8",
    )
    settings_path = tmp_path / "settings.json"

    inputs = iter(
        [
            "1",
            "2",
            "3",
            "4",
            "1",
            "2",
            "abc",
            "2",
            "0",
            "2",
            "30",
            "3",
            "x",
            "b",
            "5",
            "6",
            "bad",
            "q",
        ]
    )
    outputs: list[str] = []
    commands: list[tuple[str, ...]] = []
    status_calls: list[tuple[str, ...]] = []

    def fake_runner(
        cmd: Sequence[str],
        *,
        cwd: Path,
        env: Mapping[str, str],
    ) -> int:
        assert cwd == workspace
        assert env["HOME"] == str(tmp_path / "home")
        assert env["AGY_CLI_DISABLE_AUTO_UPDATE"] == "true"
        commands.append(tuple(cmd))
        return 0

    def fake_status(
        args: Sequence[str],
        *,
        cwd: Path,
        env: Mapping[str, str],
        agy_bin: str = "agy",
        timeout: float = 30.0,
    ) -> subprocess.CompletedProcess[str]:
        del cwd, env, agy_bin, timeout
        cmd = tuple(args)
        status_calls.append(cmd)
        if cmd == ("--version",):
            return _completed(args, 0, stdout="1.6.4\n")
        if cmd == ("login", "--status"):
            return _completed(args, 0)
        if cmd == ("remote-control", "status"):
            # Real agy exits 0 even when inactive!
            return _completed(args, 0, stdout="Daemon status: inactive\n")
        if cmd == ("remote-control", "start", "--name", "ha-console-test"):
            return _completed(args, 0, stdout="Daemon started")
        return _completed(args, 1)

    rc = run_console(
        home_dir=tmp_path / "home",
        workspace_dir=workspace,
        options_path=options_path,
        settings_path=settings_path,
        agy_bin="agy",
        shell_bin="/bin/bash",
        input_fn=lambda _prompt: next(inputs),
        output_fn=outputs.append,
        runner_fn=fake_runner,
        status_runner=fake_status,
    )
    assert rc == 0
    assert settings_path.exists()
    assert commands == [
        ("agy", "login", "--no-browser"),
        ("agy", "remote-control", "pair", "--no-qr"),
        ("agy", "conversations", "list"),
        ("agy", "conversations", "clean", "--older-than", "30d", "--yes"),
        ("agy", "conversations", "compact", "--yes"),
        ("agy", "usage"),
        ("/bin/bash",),
    ]
    assert ("remote-control", "start", "--name", "ha-console-test") in status_calls

    joined = "\n".join(outputs)
    assert "CLI version    : 1.6.4" in joined
    assert "Instance name  : ha-console-test" in joined
    assert "Remote Control : stopped" in joined
    assert "Remote Control active" in joined
    assert "Login status: signed in" in joined
    assert "Remote Control status: stopped" in joined
    assert "Daemon status: inactive" in joined
    assert "Invalid number of days" in joined
    assert "Days must be between 1 and 3650" in joined
    assert "Unknown option: 'x'" in joined
    assert "Unknown option: 'bad'" in joined
    assert "Goodbye." in joined


def test_run_console_status_running_and_post_login_failures(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bad_options = tmp_path / "options.json"
    bad_options.write_text('{"agent_mode": "invalid"}', encoding="utf-8")

    inputs = iter(["1", "2", "q"])
    outputs: list[str] = []

    def fake_status(
        args: Sequence[str],
        *,
        cwd: Path,
        env: Mapping[str, str],
        agy_bin: str = "agy",
        timeout: float = 30.0,
    ) -> subprocess.CompletedProcess[str]:
        del cwd, env, agy_bin, timeout
        cmd = tuple(args)
        if cmd == ("--version",):
            raise OSError("missing agy")
        if cmd == ("login", "--status"):
            return _completed(args, 1)
        if cmd == ("remote-control", "status"):
            return _completed(args, 0, stdout="Daemon status: running\n")
        if cmd == ("remote-control", "start", "--name", "home-assistant"):
            return _completed(args, 1, stderr="network error")
        return _completed(args, 1)

    rc = run_console(
        home_dir=tmp_path / "home",
        workspace_dir=tmp_path / "missing-workspace",
        options_path=bad_options,
        settings_path=tmp_path / "settings.json",
        input_fn=lambda _prompt: next(inputs),
        output_fn=outputs.append,
        runner_fn=lambda cmd, *, cwd, env: 0,
        status_runner=fake_status,
    )
    assert rc == 0
    joined = "\n".join(outputs)
    assert "Warning: using default config" in joined
    assert "CLI version    : unknown" in joined
    assert (
        "Warning: could not start Remote Control immediately: network error." in joined
    )
    assert "Login status: not signed in" in joined
    assert "Remote Control status: running" in joined

    # Post-login settings sync OSError branch
    def fail_sync(*_args: object, **_kwargs: object) -> dict[str, object]:
        raise OSError("read-only fs")

    monkeypatch.setattr(console_mod, "sync_settings", fail_sync)
    outputs.clear()
    inputs_retry = iter(["1", "q"])
    assert (
        run_console(
            home_dir=tmp_path / "home",
            workspace_dir=tmp_path,
            options_path=tmp_path / "missing-options.json",
            settings_path=tmp_path / "settings.json",
            input_fn=lambda _prompt: next(inputs_retry),
            output_fn=outputs.append,
            runner_fn=lambda cmd, *, cwd, env: 0,
            status_runner=fake_status,
        )
        == 0
    )
    assert any("failed to update settings.json: read-only fs" in s for s in outputs)


@pytest.mark.parametrize("exc", [EOFError(), KeyboardInterrupt()])
def test_run_console_exits_cleanly_on_interrupt(
    tmp_path: Path,
    exc: BaseException,
) -> None:
    outputs: list[str] = []

    def raise_exc(_prompt: str) -> str:
        raise exc

    def fake_status(
        args: Sequence[str],
        *,
        cwd: Path,
        env: Mapping[str, str],
        agy_bin: str = "agy",
        timeout: float = 30.0,
    ) -> subprocess.CompletedProcess[str]:
        del cwd, env, agy_bin, timeout
        return _completed(args, 1)

    rc = run_console(
        home_dir=tmp_path / "home",
        workspace_dir=tmp_path,
        options_path=tmp_path / "no-options.json",
        input_fn=raise_exc,
        output_fn=outputs.append,
        status_runner=fake_status,
    )
    assert rc == 0
    assert any("Exiting console." in line for line in outputs)


def test_run_interactive_success_and_oserror(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def ok_run(cmd: list[str], **_kw: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr("subprocess.run", ok_run)
    assert run_interactive(("echo", "hi"), cwd=tmp_path, env={}) == 0

    def fail_run(_cmd: list[str], **_kw: object) -> subprocess.CompletedProcess[str]:
        raise OSError("missing binary")

    monkeypatch.setattr("subprocess.run", fail_run)
    assert run_interactive(("nope",), cwd=tmp_path, env={}) == 1


def test_main_delegates_to_run_console(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(console_mod, "run_console", lambda: 0)
    assert main() == 0
