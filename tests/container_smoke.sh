#!/usr/bin/env bash
set -euo pipefail

IMAGE="${1:-ha-antigravity-app:dev}"
TMP_DATA="$(mktemp -d)"
CONTAINER_NAME="ha-agy-smoke-$$"

cleanup() {
    docker rm -f "${CONTAINER_NAME}" >/dev/null 2>&1 || true
    if [[ -d "${TMP_DATA}" ]]; then
        rm -rf "${TMP_DATA}" 2>/dev/null || {
            docker run --rm -v "${TMP_DATA}:/cleanup" --entrypoint /bin/sh "${IMAGE}" \
                -c 'rm -rf /cleanup/home /cleanup/workspace /cleanup/options.json' >/dev/null 2>&1 || true
            rm -rf "${TMP_DATA}"
        }
    fi
}
trap cleanup EXIT

cat >"${TMP_DATA}/options.json" <<'EOF'
{
  "instance_name": "smoke-test-instance",
  "agent_mode": "default",
  "tool_permission": "request-review",
  "retention_days": 0,
  "usage_poll_interval": 0,
  "log_level": "info",
  "mqtt": {
    "server": "mqtt://core-mosquitto",
    "base_topic": "antigravity"
  }
}
EOF

# Mirror Home Assistant Supervisor: /data is traversable (0755) while
# /data/options.json is owned by root:root (0600)
chmod 0755 "${TMP_DATA}"
docker run --rm -v "${TMP_DATA}:/setup" --entrypoint /bin/sh "${IMAGE}" \
    -c 'chown 0:0 /setup/options.json && chmod 0600 /setup/options.json'

echo "Checking agy version in ${IMAGE}..."
agy_version="$(docker run --rm --entrypoint /usr/local/bin/agy "${IMAGE}" --version)"
echo "agy version: ${agy_version}"
[[ "${agy_version}" =~ ^[0-9]+\.[0-9]+\.[0-9]+ ]] || {
    echo "ERROR: Unexpected agy version output: ${agy_version}" >&2
    exit 1
}

echo "Starting container ${CONTAINER_NAME}..."
docker run -d \
    --name "${CONTAINER_NAME}" \
    -v "${TMP_DATA}:/data" \
    "${IMAGE}" >/dev/null

echo "Waiting for s6-overlay services (daemon, ttyd, ingress-proxy) to initialize..."
ready=0
for _ in $(seq 1 30); do
    if docker exec "${CONTAINER_NAME}" bash -c '
        curl -fsS http://127.0.0.1:8099/ >/dev/null 2>&1 \
        && python3 -c "
import pathlib, sys
tcp = pathlib.Path(\"/proc/net/tcp\").read_text(encoding=\"utf-8\")
ok = pathlib.Path(\"/data/home/.gemini/antigravity-cli/settings.json\").exists()
listening = any(
    parts[1] == \"0100007F:1E01\" and parts[3] == \"0A\"
    for line in tcp.splitlines()[1:]
    if len(parts := line.split()) >= 4
)
sys.exit(0 if (ok and listening) else 1)
"
    ' >/dev/null 2>&1; then
        ready=1
        break
    fi
    sleep 1
done

if [[ "${ready}" -ne 1 ]]; then
    echo "ERROR: Container did not become ready in time." >&2
    docker logs "${CONTAINER_NAME}" >&2 || true
    exit 1
fi

echo "Verifying permissions, ownership, settings.json, UIDs, proxy, tempio removal, and isolation..."
docker exec "${CONTAINER_NAME}" python3 - <<'EOF'
import json
import pathlib
import stat

def assert_mode_owner(path: pathlib.Path, expected_mode: int) -> None:
    st = path.stat()
    actual_mode = stat.S_IMODE(st.st_mode)
    assert actual_mode == expected_mode, f"{path}: mode {oct(actual_mode)} != {oct(expected_mode)}"
    assert (st.st_uid, st.st_gid) == (1000, 1000), f"{path}: owner {(st.st_uid, st.st_gid)} != (1000, 1000)"

assert not pathlib.Path("/usr/bin/tempio").exists(), "Unused /usr/bin/tempio should be removed"

assert_mode_owner(pathlib.Path("/data/home"), 0o755)
assert_mode_owner(pathlib.Path("/data/home/.gemini"), 0o700)
assert_mode_owner(pathlib.Path("/data/home/.gemini/antigravity-cli"), 0o700)
assert_mode_owner(pathlib.Path("/data/home/.ssh"), 0o700)
assert_mode_owner(pathlib.Path("/data/workspace"), 0o755)

settings_path = pathlib.Path("/data/home/.gemini/antigravity-cli/settings.json")
assert_mode_owner(settings_path, 0o600)
settings = json.loads(settings_path.read_text(encoding="utf-8"))
assert settings == {
    "agentMode": "",
    "cliRemoteControlHostname": "smoke-test-instance",
    "toolPermission": "request-review",
}, f"Unexpected settings.json: {settings}"

runtime_opts_path = pathlib.Path("/data/home/.gemini/antigravity-cli/app-options.json")
assert_mode_owner(runtime_opts_path, 0o600)
runtime_opts = json.loads(runtime_opts_path.read_text(encoding="utf-8"))
assert runtime_opts == {
    "agent_mode": "default",
    "instance_name": "smoke-test-instance",
    "log_level": "info",
    "mqtt": {
        "base_topic": "antigravity",
        "ca": "",
        "cert": "",
        "key": "",
        "password": "",
        "server": "mqtt://core-mosquitto",
        "user": "",
    },
    "retention_days": 0,
    "tool_permission": "request-review",
    "usage_poll_interval": 0,
}, f"Unexpected app-options.json: {runtime_opts}"

# Verify ha-agy-daemon, ttyd, and nginx all run as UID 1000
daemon_uids = []
ttyd_uids = []
nginx_uids = []
for proc in pathlib.Path("/proc").iterdir():
    if not proc.name.isdigit():
        continue
    try:
        cmdline = (proc / "cmdline").read_bytes().replace(b"\x00", b" ").decode("utf-8", errors="ignore")
        status_text = (proc / "status").read_text(encoding="utf-8")
        environ = (proc / "environ").read_bytes().decode("utf-8", errors="ignore")
    except OSError:
        continue
    uid_line = next((line for line in status_text.splitlines() if line.startswith("Uid:")), "")
    real_uid = int(uid_line.split()[1]) if uid_line else -1
    if "ha-agy-daemon" in cmdline:
        daemon_uids.append(real_uid)
        assert "AGY_CLI_DISABLE_AUTO_UPDATE=true" in environ, "Missing AGY_CLI_DISABLE_AUTO_UPDATE=true in daemon env"
    if "/usr/local/bin/ttyd" in cmdline:
        ttyd_uids.append(real_uid)
        assert "AGY_CLI_DISABLE_AUTO_UPDATE=true" in environ, "Missing AGY_CLI_DISABLE_AUTO_UPDATE=true in ttyd env"
    if "/usr/sbin/nginx" in cmdline or "nginx:" in cmdline:
        nginx_uids.append(real_uid)

assert daemon_uids and all(uid == 1000 for uid in daemon_uids), f"Unexpected ha-agy-daemon UIDs: {daemon_uids}"
assert ttyd_uids and all(uid == 1000 for uid in ttyd_uids), f"Unexpected ttyd UIDs: {ttyd_uids}"
assert nginx_uids and all(uid == 1000 for uid in nginx_uids), f"Unexpected nginx UIDs: {nginx_uids}"

# Verify ttyd listens strictly on 127.0.0.1:7681 (port 0x1E01)
tcp_lines = pathlib.Path("/proc/net/tcp").read_text(encoding="utf-8").splitlines()[1:]
ttyd_listeners = [
    parts[1]
    for line in tcp_lines
    if len(parts := line.split()) >= 4 and parts[3] == "0A" and parts[1].endswith(":1E01")
]
assert ttyd_listeners == ["0100007F:1E01"], f"Expected loopback-only ttyd listener, got: {ttyd_listeners}"

tcp6_path = pathlib.Path("/proc/net/tcp6")
if tcp6_path.exists():
    tcp6_lines = tcp6_path.read_text(encoding="utf-8").splitlines()[1:]
    v6_ttyd_listeners = [
        parts[1]
        for line in tcp6_lines
        if len(parts := line.split()) >= 4 and parts[3] == "0A" and parts[1].endswith(":1E01")
    ]
    assert v6_ttyd_listeners == [], f"Unexpected IPv6 listeners on 7681: {v6_ttyd_listeners}"

# Verify no Home Assistant mounts exist
for forbidden_mount in ("/config", "/homeassistant", "/media", "/share", "/backup", "/ssl"):
    assert not pathlib.Path(forbidden_mount).exists(), f"Forbidden mount exists: {forbidden_mount}"

print("All container smoke checks passed.")
EOF

echo "Checking daemon logs for unsigned notice and zero permission errors..."
container_logs=""
for _ in $(seq 1 10); do
    container_logs="$(docker logs "${CONTAINER_NAME}" 2>&1)"
    if grep -q "not signed in" <<<"${container_logs}"; then
        break
    fi
    sleep 1
done
if grep -q "Permission denied" <<<"${container_logs}"; then
    echo "ERROR: Found Permission denied in container logs!" >&2
    echo "${container_logs}" >&2
    exit 1
fi
if grep -q "agy-remote exited" <<<"${container_logs}"; then
    echo "ERROR: agy-remote exited unexpectedly!" >&2
    echo "${container_logs}" >&2
    exit 1
fi
if ! grep -q "not signed in" <<<"${container_logs}"; then
    echo "ERROR: Expected unsigned notice in container logs!" >&2
    echo "${container_logs}" >&2
    exit 1
fi

echo "Testing graceful stop..."
docker stop --time 15 "${CONTAINER_NAME}" >/dev/null
echo "Smoke test completed successfully."
