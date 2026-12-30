"""Non-destructive standalone reflink backup service for managed_process profiles."""

from datetime import datetime
import os
from pathlib import Path
import re
import shutil
import stat

from PySide6.QtCore import QObject, Signal

from leoworld_control_center.core.backup import LOW_DISK_THRESHOLD_BYTES
from leoworld_control_center.core.backup_verify import read_path_available_bytes
from leoworld_control_center.core.process import AsyncCommandRunner, CommandResult
from leoworld_control_center.models.profile import ServerProfile, validate_profile_id
from leoworld_control_center.models.settings import (
    DEFAULT_STANDALONE_BACKUP_RETENTION,
    MAX_STANDALONE_BACKUP_RETENTION,
    MIN_STANDALONE_BACKUP_RETENTION,
)
from leoworld_control_center.models.tunnel import StandaloneBackupResult

_SNAPSHOT_DIR_RE = re.compile(r"^\d{8}-\d{6}$")


def _clamp_retention_count(keep_count: int) -> int:
    if isinstance(keep_count, bool) or not isinstance(keep_count, int):
        return DEFAULT_STANDALONE_BACKUP_RETENTION
    return max(MIN_STANDALONE_BACKUP_RETENTION, min(keep_count, MAX_STANDALONE_BACKUP_RETENTION))


def prune_old_standalone_snapshots(
    backup_root: Path,
    keep_count: int,
    protected_path: Path | None = None,
) -> tuple[str, ...]:
    """Remove the oldest timestamped snapshot directories beyond keep_count.

    Only direct, non-symlink child directories matching ``YYYYMMDD-HHMMSS`` are
    considered. ``protected_path`` and any non-matching entries are never removed.
    """
    if keep_count <= 0:
        return ()

    root_path = Path(backup_root)
    try:
        if root_path.is_symlink() or not root_path.is_dir():
            return ()
        root_resolved = root_path.resolve(strict=True)
    except OSError:
        return ()

    protected_resolved: Path | None = None
    if protected_path is not None:
        try:
            protected_resolved = Path(protected_path).resolve(strict=False)
        except OSError:
            protected_resolved = None

    candidates: list[Path] = []
    try:
        with os.scandir(root_resolved) as entries:
            for entry in entries:
                if not _SNAPSHOT_DIR_RE.fullmatch(entry.name):
                    continue
                try:
                    if entry.is_symlink() or not entry.is_dir(follow_symlinks=False):
                        continue
                except OSError:
                    continue
                candidates.append(root_resolved / entry.name)
    except OSError:
        return ()

    candidates.sort(key=lambda p: p.name)
    excess = len(candidates) - keep_count
    if excess <= 0:
        return ()

    removed: list[str] = []
    for candidate in candidates[:excess]:
        try:
            if candidate.is_symlink() or not candidate.is_dir():
                continue
            resolved = candidate.resolve(strict=True)
        except OSError:
            continue
        if resolved.parent != root_resolved:
            continue
        if protected_resolved is not None and resolved == protected_resolved:
            continue
        try:
            shutil.rmtree(resolved)
        except OSError:
            continue
        removed.append(candidate.name)

    return tuple(removed)


def default_standalone_backup_root(
    profile: ServerProfile,
    *,
    base_dir: Path | None = None,
) -> Path:
    if profile.backup_dir.strip():
        return Path(profile.backup_dir.strip())
    safe_id = validate_profile_id(profile.profile_id)
    root = Path(base_dir) if base_dir is not None else (Path.home() / "Minecraft-Server-Backups")
    return root / safe_id


class StandaloneBackupService(QObject):
    """Creates non-destructive timestamped reflink copies via allowlisted `cp`."""

    backup_finished = Signal(object)

    def __init__(
        self,
        parent: QObject | None = None,
        *,
        default_backup_base: Path | None = None,
        min_free_bytes: int = LOW_DISK_THRESHOLD_BYTES,
        available_bytes_fn=None,
        retention_count: int = DEFAULT_STANDALONE_BACKUP_RETENTION,
    ):
        super().__init__(parent)
        self._runner = AsyncCommandRunner(self)
        self._default_backup_base = default_backup_base
        self._min_free_bytes = max(0, int(min_free_bytes))
        self._available_bytes_fn = available_bytes_fn or read_path_available_bytes
        self._retention_count = _clamp_retention_count(retention_count)
        self._in_flight = False

    @property
    def retention_count(self) -> int:
        return self._retention_count

    def set_retention_count(self, keep_count: int) -> None:
        self._retention_count = _clamp_retention_count(keep_count)

    @property
    def is_running(self) -> bool:
        return self._in_flight or self._runner.has_running_processes

    @property
    def has_running_processes(self) -> bool:
        return self._runner.has_running_processes

    def trigger_backup(
        self,
        profile: ServerProfile,
        *,
        server_running: bool,
        port_listening: bool | None,
        timestamp: str | None = None,
    ) -> bool:
        """Validate safety invariants and copy server_dir into a fresh timestamped folder."""
        if self._in_flight:
            self.backup_finished.emit(
                StandaloneBackupResult(
                    success=False,
                    message="A backup is already running.",
                    skipped_reason="in_flight",
                )
            )
            return False

        if server_running:
            self.backup_finished.emit(
                StandaloneBackupResult(
                    success=False,
                    message="Stop the server before creating a backup snapshot.",
                    skipped_reason="server_running",
                )
            )
            return False

        if port_listening is True:
            self.backup_finished.emit(
                StandaloneBackupResult(
                    success=False,
                    message=f"Port {profile.port} is still listening; wait until stopped before backing up.",
                    skipped_reason="port_listening",
                )
            )
            return False

        source_dir = Path(profile.server_dir)
        try:
            src_st = os.lstat(source_dir)
        except OSError as exc:
            self.backup_finished.emit(
                StandaloneBackupResult(
                    success=False,
                    message=f"Server directory unavailable: {exc}",
                    skipped_reason="missing_source",
                )
            )
            return False
        if stat.S_ISLNK(src_st.st_mode) or not stat.S_ISDIR(src_st.st_mode):
            self.backup_finished.emit(
                StandaloneBackupResult(
                    success=False,
                    message="Refusing to back up a symlinked or non-directory server path.",
                    skipped_reason="unsafe_source",
                )
            )
            return False

        backup_root = default_standalone_backup_root(
            profile, base_dir=self._default_backup_base
        )
        if backup_root.is_symlink():
            self.backup_finished.emit(
                StandaloneBackupResult(
                    success=False,
                    message="Refusing to back up into a symlinked backup folder.",
                    skipped_reason="unsafe_destination",
                )
            )
            return False

        try:
            backup_root.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            self.backup_finished.emit(
                StandaloneBackupResult(
                    success=False,
                    message=f"Unable to create backup folder: {exc}",
                    skipped_reason="destination_error",
                )
            )
            return False

        src_real = os.path.realpath(source_dir)
        root_real = os.path.realpath(backup_root)
        try:
            if os.path.commonpath([src_real, root_real]) == src_real:
                self.backup_finished.emit(
                    StandaloneBackupResult(
                        success=False,
                        message="Backup folder cannot be inside the server directory.",
                        skipped_reason="recursive_destination",
                    )
                )
                return False
        except ValueError:
            pass

        avail = self._available_bytes_fn(backup_root)
        if avail is not None and avail < self._min_free_bytes:
            self.backup_finished.emit(
                StandaloneBackupResult(
                    success=False,
                    message="Low disk space on backup destination; backup skipped for safety.",
                    skipped_reason="low_disk",
                )
            )
            return False

        stamp = (timestamp or datetime.now().strftime("%Y%m%d-%H%M%S")).strip()
        if not stamp or "/" in stamp or "\\" in stamp or ".." in stamp:
            self.backup_finished.emit(
                StandaloneBackupResult(
                    success=False,
                    message="Invalid snapshot timestamp.",
                    skipped_reason="invalid_timestamp",
                )
            )
            return False

        dest = backup_root / stamp
        if dest.exists() or dest.is_symlink():
            self.backup_finished.emit(
                StandaloneBackupResult(
                    success=False,
                    message=f"Snapshot {stamp} already exists; refusing to overwrite.",
                    skipped_reason="snapshot_exists",
                )
            )
            return False

        self._in_flight = True

        def on_done(result: CommandResult) -> None:
            self._in_flight = False
            if result.succeeded:
                pruned = prune_old_standalone_snapshots(
                    backup_root,
                    self._retention_count,
                    protected_path=dest,
                )
                message = f"Backup created: {dest.name}"
                if pruned:
                    noun = "snapshot" if len(pruned) == 1 else "snapshots"
                    message += f" (pruned {len(pruned)} old {noun})"
                self.backup_finished.emit(
                    StandaloneBackupResult(
                        success=True,
                        snapshot_path=str(dest),
                        message=message,
                    )
                )
            else:
                self.backup_finished.emit(
                    StandaloneBackupResult(
                        success=False,
                        snapshot_path=str(dest),
                        message=result.stderr.strip() or "Backup copy failed.",
                        skipped_reason="copy_failed",
                    )
                )

        # Strictly allowlisted non-destructive reflink copy to a new folder.
        return self._runner.run(
            "cp",
            ["-a", "--reflink=auto", "-T", "--", str(source_dir), str(dest)],
            on_done,
            timeout_ms=300000,
        )

    def cleanup(self) -> None:
        self._runner.terminate_all()
        self._in_flight = False
