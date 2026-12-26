# Home Assistant Antigravity Remote Control

[![CI](https://github.com/marcomsousa/ha-antigravity-app/actions/workflows/ci.yml/badge.svg)](https://github.com/marcomsousa/ha-antigravity-app/actions/workflows/ci.yml)
[![Release](https://github.com/marcomsousa/ha-antigravity-app/actions/workflows/release.yml/badge.svg)](https://github.com/marcomsousa/ha-antigravity-app/actions/workflows/release.yml)
[![GitHub Release](https://img.shields.io/github/v/release/marcomsousa/ha-antigravity-app?logo=github)](https://github.com/marcomsousa/ha-antigravity-app/releases)
[![License: MIT](https://img.shields.io/github/license/marcomsousa/ha-antigravity-app)](LICENSE)
[![Home Assistant App](https://img.shields.io/badge/Home%20Assistant-App-41BDF5?logo=home-assistant&logoColor=white)](https://github.com/marcomsousa/ha-antigravity-app)
[![aarch64](https://img.shields.io/badge/aarch64-yes-brightgreen)](https://github.com/marcomsousa/ha-antigravity-app)
[![amd64](https://img.shields.io/badge/amd64-yes-brightgreen)](https://github.com/marcomsousa/ha-antigravity-app)
[![GHCR](https://img.shields.io/badge/GHCR-ha--antigravity--app-2496ED?logo=docker&logoColor=white)](https://github.com/marcomsousa/ha-antigravity-app/pkgs/container/ha-antigravity-app)
[![Python 3.13+](https://img.shields.io/badge/python-3.13%2B-3776AB?logo=python&logoColor=white)](pyproject.toml)
[![Dependencies](https://img.shields.io/badge/dependencies-zero%20stdlib--only-brightgreen)](pyproject.toml)
[![Ruff](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json)](https://github.com/astral-sh/ruff)
[![Checked with mypy](https://www.mypy-lang.org/static/mypy_badge.svg)](https://mypy-lang.org/)
[![Last Commit](https://img.shields.io/github/last-commit/marcomsousa/ha-antigravity-app)](https://github.com/marcomsousa/ha-antigravity-app/commits/main)
[![GitHub Issues](https://img.shields.io/github/issues/marcomsousa/ha-antigravity-app)](https://github.com/marcomsousa/ha-antigravity-app/issues)
[![GitHub Stars](https://img.shields.io/github/stars/marcomsousa/ha-antigravity-app)](https://github.com/marcomsousa/ha-antigravity-app/stargazers)

A minimal, isolated Home Assistant App (Add-on) that runs the **unmodified official Google Antigravity CLI (`agy`)** as an always-on **Remote Control** daemon so the owner can connect from any browser at [antigravity.google.com](https://antigravity.google.com) or Antigravity Mobile.

[![Open your Home Assistant instance and show the add add-on repository dialog with a specific repository URL pre-filled.](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2Fmarcomsousa%2Fha-antigravity-app)

## Google Antigravity Policy Compliance

This project is designed strictly to comply with the [Google Antigravity Additional Terms of Service](https://antigravity.google/terms):

1. **Unmodified official runtime only:** Downloads the official `agy` CLI release archives exclusively from `https://storage.googleapis.com/antigravity-public/antigravity-cli/...`, verifies their **SHA-512** checksum at image build time, disables in-container auto-updates (`AGY_CLI_DISABLE_AUTO_UPDATE=true`), and never reads, parses, proxies, or modifies OAuth credential files. It runs strictly in **Remote Control** mode for `https://antigravity.google.com` and Antigravity Mobile.
2. **Single-user only:** Enforces `panel_admin: true` with no multi-user support, no account pooling, and no credential sharing.
3. **No REST API and no proxy:** Exposes zero HTTP inference endpoints, zero model proxies, and zero host ports. The optional setup console runs `ttyd` strictly on loopback (`127.0.0.1:7681`) behind a non-root `nginx` Ingress gateway on port `8099` that accepts connections only from Home Assistant Supervisor (`172.30.32.2`) and local healthchecks (`127.0.0.1`).
4. **Zero Home Assistant data or API injection:** Sets `homeassistant_api: false` and `hassio_api: false`, defines no `map:` mounts, bundles no Home Assistant MCP servers, and passes no Home Assistant credentials, files, or entity data into `agy`.

All persistent state lives strictly inside the App's isolated `/data` volume (`/data/home` and `/data/workspace`) owned by the unprivileged `antigravity` user (UID/GID `1000`).

## Quick Installation

1. Click the **Add repository** badge above, or in Home Assistant open **Settings → Apps → App Store → ⋮ → Repositories** and add:
   ```text
   https://github.com/marcomsousa/ha-antigravity-app
   ```
2. Install **Antigravity Remote Control** and start the App.
3. Open the **Antigravity** Ingress panel in the Home Assistant sidebar (admin only).
4. Choose option **`1`** (`agy login --no-browser`) to complete your one-time Google sign-in.
5. Once authenticated, the daemon starts automatically and your instance appears online at [antigravity.google.com](https://antigravity.google.com).

## Configuration Options

| Option | Default | Description |
| :--- | :--- | :--- |
| `instance_name` | `home-assistant` | Name shown for this machine in Antigravity Remote Control. |
| `agent_mode` | `default` | Default agent execution mode (`default`, `accept-edits`, or `plan`). |
| `tool_permission` | `request-review` | Default tool approval policy (`strict`, `request-review`, `proceed-in-sandbox`, or `always-proceed`). |
| `retention_days` | `0` | Automatically delete saved conversations older than this many days (`0` disables automatic cleanup; max `365`). |
| `usage_poll_interval` | `300` | Interval in seconds to run official `agy usage --json` and publish outbound MQTT Auto-Discovery sensors and quota reset triggers (`scheduled_reset` / `bonus_reset`; `0` disables). |
| `log_level` | `info` | Controller logging verbosity (`debug`, `info`, `warning`, or `error`). |
| `mqtt` | `enabled: false`, `server: mqtt://core-mosquitto`, `base_topic: antigravity` | Optional outbound-only MQTT settings (`enabled`, `server`, `ca`, `key`, `cert`, `user`, `password`, `base_topic`). Defaults to port `1883` (`mqtt://`) or `8883` (`mqtts://`). |

## Automation Example (Quota Reset Notifications)

When MQTT Auto-Discovery is enabled, you can notify on **scheduled weekly resets** or **early bonus/free resets from Google** using the single `event.antigravity_quota_reset` entity (ignoring routine 5-hour resets and explaining what was reset). Replace `notify.notify` with your preferred notification service (such as a mobile app or Telegram):

```yaml
alias: "Antigravity Quota Reset Notification"
description: "Notify on scheduled weekly quota resets or early bonus resets from Google."
mode: queued
max: 5
triggers:
  - trigger: state
    entity_id: event.antigravity_quota_reset
    not_from:
      - unavailable
    not_to:
      - unavailable
      - unknown
conditions:
  - condition: or
    conditions:
      - condition: state
        entity_id: event.antigravity_quota_reset
        attribute: event_type
        state: bonus_reset
      - condition: template
        value_template: >-
          {{ 'weekly' in (state_attr('event.antigravity_quota_reset', 'windows') or []) }}
actions:
  - action: notify.notify
    data:
      title: >-
        {%- set et = state_attr('event.antigravity_quota_reset', 'event_type') -%}
        {%- if et == 'bonus_reset' -%}Antigravity Bonus Quota Reset{%- else -%}Antigravity Weekly Quota Reset{%- endif -%}
      message: >-
        {%- set et = state_attr('event.antigravity_quota_reset', 'event_type') -%}
        {%- set groups = state_attr('event.antigravity_quota_reset', 'groups') or [] -%}
        {%- set windows = state_attr('event.antigravity_quota_reset', 'windows') or [] -%}
        {%- set resets = state_attr('event.antigravity_quota_reset', 'resets') or [] -%}
        {%- if resets -%}
        {%- if et == 'bonus_reset' -%}Google bonus/free quota reset detected ({{ groups | join(', ') }} — {{ windows | join(', ') }}).
        {%- else -%}Scheduled weekly quota reset completed ({{ groups | join(', ') }} — {{ windows | join(', ') }}).
        {%- endif -%}
        {{ '\n\nReset details:\n' }}
        {%- for r in resets -%}
        - {{ r.group }} ({{ r.window }}): {{ r.previous_remaining }}% -> {{ r.remaining }}%{{ '\n' }}
        {%- endfor -%}
        {{ '\nCurrent quotas:\n' }}
        - Gemini Weekly: {{ states('sensor.antigravity_gemini_weekly_remaining') }}%
        - Gemini 5h: {{ states('sensor.antigravity_gemini_5h_remaining') }}%
        - Claude/GPT Weekly: {{ states('sensor.antigravity_3p_weekly_remaining') }}%
        - Claude/GPT 5h: {{ states('sensor.antigravity_3p_5h_remaining') }}%
        {%- else -%}
        Manual test (no quota reset recorded yet).
        {%- endif -%}
```

## Documentation & Troubleshooting

See [antigravity_remote/DOCS.md](antigravity_remote/DOCS.md) for detailed configuration options, first-time sign-in, Business pairing links, quota reset automation triggers, conversation maintenance, and troubleshooting steps.

## Supported Architectures

- `aarch64` (e.g., Raspberry Pi 5 / Home Assistant OS 64-bit ARM)
- `amd64` (x86-64 Home Assistant OS / Supervised)

## License

MIT License — see [LICENSE](LICENSE).
