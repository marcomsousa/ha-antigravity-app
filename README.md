# Home Assistant Antigravity Remote Control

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
| `mqtt` | `server: mqtt://core-mosquitto`, `base_topic: antigravity` | Optional outbound-only MQTT settings (`server`, `ca`, `key`, `cert`, `user`, `password`, `base_topic`). Defaults to port `1883` (`mqtt://`) or `8883` (`mqtts://`). |

## Documentation & Troubleshooting

See [antigravity_remote/DOCS.md](antigravity_remote/DOCS.md) for detailed configuration options, first-time sign-in, Business pairing links, quota reset automation triggers, conversation maintenance, and troubleshooting steps.

## Supported Architectures

- `aarch64` (e.g., Raspberry Pi 5 / Home Assistant OS 64-bit ARM)
- `amd64` (x86-64 Home Assistant OS / Supervised)

## License

MIT License — see [LICENSE](LICENSE).
