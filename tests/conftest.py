"""Shared pytest fixtures for ha-antigravity-app tests."""

from __future__ import annotations

from pathlib import Path

import pytest

from ha_antigravity_app.config import AppConfig


@pytest.fixture
def repo_root() -> Path:
    """Return the repository root directory."""
    return Path(__file__).resolve().parent.parent


@pytest.fixture
def default_config() -> AppConfig:
    """Return the default validated AppConfig."""
    return AppConfig()
