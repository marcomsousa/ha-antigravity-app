# Changelog

## 0.4.2

- Update pinned official Google Antigravity CLI (`agy`) from `1.6.6` to `1.6.7` with SHA-512 verification for both `amd64` and `arm64`.
- Update pinned `ghcr.io/home-assistant/base-debian:trixie` base image digest and container version labels.

## 0.4.1

- Update pinned official Google Antigravity CLI (`agy`) from `1.6.4` to `1.6.6` with SHA-512 verification for both `amd64` and `arm64`.
- Add Home Assistant MQTT device screenshot to `README.md`.
- Improve CI and automated dependency bump workflows.

## 0.4.0

- Change `usage_poll_interval` from seconds to **minutes** (`0`–`1440`, default **`60`** minutes) to reduce unnecessary background polling while preserving immediate post-deadline re-polling for scheduled resets (`weekly_reset` / `5h_reset`).
  - **Upgrade note:** Because `usage_poll_interval` is now measured in minutes instead of seconds, review your configured value after upgrading from `0.3.x` (for example, change `300` to `60`).
- Document clearly in `README.md` and `antigravity_remote/DOCS.md` that Home Assistant sensors and quota reset automations require MQTT to be enabled (`mqtt.enabled: true`).

## 0.3.2

- Replace `scheduled_reset` with explicit window-aware `event_types` (`weekly_reset`, `5h_reset`, `bonus_reset`) on `event.antigravity_quota_reset` (priority: `bonus_reset` > `weekly_reset` > `5h_reset`) so Home Assistant automations can filter directly in the UI without template conditions, while keeping all event attributes strictly structured and language-neutral.
- Simplify the quota reset automation examples in `README.md` and `antigravity_remote/DOCS.md`.

## 0.3.1

- Consolidate quota reset triggers into a single `event.antigravity_quota_reset` entity and a single `quota_reset` Device Trigger, aggregating all buckets that reset in the same poll into one non-retained event payload (`buckets`, `groups`, `windows`, `count`, `resets`) to keep the Home Assistant device page clean and avoid duplicate notifications on simultaneous or global resets.

## 0.3.0

- Add explicit `mqtt.enabled` boolean toggle (default `false`) while keeping `server: mqtt://core-mosquitto` and `base_topic: antigravity` pre-filled so fresh installs without MQTT start with zero warnings.
  - **Upgrade note:** If you enabled MQTT sensors on `0.2.x`, toggle **Enable MQTT** on under **Configuration → MQTT** after upgrading.
- Add automatic Home Assistant MQTT `event` entities (`event.antigravity_quota_reset` and per-bucket `event.antigravity_<bucket>_quota_reset`) and native Device Triggers for both scheduled resets (`scheduled_reset`) and early/free Google resets (`bonus_reset`), with non-retained payloads, persistent baseline state (`usage-state.json`), broker-failure retry, and prompt post-deadline re-polling.
- Refocus `antigravity_remote/DOCS.md` on post-install configuration, options reference, MQTT reset automation examples, and troubleshooting.
- Add CI, release, license, architecture, GHCR, Python, zero-dependency, Ruff, and mypy badges to `README.md`.

## 0.2.1

- Fix Jinja2 MQTT Discovery template syntax for bucket IDs starting with a digit (such as `3p_weekly` and `3p_5h` for Claude and GPT models) by using bracket notation (`value_json['<bucket_id>']`).

## 0.2.0

- Add optional outbound-only pure-stdlib MQTT 3.1.1 Auto-Discovery publishing for official `agy usage --json` quota sensors (weekly and 5-hour remaining `%` and UTC reset `timestamp` per model group) and a `Remote Control` connectivity binary sensor.
- Add `usage_poll_interval` (default `300` seconds; `0` disables) and nested `mqtt:` options (`server` defaulting to `mqtt://core-mosquitto` with default port `1883`/`8883`, `ca`, `key`, `cert`, `user`, `password`, and `base_topic` defaulting to `antigravity`).
- Strictly preserves `homeassistant_api: false`, `hassio_api: false`, zero exposed host ports, zero runtime dependencies, and never passes MQTT credentials into `agy`.

## 0.1.1

- Fix non-root runtime startup on Home Assistant OS where Supervisor writes `/data/options.json` as `root:root` (`0600`). `ha-agy-init` now writes a validated, `0600` `antigravity`-owned copy at `/data/home/.gemini/antigravity-cli/app-options.json` without modifying Supervisor's `/data/options.json`.
- Update container smoke test to enforce `root:root` `0600` on `/data/options.json` and assert zero `Permission denied` or restart-loop errors in container logs.

## 0.1.0

- Initial clean-room release of **Antigravity Remote Control** for Home Assistant (`aarch64` and `amd64`).
- Runs unmodified official Google Antigravity CLI (`agy` `1.6.4`, SHA-512 verified) in Remote Control mode under `s6-overlay` v3.
- Non-root runtime isolation (`antigravity` UID/GID `1000`), zero Home Assistant API/volume mounts, zero exposed host ports, and `panel_admin: true`.
- Supervisor-only non-root `nginx` Ingress gateway on port `8099` (`allow 172.30.32.2; deny all;`) fronting loopback `ttyd` `1.7.7` (SHA-256 verified) on `127.0.0.1:7681`, with native Docker `HEALTHCHECK` and `backup_exclude`.
- Pure-stdlib Python lifecycle controller (`ha-agy-init`, `ha-agy-daemon`, `ha-agy-console`) with atomic `settings.json` updates preserving user `model` and custom keys, accurate `agy remote-control status` output parsing, status banner, immediate post-login Remote Control startup, and `agy usage` quota display.
- Optional daily conversation retention cleanup and interactive Ingress maintenance menu.
- Hardened base image with security upgrades and unused `/usr/bin/tempio` removed.
