"""Minimal pure-stdlib MQTT 3.1.1 outbound-only publisher."""

from __future__ import annotations

import socket
import ssl
import struct
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence

    from ha_antigravity_app.config import MqttConfig

_MAX_REMAINING_LENGTH = 268_435_455

_CONNACK_REASONS: dict[int, str] = {
    1: "unacceptable protocol version",
    2: "identifier rejected",
    3: "server unavailable",
    4: "bad username or password",
    5: "not authorized",
}


class MqttError(OSError):
    """Raised when connecting to or publishing on an MQTT broker fails."""


def encode_remaining_length(length: int) -> bytes:
    """Encode a packet remaining length per MQTT 3.1.1 section 2.2.3."""
    if length < 0 or length > _MAX_REMAINING_LENGTH:
        raise ValueError(f"Invalid MQTT remaining length: {length}.")
    out = bytearray()
    remaining = length
    while True:
        encoded = remaining % 128
        remaining //= 128
        if remaining > 0:
            encoded |= 0x80
        out.append(encoded)
        if remaining == 0:
            break
    return bytes(out)


def encode_utf8(value: str) -> bytes:
    """Encode a length-prefixed UTF-8 string per MQTT 3.1.1 section 1.5.3."""
    raw = value.encode("utf-8")
    if len(raw) > 65535:
        raise ValueError(f"MQTT UTF-8 string exceeds 65535 bytes ({len(raw)}).")
    return struct.pack("!H", len(raw)) + raw


def build_connect_packet(
    *,
    client_id: str,
    user: str = "",
    password: str = "",
    keepalive: int = 30,
) -> bytes:
    """Build an MQTT 3.1.1 CONNECT packet (clean session)."""
    connect_flags = 0x02  # Clean Session
    payload = encode_utf8(client_id)
    if user:
        connect_flags |= 0x80  # Username Flag
        payload += encode_utf8(user)
        if password:
            connect_flags |= 0x40  # Password Flag
            payload += encode_utf8(password)
    variable_header = encode_utf8("MQTT") + struct.pack(
        "!BBH", 4, connect_flags, keepalive
    )
    body = variable_header + payload
    return b"\x10" + encode_remaining_length(len(body)) + body


def build_publish_packet(
    topic: str,
    payload: str | bytes,
    *,
    retain: bool = True,
) -> bytes:
    """Build an MQTT 3.1.1 QoS 0 PUBLISH packet."""
    payload_bytes = payload.encode("utf-8") if isinstance(payload, str) else payload
    body = encode_utf8(topic) + payload_bytes
    header = 0x31 if retain else 0x30
    return bytes([header]) + encode_remaining_length(len(body)) + body


def build_ssl_context(config: MqttConfig) -> ssl.SSLContext:
    """Construct a TLS client context from optional CA/cert/key settings."""
    context = ssl.create_default_context(ssl.Purpose.SERVER_AUTH)
    if config.ca:
        if "-----BEGIN" in config.ca:
            context.load_verify_locations(cadata=config.ca)
        else:
            context.load_verify_locations(cafile=config.ca)
    if config.cert:
        context.load_cert_chain(
            certfile=config.cert,
            keyfile=config.key or None,
        )
    return context


def _recv_exact(sock: socket.socket, count: int) -> bytes:
    chunks = bytearray()
    while len(chunks) < count:
        chunk = sock.recv(count - len(chunks))
        if not chunk:
            raise MqttError("MQTT broker closed connection unexpectedly.")
        chunks.extend(chunk)
    return bytes(chunks)


def publish_messages(
    config: MqttConfig,
    messages: Sequence[tuple[str, str, bool]],
    *,
    client_id: str = "ha-antigravity-app",
    timeout: float = 10.0,
) -> None:
    """Connect, publish QoS 0 messages, and cleanly disconnect."""
    if not messages:
        return
    scheme, host, port = config.endpoint
    try:
        raw_sock = socket.create_connection((host, port), timeout=timeout)
    except OSError as exc:
        raise MqttError(f"MQTT publish failed ({host}:{port}): {exc}") from exc
    sock: socket.socket = raw_sock
    try:
        sock.settimeout(timeout)
        if scheme == "mqtts":
            try:
                sock = build_ssl_context(config).wrap_socket(
                    raw_sock,
                    server_hostname=host,
                )
            except (OSError, ssl.SSLError) as exc:
                raw_sock.close()
                raise MqttError(f"MQTT TLS handshake failed: {exc}") from exc

        connect_pkt = build_connect_packet(
            client_id=client_id,
            user=config.user,
            password=config.password,
        )
        sock.sendall(connect_pkt)

        ack = _recv_exact(sock, 4)
        if ack[0] != 0x20 or ack[1] != 0x02:
            raise MqttError(f"Unexpected MQTT CONNACK header: {ack!r}.")
        return_code = ack[3]
        if return_code != 0:
            reason = _CONNACK_REASONS.get(return_code, f"code {return_code}")
            raise MqttError(f"MQTT connection refused: {reason}.")

        for topic, payload, retain in messages:
            sock.sendall(build_publish_packet(topic, payload, retain=retain))
        sock.sendall(b"\xe0\x00")
    except MqttError:
        raise
    except OSError as exc:
        raise MqttError(f"MQTT publish failed ({host}:{port}): {exc}") from exc
    finally:
        sock.close()
