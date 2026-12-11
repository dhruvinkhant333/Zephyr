from datetime import datetime
import os
from pathlib import Path
import re

from PySide6.QtCore import QObject, Signal

from leoworld_control_center.core.process import AsyncCommandRunner, CommandResult
from leoworld_control_center.models.backup_status import (
    BackupEntry,
    BackupInventory,
)

DEFAULT_BACKUP_ROOT = Path.home() / "Minecraft-Server-Backups"
DEFAULT_BACKUP_SCRIPT = Path.home() / ".local" / "bin" / "leoworld-backup"

TIMESTAMP_RE = re.compile(r"(\d{8})-(\d{6})$")


def parse_backup_timestamp(
    name: str, fallback_mtime: float
) -> tuple[str, float]:
    """Extract a readable timestamp from a backup directory name or mtime."""
    match = TIMESTAMP_RE.search(name)
    if match:
        stamp = f"{match.group(1)}-{match.group(2)}"
        try:
            dt = datetime.strptime(stamp, "%Y%m%d-%H%M%S")
            return dt.strftime("%Y-%m-%d %H:%M:%S"), dt.timestamp()
        except ValueError:
            pass

    if fallback_mtime > 0:
        dt = datetime.fromtimestamp(fallback_mtime)
        return dt.strftime("%Y-%m-%d %H:%M:%S"), fallback_mtime

    return "—", 0.0


def parse_du_output(output: str) -> dict[str, int]:
    """Parse `du -d 1 -B1` output into `{path_str: size_bytes}`."""
    sizes: dict[str, int] = {}
    for line in output.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        parts = stripped.split(None, 1)
        if len(parts) != 2:
            continue
        size_raw, path_raw = parts
        try:
            sizes[path_raw.rstrip("/")] = int(size_raw)
        except ValueError:
            continue
    return sizes


def _has_world_level(entry_dir: Path) -> bool:
    """Check for world level.dat presence without reading any file contents."""
    return (
        (entry_dir / "server" / "world" / "level.dat").is_file()
        or (entry_dir / "world" / "level.dat").is_file()
        or (entry_dir / "level.dat").is_file()
    )


def discover_backup_entries(
    backup_root: Path,
    sizes: dict[str, int] | None = None,
) -> list[BackupEntry]:
    """Scan existing backup directories in read-only mode."""
    if not backup_root.is_dir():
        return []

    size_map = sizes or {}
    entries: list[BackupEntry] = []

    def add_entry(path: Path, category: str) -> None:
        try:
            stat = path.stat()
            mtime = stat.st_mtime
        except OSError:
            mtime = 0.0

        ts_display, sort_ts = parse_backup_timestamp(path.name, mtime)
        key = str(path).rstrip("/")
        entries.append(
            BackupEntry(
                name=path.name,
                category=category,
                path=str(path),
                timestamp_display=ts_display,
                sort_timestamp=sort_ts,
                size_bytes=size_map.get(key),
                has_world_level=_has_world_level(path),
            )
        )

    automated_dir = backup_root / "automated"
    for subfolder, category in (("daily", "Daily"), ("weekly", "Weekly")):
        target_dir = automated_dir / subfolder
        if target_dir.is_dir():
            try:
                children = sorted(target_dir.iterdir(), key=lambda p: p.name)
            except OSError:
                children = []
            for child in children:
                if child.is_dir() and not child.name.startswith("."):
                    add_entry(child, category)

    try:
        top_children = sorted(backup_root.iterdir(), key=lambda p: p.name)
    except OSError:
        top_children = []

    for child in top_children:
        if (
            child.is_dir()
            and not child.name.startswith(".")
            and child.name != "automated"
        ):
            add_entry(child, "Manual")

    entries.sort(key=lambda item: (item.sort_timestamp, item.name), reverse=True)
    return entries


def read_filesystem_capacity(path: Path) -> tuple[int | None, int | None]:
    """Return (available_bytes, total_bytes) via os.statvfs without blocking."""
    probe = path if path.exists() else path.parent
    try:
        vfs = os.statvfs(probe)
    except OSError:
        return None, None
    total = vfs.f_frsize * vfs.f_blocks
    avail = vfs.f_frsize * vfs.f_bavail
    return avail, total


class BackupService(QObject):
    """Read-only inspector for the existing LeoWorld backup infrastructure."""

    inventory_received = Signal(object)
    error_occurred = Signal(str)

    def __init__(
        self,
        backup_root: Path | None = None,
        script_path: Path | None = None,
        parent: QObject | None = None,
    ):
        super().__init__(parent)
        self._backup_root = Path(backup_root) if backup_root else DEFAULT_BACKUP_ROOT
        self._script_path = Path(script_path) if script_path else DEFAULT_BACKUP_SCRIPT
        self._runner = AsyncCommandRunner(self)
        self._in_flight = False

    @property
    def backup_root(self) -> Path:
        return self._backup_root

    @property
    def script_path(self) -> Path:
        return self._script_path

    @property
    def has_running_processes(self) -> bool:
        return self._runner.has_running_processes

    def refresh_inventory(self) -> bool:
        if self._in_flight:
            return False

        root_exists = self._backup_root.is_dir()
        script_exists = self._script_path.is_file()
        avail_bytes, fs_total = read_filesystem_capacity(self._backup_root)

        if not root_exists:
            inventory = BackupInventory(
                backup_root=str(self._backup_root),
                script_path=str(self._script_path),
                script_exists=script_exists,
                root_exists=False,
                entries=(),
                total_size_bytes=None,
                available_bytes=avail_bytes,
                filesystem_total_bytes=fs_total,
                error="Backup directory does not exist.",
            )
            self.inventory_received.emit(inventory)
            return True

        targets = [str(self._backup_root)]
        for sub in ("daily", "weekly"):
            sub_dir = self._backup_root / "automated" / sub
            if sub_dir.is_dir():
                targets.append(str(sub_dir))

        self._in_flight = True

        def complete(result: CommandResult) -> None:
            self._in_flight = False
            sizes = parse_du_output(result.stdout) if result.stdout else {}
            entries = discover_backup_entries(self._backup_root, sizes)
            total_size = sizes.get(str(self._backup_root).rstrip("/"))
            error = ""
            if not result.succeeded and not sizes:
                error = result.stderr.strip() or "Unable to inspect backup sizes."
                self.error_occurred.emit(error)

            inventory = BackupInventory(
                backup_root=str(self._backup_root),
                script_path=str(self._script_path),
                script_exists=script_exists,
                root_exists=True,
                entries=tuple(entries),
                total_size_bytes=total_size,
                available_bytes=avail_bytes,
                filesystem_total_bytes=fs_total,
                error=error,
            )
            self.inventory_received.emit(inventory)

        return self._runner.run("du", ["-d", "1", "-B1", *targets], complete)

    def cleanup(self) -> None:
        self._runner.terminate_all()
