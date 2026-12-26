"""Tests for pure-stdlib MQTT 3.1.1 publisher (ha_antigravity_app.mqtt)."""

from __future__ import annotations

import socket
import ssl
import struct
import threading
from typing import TYPE_CHECKING

import pytest

from ha_antigravity_app.config import MqttConfig
from ha_antigravity_app.mqtt import (
    MqttError,
    build_connect_packet,
    build_publish_packet,
    build_ssl_context,
    encode_remaining_length,
    encode_utf8,
    publish_messages,
)

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.parametrize(
    ("length", "expected"),
    [
        (0, b"\x00"),
        (127, b"\x7f"),
        (128, b"\x80\x01"),
        (16383, b"\xff\x7f"),
        (16384, b"\x80\x80\x01"),
    ],
)
def test_encode_remaining_length_valid(length: int, expected: bytes) -> None:
    assert encode_remaining_length(length) == expected


@pytest.mark.parametrize("bad_len", [-1, 268_435_456])
def test_encode_remaining_length_out_of_range(bad_len: int) -> None:
    with pytest.raises(ValueError, match="Invalid MQTT remaining length"):
        encode_remaining_length(bad_len)


def test_encode_utf8_too_long() -> None:
    with pytest.raises(ValueError, match="exceeds 65535 bytes"):
        encode_utf8("a" * 65536)


def test_build_connect_packet_flags() -> None:
    anon = build_connect_packet(client_id="cid")
    assert anon[0] == 0x10
    assert b"MQTT" in anon
    assert anon[anon.index(b"MQTT") + 5] == 0x02

    auth = build_connect_packet(client_id="cid", user="u", password="p")
    assert auth[auth.index(b"MQTT") + 5] == 0xC2
    assert b"u" in auth
    assert b"p" in auth


def test_build_publish_packet_retain_flag() -> None:
    retained = build_publish_packet("t/a", "hello", retain=True)
    assert retained[0] == 0x31
    assert retained.endswith(b"t/ahello")

    non_retained = build_publish_packet("t/b", b"bin", retain=False)
    assert non_retained[0] == 0x30
    assert non_retained.endswith(b"t/bbin")


def test_build_ssl_context_handles_pem_and_files(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[str, object]] = []

    class FakeCtx:
        def load_verify_locations(
            self,
            *,
            cafile: str | None = None,
            cadata: str | None = None,
        ) -> None:
            calls.append(("ca", cafile or cadata))

        def load_cert_chain(
            self,
            *,
            certfile: str,
            keyfile: str | None = None,
        ) -> None:
            calls.append(("chain", (certfile, keyfile)))

    monkeypatch.setattr(ssl, "create_default_context", lambda _p: FakeCtx())
    build_ssl_context(
        MqttConfig(
            server="mqtts://broker:8883",
            ca="-----BEGIN CERTIFICATE-----\nabc\n-----END CERTIFICATE-----",
            cert="/tmp/client.crt",
            key="/tmp/client.key",
        )
    )
    assert calls[0][0] == "ca"
    assert "BEGIN CERTIFICATE" in str(calls[0][1])
    assert calls[1] == ("chain", ("/tmp/client.crt", "/tmp/client.key"))

    calls.clear()
    build_ssl_context(MqttConfig(server="mqtts://broker:8883", ca="/tmp/ca.crt"))
    assert calls == [("ca", "/tmp/ca.crt")]


class _MockMqttBroker:
    def __init__(self, connack: bytes = b"\x20\x02\x00\x00") -> None:
        self.connack = connack
        self.received = bytearray()
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.bind(("127.0.0.1", 0))
        self._sock.listen(1)
        self.port: int = self._sock.getsockname()[1]
        self._thread = threading.Thread(target=self._serve, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def _serve(self) -> None:
        try:
            conn, _ = self._sock.accept()
            with conn:
                conn.settimeout(2.0)
                first = conn.recv(4096)
                self.received.extend(first)
                conn.sendall(self.connack)
                while True:
                    chunk = conn.recv(4096)
                    if not chunk:
                        break
                    self.received.extend(chunk)
                    if chunk.endswith(b"\xe0\x00"):
                        break
        except OSError:
            pass
        finally:
            self._sock.close()

    def join(self) -> None:
        self._thread.join(timeout=3.0)


def test_publish_messages_roundtrip_over_loopback() -> None:
    broker = _MockMqttBroker()
    broker.start()
    cfg = MqttConfig(
        server=f"mqtt://127.0.0.1:{broker.port}",
        user="alice",
        password="secret",
    )
    publish_messages(
        cfg,
        [("antigravity/test/topic", '{"ok":true}', True)],
        timeout=3.0,
    )
    broker.join()
    raw = bytes(broker.received)
    assert raw[0] == 0x10
    assert b"alice" in raw
    assert b"secret" in raw
    assert b"antigravity/test/topic" in raw
    assert b'{"ok":true}' in raw
    assert raw.endswith(b"\xe0\x00")


def test_publish_messages_empty_is_noop() -> None:
    publish_messages(MqttConfig(server="mqtt://127.0.0.1:1"), [])


@pytest.mark.parametrize(
    ("connack", "match"),
    [
        (b"\x20\x02\x00\x04", "bad username or password"),
        (b"\x20\x02\x00\x05", "not authorized"),
        (b"\x99\x02\x00\x00", "Unexpected MQTT CONNACK header"),
        (b"\x20\x02", "closed connection unexpectedly"),
    ],
)
def test_publish_messages_connack_errors(connack: bytes, match: str) -> None:
    broker = _MockMqttBroker(connack=connack)
    broker.start()
    cfg = MqttConfig(server=f"mqtt://127.0.0.1:{broker.port}")
    with pytest.raises(MqttError, match=match):
        publish_messages(cfg, [("t", "v", True)], timeout=3.0)
    broker.join()


def test_publish_messages_connect_and_tls_errors(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Unused ephemeral port
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        closed_port = s.getsockname()[1]

    with pytest.raises(MqttError, match="MQTT publish failed"):
        publish_messages(
            MqttConfig(server=f"mqtt://127.0.0.1:{closed_port}"),
            [("t", "v", True)],
            timeout=1.0,
        )

    # TLS handshake failure path
    broker = _MockMqttBroker()
    broker.start()

    class BrokenSsl:
        def wrap_socket(self, sock: socket.socket, server_hostname: str) -> object:
            raise ssl.SSLError("tls boom")

    monkeypatch.setattr(
        "ha_antigravity_app.mqtt.build_ssl_context",
        lambda _cfg: BrokenSsl(),
    )
    with pytest.raises(MqttError, match="MQTT TLS handshake failed"):
        publish_messages(
            MqttConfig(server=f"mqtts://127.0.0.1:{broker.port}"),
            [("t", "v", True)],
            timeout=2.0,
        )
    broker.join()
    assert tmp_path.exists()
    assert struct.calcsize("!H") == 2
