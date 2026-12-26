"""Atomic reader/writer for the official Antigravity CLI settings.json."""

from __future__ import annotations

import json
import logging
import os
import shutil
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable

    from ha_antigravity_app.config import AppConfig

DEFAULT_SETTINGS_PATH = Path("/data/home/.gemini/antigravity-cli/settings.json")
SETTINGS_FILE_MODE = 0o600

LOGGER = logging.getLogger(__name__)


def agent_mode_to_setting(agent_mode: str) -> str:
    """Map App ``agent_mode`` option values to upstream ``settings.json`` values."""
    return "" if agent_mode == "default" else agent_mode


def _default_timestamp() -> str:
    return datetime.now(tz=UTC).strftime("%Y%m%dT%H%M%SZ")


def _load_existing_settings(
    settings_path: Path,
    *,
    now_fn: Callable[[], str],
) -> dict[str, Any]:
    if not settings_path.exists():
        return {}

    raw_text = settings_path.read_text(encoding="utf-8")
    if not raw_text.strip():
        _backup_settings_file(settings_path, reason="empty", now_fn=now_fn)
        return {}

    try:
        parsed = json.loads(raw_text)
    except json.JSONDecodeError:
        _backup_settings_file(settings_path, reason="invalid JSON", now_fn=now_fn)
        return {}

    if not isinstance(parsed, dict):
        _backup_settings_file(
            settings_path,
            reason="non-object top-level JSON value",
            now_fn=now_fn,
        )
        return {}

    return dict(parsed)


def _backup_settings_file(
    settings_path: Path,
    *,
    reason: str,
    now_fn: Callable[[], str],
) -> Path:
    timestamp = now_fn()
    backup_path = settings_path.with_name(f"{settings_path.name}.bak.{timestamp}")
    shutil.copy2(settings_path, backup_path)
    backup_path.chmod(SETTINGS_FILE_MODE)
    LOGGER.warning(
        "Backed up %s to %s due to %s; regenerating managed keys.",
        settings_path,
        backup_path,
        reason,
    )
    return backup_path


def sync_settings(
    config: AppConfig,
    settings_path: Path = DEFAULT_SETTINGS_PATH,
    *,
    now_fn: Callable[[], str] | None = None,
) -> dict[str, Any]:
    """Synchronize managed keys into ``settings.json`` atomically.

    Preserves ``model`` (synced by Antigravity CLI Remote Control) and any
    other user-managed keys already present in the file.
    """
    settings_path.parent.mkdir(parents=True, exist_ok=True)
    timestamp_fn = _default_timestamp if now_fn is None else now_fn
    settings = _load_existing_settings(settings_path, now_fn=timestamp_fn)

    settings["cliRemoteControlHostname"] = config.instance_name
    settings["toolPermission"] = config.tool_permission
    settings["agentMode"] = agent_mode_to_setting(config.agent_mode)

    payload = json.dumps(settings, indent=2, sort_keys=True) + "\n"
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=settings_path.parent,
            prefix=".settings.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            tmp_path = Path(handle.name)
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        tmp_path.chmod(SETTINGS_FILE_MODE)
        tmp_path.replace(settings_path)
        tmp_path = None
    finally:
        if tmp_path is not None and tmp_path.exists():
            tmp_path.unlink(missing_ok=True)

    return settings
