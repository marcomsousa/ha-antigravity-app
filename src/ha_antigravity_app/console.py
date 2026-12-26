"""Interactive Ingress console menu (``ha-agy-console``) served via ``ttyd``."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from ha_antigravity_app.config import (
    DEFAULT_RUNTIME_OPTIONS_PATH,
    AppConfig,
    ConfigError,
    load_config,
)
from ha_antigravity_app.daemon import (
    DEFAULT_AGY_BIN,
    DEFAULT_HOME_DIR,
    DEFAULT_WORKSPACE_DIR,
    AgyRunner,
    build_agy_env,
    parse_daemon_running,
    run_agy,
)
from ha_antigravity_app.settings import DEFAULT_SETTINGS_PATH, sync_settings

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

MIN_CLEAN_DAYS = 1
MAX_CLEAN_DAYS = 3650

MAIN_MENU = """
=== Antigravity Remote Control Console ===
  1) Sign in (agy login --no-browser)
  2) Check status (login & remote-control)
  3) Business pairing link (agy remote-control pair --no-qr)
  4) Conversation maintenance (list / clean / compact)
  5) Show account quota usage (agy usage)
  6) Open shell (/data/workspace)
  q) Exit
"""

MAINTENANCE_MENU = """
--- Conversation Maintenance ---
  1) List saved conversations
  2) Clean conversations older than N days
  3) Compact idle conversations
  b) Back
"""


class InteractiveRunner(Protocol):
    """Protocol for running interactive commands attached to the terminal."""

    def __call__(
        self,
        cmd: Sequence[str],
        *,
        cwd: Path,
        env: Mapping[str, str],
    ) -> int: ...


def run_interactive(
    cmd: Sequence[str],
    *,
    cwd: Path,
    env: Mapping[str, str],
) -> int:
    """Run an interactive subprocess inheriting stdin, stdout, and stderr."""
    try:
        completed = subprocess.run(
            list(cmd),
            cwd=cwd,
            env=dict(env),
            check=False,
        )
    except OSError as exc:
        print(f"Failed to execute {cmd[0]!r}: {exc}")
        return 1
    return completed.returncode


def _exec_status(
    args: Sequence[str],
    *,
    agy_bin: str,
    cwd: Path,
    env: Mapping[str, str],
    status_runner: AgyRunner,
    timeout: float = 30.0,
) -> subprocess.CompletedProcess[str] | None:
    try:
        return status_runner(
            args,
            cwd=cwd,
            env=env,
            agy_bin=agy_bin,
            timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None


def _print_banner(
    *,
    config: AppConfig,
    agy_bin: str,
    cwd: Path,
    env: Mapping[str, str],
    status_runner: AgyRunner,
    output_fn: Callable[[str], None],
) -> None:
    ver_res = _exec_status(
        ("--version",),
        agy_bin=agy_bin,
        cwd=cwd,
        env=env,
        status_runner=status_runner,
        timeout=10.0,
    )
    version = (
        ver_res.stdout.strip().splitlines()[0]
        if ver_res is not None and ver_res.returncode == 0 and ver_res.stdout.strip()
        else "unknown"
    )
    login_res = _exec_status(
        ("login", "--status"),
        agy_bin=agy_bin,
        cwd=cwd,
        env=env,
        status_runner=status_runner,
    )
    logged_in = login_res is not None and login_res.returncode == 0
    daemon_res = _exec_status(
        ("remote-control", "status"),
        agy_bin=agy_bin,
        cwd=cwd,
        env=env,
        status_runner=status_runner,
    )
    daemon_running = (
        daemon_res is not None
        and daemon_res.returncode == 0
        and parse_daemon_running(f"{daemon_res.stdout}\n{daemon_res.stderr}")
    )
    output_fn(
        "\n".join(
            [
                "============================================================",
                "  Antigravity Remote Control Console",
                f"  CLI version    : {version}",
                f"  Instance name  : {config.instance_name}",
                f"  Login status   : {'signed in' if logged_in else 'not signed in'}",
                f"  Remote Control : {'running' if daemon_running else 'stopped'}",
                f"  Workspace      : {cwd}",
                "============================================================",
            ]
        )
    )


def _conversation_maintenance(
    *,
    agy_bin: str,
    cwd: Path,
    env: Mapping[str, str],
    input_fn: Callable[[str], str],
    output_fn: Callable[[str], None],
    runner_fn: InteractiveRunner,
) -> None:
    while True:
        output_fn(MAINTENANCE_MENU)
        choice = input_fn("Select maintenance action [1-3, b]: ").strip().lower()
        if choice == "b":
            return
        if choice == "1":
            runner_fn((agy_bin, "conversations", "list"), cwd=cwd, env=env)
        elif choice == "2":
            raw_days = input_fn(
                f"Delete conversations older than how many days "
                f"({MIN_CLEAN_DAYS}-{MAX_CLEAN_DAYS})? "
            ).strip()
            if not raw_days.isdigit():
                output_fn("Invalid number of days; please enter a positive integer.")
                continue
            days = int(raw_days)
            if not (MIN_CLEAN_DAYS <= days <= MAX_CLEAN_DAYS):
                output_fn(
                    f"Days must be between {MIN_CLEAN_DAYS} and {MAX_CLEAN_DAYS}."
                )
                continue
            runner_fn(
                (
                    agy_bin,
                    "conversations",
                    "clean",
                    "--older-than",
                    f"{days}d",
                    "--yes",
                ),
                cwd=cwd,
                env=env,
            )
        elif choice == "3":
            runner_fn(
                (agy_bin, "conversations", "compact", "--yes"),
                cwd=cwd,
                env=env,
            )
        else:
            output_fn(f"Unknown option: {choice!r}")


def _handle_post_login_start(
    *,
    config: AppConfig,
    settings_path: Path,
    agy_bin: str,
    cwd: Path,
    env: Mapping[str, str],
    status_runner: AgyRunner,
    output_fn: Callable[[str], None],
) -> None:
    try:
        sync_settings(config, settings_path)
    except OSError as exc:
        output_fn(f"Warning: failed to update settings.json: {exc}")
        return

    start_res = _exec_status(
        ("remote-control", "start", "--name", config.instance_name),
        agy_bin=agy_bin,
        cwd=cwd,
        env=env,
        status_runner=status_runner,
        timeout=60.0,
    )
    if start_res is not None and start_res.returncode == 0:
        output_fn(
            "Remote Control active — connect at https://antigravity.google.com "
            f"(instance: {config.instance_name})."
        )
    else:
        detail = ""
        if start_res is not None:
            detail = (start_res.stderr or start_res.stdout).strip()
        suffix = f": {detail}" if detail else ""
        output_fn(
            f"Warning: could not start Remote Control immediately{suffix}. "
            "The supervised daemon will retry automatically."
        )


def run_console(
    *,
    home_dir: Path = DEFAULT_HOME_DIR,
    workspace_dir: Path = DEFAULT_WORKSPACE_DIR,
    options_path: Path = DEFAULT_RUNTIME_OPTIONS_PATH,
    settings_path: Path = DEFAULT_SETTINGS_PATH,
    agy_bin: str = DEFAULT_AGY_BIN,
    shell_bin: str = "/bin/bash",
    input_fn: Callable[[str], str] = input,
    output_fn: Callable[[str], None] = print,
    runner_fn: InteractiveRunner = run_interactive,
    status_runner: AgyRunner = run_agy,
    base_env: Mapping[str, str] | None = None,
) -> int:
    """Run the interactive Ingress setup and maintenance menu."""
    env = build_agy_env(home_dir, base_env)
    cwd = workspace_dir if workspace_dir.exists() else Path.cwd()
    try:
        config = load_config(options_path)
    except ConfigError as exc:
        output_fn(f"Warning: using default config ({exc}).")
        config = AppConfig()

    _print_banner(
        config=config,
        agy_bin=agy_bin,
        cwd=cwd,
        env=env,
        status_runner=status_runner,
        output_fn=output_fn,
    )

    while True:
        output_fn(MAIN_MENU)
        try:
            choice = input_fn("Select option [1-6, q]: ").strip().lower()
            if choice == "q":
                output_fn("Goodbye.")
                return 0
            if choice == "1":
                login_rc = runner_fn(
                    (agy_bin, "login", "--no-browser"),
                    cwd=cwd,
                    env=env,
                )
                if login_rc == 0:
                    _handle_post_login_start(
                        config=config,
                        settings_path=settings_path,
                        agy_bin=agy_bin,
                        cwd=cwd,
                        env=env,
                        status_runner=status_runner,
                        output_fn=output_fn,
                    )
            elif choice == "2":
                login_res = _exec_status(
                    ("login", "--status"),
                    agy_bin=agy_bin,
                    cwd=cwd,
                    env=env,
                    status_runner=status_runner,
                )
                output_fn(
                    "Login status: signed in"
                    if login_res is not None and login_res.returncode == 0
                    else "Login status: not signed in"
                )
                daemon_res = _exec_status(
                    ("remote-control", "status"),
                    agy_bin=agy_bin,
                    cwd=cwd,
                    env=env,
                    status_runner=status_runner,
                )
                raw_status = (
                    f"{daemon_res.stdout}\n{daemon_res.stderr}".strip()
                    if daemon_res is not None
                    else ""
                )
                running = (
                    daemon_res is not None
                    and daemon_res.returncode == 0
                    and parse_daemon_running(raw_status)
                )
                output_fn(
                    "Remote Control status: running"
                    if running
                    else "Remote Control status: stopped"
                )
                if raw_status:
                    output_fn(raw_status)
            elif choice == "3":
                runner_fn(
                    (agy_bin, "remote-control", "pair", "--no-qr"),
                    cwd=cwd,
                    env=env,
                )
            elif choice == "4":
                _conversation_maintenance(
                    agy_bin=agy_bin,
                    cwd=cwd,
                    env=env,
                    input_fn=input_fn,
                    output_fn=output_fn,
                    runner_fn=runner_fn,
                )
            elif choice == "5":
                runner_fn((agy_bin, "usage"), cwd=cwd, env=env)
            elif choice == "6":
                output_fn(f"Opening shell in {cwd} (type 'exit' to return)...")
                runner_fn((shell_bin,), cwd=cwd, env=env)
            else:
                output_fn(f"Unknown option: {choice!r}")
        except (EOFError, KeyboardInterrupt):
            output_fn("\nExiting console.")
            return 0


def main() -> int:
    """CLI entrypoint for ``ha-agy-console``."""
    return run_console()
