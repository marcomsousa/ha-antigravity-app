# Changelog

## 0.1.0

- Initial clean-room release of **Antigravity Remote Control** for Home Assistant (`aarch64` and `amd64`).
- Runs unmodified official Google Antigravity CLI (`agy` `1.6.4`, SHA-512 verified) in Remote Control mode under `s6-overlay` v3.
- Non-root runtime isolation (`antigravity` UID/GID `1000`), zero Home Assistant API/volume mounts, zero exposed host ports, and `panel_admin: true`.
- Supervisor-only non-root `nginx` Ingress gateway on port `8099` (`allow 172.30.32.2; deny all;`) fronting loopback `ttyd` `1.7.7` (SHA-256 verified) on `127.0.0.1:7681`, with Docker `HEALTHCHECK`, Supervisor `watchdog`, and `backup_exclude`.
- Pure-stdlib Python lifecycle controller (`ha-agy-init`, `ha-agy-daemon`, `ha-agy-console`) with atomic `settings.json` updates preserving user `model` and custom keys, accurate `agy remote-control status` output parsing, status banner, immediate post-login Remote Control startup, and `agy usage` quota display.
- Optional daily conversation retention cleanup and interactive Ingress maintenance menu.
- Hardened base image with security upgrades and unused `/usr/bin/tempio` removed.
