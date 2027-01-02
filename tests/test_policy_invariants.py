"""CI hard-gate tests enforcing Google Antigravity Policy & isolation invariants."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

import yaml

FORBIDDEN_STRINGS = (
    "--dangerously-skip-permissions",
    "rest_command",
    "/api/generate",
    "SUPERVISOR_TOKEN",
    "allowed_non_admin_users",
    "per_user_chats",
)

SKIP_DIRS = frozenset({".git", ".venv", "__pycache__", ".pytest_cache", ".mypy_cache"})
BINARY_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".gif", ".ico", ".tar", ".gz"})
LOCAL_ONLY_FILES = frozenset({"AGENTS.md", "PLAN.md"})


def test_config_yaml_policy_invariants(repo_root: Path) -> None:
    config_path = repo_root / "antigravity_remote" / "config.yaml"
    config = yaml.safe_load(config_path.read_text(encoding="utf-8"))

    assert isinstance(config, dict)
    assert config.get("homeassistant_api", False) is False
    assert config.get("hassio_api", False) is False
    assert config.get("panel_admin", True) is True
    assert config["ingress"] is True
    assert config.get("ingress_port", 8099) == 8099
    assert config["ingress_stream"] is True
    assert "watchdog" not in config
    assert isinstance(config["backup_exclude"], list)
    assert len(config["backup_exclude"]) > 0
    assert config["init"] is False
    assert "ports" not in config
    assert "map" not in config
    assert config["options"]["agent_mode"] == "default"
    assert config["options"]["tool_permission"] == "request-review"
    assert config["options"]["usage_poll_interval"] == 60
    assert config["schema"]["usage_poll_interval"] == "int(0,1440)"
    assert config["options"]["mqtt"]["enabled"] is False
    assert config["options"]["mqtt"]["server"] == "mqtt://core-mosquitto"
    assert config["options"]["mqtt"]["base_topic"] == "antigravity"
    assert config["schema"]["mqtt"]["enabled"] == "bool"
    assert config["schema"]["mqtt"]["password"] == "password?"
    assert "allowed_non_admin_users" not in config["options"]
    assert "per_user_chats" not in config["options"]
    assert set(config["arch"]) == {"aarch64", "amd64"}


def test_readme_contains_policy_compliance_statement(repo_root: Path) -> None:
    readme = (repo_root / "README.md").read_text(encoding="utf-8")
    assert "## Google Antigravity Policy Compliance" in readme
    assert "unmodified official" in readme.lower()
    assert "remote control" in readme.lower()
    assert "single-user" in readme.lower()
    assert "no rest api" in readme.lower()
    assert "homeassistant_api: false" in readme
    assert "hassio_api: false" in readme


def test_dockerfile_security_invariants(repo_root: Path) -> None:
    dockerfile = (repo_root / "antigravity_remote" / "Dockerfile").read_text(
        encoding="utf-8"
    )
    assert re.search(
        r"^FROM ghcr\.io/home-assistant/base-debian:trixie@sha256:[0-9a-f]{64}$",
        dockerfile,
        re.MULTILINE,
    )
    assert "https://storage.googleapis.com/antigravity-public/antigravity-cli/" in (
        dockerfile
    )
    assert "sha512sum -c -" in dockerfile
    assert "sha256sum -c -" in dockerfile
    assert "AGY_CLI_DISABLE_AUTO_UPDATE=true" in dockerfile
    assert "useradd --uid 1000 --gid 1000" in dockerfile
    assert "antigravity" in dockerfile
    assert "/usr/bin/tempio" in dockerfile
    assert "HEALTHCHECK" in dockerfile
    assert 'agy --version | grep -F "${AGY_VERSION}"' in dockerfile


def test_nginx_ingress_restricts_to_supervisor_and_loopback_ttyd(
    repo_root: Path,
) -> None:
    nginx_conf = (
        repo_root / "antigravity_remote" / "rootfs" / "etc" / "nginx" / "ingress.conf"
    ).read_text(encoding="utf-8")
    assert "allow 172.30.32.2;" in nginx_conf
    assert "deny all;" in nginx_conf
    assert "proxy_pass http://127.0.0.1:7681;" in nginx_conf


def test_pyproject_has_zero_runtime_dependencies(repo_root: Path) -> None:
    data = tomllib.loads((repo_root / "pyproject.toml").read_text(encoding="utf-8"))
    assert data["project"]["dependencies"] == []


def test_no_forbidden_strings_in_repository_files(repo_root: Path) -> None:
    self_path = Path(__file__).resolve()
    offenders: list[str] = []
    for path in repo_root.rglob("*"):
        if not path.is_file():
            continue
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        if path.name in LOCAL_ONLY_FILES:
            continue
        if path.suffix.lower() in BINARY_SUFFIXES:
            continue
        if path.resolve() == self_path:
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        for forbidden in FORBIDDEN_STRINGS:
            if forbidden in text:
                offenders.append(f"{path.relative_to(repo_root)}: {forbidden}")

    assert offenders == [], f"Forbidden strings found: {offenders}"


def test_release_versions_are_synchronized(repo_root: Path) -> None:
    config = yaml.safe_load(
        (repo_root / "antigravity_remote" / "config.yaml").read_text(encoding="utf-8")
    )
    version = str(config["version"])
    assert re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version)

    pyproject = tomllib.loads(
        (repo_root / "pyproject.toml").read_text(encoding="utf-8")
    )
    assert pyproject["project"]["version"] == version

    init_text = (repo_root / "src" / "ha_antigravity_app" / "__init__.py").read_text(
        encoding="utf-8"
    )
    init_match = re.search(r'^__version__\s*=\s*"([^"]+)"$', init_text, re.MULTILINE)
    assert init_match is not None
    assert init_match.group(1) == version

    dockerfile = (repo_root / "antigravity_remote" / "Dockerfile").read_text(
        encoding="utf-8"
    )
    oci_match = re.search(r'org\.opencontainers\.image\.version="([^"]+)"', dockerfile)
    hass_match = re.search(r'io\.hass\.version="([^"]+)"', dockerfile)
    assert oci_match is not None
    assert hass_match is not None
    assert oci_match.group(1) == version
    assert hass_match.group(1) == version

    changelog = (repo_root / "antigravity_remote" / "CHANGELOG.md").read_text(
        encoding="utf-8"
    )
    assert re.search(rf"^## {re.escape(version)}\s*$", changelog, re.MULTILINE)


def test_release_workflow_auto_publishes_on_config_yaml_push(repo_root: Path) -> None:
    workflow = yaml.safe_load(
        (repo_root / ".github" / "workflows" / "release.yml").read_text(
            encoding="utf-8"
        )
    )
    triggers = workflow.get("on") or workflow.get(True)
    assert isinstance(triggers, dict)
    assert "main" in triggers["push"]["branches"]
    assert "antigravity_remote/config.yaml" in triggers["push"]["paths"]
    assert "published" in triggers["release"]["types"]
    assert {
        "prepare",
        "build",
        "merge",
        "github-release",
        "sync-catalog",
    } <= set(workflow["jobs"])
