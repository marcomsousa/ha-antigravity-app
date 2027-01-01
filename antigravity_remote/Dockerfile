# syntax=docker/dockerfile:1

FROM ghcr.io/home-assistant/base-debian:trixie@sha256:f64ce2354b2f73aedf2ee1530034adeb35de738bec88d30693c3c4ce36c7e9a9

ARG TARGETARCH
ARG AGY_VERSION="1.6.7"
ARG AGY_AMD64_URL="https://storage.googleapis.com/antigravity-public/antigravity-cli/1.6.7-6098544143237120/linux-x64/cli_linux_x64.tar.gz"
ARG AGY_AMD64_SHA512="2de21550d8eebf98b21e7c5bbb430dadece3dc66a1ae021cab3feeab2fe42b76fc5729f446f4d7158f645225034b78465dcbdbcda4b7cab20500744de58fba6b"
ARG AGY_ARM64_URL="https://storage.googleapis.com/antigravity-public/antigravity-cli/1.6.7-6098544143237120/linux-arm/cli_linux_arm64.tar.gz"
ARG AGY_ARM64_SHA512="07912ba513449f8804faf28dccf258482a104121f1c661f517f61dba1518533abcccef3451ef7b0463648a7260745ef2f088964a1c2de82d9727aacbab57eddd"
ARG TTYD_VERSION="1.7.7"
ARG TTYD_AMD64_SHA256="8a217c968aba172e0dbf3f34447218dc015bc4d5e59bf51db2f2cd12b7be4f55"
ARG TTYD_ARM64_SHA256="b38acadd89d1d396a0f5649aa52c539edbad07f4bc7348b27b4f4b7219dd4165"

ENV AGY_CLI_DISABLE_AUTO_UPDATE=true \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TERM=xterm-256color \
    SSH_CONNECTION="127.0.0.1 0 127.0.0.1 22"

SHELL ["/bin/bash", "-o", "pipefail", "-c"]

# Apply Debian security updates, install minimal runtime dependencies,
# and remove unused base-image /usr/bin/tempio (Go binary with upstream CVEs)
# hadolint ignore=DL3005
RUN apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get upgrade -y --no-install-recommends \
        -o Dpkg::Options::="--force-confdef" \
        -o Dpkg::Options::="--force-confold" \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
        ca-certificates \
        curl \
        git \
        libssl3t64 \
        nginx-light \
        openssh-client \
        procps \
        python3 \
    && rm -rf /var/lib/apt/lists/* /etc/nginx/sites-enabled/default /usr/bin/tempio

# Install pinned ttyd binary with SHA-256 verification
RUN set -euo pipefail; \
    case "${TARGETARCH}" in \
        amd64) \
            ttyd_arch="x86_64"; \
            ttyd_sha256="${TTYD_AMD64_SHA256}"; \
            ;; \
        arm64) \
            ttyd_arch="aarch64"; \
            ttyd_sha256="${TTYD_ARM64_SHA256}"; \
            ;; \
        *) \
            echo "Unsupported TARGETARCH: ${TARGETARCH}" >&2; \
            exit 1; \
            ;; \
    esac; \
    curl -fsSL -o /tmp/ttyd \
        "https://github.com/tsl0922/ttyd/releases/download/${TTYD_VERSION}/ttyd.${ttyd_arch}"; \
    echo "${ttyd_sha256}  /tmp/ttyd" | sha256sum -c -; \
    install -m 0755 /tmp/ttyd /usr/local/bin/ttyd; \
    rm -f /tmp/ttyd

# Install unmodified official Google Antigravity CLI (agy) with SHA-512 verification
RUN set -euo pipefail; \
    case "${TARGETARCH}" in \
        amd64) \
            agy_url="${AGY_AMD64_URL}"; \
            agy_sha512="${AGY_AMD64_SHA512}"; \
            ;; \
        arm64) \
            agy_url="${AGY_ARM64_URL}"; \
            agy_sha512="${AGY_ARM64_SHA512}"; \
            ;; \
        *) \
            echo "Unsupported TARGETARCH: ${TARGETARCH}" >&2; \
            exit 1; \
            ;; \
    esac; \
    curl -fsSL -o /tmp/agy.tar.gz "${agy_url}"; \
    echo "${agy_sha512}  /tmp/agy.tar.gz" | sha512sum -c -; \
    mkdir -p /tmp/agy-extract; \
    tar -xzf /tmp/agy.tar.gz -C /tmp/agy-extract; \
    install -m 0755 /tmp/agy-extract/antigravity /usr/local/bin/agy; \
    rm -rf /tmp/agy.tar.gz /tmp/agy-extract; \
    /usr/local/bin/agy --version | grep -F "${AGY_VERSION}"

# Create unprivileged runtime user (UID/GID 1000)
RUN groupadd --gid 1000 antigravity \
    && useradd --uid 1000 --gid 1000 --home-dir /data/home --shell /bin/bash --no-create-home antigravity

# Install zero-dependency pure-stdlib controller package
COPY src/ha_antigravity_app /usr/lib/python3/dist-packages/ha_antigravity_app

# Install s6-overlay services, nginx Ingress proxy config, and entrypoint wrappers
COPY antigravity_remote/rootfs /
RUN chmod 0755 \
        /usr/local/bin/ha-agy-init \
        /usr/local/bin/ha-agy-daemon \
        /usr/local/bin/ha-agy-console \
        /etc/s6-overlay/s6-rc.d/agy-remote/run \
        /etc/s6-overlay/s6-rc.d/agy-remote/finish \
        /etc/s6-overlay/s6-rc.d/ttyd/run \
        /etc/s6-overlay/s6-rc.d/ttyd/finish \
        /etc/s6-overlay/s6-rc.d/ingress-proxy/run \
        /etc/s6-overlay/s6-rc.d/ingress-proxy/finish

HEALTHCHECK --interval=30s --timeout=10s --start-period=15s --retries=3 \
    CMD ["curl", "-fsS", "http://127.0.0.1:8099/"]

LABEL org.opencontainers.image.title="Antigravity Remote Control" \
      org.opencontainers.image.description="Isolated Home Assistant App running the unmodified official Google Antigravity CLI (agy) in Remote Control mode." \
      org.opencontainers.image.source="https://github.com/marcomsousa/ha-antigravity-app" \
      org.opencontainers.image.licenses="MIT" \
      org.opencontainers.image.version="0.4.2" \
      io.hass.version="0.4.2" \
      io.hass.type="addon" \
      io.hass.arch="aarch64|amd64"
