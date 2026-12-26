"""Tests for ha_antigravity_app.daemon."""

from __future__ import annotations

import json
import signal
import subprocess
import threading
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from ha_antigravity_app import daemon as daemon_mod
from ha_antigravity_app.config import (
    DEFAULT_RUNTIME_OPTIONS_PATH,
    AppConfig,
    ConfigError,
    MqttConfig,
)
from ha_antigravity_app.daemon import (
    RemoteControlDaemon,
    build_agy_env,
    install_signal_handlers,
    main,
    parse_daemon_running,
    run_agy,
)
from ha_antigravity_app.mqtt import MqttError

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

    import pytest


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


def test_parse_daemon_running_variants() -> None:
    assert parse_daemon_running("Daemon status: running\n") is True
    assert parse_daemon_running("Daemon state: active") is True
    assert parse_daemon_running("daemon status=RUNNING") is True
    assert parse_daemon_running("Daemon status: inactive\n") is False
    assert parse_daemon_running("Daemon status: stopped") is False
    assert parse_daemon_running("") is False


def test_build_agy_env_filters_unlisted_vars(tmp_path: Path) -> None:
    env = build_agy_env(
        tmp_path,
        base_env={
            "PATH": "/usr/local/bin:/usr/bin",
            "LANG": "C.UTF-8",
            "HTTPS_PROXY": "http://proxy:8080",
            "UNRELATED_SECRET": "must-not-leak",
        },
    )
    assert env["PATH"] == "/usr/local/bin:/usr/bin"
    assert env["LANG"] == "C.UTF-8"
    assert env["HTTPS_PROXY"] == "http://proxy:8080"
    assert env["HOME"] == str(tmp_path)
    assert env["XDG_CONFIG_HOME"] == str(tmp_path / ".config")
    assert env["XDG_DATA_HOME"] == str(tmp_path / ".local" / "share")
    assert env["XDG_CACHE_HOME"] == str(tmp_path / ".cache")
    assert env["AGY_CLI_DISABLE_AUTO_UPDATE"] == "true"
    assert env["TERM"] == "xterm-256color"
    assert env["SSH_CONNECTION"] == "127.0.0.1 0 127.0.0.1 22"
    assert "UNRELATED_SECRET" not in env


def test_run_agy_passes_devnull_stdin(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, object] = {}

    def fake_run(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        captured["cmd"] = cmd
        captured.update(kwargs)
        return subprocess.CompletedProcess(cmd, 0, "ok", "")

    monkeypatch.setattr("subprocess.run", fake_run)
    res = run_agy(
        ("login", "--status"),
        cwd=tmp_path,
        env={"HOME": str(tmp_path)},
        agy_bin="/usr/local/bin/agy",
        timeout=15.0,
    )
    assert res.returncode == 0
    assert captured["cmd"] == ["/usr/local/bin/agy", "login", "--status"]
    assert captured["stdin"] is subprocess.DEVNULL
    assert captured["capture_output"] is True
    assert captured["text"] is True
    assert captured["check"] is False
    assert captured["timeout"] == 15.0


def test_is_daemon_running_returns_false_on_exit_zero_inactive(tmp_path: Path) -> None:
    def runner(
        args: Sequence[str],
        *,
        cwd: Path,
        env: Mapping[str, str],
        agy_bin: str = "agy",
        timeout: float = 60.0,
    ) -> subprocess.CompletedProcess[str]:
        return _completed(args, returncode=0, stdout="Daemon status: inactive\n")

    daemon = RemoteControlDaemon(
        AppConfig(),
        home_dir=tmp_path / "home",
        workspace_dir=tmp_path / "workspace",
        settings_path=tmp_path / "settings.json",
        runner=runner,
    )
    assert daemon.is_daemon_running() is False


def test_daemon_unsigned_logs_once_and_backs_off(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level("INFO")
    calls: list[tuple[str, ...]] = []

    def runner(
        args: Sequence[str],
        *,
        cwd: Path,
        env: Mapping[str, str],
        agy_bin: str = "agy",
        timeout: float = 60.0,
    ) -> subprocess.CompletedProcess[str]:
        calls.append(tuple(args))
        return _completed(args, returncode=1)

    daemon = RemoteControlDaemon(
        AppConfig(),
        home_dir=tmp_path / "home",
        workspace_dir=tmp_path / "workspace",
        settings_path=tmp_path / "settings.json",
        runner=runner,
        initial_backoff=5.0,
        unsigned_max_backoff=12.0,
    )
    assert daemon.step() == 5.0
    assert daemon.step() == 10.0
    assert daemon.step() == 12.0
    notices = [r for r in caplog.records if "not signed in" in r.message]
    assert len(notices) == 1
    assert calls == [("login", "--status")] * 3


def test_daemon_starts_monitors_restarts_and_handles_auth_recovery(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level("INFO")
    state = {"logged_in": False, "running": False, "start_ok": False}
    calls: list[tuple[str, ...]] = []

    def runner(
        args: Sequence[str],
        *,
        cwd: Path,
        env: Mapping[str, str],
        agy_bin: str = "agy",
        timeout: float = 60.0,
    ) -> subprocess.CompletedProcess[str]:
        cmd = tuple(args)
        calls.append(cmd)
        if cmd == ("login", "--status"):
            return _completed(args, 0 if state["logged_in"] else 1)
        if cmd == ("remote-control", "status"):
            # Mirror real agy behavior: exit code 0 for both running and inactive
            status_text = (
                "Daemon status: running\n"
                if state["running"]
                else "Daemon status: inactive\n"
            )
            return _completed(args, 0, stdout=status_text)
        if cmd == ("remote-control", "start", "--name", "ha-box"):
            if state["start_ok"]:
                state["running"] = True
                return _completed(args, 0, stdout="Daemon started")
            return _completed(args, 1, stderr="network unavailable")
        if cmd == ("remote-control", "stop"):
            state["running"] = False
            return _completed(args, 0)
        return _completed(args, 1)

    daemon = RemoteControlDaemon(
        AppConfig(instance_name="ha-box", agent_mode="plan"),
        home_dir=tmp_path / "home",
        workspace_dir=tmp_path / "workspace",
        settings_path=tmp_path / "settings.json",
        runner=runner,
        initial_backoff=4.0,
        max_backoff=10.0,
        status_interval=30.0,
    )

    # 1. Unsigned
    assert daemon.step() == 4.0
    # 2. Signed in, start fails -> exponential backoff
    state["logged_in"] = True
    assert daemon.step() == 4.0
    assert any("Authentication detected" in r.message for r in caplog.records)
    assert daemon.step() == 8.0
    # 3. Start succeeds
    state["start_ok"] = True
    assert daemon.step() == 30.0
    assert daemon.daemon_started is True
    assert (tmp_path / "settings.json").exists()
    # 4. Already running steady state
    assert daemon.step() == 30.0
    # 5. Daemon unexpectedly stops -> restarted
    state["running"] = False
    assert daemon.step() == 30.0
    assert state == {"logged_in": True, "running": True, "start_ok": True}
    # 6. Clean stop
    daemon.stop_remote_control()
    assert state["running"] is False
    assert ("remote-control", "stop") in calls


def test_daemon_attaches_to_existing_running_daemon(tmp_path: Path) -> None:
    def runner(
        args: Sequence[str],
        *,
        cwd: Path,
        env: Mapping[str, str],
        agy_bin: str = "agy",
        timeout: float = 60.0,
    ) -> subprocess.CompletedProcess[str]:
        if tuple(args) == ("remote-control", "status"):
            return _completed(args, 0, stdout="Daemon status: running\n")
        return _completed(args, 0)

    daemon = RemoteControlDaemon(
        AppConfig(),
        home_dir=tmp_path / "home",
        workspace_dir=tmp_path / "workspace",
        settings_path=tmp_path / "settings.json",
        runner=runner,
        status_interval=25.0,
    )
    assert daemon.step() == 25.0
    assert daemon.daemon_started is True


def test_daemon_retention_runs_once_per_interval(tmp_path: Path) -> None:
    now = {"t": 100.0}
    clean_calls: list[tuple[str, ...]] = []
    clean_rc = {"code": 0}

    def runner(
        args: Sequence[str],
        *,
        cwd: Path,
        env: Mapping[str, str],
        agy_bin: str = "agy",
        timeout: float = 60.0,
    ) -> subprocess.CompletedProcess[str]:
        cmd = tuple(args)
        if cmd[0] == "conversations":
            clean_calls.append(cmd)
            return _completed(args, clean_rc["code"])
        return _completed(args, 0)

    daemon = RemoteControlDaemon(
        AppConfig(retention_days=30),
        home_dir=tmp_path / "home",
        workspace_dir=tmp_path / "workspace",
        settings_path=tmp_path / "settings.json",
        runner=runner,
        monotonic_fn=lambda: now["t"],
        retention_interval=86400.0,
    )

    assert daemon.maybe_run_retention() is True
    assert clean_calls == [
        ("conversations", "clean", "--older-than", "30d", "--yes"),
    ]
    now["t"] += 1000.0
    assert daemon.maybe_run_retention() is False
    now["t"] += 86400.0
    clean_rc["code"] = 1
    assert daemon.maybe_run_retention() is False
    assert len(clean_calls) == 2


def test_daemon_handles_oserror_timeout_and_settings_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def failing_runner(
        args: Sequence[str],
        *,
        cwd: Path,
        env: Mapping[str, str],
        agy_bin: str = "agy",
        timeout: float = 60.0,
    ) -> subprocess.CompletedProcess[str]:
        if args[0] == "login":
            raise OSError("agy not found")
        raise subprocess.TimeoutExpired(cmd=list(args), timeout=timeout)

    daemon = RemoteControlDaemon(
        AppConfig(),
        home_dir=tmp_path / "home",
        workspace_dir=tmp_path / "workspace",
        settings_path=tmp_path / "settings.json",
        runner=failing_runner,
    )
    assert daemon.is_logged_in() is False
    assert daemon.is_daemon_running() is False

    def fail_sync(*_args: object, **_kwargs: object) -> dict[str, object]:
        raise OSError("disk full")

    monkeypatch.setattr(daemon_mod, "sync_settings", fail_sync)
    assert daemon.start_remote_control() is False


def test_daemon_run_stops_cleanly_on_stop_event(tmp_path: Path) -> None:
    stop_event = threading.Event()
    calls: list[tuple[str, ...]] = []

    def runner(
        args: Sequence[str],
        *,
        cwd: Path,
        env: Mapping[str, str],
        agy_bin: str = "agy",
        timeout: float = 60.0,
    ) -> subprocess.CompletedProcess[str]:
        cmd = tuple(args)
        calls.append(cmd)
        if cmd == ("remote-control", "status"):
            return _completed(args, 0, stdout="Daemon status: inactive\n")
        if cmd == ("remote-control", "start", "--name", "home-assistant"):
            stop_event.set()
            return _completed(args, 0)
        if cmd == ("remote-control", "stop"):
            return _completed(args, 1, stderr="already stopped")
        return _completed(args, 0)

    daemon = RemoteControlDaemon(
        AppConfig(),
        home_dir=tmp_path / "home",
        workspace_dir=tmp_path / "workspace",
        settings_path=tmp_path / "settings.json",
        runner=runner,
        stop_event=stop_event,
    )
    assert daemon.run() == 0
    assert ("remote-control", "stop") in calls


def test_install_signal_handlers_sets_event() -> None:
    stop_event = threading.Event()
    orig_sigterm = signal.getsignal(signal.SIGTERM)
    orig_sigint = signal.getsignal(signal.SIGINT)
    try:
        install_signal_handlers(stop_event)
        handler = signal.getsignal(signal.SIGTERM)
        assert callable(handler)
        handler(signal.SIGTERM, None)
        assert stop_event.is_set()
    finally:
        signal.signal(signal.SIGTERM, orig_sigterm)
        signal.signal(signal.SIGINT, orig_sigint)


def test_main_success_and_config_error(monkeypatch: pytest.MonkeyPatch) -> None:
    seen_paths: list[Path] = []

    def fake_load(path: Path) -> AppConfig:
        seen_paths.append(path)
        return AppConfig()

    monkeypatch.setattr(daemon_mod, "load_config", fake_load)
    monkeypatch.setattr(daemon_mod, "install_signal_handlers", lambda _evt: None)

    class FakeDaemon:
        def __init__(self, *_args: object, **_kwargs: object) -> None:
            pass

        def run(self) -> int:
            return 0

    monkeypatch.setattr(daemon_mod, "RemoteControlDaemon", FakeDaemon)
    assert main() == 0
    assert seen_paths == [DEFAULT_RUNTIME_OPTIONS_PATH]

    def fail_load(path: Path) -> AppConfig:
        del path
        raise ConfigError("invalid")

    monkeypatch.setattr(daemon_mod, "load_config", fail_load)
    assert main() == 1


def test_daemon_mqtt_publish_interval_error_and_offline(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level("INFO")
    now = {"t": 10.0}
    published: list[list[tuple[str, str, bool]]] = []
    fail_next = {"value": False}
    usage_json = (
        '{"command":{"data":{"groups":[{"name":"Gemini Models","buckets":'
        '[{"id":"gemini-weekly","window":"weekly","remaining_fraction":0.8,'
        '"reset_time":"2027-01-01T16:38:24Z"}]}]}}}'
    )

    def runner(
        args: Sequence[str],
        *,
        cwd: Path,
        env: Mapping[str, str],
        agy_bin: str = "agy",
        timeout: float = 60.0,
    ) -> subprocess.CompletedProcess[str]:
        cmd = tuple(args)
        if cmd == ("--version",):
            return _completed(args, 0, stdout="1.6.4\n")
        if cmd == ("usage", "--json"):
            return _completed(args, 0, stdout=usage_json)
        return _completed(args, 0)

    def publisher(
        config: MqttConfig,
        messages: Sequence[tuple[str, str, bool]],
    ) -> None:
        assert config.server == "mqtt://core-mosquitto"
        if fail_next["value"]:
            raise MqttError("broker down")
        published.append(list(messages))

    daemon = RemoteControlDaemon(
        AppConfig(
            usage_poll_interval=300,
            mqtt=MqttConfig(enabled=True, server="mqtt://core-mosquitto"),
        ),
        home_dir=tmp_path / "home",
        workspace_dir=tmp_path / "workspace",
        settings_path=tmp_path / "settings.json",
        runner=runner,
        mqtt_publisher=publisher,
        monotonic_fn=lambda: now["t"],
    )

    # First publish succeeds
    assert daemon.maybe_publish_mqtt(logged_in=True, running=True) is True
    assert len(published) == 1
    assert any("gemini_weekly_remaining" in t for t, _, _ in published[0])

    # Not due yet and same state -> skipped
    now["t"] += 30.0
    assert daemon.maybe_publish_mqtt(logged_in=True, running=True) is False

    # Failure logs once without spam
    fail_next["value"] = True
    now["t"] += 300.0
    assert daemon.maybe_publish_mqtt(logged_in=True, running=True) is False
    assert daemon.maybe_publish_mqtt(logged_in=True, running=True) is False
    assert sum(1 for r in caplog.records if "MQTT publish failed" in r.message) == 1

    # Recovery logs once
    fail_next["value"] = False
    assert daemon.maybe_publish_mqtt(logged_in=True, running=True) is True
    assert any("MQTT publish recovered" in r.message for r in caplog.records)

    # Clean stop publishes offline availability
    daemon.stop_remote_control()
    last_topics = {t: p for t, p, _ in published[-1]}
    assert last_topics["antigravity/home_assistant/availability"] == "offline"


def _make_usage_json(remaining: float, reset_time: str | None) -> str:
    bucket: dict[str, object] = {
        "id": "gemini-5h",
        "window": "5h",
        "remaining_fraction": remaining / 100.0,
    }
    if reset_time is not None:
        bucket["reset_time"] = reset_time
    return json.dumps(
        {
            "command": {
                "data": {
                    "groups": [{"name": "Gemini Models", "buckets": [bucket]}],
                }
            }
        }
    )


def test_daemon_quota_reset_events_persistence_and_repoll(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    caplog.set_level("INFO")
    mono = {"t": 0.0}
    wall = {"dt": datetime(2026, 12, 26, 18, 0, 0, tzinfo=UTC)}
    usage_reply = {"json": _make_usage_json(50.0, "2026-12-26T22:00:00Z")}
    published: list[list[tuple[str, str, bool]]] = []
    fail_publish = {"value": False}
    state_path = tmp_path / "home" / ".gemini" / "antigravity-cli" / "usage-state.json"

    def runner(
        args: Sequence[str],
        *,
        cwd: Path,
        env: Mapping[str, str],
        agy_bin: str = "agy",
        timeout: float = 60.0,
    ) -> subprocess.CompletedProcess[str]:
        cmd = tuple(args)
        if cmd == ("--version",):
            return _completed(args, 0, stdout="1.6.4\n")
        if cmd == ("usage", "--json"):
            return _completed(args, 0, stdout=usage_reply["json"])
        return _completed(args, 0)

    def publisher(
        config: MqttConfig,
        messages: Sequence[tuple[str, str, bool]],
    ) -> None:
        del config
        if fail_publish["value"]:
            raise MqttError("broker unreachable")
        published.append(list(messages))

    daemon = RemoteControlDaemon(
        AppConfig(
            usage_poll_interval=300,
            mqtt=MqttConfig(enabled=True, server="mqtt://core-mosquitto"),
        ),
        home_dir=tmp_path / "home",
        workspace_dir=tmp_path / "workspace",
        settings_path=tmp_path / "settings.json",
        usage_state_path=state_path,
        runner=runner,
        mqtt_publisher=publisher,
        monotonic_fn=lambda: mono["t"],
        now_fn=lambda: wall["dt"],
    )

    # First poll establishes baseline and saves usage-state.json with zero reset events
    assert daemon.maybe_publish_mqtt(logged_in=True, running=True) is True
    assert state_path.exists()
    assert not any("/events/" in t for t, _, _ in published[-1])

    # Google bonus reset while broker is down: baseline MUST NOT advance
    usage_reply["json"] = _make_usage_json(100.0, None)
    mono["t"] += 300.0
    fail_publish["value"] = True
    assert daemon.maybe_publish_mqtt(logged_in=True, running=True) is False

    # Retry succeeds and delivers a single aggregated bonus_reset with retain=False
    fail_publish["value"] = False
    assert daemon.maybe_publish_mqtt(logged_in=True, running=True) is True
    evt_msgs = [(t, json.loads(p), r) for t, p, r in published[-1] if "/events/" in t]
    assert len(evt_msgs) == 1
    topic, payload, retain = evt_msgs[0]
    assert retain is False
    assert topic.endswith("/events/quota_reset")
    assert payload["event_type"] == "bonus_reset"
    assert payload["count"] == 1
    assert payload["buckets"] == ["gemini_5h"]
    assert payload["resets"][0]["previous_remaining"] == 50.0
    assert payload["resets"][0]["remaining"] == 100.0
    assert any(
        "Detected bonus_reset for gemini_5h" in r.message for r in caplog.records
    )

    # Usage drops to 40% with reset at 22:00Z
    usage_reply["json"] = _make_usage_json(40.0, "2026-12-26T22:00:00Z")
    mono["t"] += 300.0
    assert daemon.maybe_publish_mqtt(logged_in=True, running=True) is True

    # Prompt re-poll fires when now_utc crosses 22:00Z after 60s cooldown (< 300s)
    usage_reply["json"] = _make_usage_json(100.0, "2026-12-27T03:00:00Z")
    wall["dt"] = datetime(2026, 12, 26, 22, 0, 10, tzinfo=UTC)
    mono["t"] += 30.0
    assert daemon.maybe_publish_mqtt(logged_in=True, running=True) is False
    mono["t"] += 35.0
    assert daemon.maybe_publish_mqtt(logged_in=True, running=True) is True
    evt_msgs = [(t, json.loads(p), r) for t, p, r in published[-1] if "/events/" in t]
    assert len(evt_msgs) == 1
    assert evt_msgs[0][0].endswith("/events/quota_reset")
    assert evt_msgs[0][1]["event_type"] == "scheduled_reset"
    assert evt_msgs[0][1]["buckets"] == ["gemini_5h"]
    assert evt_msgs[0][2] is False

    # Simulate App restart with unchanged usage -> no duplicate event
    restarted_same = RemoteControlDaemon(
        AppConfig(
            usage_poll_interval=300,
            mqtt=MqttConfig(enabled=True, server="mqtt://core-mosquitto"),
        ),
        home_dir=tmp_path / "home",
        workspace_dir=tmp_path / "workspace",
        settings_path=tmp_path / "settings.json",
        usage_state_path=state_path,
        runner=runner,
        mqtt_publisher=publisher,
        monotonic_fn=lambda: mono["t"],
        now_fn=lambda: wall["dt"],
    )
    assert restarted_same.maybe_publish_mqtt(logged_in=True, running=True) is True
    assert not any("/events/" in t for t, _, _ in published[-1])

    # Consume down to 30%, save error is handled gracefully
    usage_reply["json"] = _make_usage_json(30.0, "2026-12-27T03:00:00Z")
    mono["t"] += 300.0
    with monkeypatch.context() as ctx:
        ctx.setattr(
            daemon_mod,
            "save_usage_state",
            lambda _s, _p: (_ for _ in ()).throw(OSError("readonly")),
        )
        assert restarted_same.maybe_publish_mqtt(logged_in=True, running=True) is True
    assert any("Failed to persist usage state" in r.message for r in caplog.records)

    # Persist 30% state, then simulate scheduled reset occurring while App was stopped
    usage_reply["json"] = _make_usage_json(30.0, "2026-12-27T03:00:00Z")
    mono["t"] += 300.0
    assert daemon.maybe_publish_mqtt(logged_in=True, running=True) is True

    wall["dt"] = datetime(2026, 12, 27, 3, 5, 0, tzinfo=UTC)
    usage_reply["json"] = _make_usage_json(100.0, None)
    restarted_after_reset = RemoteControlDaemon(
        AppConfig(
            usage_poll_interval=300,
            mqtt=MqttConfig(enabled=True, server="mqtt://core-mosquitto"),
        ),
        home_dir=tmp_path / "home",
        workspace_dir=tmp_path / "workspace",
        settings_path=tmp_path / "settings.json",
        usage_state_path=state_path,
        runner=runner,
        mqtt_publisher=publisher,
        monotonic_fn=lambda: mono["t"],
        now_fn=lambda: wall["dt"],
    )
    assert (
        restarted_after_reset.maybe_publish_mqtt(logged_in=True, running=True) is True
    )
    evt_msgs = [(t, json.loads(p), r) for t, p, r in published[-1] if "/events/" in t]
    assert len(evt_msgs) == 1
    assert evt_msgs[0][0].endswith("/events/quota_reset")
    assert evt_msgs[0][1]["event_type"] == "scheduled_reset"
    assert evt_msgs[0][1]["buckets"] == ["gemini_5h"]
    assert evt_msgs[0][2] is False

    # Disabled toggle skips MQTT even when server URL is pre-filled
    disabled_calls: list[list[tuple[str, str, bool]]] = []
    disabled_daemon = RemoteControlDaemon(
        AppConfig(
            usage_poll_interval=300,
            mqtt=MqttConfig(enabled=False, server="mqtt://core-mosquitto"),
        ),
        home_dir=tmp_path / "home",
        workspace_dir=tmp_path / "workspace",
        settings_path=tmp_path / "settings.json",
        runner=runner,
        mqtt_publisher=lambda _cfg, msgs: disabled_calls.append(list(msgs)),
    )
    assert disabled_daemon.maybe_publish_mqtt(logged_in=True, running=True) is False
    assert disabled_calls == []
