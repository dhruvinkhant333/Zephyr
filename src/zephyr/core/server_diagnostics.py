import json
import os
from pathlib import Path
import struct

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtNetwork import QAbstractSocket, QTcpSocket

from zephyr.core.host_resources import read_host_memory
from zephyr.core.process import AsyncCommandRunner, CommandResult
from zephyr.models.server_status import ServerProcessHealth

SLP_TIMEOUT_MS = 1500
SLP_PROTOCOL_VERSION = 767


def encode_varint(value: int) -> bytes:
    """Encode a non-negative integer in Minecraft VarInt format."""
    out = bytearray()
    n = value & 0xFFFFFFFF
    while True:
        byte = n & 0x7F
        n >>= 7
        if n:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            break
    return bytes(out)


def decode_varint(data: bytes, offset: int = 0) -> tuple[int, int]:
    """Decode a Minecraft VarInt from bytes starting at offset -> (value, next_offset)."""
    num = 0
    pos = offset
    for shift in (0, 7, 14, 21, 28):
        if pos >= len(data):
            raise EOFError("Incomplete VarInt")
        byte = data[pos]
        pos += 1
        num |= (byte & 0x7F) << shift
        if not (byte & 0x80):
            return num, pos
    raise ValueError("VarInt exceeds 5 bytes")


def build_slp_status_request(
    host: str = "127.0.0.1", port: int = 25565
) -> bytes:
    """Build a read-only Minecraft Server List Ping (SLP) status request packet."""
    host_bytes = host.encode("utf-8")
    handshake = (
        b"\x00"
        + encode_varint(SLP_PROTOCOL_VERSION)
        + encode_varint(len(host_bytes))
        + host_bytes
        + struct.pack(">H", port)
        + b"\x01"
    )
    return encode_varint(len(handshake)) + handshake + b"\x01\x00"


def _extract_motd(desc: object) -> str:
    if isinstance(desc, str):
        return desc.strip()
    if isinstance(desc, dict):
        text = str(desc.get("text", "") or "")
        extra = desc.get("extra")
        if isinstance(extra, list):
            text += "".join(
                str(part.get("text", "") if isinstance(part, dict) else part)
                for part in extra
            )
        return text.strip()
    return ""


def parse_slp_response(payload: bytes) -> dict[str, object] | None:
    """Parse a Minecraft SLP status response frame if complete, else return None."""
    if not payload:
        return None

    try:
        pkt_len, offset = decode_varint(payload, 0)
        if len(payload) < offset + pkt_len:
            return None
        pkt_id, offset = decode_varint(payload, offset)
        if pkt_id != 0:
            return None
        json_len, offset = decode_varint(payload, offset)
        if len(payload) < offset + json_len:
            return None
        raw_json = payload[offset : offset + json_len].decode(
            "utf-8", errors="replace"
        )
        data = json.loads(raw_json)
    except (EOFError, ValueError):
        return None

    if not isinstance(data, dict):
        return None

    players = data.get("players") if isinstance(data.get("players"), dict) else {}
    version = data.get("version") if isinstance(data.get("version"), dict) else {}

    online = players.get("online")
    max_p = players.get("max")
    result: dict[str, object] = {
        "players_online": int(online) if isinstance(online, int) else None,
        "players_max": int(max_p) if isinstance(max_p, int) else None,
        "slp_version": str(version.get("name", "") or ""),
        "slp_motd": _extract_motd(data.get("description")),
    }
    raw_sample = players.get("sample")
    if isinstance(raw_sample, list):
        sample: list[tuple[str, str]] = []
        for entry in raw_sample[:64]:
            if isinstance(entry, dict):
                name = str(entry.get("name", "") or "").strip()
                uid = str(entry.get("id", "") or "").strip()
                if name:
                    sample.append((name, uid))
        result["players_sample"] = tuple(sample)

    return result


def parse_ps_output(output: str) -> dict[str, object]:
    """Parse `ps -p <pid> -o pid=,comm=,stat=,%cpu=,%mem=,rss=,etimes=,nlwp=`."""
    for raw_line in output.splitlines():
        parts = raw_line.strip().split(None, 7)
        if len(parts) < 8:
            continue
        pid_s, comm, stat, cpu_s, mem_s, rss_s, etimes_s, nlwp_s = parts
        try:
            pid = int(pid_s)
            cpu_pct = float(cpu_s)
            mem_pct = float(mem_s)
            rss_bytes = int(rss_s) * 1024
            uptime_sec = int(etimes_s)
            threads = int(nlwp_s)
        except ValueError:
            continue
        return {
            "pid": pid,
            "process_name": comm,
            "is_java": comm == "java",
            "proc_state": stat,
            "cpu_percent": cpu_pct,
            "mem_percent": mem_pct,
            "rss_bytes": rss_bytes,
            "uptime_seconds": uptime_sec,
            "threads": threads,
        }
    return {}


def read_proc_metrics(
    pid: int,
    *,
    proc_root: Path = Path("/proc"),
) -> dict[str, object]:
    """Read live Linux process metrics safely from /proc/<pid>/stat without spawning subprocesses."""
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return {}

    stat_path = proc_root / str(pid) / "stat"
    try:
        raw_stat = stat_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return {}

    open_idx = raw_stat.find("(")
    close_idx = raw_stat.rfind(")")
    if open_idx < 0 or close_idx <= open_idx:
        return {}

    comm = raw_stat[open_idx + 1 : close_idx].strip()
    rest = raw_stat[close_idx + 2 :].split()
    if len(rest) < 22:
        return {}

    try:
        proc_state = rest[0]
        utime_ticks = int(rest[11])
        stime_ticks = int(rest[12])
        threads = int(rest[17])
        starttime_ticks = int(rest[19])
        rss_pages = int(rest[21])
        clk_tck = os.sysconf("SC_CLK_TCK")
        page_size = os.sysconf("SC_PAGE_SIZE")
    except (ValueError, IndexError, OSError):
        return {}

    if clk_tck <= 0 or page_size <= 0:
        return {}

    total_cpu_ticks = max(0, utime_ticks + stime_ticks)
    cpu_usage_nsec = int((total_cpu_ticks / clk_tck) * 1_000_000_000)
    rss_bytes = max(0, rss_pages) * page_size

    uptime_seconds: int | None = None
    cpu_percent: float | None = None
    try:
        uptime_text = (proc_root / "uptime").read_text(encoding="utf-8", errors="replace")
        sys_uptime = float(uptime_text.strip().split()[0])
        elapsed = sys_uptime - (starttime_ticks / clk_tck)
        if elapsed >= 0:
            uptime_seconds = int(elapsed)
            cpu_percent = round(
                ((total_cpu_ticks / clk_tck) / max(elapsed, 1.0)) * 100.0, 1
            )
    except (OSError, ValueError, IndexError):
        pass

    mem_percent: float | None = None
    meminfo_path = proc_root / "meminfo"
    host_mem = read_host_memory(meminfo_path) if meminfo_path.exists() else read_host_memory()
    if host_mem.total_bytes and host_mem.total_bytes > 0:
        mem_percent = round((rss_bytes / host_mem.total_bytes) * 100.0, 1)

    return {
        "pid": pid,
        "process_name": comm,
        "is_java": comm == "java",
        "proc_state": proc_state,
        "cpu_percent": cpu_percent,
        "mem_percent": mem_percent,
        "rss_bytes": rss_bytes,
        "uptime_seconds": uptime_seconds,
        "threads": threads if threads >= 0 else None,
        "cpu_usage_nsec": cpu_usage_nsec,
    }


def _merge_proc_fallback(
    ps_data: dict[str, object],
    proc_data: dict[str, object],
) -> dict[str, object]:
    """Use ps fields when present and fill missing values from /proc/<pid>."""
    if not ps_data:
        return dict(proc_data)
    merged = dict(ps_data)
    for key in (
        "pid",
        "process_name",
        "is_java",
        "proc_state",
        "cpu_percent",
        "mem_percent",
        "rss_bytes",
        "uptime_seconds",
        "threads",
    ):
        if merged.get(key) is None and proc_data.get(key) is not None:
            merged[key] = proc_data[key]
    return merged


class ServerDiagnosticsService(QObject):
    """Read-only Java process health and localhost SLP player count inspector."""

    diagnostics_received = Signal(object)

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self._runner = AsyncCommandRunner(self)
        self._in_flight = False
        self._generation = 0
        self._active_socket: QTcpSocket | None = None

    @property
    def has_running_processes(self) -> bool:
        return self._runner.has_running_processes

    def _abort_in_flight(self) -> None:
        self._generation += 1
        self._in_flight = False
        if self._active_socket is not None:
            sock = self._active_socket
            self._active_socket = None
            sock.abort()
            sock.deleteLater()

    def refresh(
        self,
        main_pid: int | None,
        is_active: bool,
        port: int = 25565,
        enable_status: bool | None = True,
    ) -> bool:
        if not is_active or not main_pid or main_pid <= 0:
            self._abort_in_flight()
            self.diagnostics_received.emit(
                ServerProcessHealth(
                    slp_available=False if not is_active else None,
                    slp_note=(
                        "Server is not active."
                        if not is_active
                        else "Process ID unavailable."
                    ),
                )
            )
            return True

        if self._in_flight:
            return False

        self._generation += 1
        gen = self._generation
        self._in_flight = True
        should_slp = enable_status is not False
        proc_fallback = read_proc_metrics(main_pid)
        state: dict[str, object] = {
            "ps": {},
            "slp": None,
            "slp_done": not should_slp,
            "ps_done": False,
            "slp_note": (
                "Status query disabled in server.properties (enable-status=false)."
                if not should_slp
                else ""
            ),
        }

        def maybe_finish() -> None:
            if gen != self._generation:
                return
            if not (state["ps_done"] and state["slp_done"]):
                return
            self._in_flight = False
            ps_raw: dict[str, object] = state["ps"]  # type: ignore[assignment]
            ps_data = _merge_proc_fallback(ps_raw, proc_fallback)
            slp_data = state["slp"]
            slp_avail = bool(slp_data is not None)
            health = ServerProcessHealth(
                pid=ps_data.get("pid", main_pid),  # type: ignore[arg-type]
                process_name=str(ps_data.get("process_name", "")),
                is_java=bool(ps_data.get("is_java", False)),
                cpu_percent=ps_data.get("cpu_percent"),  # type: ignore[arg-type]
                mem_percent=ps_data.get("mem_percent"),  # type: ignore[arg-type]
                rss_bytes=ps_data.get("rss_bytes"),  # type: ignore[arg-type]
                uptime_seconds=ps_data.get("uptime_seconds"),  # type: ignore[arg-type]
                threads=ps_data.get("threads"),  # type: ignore[arg-type]
                proc_state=str(ps_data.get("proc_state", "")),
                players_online=(
                    slp_data.get("players_online")
                    if isinstance(slp_data, dict)
                    else None
                ),
                players_max=(
                    slp_data.get("players_max")
                    if isinstance(slp_data, dict)
                    else None
                ),
                slp_version=(
                    str(slp_data.get("slp_version", ""))
                    if isinstance(slp_data, dict)
                    else ""
                ),
                slp_motd=(
                    str(slp_data.get("slp_motd", ""))
                    if isinstance(slp_data, dict)
                    else ""
                ),
                slp_available=slp_avail if should_slp else False,
                slp_note=str(state["slp_note"] or ""),
                players_sample=(
                    slp_data.get("players_sample", ())
                    if isinstance(slp_data, dict)
                    else ()
                ),  # type: ignore[arg-type]
            )
            self.diagnostics_received.emit(health)

        def on_ps(res: CommandResult) -> None:
            if gen != self._generation:
                return
            if res.succeeded:
                state["ps"] = parse_ps_output(res.stdout)
            state["ps_done"] = True
            maybe_finish()

        self._runner.run(
            "ps",
            [
                "-p",
                str(main_pid),
                "-o",
                "pid=,comm=,stat=,%cpu=,%mem=,rss=,etimes=,nlwp=",
            ],
            on_ps,
        )

        if should_slp:
            self._query_localhost_slp(port, state, maybe_finish, gen)

        return True

    def _query_localhost_slp(
        self,
        port: int,
        state: dict[str, object],
        on_done,
        generation: int | None = None,
    ) -> None:
        socket = QTcpSocket(self)
        self._active_socket = socket
        timeout = QTimer(socket)
        timeout.setSingleShot(True)
        buffer = bytearray()
        finished = False

        def finish_slp(parsed: dict[str, object] | None, note: str = "") -> None:
            nonlocal finished
            if finished:
                return
            finished = True
            timeout.stop()
            if self._active_socket is socket:
                self._active_socket = None
            socket.abort()
            socket.deleteLater()
            if generation is not None and generation != self._generation:
                return
            state["slp"] = parsed
            state["slp_note"] = note
            state["slp_done"] = True
            on_done()

        def on_connected() -> None:
            socket.write(build_slp_status_request("127.0.0.1", port))

        def on_ready_read() -> None:
            buffer.extend(bytes(socket.readAll()))
            parsed = parse_slp_response(bytes(buffer))
            if parsed is not None:
                finish_slp(parsed, "Verified via localhost status ping")
            elif len(buffer) > 65536:
                finish_slp(None, "Status response exceeded safe limit")

        def on_error(_err: QAbstractSocket.SocketError) -> None:
            finish_slp(None, "Localhost status ping unavailable")

        def on_disconnected() -> None:
            if not finished:
                parsed = parse_slp_response(bytes(buffer))
                finish_slp(
                    parsed,
                    "Verified via localhost status ping"
                    if parsed
                    else "Status connection closed before response",
                )

        def on_timeout() -> None:
            finish_slp(None, "Localhost status ping timed out")

        socket.connected.connect(on_connected)
        socket.readyRead.connect(on_ready_read)
        socket.errorOccurred.connect(on_error)
        socket.disconnected.connect(on_disconnected)
        timeout.timeout.connect(on_timeout)

        timeout.start(SLP_TIMEOUT_MS)
        socket.connectToHost("127.0.0.1", port)

    def cleanup(self) -> None:
        self._abort_in_flight()
        self._runner.terminate_all()
