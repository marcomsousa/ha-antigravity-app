"""Initialization command (``ha-agy-init``) for isolated /data state."""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import TYPE_CHECKING

from ha_antigravity_app.config import (
    AppConfig,
    ConfigError,
    configure_logging,
    load_config,
    write_runtime_config,
)
from ha_antigravity_app.settings import sync_settings

if TYPE_CHECKING:
    from collections.abc import Callable

DEFAULT_DATA_DIR = Path("/data")
DEFAULT_UID = 1000
DEFAULT_GID = 1000

LOGGER = logging.getLogger(__name__)


def _apply_ownership(
    root: Path,
    uid: int,
    gid: int,
    chown_fn: Callable[[Path, int, int], None],
) -> None:
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        current = Path(dirpath)
        chown_fn(current, uid, gid)
        for name in dirnames:
            candidate = current / name
            if candidate.is_symlink():
                chown_fn(candidate, uid, gid)
        for name in filenames:
            chown_fn(current / name, uid, gid)


def initialize_environment(
    *,
    data_dir: Path = DEFAULT_DATA_DIR,
    options_path: Path | None = None,
    uid: int = DEFAULT_UID,
    gid: int = DEFAULT_GID,
    chown_fn: Callable[[Path, int, int], None] | None = None,
) -> AppConfig:
    """Create isolated directories, enforce permissions, and sync settings.json."""
    resolved_options = (
        options_path if options_path is not None else data_dir / "options.json"
    )
    config = load_config(resolved_options)
    configure_logging(config.log_level)

    home_dir = data_dir / "home"
    gemini_dir = home_dir / ".gemini"
    cli_dir = gemini_dir / "antigravity-cli"
    ssh_dir = home_dir / ".ssh"
    workspace_dir = data_dir / "workspace"

    for path, mode in (
        (home_dir, 0o755),
        (gemini_dir, 0o700),
        (cli_dir, 0o700),
        (ssh_dir, 0o700),
        (workspace_dir, 0o755),
    ):
        path.mkdir(parents=True, exist_ok=True)
        path.chmod(mode)

    settings_path = cli_dir / "settings.json"
    sync_settings(config, settings_path)
    write_runtime_config(config, cli_dir / "app-options.json")

    effective_chown: Callable[[Path, int, int], None] | None = chown_fn
    if effective_chown is None and os.geteuid() == 0:
        effective_chown = os.lchown

    if effective_chown is not None:
        _apply_ownership(home_dir, uid, gid, effective_chown)
        _apply_ownership(workspace_dir, uid, gid, effective_chown)

    LOGGER.info(
        "Initialized Antigravity environment under %s (instance=%s).",
        data_dir,
        config.instance_name,
    )
    return config


def main() -> int:
    """CLI entrypoint for ``ha-agy-init``."""
    try:
        initialize_environment()
    except (ConfigError, OSError) as exc:
        logging.basicConfig(
            level=logging.ERROR,
            format="%(asctime)s %(levelname)s %(name)s: %(message)s",
            force=True,
        )
        LOGGER.error("Initialization failed: %s", exc)
        return 1
    return 0
