"""Read-only host memory inspection and server readiness classification."""

from pathlib import Path
import re

from leoworld_control_center.models.performance import (
    HostMemoryStatus,
    HostPlayHeadroomStatus,
)
from leoworld_control_center.models.server_status import (
    ServerProcessHealth,
    ServerReadiness,
    ServerStatus,
)

DEFAULT_MEMINFO_PATH = Path("/proc/meminfo")
DEFAULT_HOST_PLAY_MIN_AVAILABLE_BYTES = 4 * 1024 ** 3

_MEMINFO_LINE_RE = re.compile(
    r"^(MemTotal|MemAvailable):\s*(\d+)\s*(kB|KiB|B|MB|MiB)?\s*$",
    re.IGNORECASE,
)


def parse_meminfo(text: str) -> HostMemoryStatus:
    """Parse MemTotal and MemAvailable from Linux /proc/meminfo text."""
    total_bytes: int | None = None
    available_bytes: int | None = None

    for raw_line in (text or "").splitlines():
        match = _MEMINFO_LINE_RE.match(raw_line.strip())
        if not match:
            continue
        key, raw_value, raw_unit = match.groups()
        value = int(raw_value)
        unit = (raw_unit or "kB").lower()
        if unit == "b":
            byte_value = value
        elif unit in {"mb", "mib"}:
            byte_value = value * 1024 * 1024
        else:
            # Linux /proc/meminfo reports kB as 1024-byte kibibytes.
            byte_value = value * 1024

        if key.lower() == "memtotal":
            total_bytes = byte_value
        elif key.lower() == "memavailable":
            available_bytes = byte_value

    if total_bytes is None or available_bytes is None:
        return HostMemoryStatus(
            total_bytes=total_bytes,
            available_bytes=available_bytes,
            error="MemTotal or MemAvailable missing from meminfo.",
        )

    if total_bytes <= 0:
        return HostMemoryStatus(
            total_bytes=total_bytes,
            available_bytes=available_bytes,
            error="Invalid MemTotal value in meminfo.",
        )

    return HostMemoryStatus(
        total_bytes=total_bytes,
        available_bytes=available_bytes,
    )


def read_host_memory(
    meminfo_path: Path | None = None,
) -> HostMemoryStatus:
    """Read host RAM totals safely from /proc/meminfo (or an injected path)."""
    path = Path(meminfo_path) if meminfo_path is not None else DEFAULT_MEMINFO_PATH
    try:
        content = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return HostMemoryStatus(error=f"Unable to read {path}: {exc}")
    return parse_meminfo(content)


def evaluate_host_play_headroom(
    memory: HostMemoryStatus,
    min_available_bytes: int = DEFAULT_HOST_PLAY_MIN_AVAILABLE_BYTES,
) -> HostPlayHeadroomStatus:
    """Check whether available host RAM meets the configured Host+Play headroom threshold."""
    threshold = max(0, int(min_available_bytes))
    if memory.available_bytes is None:
        return HostPlayHeadroomStatus(
            memory=memory,
            min_available_bytes=threshold,
            sufficient=None,
            warning=memory.error or "Host RAM availability could not be determined.",
        )

    if memory.available_bytes < threshold:
        avail_gib = memory.available_bytes / (1024.0 ** 3)
        thresh_gib = threshold / (1024.0 ** 3)
        return HostPlayHeadroomStatus(
            memory=memory,
            min_available_bytes=threshold,
            sufficient=False,
            warning=(
                f"Low host RAM headroom: {avail_gib:.2f} GiB available "
                f"(recommended at least {thresh_gib:.2f} GiB before starting the server)."
            ),
        )

    return HostPlayHeadroomStatus(
        memory=memory,
        min_available_bytes=threshold,
        sufficient=True,
    )


def classify_server_readiness(
    server_status: ServerStatus | None,
    process_health: ServerProcessHealth | None = None,
    *,
    port_listening: bool | None = None,
) -> ServerReadiness:
    """Classify Minecraft server readiness from systemd state and SLP/port availability."""
    if server_status is None:
        return ServerReadiness.UNKNOWN

    state = (server_status.active_state or "").strip().lower()
    if state == "failed":
        return ServerReadiness.FAILED
    if state == "inactive":
        return ServerReadiness.STOPPED
    if state == "deactivating":
        return ServerReadiness.STOPPING
    if state in {"activating", "reloading"}:
        return ServerReadiness.STARTING_LOADING_WORLD
    if state == "active":
        slp_ready = bool(
            process_health is not None and process_health.slp_available is True
        )
        if slp_ready or port_listening is True:
            return ServerReadiness.READY_FOR_PLAYERS
        return ServerReadiness.STARTING_LOADING_WORLD

    return ServerReadiness.UNKNOWN
