# Antigravity Remote Control Documentation

This Home Assistant App runs the **unmodified official Google Antigravity CLI (`agy`)** as an always-on **Remote Control** daemon inside an isolated container.

## Installation

1. Add the repository `https://github.com/marcomsousa/ha-antigravity-app` to the Home Assistant App Store.
2. Install **Antigravity Remote Control**.
3. Review the options (the defaults are safe and ready to use).
4. Start the App.

## First-Time Sign-In

1. Open the **Antigravity** panel in the Home Assistant sidebar (administrator access required).
2. In the Ingress console menu, enter **`1`** to run `agy login --no-browser`.
3. Open the printed OAuth URL in your browser, sign in with your Google account, and paste the authorization code back into the terminal.
4. As soon as sign-in succeeds, the console syncs `settings.json` and starts `agy remote-control start --name <instance_name>` immediately (the supervised daemon also monitors and restarts it automatically).
5. Open [https://antigravity.google.com](https://antigravity.google.com) (or Antigravity Mobile) and confirm your instance appears online.

## Business / Team Pairing

If your account is an eligible Business, Gemini Team, or Workspace PAYG account:

1. Open the **Antigravity** Ingress panel.
2. Enter **`3`** to run `agy remote-control pair --no-qr`.
3. Follow the one-time pairing code and link printed in the terminal.

## Options Reference

### `instance_name` (default: `home-assistant`)

Machine name shown in Antigravity Remote Control. Must start with a letter or digit and contain only letters, digits, dots, underscores, or hyphens (1–63 characters).

### `agent_mode` (default: `default`)

Default agent execution mode synchronized to `/data/home/.gemini/antigravity-cli/settings.json`:

- `default` — Standard CLI default (stored as `""` in `settings.json`).
- `accept-edits` — Automatically accept file edits.
- `plan` — Start in planning mode.

### `tool_permission` (default: `request-review`)

Default tool approval policy synchronized to `settings.json`:

- `strict`
- `request-review` (recommended safe default)
- `proceed-in-sandbox`
- `always-proceed`

> **Note:** Your active `model` selection and any additional keys you configure in `settings.json` are always preserved across restarts.

### `retention_days` (default: `0`)

When greater than `0` (up to `365`), the daemon runs `agy conversations clean --older-than <N>d --yes` once every 24 hours to remove aged conversations and compact the summary database. Set to `0` to disable automatic cleanup.

### `usage_poll_interval` (default: `300`)

Interval in seconds between official `agy usage --json` checks published over outbound MQTT Auto-Discovery. Set to `0` to disable MQTT publishing.

### `mqtt` (outbound-only Auto-Discovery)

Uses the standard MQTT configuration structure (no Home Assistant API permissions required):

- `server` (default: `mqtt://core-mosquitto`) — `mqtt://host[:port]` (default port `1883`) or `mqtts://host[:port]` (default port `8883`). Leave empty to disable MQTT.
- `ca` — Optional path or inline PEM content of the broker CA certificate.
- `key` — Optional path to the TLS client private key file.
- `cert` — Optional path to the TLS client certificate file.
- `user` — Optional MQTT username.
- `password` — Optional MQTT password (never logged and never passed into `agy`).
- `base_topic` (default: `antigravity`) — Base topic prefix for availability, daemon status, and quota state payloads.

When connected to Home Assistant's MQTT broker, a **Google Antigravity Remote Control** device is automatically discovered with:

- `binary_sensor.antigravity_remote_control` (`connectivity`)
- Per-model-group quota sensors (`sensor.antigravity_<bucket>_remaining` in `%` and `sensor.antigravity_<bucket>_reset` as `timestamp`, which Home Assistant automatically displays in your local timezone).

### `log_level` (default: `info`)

Log verbosity for the controller daemon (`debug`, `info`, `warning`, or `error`).

## Conversation Maintenance

From the **Antigravity** Ingress panel, select option **`4`** to:

- **List** saved conversations and disk usage (`agy conversations list`).
- **Clean** conversations older than a chosen number of days (`agy conversations clean --older-than <N>d --yes`).
- **Compact** idle saved conversations (`agy conversations compact --yes`).

To check your official account quota usage directly from the console, choose option **`5`** (`agy usage`).

## Security & Isolation

- Runs as the unprivileged `antigravity` user (UID/GID `1000`). Only the brief startup `oneshot` initializes directory ownership and permissions (`0700` on `.gemini` and `.ssh`, `0600` on `settings.json`).
- Uses `homeassistant_api: false`, `hassio_api: false`, and zero `map:` mounts. No Home Assistant files, APIs, tokens, or MCP servers are injected.
- Exposes zero host ports. The `ttyd` console binds strictly to loopback (`127.0.0.1:7681`) behind a non-root `nginx` Ingress gateway on port `8099` restricted to Home Assistant Supervisor (`172.30.32.2`) and local healthchecks (`127.0.0.1`).
- Configured with a native Docker `HEALTHCHECK` against `http://127.0.0.1:8099/` and `backup_exclude` rules so logs, caches, and conversation histories do not bloat Home Assistant backups.
- Keeps `AGY_CLI_DISABLE_AUTO_UPDATE=true` so binary upgrades happen reproducibly via SHA-512-verified container image releases.

## Troubleshooting

- **Daemon logs "not signed in":** Open the Ingress panel and run option **`1`** (`agy login --no-browser`). The daemon checks auth status with bounded exponential backoff so it does not spam logs.
- **Check daemon status:** Open the Ingress panel and choose option **`2`**, or check the App **Log** tab in Home Assistant.
- **Corrupt `settings.json`:** If `settings.json` contains invalid JSON, the controller saves a timestamped backup alongside it before recreating a clean file with safe defaults.
- **Restarting cleanly:** Stopping the App sends `SIGTERM` to the controller, which calls `agy remote-control stop` before exiting.
