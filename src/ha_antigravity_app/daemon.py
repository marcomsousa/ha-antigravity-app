"""Supervised lifecycle daemon (``ha-agy-daemon``) for ``agy remote-control``."""

from __future__ import annotations

import logging
import os
import re
import signal
import subprocess
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from ha_antigravity_app.config import (
    DEFAULT_RUNTIME_OPTIONS_PATH,
    AppConfig,
    ConfigError,
    MqttConfig,
    configure_logging,
    load_config,
)
from ha_antigravity_app.mqtt import MqttError, publish_messages
from ha_antigravity_app.settings import DEFAULT_SETTINGS_PATH, sync_settings
from ha_antigravity_app.usage import (
    QuotaResetEvent,
    UsageSnapshot,
    build_discovery_and_state_messages,
    detect_quota_resets,
    has_due_reset_time,
    load_usage_state,
    parse_usage_output,
    save_usage_state,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence
    from types import FrameType

DEFAULT_HOME_DIR = Path("/data/home")
DEFAULT_WORKSPACE_DIR = Path("/data/workspace")
DEFAULT_AGY_BIN = "agy"
RESET_REPOLL_COOLDOWN_SECONDS = 60.0

SAFE_ENV_KEYS = frozenset(
    {
        "CURL_CA_BUNDLE",
        "HTTPS_PROXY",
        "HTTP_PROXY",
        "LANG",
        "LC_ALL",
        "NO_PROXY",
        "PATH",
        "SSH_CONNECTION",
        "SSL_CERT_FILE",
        "TERM",
        "TZ",
        "http_proxy",
        "https_proxy",
        "no_proxy",
    }
)

DAEMON_RUNNING_RE = re.compile(
    r"\bdaemon\s+(?:status|state)\s*[:=]\s*(?:running|active)\b",
    re.IGNORECASE,
)

LOGGER = logging.getLogger(__name__)


def parse_daemon_running(output: str) -> bool:
    """Return True when ``agy remote-control status`` output indicates active state.

    Note: ``agy remote-control status`` exits with code 0 even when the daemon
    is inactive, so callers must inspect stdout/stderr rather than relying on
    the exit code alone.
    """
    return bool(DAEMON_RUNNING_RE.search(output))


class AgyRunner(Protocol):
    """Protocol for executing ``agy`` CLI subcommands."""

    def __call__(
        self,
        args: Sequence[str],
        *,
        cwd: Path,
        env: Mapping[str, str],
        agy_bin: str = ...,
        timeout: float = ...,
    ) -> subprocess.CompletedProcess[str]: ...


class MqttPublisher(Protocol):
    """Protocol for publishing outbound MQTT discovery and state messages."""

    def __call__(
        self,
        config: MqttConfig,
        messages: Sequence[tuple[str, str, bool]],
    ) -> None: ...


def build_agy_env(
    home_dir: Path,
    base_env: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Construct a minimal, isolated environment for running ``agy``."""
    source = os.environ if base_env is None else base_env
    env = {key: value for key, value in source.items() if key in SAFE_ENV_KEYS}
    home_str = str(home_dir)
    env["HOME"] = home_str
    env["XDG_CONFIG_HOME"] = str(home_dir / ".config")
    env["XDG_DATA_HOME"] = str(home_dir / ".local" / "share")
    env["XDG_CACHE_HOME"] = str(home_dir / ".cache")
    env["AGY_CLI_DISABLE_AUTO_UPDATE"] = "true"
    env.setdefault("TERM", "xterm-256color")
    env.setdefault("SSH_CONNECTION", "127.0.0.1 0 127.0.0.1 22")
    return env


def run_agy(
    args: Sequence[str],
    *,
    cwd: Path,
    env: Mapping[str, str],
    agy_bin: str = DEFAULT_AGY_BIN,
    timeout: float = 60.0,
) -> subprocess.CompletedProcess[str]:
    """Invoke the official ``agy`` binary non-interactively with ``DEVNULL`` stdin."""
    return subprocess.run(
        [agy_bin, *args],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=False,
        cwd=cwd,
        env=dict(env),
        timeout=timeout,
    )


class RemoteControlDaemon:
    """Manages sign-in polling, daemon supervision, and conversation retention."""

    def __init__(
        self,
        config: AppConfig,
        *,
        home_dir: Path = DEFAULT_HOME_DIR,
        workspace_dir: Path = DEFAULT_WORKSPACE_DIR,
        settings_path: Path = DEFAULT_SETTINGS_PATH,
        usage_state_path: Path | None = None,
        agy_bin: str = DEFAULT_AGY_BIN,
        runner: AgyRunner = run_agy,
        mqtt_publisher: MqttPublisher = publish_messages,
        stop_event: threading.Event | None = None,
        monotonic_fn: Callable[[], float] = time.monotonic,
        now_fn: Callable[[], datetime] = lambda: datetime.now(UTC),
        status_interval: float = 30.0,
        initial_backoff: float = 5.0,
        max_backoff: float = 300.0,
        unsigned_max_backoff: float = 30.0,
        retention_interval: float = 86400.0,
        base_env: Mapping[str, str] | None = None,
    ) -> None:
        self.config = config
        self.home_dir = home_dir
        self.workspace_dir = workspace_dir
        self.settings_path = settings_path
        self.usage_state_path = (
            home_dir / ".gemini" / "antigravity-cli" / "usage-state.json"
            if usage_state_path is None
            else usage_state_path
        )
        self.agy_bin = agy_bin
        self.runner = runner
        self.mqtt_publisher = mqtt_publisher
        self.stop_event = threading.Event() if stop_event is None else stop_event
        self.monotonic_fn = monotonic_fn
        self.now_fn = now_fn
        self.status_interval = status_interval
        self.initial_backoff = initial_backoff
        self.max_backoff = max_backoff
        self.unsigned_max_backoff = unsigned_max_backoff
        self.retention_interval = retention_interval
        self._env = build_agy_env(home_dir, base_env)

        self.unsigned_notice_logged = False
        self.daemon_started = False
        self._unsigned_backoff = initial_backoff
        self._error_backoff = initial_backoff
        self._last_retention_at: float | None = None
        self._last_usage_publish_at: float | None = None
        self._last_usage_poll_utc: datetime | None = None
        self._last_mqtt_state: tuple[bool, bool] | None = None
        self._last_usage_snapshot: UsageSnapshot | None = load_usage_state(
            self.usage_state_path
        )
        self._agy_version: str | None = None
        self._mqtt_error_logged = False

    def _exec(
        self,
        args: Sequence[str],
        *,
        timeout: float = 60.0,
    ) -> subprocess.CompletedProcess[str] | None:
        try:
            return self.runner(
                args,
                cwd=self.workspace_dir,
                env=self._env,
                agy_bin=self.agy_bin,
                timeout=timeout,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            LOGGER.warning("Command %r failed: %s", [self.agy_bin, *args], exc)
            return None

    def is_logged_in(self) -> bool:
        """Check authentication strictly via ``agy login --status``."""
        result = self._exec(("login", "--status"), timeout=30.0)
        return result is not None and result.returncode == 0

    def is_daemon_running(self) -> bool:
        """Check Remote Control daemon state via ``agy remote-control status``."""
        result = self._exec(("remote-control", "status"), timeout=30.0)
        if result is None or result.returncode != 0:
            return False
        return parse_daemon_running(f"{result.stdout}\n{result.stderr}")

    def start_remote_control(self) -> bool:
        """Sync managed settings and start ``agy remote-control``."""
        try:
            sync_settings(self.config, self.settings_path)
        except OSError as exc:
            LOGGER.warning("Failed to synchronize settings.json: %s", exc)
            return False

        result = self._exec(
            ("remote-control", "start", "--name", self.config.instance_name),
            timeout=60.0,
        )
        detail = ""
        if result is not None:
            detail = (result.stderr or result.stdout).strip()
        if result is not None and result.returncode == 0:
            LOGGER.info(
                "Started Antigravity Remote Control daemon (instance=%s)%s.",
                self.config.instance_name,
                f": {detail}" if detail else "",
            )
            return True

        LOGGER.warning(
            "Failed to start Antigravity Remote Control daemon%s.",
            f": {detail}" if detail else "",
        )
        return False

    def get_agy_version(self) -> str:
        """Return and cache the installed ``agy`` CLI version string."""
        if self._agy_version is None:
            result = self._exec(("--version",), timeout=10.0)
            if result is not None and result.returncode == 0 and result.stdout.strip():
                self._agy_version = result.stdout.strip().splitlines()[0]
            else:
                return "unknown"
        return self._agy_version

    def fetch_usage(self) -> UsageSnapshot | None:
        """Run official ``agy usage --json`` and parse quota buckets."""
        result = self._exec(("usage", "--json"), timeout=45.0)
        if result is None or result.returncode != 0:
            return None
        return parse_usage_output(result.stdout)

    def maybe_publish_mqtt(
        self,
        *,
        logged_in: bool,
        running: bool,
        force: bool = False,
        availability: str = "online",
    ) -> bool:
        """Publish outbound MQTT Auto-Discovery and state when due."""
        if not self.config.mqtt.is_active or self.config.usage_poll_interval <= 0:
            return False

        now = self.monotonic_fn()
        now_utc = self.now_fn().astimezone(UTC)
        state = (logged_in, running)
        poll_interval_seconds = self.config.usage_poll_interval * 60.0
        interval_due = (
            self._last_usage_publish_at is None
            or now - self._last_usage_publish_at >= poll_interval_seconds
        )
        reset_cooldown_elapsed = (
            self._last_usage_publish_at is None
            or now - self._last_usage_publish_at >= RESET_REPOLL_COOLDOWN_SECONDS
        )
        reset_due = (
            logged_in
            and availability == "online"
            and reset_cooldown_elapsed
            and has_due_reset_time(
                self._last_usage_snapshot,
                now=now_utc,
                last_poll_utc=self._last_usage_poll_utc,
            )
        )
        state_changed = state != self._last_mqtt_state
        if not (force or interval_due or reset_due or state_changed):
            return False

        should_fetch_usage = (
            logged_in
            and availability == "online"
            and (force or interval_due or reset_due)
        )
        candidate_snapshot = self._last_usage_snapshot
        reset_events: tuple[QuotaResetEvent, ...] = ()
        if should_fetch_usage:
            fetched = self.fetch_usage()
            if fetched is not None:
                reset_events = detect_quota_resets(
                    self._last_usage_snapshot,
                    fetched,
                    now=now_utc,
                )
                candidate_snapshot = fetched

        messages = build_discovery_and_state_messages(
            config=self.config,
            snapshot=candidate_snapshot if logged_in else None,
            running=running,
            logged_in=logged_in,
            agy_version=self.get_agy_version(),
            availability=availability,
            reset_events=reset_events,
        )
        try:
            self.mqtt_publisher(self.config.mqtt, messages)
        except (MqttError, OSError) as exc:
            if not self._mqtt_error_logged:
                LOGGER.warning("MQTT publish failed: %s", exc)
                self._mqtt_error_logged = True
            return False

        if should_fetch_usage:
            self._last_usage_publish_at = now
            self._last_usage_poll_utc = now_utc
            if (
                candidate_snapshot is not None
                and candidate_snapshot is not self._last_usage_snapshot
            ):
                self._last_usage_snapshot = candidate_snapshot
                for event in reset_events:
                    LOGGER.info(
                        "Detected %s for %s (%.1f%% -> %.1f%%).",
                        event.event_type,
                        event.bucket_id,
                        event.previous_remaining,
                        event.remaining,
                    )
                try:
                    save_usage_state(candidate_snapshot, self.usage_state_path)
                except OSError as exc:
                    LOGGER.warning("Failed to persist usage state: %s", exc)
        if self._mqtt_error_logged:
            LOGGER.info("MQTT publish recovered.")
            self._mqtt_error_logged = False
        self._last_mqtt_state = state
        return True

    def stop_remote_control(self) -> None:
        """Stop and unregister the Remote Control daemon cleanly."""
        LOGGER.info("Stopping Antigravity Remote Control daemon.")
        self.maybe_publish_mqtt(
            logged_in=self._last_mqtt_state[0] if self._last_mqtt_state else False,
            running=False,
            force=True,
            availability="offline",
        )
        result = self._exec(("remote-control", "stop"), timeout=15.0)
        if result is not None and result.returncode != 0:
            detail = (result.stderr or result.stdout).strip()
            LOGGER.debug(
                "remote-control stop returned %d%s.",
                result.returncode,
                f": {detail}" if detail else "",
            )
        self.daemon_started = False

    def maybe_run_retention(self) -> bool:
        """Run daily conversation cleanup when ``retention_days > 0``."""
        if self.config.retention_days <= 0:
            return False

        now = self.monotonic_fn()
        if (
            self._last_retention_at is not None
            and now - self._last_retention_at < self.retention_interval
        ):
            return False

        self._last_retention_at = now
        age_arg = f"{self.config.retention_days}d"
        result = self._exec(
            ("conversations", "clean", "--older-than", age_arg, "--yes"),
            timeout=120.0,
        )
        if result is not None and result.returncode == 0:
            LOGGER.info("Ran conversation retention cleanup (older than %s).", age_arg)
            return True

        LOGGER.warning("Conversation retention cleanup did not succeed (%s).", age_arg)
        return False

    def step(self) -> float:
        """Execute one supervision iteration and return the next wait interval."""
        if not self.is_logged_in():
            self.daemon_started = False
            if not self.unsigned_notice_logged:
                LOGGER.info(
                    "Antigravity CLI is not signed in. Open the Antigravity Ingress "
                    "panel and select option 1 (agy login --no-browser) to sign in."
                )
                self.unsigned_notice_logged = True
            self.maybe_publish_mqtt(logged_in=False, running=False)
            delay = self._unsigned_backoff
            self._unsigned_backoff = min(
                self._unsigned_backoff * 2.0,
                self.unsigned_max_backoff,
            )
            return delay

        if self.unsigned_notice_logged:
            LOGGER.info("Authentication detected; proceeding with Remote Control.")
            self.unsigned_notice_logged = False
        self._unsigned_backoff = self.initial_backoff

        if self.daemon_started and self.is_daemon_running():
            self._error_backoff = self.initial_backoff
            self.maybe_run_retention()
            self.maybe_publish_mqtt(logged_in=True, running=True)
            return self.status_interval

        if not self.daemon_started and self.is_daemon_running():
            self.daemon_started = True
            self._error_backoff = self.initial_backoff
            LOGGER.info("Attached to running Antigravity Remote Control daemon.")
            self.maybe_run_retention()
            self.maybe_publish_mqtt(logged_in=True, running=True)
            return self.status_interval

        if self.start_remote_control():
            self.daemon_started = True
            self._error_backoff = self.initial_backoff
            self.maybe_run_retention()
            self.maybe_publish_mqtt(logged_in=True, running=True)
            return self.status_interval

        self.daemon_started = False
        self.maybe_publish_mqtt(logged_in=True, running=False)
        delay = self._error_backoff
        self._error_backoff = min(self._error_backoff * 2.0, self.max_backoff)
        return delay

    def run(self) -> int:
        """Supervise ``agy remote-control`` until ``stop_event`` is set."""
        try:
            while not self.stop_event.is_set():
                wait_seconds = self.step()
                self.stop_event.wait(wait_seconds)
        finally:
            self.stop_remote_control()
        return 0


def install_signal_handlers(stop_event: threading.Event) -> None:
    """Register SIGTERM and SIGINT handlers to trigger clean shutdown."""

    def _handle_signal(signum: int, _frame: FrameType | None) -> None:
        LOGGER.info("Received signal %d; initiating clean shutdown.", signum)
        stop_event.set()

    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)


def main() -> int:
    """CLI entrypoint for ``ha-agy-daemon``."""
    try:
        config = load_config(DEFAULT_RUNTIME_OPTIONS_PATH)
        configure_logging(config.log_level)
    except ConfigError as exc:
        logging.basicConfig(
            level=logging.ERROR,
            format="%(asctime)s %(levelname)s %(name)s: %(message)s",
            force=True,
        )
        LOGGER.error("Configuration error: %s", exc)
        return 1

    stop_event = threading.Event()
    install_signal_handlers(stop_event)
    daemon = RemoteControlDaemon(config, stop_event=stop_event)
    return daemon.run()
