"""Tests for Minecraft idle auto-wake protocol codec, QTcpServer proxy, settings, and lifecycle."""

import json
from pathlib import Path
import struct

from PySide6.QtCore import QCoreApplication, QEventLoop, QTimer
from PySide6.QtNetwork import QTcpSocket
from PySide6.QtWidgets import QApplication, QMessageBox
import pytest

from leoworld_control_center.core.auto_wake import (
    DENIED_DISCONNECT_REASON,
    MAX_CONNECTION_BUFFER_BYTES,
    SLEEPING_MOTD,
    WAKING_DISCONNECT_REASON,
    AutoWakeProxyService,
    build_login_disconnect_packet,
    build_status_response_packet,
    decode_mc_string,
    decode_varint,
    encode_mc_string,
    encode_varint,
    frame_packet,
    is_player_allowed_to_wake,
    parse_handshake_packet,
    parse_login_start_username,
)
from leoworld_control_center.core.settings import SettingsManager
from leoworld_control_center.models.session import AutoWakeStatus
from leoworld_control_center.models.settings import AppSettings
from leoworld_control_center.ui.main_window import MainWindow
from leoworld_control_center.ui.pages.overview_page import OverviewPage
from leoworld_control_center.ui.pages.settings_page import SettingsPage


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _make_handshake(protocol: int, addr: str, port: int, next_state: int) -> bytes:
    payload = (
        encode_varint(protocol)
        + encode_mc_string(addr)
        + struct.pack(">H", port)
        + encode_varint(next_state)
    )
    return frame_packet(0x00, payload)


def _make_login_start(username: str) -> bytes:
    # Include trailing optional UUID bytes (16 bytes) like MC 1.19.1+ clients.
    payload = encode_mc_string(username) + (b"\x00" * 16)
    return frame_packet(0x00, payload)


def _decode_first_packet(raw: bytes) -> tuple[int, bytes, bytes]:
    length, pos = decode_varint(raw, 0)
    body = raw[pos : pos + length]
    rest = raw[pos + length :]
    packet_id, id_end = decode_varint(body, 0)
    return packet_id, body[id_end:], rest


def _tcp_exchange(port: int, payload: bytes, *, expect_disconnect: bool = False, wait_ms: int = 800) -> bytes:
    sock = QTcpSocket()
    received = bytearray()
    loop = QEventLoop()

    def _finish() -> None:
        if loop.isRunning():
            loop.quit()

    def _on_connected() -> None:
        sock.write(payload)
        sock.flush()

    def _on_ready_read() -> None:
        received.extend(bytes(sock.readAll()))
        if not expect_disconnect:
            _finish()

    sock.connected.connect(_on_connected)
    sock.readyRead.connect(_on_ready_read)
    if expect_disconnect:
        sock.disconnected.connect(_finish)
    sock.errorOccurred.connect(lambda _err: _finish())

    sock.connectToHost("127.0.0.1", port)
    QTimer.singleShot(wait_ms, _finish)
    loop.exec()
    if sock.bytesAvailable() > 0:
        received.extend(bytes(sock.readAll()))
    sock.abort()
    QCoreApplication.processEvents()
    return bytes(received)


def test_varint_string_and_packet_codec_round_trips():
    for val in (0, 1, 127, 128, 25565, 2147483647, -1, -2147483648):
        encoded = encode_varint(val)
        decoded, end = decode_varint(encoded, 0)
        assert decoded == val
        assert end == len(encoded)

    text = "Zephyr — hello ✓"
    enc_s = encode_mc_string(text)
    dec_s, s_end = decode_mc_string(enc_s, 0)
    assert dec_s == text
    assert s_end == len(enc_s)

    hs_frame = _make_handshake(767, "127.0.0.1", 25565, 1)
    pid, hs_payload, rest = _decode_first_packet(hs_frame)
    assert pid == 0x00
    assert rest == b""
    assert parse_handshake_packet(hs_payload) == (767, "127.0.0.1", 25565, 1)

    login_frame = _make_login_start("FriendOne")
    pid, login_payload, _ = _decode_first_packet(login_frame)
    assert pid == 0x00
    assert parse_login_start_username(login_payload) == "FriendOne"

    status_pkt = build_status_response_packet(767, SLEEPING_MOTD, max_players=8)
    s_pid, s_payload, _ = _decode_first_packet(status_pkt)
    assert s_pid == 0x00
    s_json, _ = decode_mc_string(s_payload, 0, max_length=2048)
    parsed = json.loads(s_json)
    assert parsed["description"]["text"] == SLEEPING_MOTD
    assert parsed["players"]["max"] == 8

    disc_pkt = build_login_disconnect_packet(WAKING_DISCONNECT_REASON)
    d_pid, d_payload, _ = _decode_first_packet(disc_pkt)
    assert d_pid == 0x00
    d_json, _ = decode_mc_string(d_payload, 0, max_length=512)
    assert json.loads(d_json)["text"] == WAKING_DISCONNECT_REASON


def test_codec_rejects_malformed_packets():
    with pytest.raises(ValueError):
        decode_varint(b"")
    with pytest.raises(ValueError):
        decode_varint(b"\x80\x80\x80\x80\x80\x01")
    with pytest.raises(ValueError):
        decode_mc_string(encode_varint(10) + b"abc")
    with pytest.raises(ValueError):
        decode_mc_string(encode_varint(2) + b"\xff\xfe")
    with pytest.raises(ValueError):
        parse_handshake_packet(encode_varint(767) + encode_mc_string("localhost"))
    with pytest.raises(ValueError):
        parse_handshake_packet(
            encode_varint(767)
            + encode_mc_string("localhost")
            + struct.pack(">H", 25565)
            + encode_varint(1)
            + b"\x00"
        )
    with pytest.raises(ValueError):
        parse_login_start_username(encode_mc_string("   "))


def test_is_player_allowed_to_wake_and_symlink_safety(tmp_path: Path):
    srv = tmp_path / "server"
    srv.mkdir()
    assert is_player_allowed_to_wake(srv, "Alice", whitelist_only=False) is True
    assert is_player_allowed_to_wake(srv, "  ", whitelist_only=False) is False

    # Missing whitelist.json -> denied
    assert is_player_allowed_to_wake(srv, "Alice", whitelist_only=True) is False

    wl = srv / "whitelist.json"
    wl.write_text(json.dumps([{"uuid": "fake-uuid", "name": "Alice"}]), encoding="utf-8")
    assert is_player_allowed_to_wake(srv, "alice", whitelist_only=True) is True
    assert is_player_allowed_to_wake(srv, "Bob", whitelist_only=True) is False

    # Symlinked whitelist.json must be refused
    outside = tmp_path / "outside_wl.json"
    outside.write_text(json.dumps([{"uuid": "x", "name": "Mallory"}]), encoding="utf-8")
    wl.unlink()
    wl.symlink_to(outside)
    assert is_player_allowed_to_wake(srv, "Mallory", whitelist_only=True) is False


def test_auto_wake_proxy_status_denied_allowed_and_garbage(qapp, tmp_path: Path):
    srv = tmp_path / "server"
    srv.mkdir()
    (srv / "whitelist.json").write_text(
        json.dumps([{"uuid": "fake-uuid", "name": "FriendOne"}]),
        encoding="utf-8",
    )

    proxy = AutoWakeProxyService(
        server_dir=srv,
        whitelist_only=True,
        cooldown_seconds=30,
        max_players=8,
    )
    woken: list[str] = []
    proxy.wake_requested.connect(woken.append)

    try:
        assert proxy.start_listening(0) is True
        port = proxy.listening_port
        assert port is not None and port > 0

        # 1. Status ping returns sleeping MOTD and echoes ping, keeps proxy listening.
        status_req = _make_handshake(767, "127.0.0.1", port, 1) + frame_packet(0x00)
        raw_status = _tcp_exchange(port, status_req, expect_disconnect=False)
        pid, payload, _ = _decode_first_packet(raw_status)
        assert pid == 0x00
        status_json, _ = decode_mc_string(payload, 0, max_length=2048)
        assert SLEEPING_MOTD in json.loads(status_json)["description"]["text"]
        assert proxy.is_listening is True

        ping_val = struct.pack(">q", 123456789)
        ping_req = _make_handshake(767, "127.0.0.1", port, 1) + frame_packet(0x01, ping_val)
        raw_pong = _tcp_exchange(port, ping_req, expect_disconnect=True)
        pong_pid, pong_payload, _ = _decode_first_packet(raw_pong)
        assert pong_pid == 0x01
        assert pong_payload == ping_val
        assert proxy.is_listening is True

        # 2. Oversized garbage input disconnects cleanly without crashing.
        garbage = b"\xff" * (MAX_CONNECTION_BUFFER_BYTES + 128)
        _tcp_exchange(port, garbage, expect_disconnect=True)
        assert proxy.is_listening is True
        assert woken == []

        # 3. Non-whitelisted Login Start returns denied disconnect and does not wake.
        denied_req = _make_handshake(767, "127.0.0.1", port, 2) + _make_login_start("Stranger")
        raw_denied = _tcp_exchange(port, denied_req, expect_disconnect=True)
        d_pid, d_payload, _ = _decode_first_packet(raw_denied)
        assert d_pid == 0x00
        d_json, _ = decode_mc_string(d_payload, 0, max_length=512)
        assert DENIED_DISCONNECT_REASON == json.loads(d_json)["text"]
        assert woken == []
        assert proxy.is_listening is True

        # 4. Whitelisted Login Start sends waking message, releases port immediately, emits wake_requested.
        port_was_closed_on_signal: list[bool] = []
        proxy.wake_requested.connect(
            lambda _u: port_was_closed_on_signal.append(not proxy.is_listening)
        )
        allow_req = _make_handshake(767, "127.0.0.1", port, 2) + _make_login_start("friendone")
        raw_allow = _tcp_exchange(port, allow_req, expect_disconnect=True)
        a_pid, a_payload, _ = _decode_first_packet(raw_allow)
        assert a_pid == 0x00
        a_json, _ = decode_mc_string(a_payload, 0, max_length=512)
        assert WAKING_DISCONNECT_REASON == json.loads(a_json)["text"]
        assert woken == ["friendone"]
        assert port_was_closed_on_signal == [True]
        assert proxy.is_listening is False
    finally:
        proxy.cleanup()


def test_app_settings_auto_wake_defaults_and_clamping():
    defaults = AppSettings.from_mapping({})
    assert defaults.auto_wake_enabled is False
    assert defaults.auto_wake_whitelist_only is True
    assert defaults.auto_wake_cooldown_seconds == 30

    low = AppSettings.from_mapping({"auto_wake_cooldown_seconds": 1})
    assert low.auto_wake_cooldown_seconds == 10
    high = AppSettings.from_mapping({"auto_wake_cooldown_seconds": 9999})
    assert high.auto_wake_cooldown_seconds == 300
    bad = AppSettings.from_mapping(
        {
            "auto_wake_enabled": "yes",
            "auto_wake_whitelist_only": 0,
            "auto_wake_cooldown_seconds": True,
        }
    )
    assert bad.auto_wake_enabled is False
    assert bad.auto_wake_whitelist_only is True
    assert bad.auto_wake_cooldown_seconds == 30

    roundtrip = AppSettings.from_mapping(
        AppSettings(
            auto_wake_enabled=True,
            auto_wake_whitelist_only=False,
            auto_wake_cooldown_seconds=120,
        ).to_dict()
    )
    assert roundtrip.auto_wake_enabled is True
    assert roundtrip.auto_wake_whitelist_only is False
    assert roundtrip.auto_wake_cooldown_seconds == 120


def test_settings_overview_ui_and_mainwindow_port_release(qapp, tmp_path: Path, monkeypatch):
    settings_page = SettingsPage()
    settings_page.set_advanced_mode(False)
    assert settings_page.auto_wake_check.isHidden() is False
    assert settings_page.auto_wake_whitelist_check.isHidden() is True
    assert settings_page.auto_wake_cooldown_spin.isHidden() is True

    settings_page.set_advanced_mode(True)
    assert settings_page.auto_wake_whitelist_check.isHidden() is False
    assert settings_page.auto_wake_cooldown_spin.isHidden() is False

    overview = OverviewPage()
    overview.set_auto_wake_status(AutoWakeStatus(enabled=False, listening=False))
    assert "Off" in overview.auto_wake_badge.text()
    overview.set_auto_wake_status(
        AutoWakeStatus(enabled=True, listening=True, port=25565)
    )
    assert "Ready" in overview.auto_wake_badge.text()

    settings_mgr = SettingsManager(config_path=tmp_path / "settings.json")
    win = MainWindow(
        settings_manager=settings_mgr,
        auto_start=False,
        server_dir=tmp_path / "server",
    )
    try:
        assert win.auto_wake_service.start_listening(0) is True
        assert win.auto_wake_service.is_listening is True

        # Confirm manual start unconditionally releases the auto-wake port BEFORE launching server.
        was_listening_during_start: list[bool] = []
        monkeypatch.setattr(
            QMessageBox, "question", lambda *_a, **_k: QMessageBox.StandardButton.Yes
        )
        runner = (
            win.managed_runner
            if win._active_profile.is_process_managed
            else win.systemd
        )
        monkeypatch.setattr(
            runner,
            "control_server",
            lambda _action: (was_listening_during_start.append(win.auto_wake_service.is_listening) or True),
        )
        win.control("start")
        assert was_listening_during_start == [False]
        assert win.auto_wake_service.is_listening is False
    finally:
        win.auto_wake_service.cleanup()
        win.close()
