"""Lightweight localhost-only Minecraft Java idle auto-wake proxy (lazymc pattern)."""

from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import stat
import struct
import time

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtNetwork import QHostAddress, QTcpServer, QTcpSocket

from leoworld_control_center.core.players import (
    FORBIDDEN_AUTH_FILENAMES,
    MAX_JSON_FILE_BYTES,
)
from leoworld_control_center.models.session import AutoWakeStatus
from leoworld_control_center.models.settings import (
    DEFAULT_AUTO_WAKE_COOLDOWN_SECONDS,
    MAX_AUTO_WAKE_COOLDOWN_SECONDS,
    MIN_AUTO_WAKE_COOLDOWN_SECONDS,
)

MAX_CONNECTION_BUFFER_BYTES = 4096
MAX_CONCURRENT_CONNECTIONS = 16
CONNECTION_IDLE_TIMEOUT_MS = 3000
MAX_PLAYER_NAME_CHARS = 64
MAX_VARINT_BYTES = 5

SLEEPING_MOTD = "Zephyr: Server sleeping — join to wake!"
DENIED_DISCONNECT_REASON = "Server is sleeping. Only whitelisted friends can wake it."
WAKING_DISCONNECT_REASON = "Zephyr is waking the server! Reconnect in ~15 seconds."
COOLDOWN_DISCONNECT_REASON = "Server is already waking up. Please try again in a moment."


def encode_varint(value: int) -> bytes:
    """Encode a signed 32-bit integer as a Minecraft protocol VarInt."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("VarInt value must be an int.")
    if value < -(1 << 31) or value >= (1 << 31):
        raise ValueError("VarInt value out of 32-bit signed range.")

    unsigned = value & 0xFFFFFFFF
    out = bytearray()
    while True:
        byte = unsigned & 0x7F
        unsigned >>= 7
        if unsigned:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            break
    return bytes(out)


def decode_varint(data: bytes | bytearray, offset: int = 0) -> tuple[int, int]:
    """Decode a Minecraft protocol VarInt starting at `offset`.

    Returns (signed_32bit_value, next_offset). Raises ValueError if truncated or invalid.
    """
    if offset < 0 or offset >= len(data):
        raise ValueError("Truncated VarInt.")

    value = 0
    shift = 0
    pos = offset
    for _ in range(MAX_VARINT_BYTES):
        if pos >= len(data):
            raise ValueError("Truncated VarInt.")
        byte = data[pos]
        pos += 1
        value |= (byte & 0x7F) << shift
        if not (byte & 0x80):
            if value >= (1 << 31):
                value -= 1 << 32
            return value, pos
        shift += 7

    raise ValueError("VarInt is too large (exceeds 5 bytes).")


def encode_mc_string(text: str) -> bytes:
    """Encode a UTF-8 string prefixed by its byte length as a VarInt."""
    if not isinstance(text, str):
        raise ValueError("Minecraft string must be str.")
    raw = text.encode("utf-8")
    return encode_varint(len(raw)) + raw


def decode_mc_string(
    data: bytes | bytearray,
    offset: int = 0,
    *,
    max_length: int = 255,
) -> tuple[str, int]:
    """Decode a VarInt-prefixed UTF-8 Minecraft protocol string."""
    byte_len, pos = decode_varint(data, offset)
    if byte_len < 0 or byte_len > max_length * 4:
        raise ValueError("String byte length out of bounds.")
    end = pos + byte_len
    if end > len(data):
        raise ValueError("Truncated Minecraft string.")
    try:
        text = bytes(data[pos:end]).decode("utf-8", errors="strict")
    except UnicodeDecodeError as exc:
        raise ValueError("Invalid UTF-8 in Minecraft string.") from exc
    if len(text) > max_length:
        raise ValueError("Decoded string exceeds maximum allowed length.")
    return text, end


def frame_packet(packet_id: int, payload: bytes = b"") -> bytes:
    """Wrap a packet ID and payload in a length-prefixed Minecraft frame."""
    body = encode_varint(packet_id) + payload
    return encode_varint(len(body)) + body


def parse_handshake_packet(payload: bytes | bytearray) -> tuple[int, str, int, int]:
    """Parse a Handshake (0x00) payload into (protocol_version, server_addr, port, next_state)."""
    protocol_version, pos = decode_varint(payload, 0)
    server_addr, pos = decode_mc_string(payload, pos, max_length=255)
    if pos + 2 > len(payload):
        raise ValueError("Truncated handshake port.")
    port = struct.unpack_from(">H", payload, pos)[0]
    pos += 2
    next_state, pos = decode_varint(payload, pos)
    if pos != len(payload):
        raise ValueError("Unexpected trailing bytes in handshake packet.")
    return protocol_version, server_addr, port, next_state


def parse_login_start_username(payload: bytes | bytearray) -> str:
    """Extract the player username from a Login Start (0x00) packet payload."""
    username, _pos = decode_mc_string(payload, 0, max_length=MAX_PLAYER_NAME_CHARS)
    cleaned = username.strip()
    if not cleaned or any(ord(ch) < 32 or ord(ch) == 127 for ch in username):
        raise ValueError("Invalid player username in Login Start packet.")
    return cleaned


def build_status_response_packet(
    protocol_version: int,
    motd: str = SLEEPING_MOTD,
    max_players: int = 8,
) -> bytes:
    """Build a Status Response (0x00) packet advertising the sleeping server."""
    status_obj = {
        "version": {"name": "Sleeping", "protocol": int(protocol_version)},
        "players": {"max": max(0, int(max_players)), "online": 0, "sample": []},
        "description": {"text": motd},
    }
    encoded = encode_mc_string(json.dumps(status_obj, separators=(",", ":")))
    return frame_packet(0x00, encoded)


def build_login_disconnect_packet(reason_text: str) -> bytes:
    """Build a Login Disconnect (0x00) JSON chat packet."""
    encoded = encode_mc_string(json.dumps({"text": reason_text}, separators=(",", ":")))
    return frame_packet(0x00, encoded)


def is_player_allowed_to_wake(
    server_dir: Path | str | None,
    username: str,
    whitelist_only: bool = True,
) -> bool:
    """Determine whether `username` may wake the server without touching secret files."""
    if not isinstance(username, str):
        return False
    clean_name = username.strip()
    if (
        not clean_name
        or len(clean_name) > MAX_PLAYER_NAME_CHARS
        or any(ord(ch) < 32 or ord(ch) == 127 for ch in username)
    ):
        return False

    if not whitelist_only:
        return True

    if server_dir is None or not str(server_dir).strip():
        return False

    root = Path(server_dir)
    try:
        root_st = os.lstat(root)
    except OSError:
        return False
    if stat.S_ISLNK(root_st.st_mode) or not stat.S_ISDIR(root_st.st_mode):
        return False

    wl_path = root / "whitelist.json"
    if wl_path.name.lower() in FORBIDDEN_AUTH_FILENAMES:
        return False

    try:
        wl_lst = wl_path.lstat()
    except OSError:
        return False
    if stat.S_ISLNK(wl_lst.st_mode) or not stat.S_ISREG(wl_lst.st_mode):
        return False

    try:
        resolved_root = root.resolve(strict=True)
        resolved_wl = wl_path.resolve(strict=True)
        resolved_wl.relative_to(resolved_root)
    except (OSError, ValueError):
        return False

    if resolved_wl.name.lower() in FORBIDDEN_AUTH_FILENAMES:
        return False

    open_flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(resolved_wl, open_flags)
    except OSError:
        return False

    try:
        try:
            fst = os.fstat(fd)
        except OSError:
            return False
        if not stat.S_ISREG(fst.st_mode) or fst.st_size > MAX_JSON_FILE_BYTES:
            return False
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = os.read(fd, min(65536, MAX_JSON_FILE_BYTES + 1 - total))
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
            if total > MAX_JSON_FILE_BYTES:
                return False
    finally:
        os.close(fd)

    try:
        raw = b"".join(chunks).decode("utf-8", errors="replace")
        parsed = json.loads(raw)
    except ValueError:
        return False

    if not isinstance(parsed, list):
        return False

    needle = clean_name.lower()
    for item in parsed:
        if not isinstance(item, dict):
            continue
        name = item.get("name")
        if isinstance(name, str) and name.strip().lower() == needle:
            return True
    return False


def _clamp_cooldown(seconds: int) -> int:
    if isinstance(seconds, bool) or not isinstance(seconds, int):
        return DEFAULT_AUTO_WAKE_COOLDOWN_SECONDS
    return max(MIN_AUTO_WAKE_COOLDOWN_SECONDS, min(seconds, MAX_AUTO_WAKE_COOLDOWN_SECONDS))


@dataclass
class _ClientState:
    socket: QTcpSocket
    timer: QTimer
    buffer: bytearray = field(default_factory=bytearray)
    state: str = "handshake"
    protocol_version: int = 0


class AutoWakeProxyService(QObject):
    """Localhost-only QTcpServer responder that wakes a sleeping Minecraft server."""

    wake_requested = Signal(str)
    status_changed = Signal(object)

    def __init__(
        self,
        parent: QObject | None = None,
        *,
        server_dir: Path | str | None = None,
        whitelist_only: bool = True,
        cooldown_seconds: int = DEFAULT_AUTO_WAKE_COOLDOWN_SECONDS,
        max_players: int = 8,
    ) -> None:
        super().__init__(parent)
        self._server = QTcpServer(self)
        self._server.newConnection.connect(self._on_new_connection)
        self._clients: dict[QTcpSocket, _ClientState] = {}

        self._server_dir: Path | None = Path(server_dir) if server_dir else None
        self._whitelist_only = bool(whitelist_only)
        self._cooldown_seconds = _clamp_cooldown(cooldown_seconds)
        self._max_players = max(1, int(max_players))
        self._last_wake_mono: float | None = None
        self._last_woken_by = ""
        self._enabled = False
        self._detail = ""

    @property
    def is_listening(self) -> bool:
        return self._server.isListening()

    @property
    def listening_port(self) -> int | None:
        if not self._server.isListening():
            return None
        port = int(self._server.serverPort())
        return port if port > 0 else None

    @property
    def status(self) -> AutoWakeStatus:
        return AutoWakeStatus(
            enabled=self._enabled,
            listening=self._server.isListening(),
            port=self.listening_port,
            last_woken_by=self._last_woken_by,
            detail=self._detail,
        )

    def configure(
        self,
        *,
        enabled: bool | None = None,
        server_dir: Path | str | None = None,
        whitelist_only: bool | None = None,
        cooldown_seconds: int | None = None,
        max_players: int | None = None,
    ) -> None:
        if enabled is not None:
            self._enabled = bool(enabled)
        if server_dir is not None:
            self._server_dir = Path(server_dir) if str(server_dir).strip() else None
        if whitelist_only is not None:
            self._whitelist_only = bool(whitelist_only)
        if cooldown_seconds is not None:
            self._cooldown_seconds = _clamp_cooldown(cooldown_seconds)
        if max_players is not None:
            self._max_players = max(1, int(max_players))

    def _emit_status(self) -> None:
        self.status_changed.emit(self.status)

    def start_listening(self, port: int) -> bool:
        """Bind strictly to 127.0.0.1 on `port` (`0` picks an ephemeral port for tests)."""
        if isinstance(port, bool) or not isinstance(port, int) or port < 0 or port > 65535:
            self._detail = "Invalid auto-wake port."
            self._emit_status()
            return False

        if self._server.isListening():
            if port != 0 and self._server.serverPort() == port:
                return True
            self.stop_listening()

        self._enabled = True
        ok = self._server.listen(QHostAddress(QHostAddress.SpecialAddress.LocalHost), port)
        if ok:
            self._detail = f"Listening on 127.0.0.1:{self._server.serverPort()}"
        else:
            self._detail = self._server.errorString() or "Failed to bind auto-wake listener."
        self._emit_status()
        return ok

    def stop_listening(self, *, detail: str = "") -> None:
        """Close all client sockets and release the listening port immediately."""
        for sock in list(self._clients.keys()):
            self._drop_client(sock, abort=True)

        was_listening = self._server.isListening()
        if was_listening:
            self._server.close()

        if detail:
            self._detail = detail
        elif not self._enabled:
            self._detail = "Disabled"
        else:
            self._detail = "Idle"

        if was_listening or detail:
            self._emit_status()

    def _on_new_connection(self) -> None:
        while self._server.hasPendingConnections():
            sock = self._server.nextPendingConnection()
            if sock is None:
                continue
            if len(self._clients) >= MAX_CONCURRENT_CONNECTIONS:
                sock.abort()
                sock.deleteLater()
                continue

            timer = QTimer(self)
            timer.setSingleShot(True)
            timer.setInterval(CONNECTION_IDLE_TIMEOUT_MS)
            client = _ClientState(socket=sock, timer=timer)
            self._clients[sock] = client

            timer.timeout.connect(lambda s=sock: self._drop_client(s, abort=True))
            sock.readyRead.connect(lambda s=sock: self._on_ready_read(s))
            sock.disconnected.connect(lambda s=sock: self._drop_client(s, abort=False))
            timer.start()

    def _drop_client(self, sock: QTcpSocket, *, abort: bool) -> None:
        client = self._clients.pop(sock, None)
        if client is not None:
            client.timer.stop()
            client.timer.deleteLater()
            client.buffer.clear()
        try:
            if abort:
                sock.abort()
            else:
                sock.close()
        except RuntimeError:
            pass
        try:
            sock.deleteLater()
        except RuntimeError:
            pass

    def _send_and_close(self, sock: QTcpSocket, data: bytes) -> None:
        try:
            sock.write(data)
            sock.flush()
            sock.waitForBytesWritten(200)
            sock.disconnectFromHost()
        except RuntimeError:
            pass
        self._drop_client(sock, abort=False)

    def _on_ready_read(self, sock: QTcpSocket) -> None:
        client = self._clients.get(sock)
        if client is None:
            return
        client.timer.start()

        chunk = bytes(sock.readAll())
        if len(client.buffer) + len(chunk) > MAX_CONNECTION_BUFFER_BYTES:
            self._drop_client(sock, abort=True)
            return
        client.buffer.extend(chunk)

        while sock in self._clients and client.buffer:
            try:
                packet_len, hdr_end = decode_varint(client.buffer, 0)
            except ValueError as exc:
                if (
                    "Truncated" in str(exc)
                    and len(client.buffer) < MAX_VARINT_BYTES
                ):
                    return
                self._drop_client(sock, abort=True)
                return

            if packet_len <= 0 or packet_len > MAX_CONNECTION_BUFFER_BYTES:
                self._drop_client(sock, abort=True)
                return

            frame_end = hdr_end + packet_len
            if len(client.buffer) < frame_end:
                return

            body = bytes(client.buffer[hdr_end:frame_end])
            del client.buffer[:frame_end]

            try:
                packet_id, id_end = decode_varint(body, 0)
            except ValueError:
                self._drop_client(sock, abort=True)
                return
            payload = body[id_end:]

            if not self._handle_packet(client, packet_id, payload):
                return

    def _handle_packet(
        self,
        client: _ClientState,
        packet_id: int,
        payload: bytes,
    ) -> bool:
        """Process one framed packet. Returns False if socket/server was closed."""
        sock = client.socket

        if client.state == "handshake":
            if packet_id != 0x00:
                self._drop_client(sock, abort=True)
                return False
            try:
                proto_ver, _addr, _port, next_state = parse_handshake_packet(payload)
            except ValueError:
                self._drop_client(sock, abort=True)
                return False
            client.protocol_version = proto_ver
            if next_state == 1:
                client.state = "status"
                return True
            if next_state == 2:
                client.state = "login"
                return True
            self._drop_client(sock, abort=True)
            return False

        if client.state == "status":
            if packet_id == 0x00:
                resp = build_status_response_packet(
                    client.protocol_version,
                    motd=SLEEPING_MOTD,
                    max_players=self._max_players,
                )
                sock.write(resp)
                sock.flush()
                return True
            if packet_id == 0x01 and len(payload) == 8:
                self._send_and_close(sock, frame_packet(0x01, payload))
                return False
            self._drop_client(sock, abort=True)
            return False

        if client.state == "login":
            if packet_id != 0x00:
                self._drop_client(sock, abort=True)
                return False
            try:
                username = parse_login_start_username(payload)
            except ValueError:
                self._drop_client(sock, abort=True)
                return False

            if not is_player_allowed_to_wake(
                self._server_dir,
                username,
                self._whitelist_only,
            ):
                self._send_and_close(
                    sock, build_login_disconnect_packet(DENIED_DISCONNECT_REASON)
                )
                return False

            now = time.monotonic()
            if (
                self._last_wake_mono is not None
                and (now - self._last_wake_mono) < self._cooldown_seconds
            ):
                self._send_and_close(
                    sock, build_login_disconnect_packet(COOLDOWN_DISCONNECT_REASON)
                )
                return False

            # Allowed wake trigger: notify client, release port immediately, then emit.
            self._last_wake_mono = now
            self._last_woken_by = username
            self._send_and_close(
                sock, build_login_disconnect_packet(WAKING_DISCONNECT_REASON)
            )
            self.stop_listening(detail=f"Waking server for {username}")
            self.wake_requested.emit(username)
            return False

        self._drop_client(sock, abort=True)
        return False

    def cleanup(self) -> None:
        self._enabled = False
        self.stop_listening(detail="Stopped")
