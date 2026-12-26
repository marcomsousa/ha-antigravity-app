# Home Assistant App: Antigravity Remote Control

Always-on Google Antigravity CLI (`agy`) Remote Control daemon for Home Assistant, accessible from [antigravity.google.com](https://antigravity.google.com) or Antigravity Mobile.

## First-Time Sign-In

1. Review the **Configuration** tab. The defaults work out of the box with zero warnings (`mqtt.enabled` defaults to `false`). If you want Home Assistant MQTT status sensors, quota sensors, and reset triggers, toggle **Enable MQTT** on and add your broker `user` and `password` under `mqtt`.
2. Click **Start** on the **Info** tab, and optionally enable **Start on boot**, **Watchdog**, and **Show in sidebar**.
3. Open the **Antigravity** panel in the sidebar (or click **Open Web UI** — administrator access required).
4. In the console menu, enter **`1`** to run `agy login --no-browser`.
5. Open the printed OAuth URL in your browser, sign in with your Google account, and paste the authorization code back into the terminal.
6. As soon as sign-in succeeds, the App syncs `settings.json` and starts Remote Control automatically.
7. Open [https://antigravity.google.com](https://antigravity.google.com) (or Antigravity Mobile) and confirm your instance appears online.

## Business / Team Pairing

If your account is an eligible Business, Gemini Team, or Workspace PAYG account:

1. Open the **Antigravity** panel in the sidebar (or click **Open Web UI**).
2. Enter **`3`** to run `agy remote-control pair --no-qr`.
3. Follow the one-time pairing code and link printed in the terminal.

## Options Reference

Configure the App on the **Configuration** tab. Optional MQTT fields (`ca`, `key`, `cert`, `user`, `password`) appear when you enable **Show unused optional configuration options** in the UI (or switch to **Edit in YAML**).

Example configuration:

```yaml
instance_name: home-assistant
agent_mode: default
tool_permission: request-review
retention_days: 0
usage_poll_interval: 300
log_level: info
mqtt:
  enabled: false
  server: mqtt://core-mosquitto
  base_topic: antigravity
  user: mqtt_user
  password: secret_password
```

### Option: `instance_name` (required)

Default: `home-assistant`

Friendly machine name displayed in Google Antigravity Remote Control. Must be 1–63 characters long, start with a letter or digit, and contain only letters, digits, dots (`.`), underscores (`_`), or hyphens (`-`).

### Option: `agent_mode` (required)

Default: `default`

Default agent execution mode written to `/data/home/.gemini/antigravity-cli/settings.json`:

- `default` — Standard CLI default (stored as `""` in `settings.json`).
- `accept-edits` — Automatically accept file edits.
- `plan` — Start in planning mode.

### Option: `tool_permission` (required)

Default: `request-review`

Default tool approval policy written to `settings.json`:

- `strict`
- `request-review` (recommended safe default)
- `proceed-in-sandbox`
- `always-proceed`

> **Note:** Your active `model` selection and any custom keys in `settings.json` are always preserved across restarts.

### Option: `retention_days` (required)

Default: `0` (allowed range: `0`–`365`)

When greater than `0`, runs `agy conversations clean --older-than <N>d --yes` once every 24 hours to delete aged conversations and compact the summary database. Set to `0` to disable automatic cleanup.

### Option: `usage_poll_interval` (required)

Default: `300` (allowed range: `0`–`86400` seconds)

Interval in seconds between official `agy usage --json` polls published over outbound MQTT. Set to `0` to disable MQTT publishing.

### Option: `log_level` (required)

Default: `info`

Logging verbosity for the controller shown on the App's **Log** tab: `debug`, `info`, `warning`, or `error`.

### Option: `mqtt` (optional)

Outbound-only MQTT broker settings used to publish Home Assistant MQTT Auto-Discovery status sensors, quota sensors, and reset triggers.

#### Option: `mqtt.enabled`

Default: `false`

Master toggle for outbound MQTT publishing. Leave `false` if you do not use MQTT — the App starts cleanly with zero warnings while keeping `server` and `base_topic` pre-filled. Toggle to `true` to publish Auto-Discovery sensors and reset triggers.

#### Option: `mqtt.server`

Default: `mqtt://core-mosquitto`

Broker URL in the format `mqtt://host[:port]` (default port `1883`) or `mqtts://host[:port]` (default port `8883`). Leave empty or keep `mqtt.enabled: false` to disable MQTT.

#### Option: `mqtt.base_topic`

Default: `antigravity`

Base topic prefix for availability, daemon status, and quota payloads. Do not include leading or trailing slashes (`/`), spaces, or MQTT wildcards (`+`, `#`).

#### Option: `mqtt.user` and `mqtt.password`

Optional credentials for authenticated brokers (for example, the Mosquitto broker app). Passwords are masked in the UI and never logged.

#### Option: `mqtt.ca`, `mqtt.cert`, and `mqtt.key`

Optional TLS settings for `mqtts://` brokers:

- `ca` — File path or inline PEM content of the broker CA certificate.
- `cert` — File path to the client TLS certificate (for mutual TLS).
- `key` — File path to the client TLS private key (for mutual TLS).

Example TLS configuration:

```yaml
mqtt:
  enabled: true
  server: mqtts://broker.example.com:8883
  base_topic: antigravity
  ca: /data/home/certs/ca.pem
  user: mqtt_user
  password: secret_password
```

To disable MQTT publishing completely, set `mqtt.enabled: false` (default) or `usage_poll_interval: 0`:

```yaml
mqtt:
  enabled: false
```

### MQTT Auto-Discovery Sensors & Reset Triggers

When `mqtt.enabled` is `true`, `mqtt.server` is configured, `usage_poll_interval` is greater than `0`, and the Home Assistant **MQTT** integration is active, a **Google Antigravity Remote Control** device is automatically discovered with the following entities (shown with default `base_topic: antigravity`):

| Entity ID | Type / Unit | Description |
| --- | --- | --- |
| `binary_sensor.antigravity_remote_control` | `connectivity` | Online/offline status of the `agy remote-control` daemon |
| `sensor.antigravity_gemini_weekly_remaining` | `%` | Gemini models weekly quota remaining |
| `sensor.antigravity_gemini_weekly_reset` | `timestamp` | Next Gemini weekly quota reset time |
| `sensor.antigravity_gemini_5h_remaining` | `%` | Gemini models 5-hour quota remaining |
| `sensor.antigravity_gemini_5h_reset` | `timestamp` | Next Gemini 5-hour quota reset time |
| `sensor.antigravity_3p_weekly_remaining` | `%` | Claude and GPT models weekly quota remaining |
| `sensor.antigravity_3p_weekly_reset` | `timestamp` | Next Claude and GPT weekly quota reset time |
| `sensor.antigravity_3p_5h_remaining` | `%` | Claude and GPT models 5-hour quota remaining |
| `sensor.antigravity_3p_5h_reset` | `timestamp` | Next Claude and GPT 5-hour quota reset time |
| `event.antigravity_quota_reset` | `event` | Fires once when quota resets (`scheduled_reset`, `bonus_reset`), listing all affected buckets in `buckets` and `resets` |

A matching Home Assistant **Device** trigger (`quota_reset`) is also registered under the **Antigravity Remote Control** device.

Reset event types:

- `scheduled_reset` — Triggered when quota restores to `100.0%` (or rolls into a new window) at the scheduled reset date/time. The App automatically runs a prompt re-poll shortly after a bucket's reset timestamp passes.
- `bonus_reset` — Triggered when quota restores to `100.0%` before the scheduled reset time (for example, a free or bonus reset granted by Google).

> **Note:** Home Assistant renders `timestamp` entities in your configured local timezone. Reset timestamps report `unknown` when a bucket is at `100%` remaining and no reset window is active. Event messages are published non-retained so restarts never replay old resets.

Example Home Assistant automation notifying on **weekly resets** or **Google bonus/free resets** (ignoring routine 5-hour resets and explaining what was reset; replace `notify.notify` with your preferred notification service, such as a mobile app or Telegram):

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

## Web UI Console

The interactive console in the **Antigravity** panel provides these actions:

- **`1`** — Sign in (`agy login --no-browser`) and immediately start Remote Control.
- **`2`** — Check login and Remote Control daemon status.
- **`3`** — Generate a Business / Team pairing link (`agy remote-control pair --no-qr`).
- **`4`** — Conversation maintenance:
  - List saved conversations (`agy conversations list`).
  - Clean conversations older than N days (`agy conversations clean --older-than <N>d --yes`).
  - Compact idle conversations (`agy conversations compact --yes`).
- **`5`** — Show current account quota usage (`agy usage`).
- **`6`** — Open an interactive shell inside `/data/workspace`.

## Troubleshooting

- **Logs report "not signed in":** Open the Web UI and run option **`1`** (`agy login --no-browser`). The daemon retries with exponential backoff so it does not spam logs.
- **MQTT sensors not appearing:** Verify the Home Assistant **MQTT** integration is enabled, confirm `mqtt.server`, `mqtt.user`, and `mqtt.password` match your broker, ensure `usage_poll_interval` is greater than `0`, and check the App **Log** tab (temporarily set `log_level: debug` for detailed diagnostics).
- **Corrupt `settings.json`:** If `settings.json` is manually edited with invalid JSON, the controller saves a timestamped backup next to it before recreating a clean file with safe defaults.
- **Clean restarts:** Stopping or restarting the App sends `SIGTERM` to the controller, which stops `agy remote-control` cleanly before exiting.
