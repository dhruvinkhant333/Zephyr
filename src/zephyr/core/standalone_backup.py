"""Non-destructive standalone backup service (reflink or tar.gz) for managed_process profiles."""

from datetime import datetime
import fnmatch
import os
from pathlib import Path
import re
import shutil
import stat
import tarfile

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal

from zephyr.core.backup import LOW_DISK_THRESHOLD_BYTES
from zephyr.core.backup_verify import _is_within_root, read_path_available_bytes
from zephyr.core.process import AsyncCommandRunner, CommandResult
from zephyr.models.profile import ServerProfile, validate_profile_id
from zephyr.models.settings import (
    DEFAULT_BACKUP_COMPRESSION,
    DEFAULT_BACKUP_EXCLUDE_PATTERNS,
    DEFAULT_BACKUP_MAX_STORAGE_GIB,
    DEFAULT_BACKUP_SCOPE,
    DEFAULT_STANDALONE_BACKUP_RETENTION,
    MAX_BACKUP_MAX_STORAGE_GIB,
    MAX_STANDALONE_BACKUP_RETENTION,
    MIN_BACKUP_MAX_STORAGE_GIB,
    MIN_STANDALONE_BACKUP_RETENTION,
    VALID_BACKUP_COMPRESSIONS,
    VALID_BACKUP_SCOPES,
)
from zephyr.models.tunnel import StandaloneBackupResult

_SNAPSHOT_DIR_RE = re.compile(r"^\d{8}-\d{6}$")
_SNAPSHOT_TAR_RE = re.compile(r"^\d{8}-\d{6}\.tar\.gz$")

FORBIDDEN_BACKUP_FILENAMES = frozenset({
    "offline-utils-auth.json",
    "offline-utils.json",
    "playit.toml",
})

WORLD_ONLY_CONFIG_FILES = frozenset({
    "server.properties",
    "whitelist.json",
    "ops.json",
    "banned-players.json",
    "banned-ips.json",
})

WORLD_ONLY_DEFAULT_EXCLUDES = frozenset({
    "libraries",
    "versions",
    "cache",
    "logs",
    "crash-reports",
    "bundler",
    ".mixin.out",
})


def _clamp_retention_count(keep_count: int) -> int:
    if isinstance(keep_count, bool) or not isinstance(keep_count, int):
        return DEFAULT_STANDALONE_BACKUP_RETENTION
    return max(MIN_STANDALONE_BACKUP_RETENTION, min(keep_count, MAX_STANDALONE_BACKUP_RETENTION))


def _clamp_max_storage_gib(max_gib: int) -> int:
    if isinstance(max_gib, bool) or not isinstance(max_gib, int):
        return DEFAULT_BACKUP_MAX_STORAGE_GIB
    return max(MIN_BACKUP_MAX_STORAGE_GIB, min(max_gib, MAX_BACKUP_MAX_STORAGE_GIB))


def parse_exclude_patterns(raw: str | tuple[str, ...] | list[str]) -> tuple[str, ...]:
    """Parse safe comma-separated folder/file exclude patterns (no path traversal)."""
    if isinstance(raw, (tuple, list)):
        parts = [str(p) for p in raw]
    elif isinstance(raw, str):
        parts = raw.split(",")
    else:
        return ()

    cleaned: list[str] = []
    for part in parts:
        item = part.strip()
        if not item or item in {".", ".."} or "/" in item or "\\" in item:
            continue
        if item not in cleaned:
            cleaned.append(item)
    return tuple(cleaned[:32])


def _matches_exclude(name: str, patterns: tuple[str, ...]) -> bool:
    if name.lower() in FORBIDDEN_BACKUP_FILENAMES:
        return True
    for pat in patterns:
        if name == pat or fnmatch.fnmatch(name, pat):
            return True
    return False


def _is_world_dir(path: Path) -> bool:
    try:
        if path.is_symlink() or not path.is_dir():
            return False
        lvl = path / "level.dat"
        return lvl.is_file() and not lvl.is_symlink()
    except OSError:
        return False


def collect_backup_items(
    source_dir: Path,
    *,
    scope: str = DEFAULT_BACKUP_SCOPE,
    exclude_patterns: tuple[str, ...] = (),
) -> list[tuple[Path, str]]:
    """Return top-level (src_path, rel_name) items selected for backup without following symlinks."""
    resolved_scope = scope if scope in VALID_BACKUP_SCOPES else DEFAULT_BACKUP_SCOPE
    effective_excludes = (
        tuple(dict.fromkeys((*WORLD_ONLY_DEFAULT_EXCLUDES, *exclude_patterns)))
        if resolved_scope == "world_only"
        else exclude_patterns
    )
    items: list[tuple[Path, str]] = []
    try:
        entries = sorted(os.scandir(source_dir), key=lambda e: e.name)
    except OSError:
        return []

    for entry in entries:
        name = entry.name
        if _matches_exclude(name, effective_excludes):
            continue
        try:
            if entry.is_symlink():
                continue
            is_dir = entry.is_dir(follow_symlinks=False)
            is_file = entry.is_file(follow_symlinks=False)
        except OSError:
            continue

        entry_path = source_dir / name
        if resolved_scope == "world_only":
            if is_dir and _is_world_dir(entry_path):
                items.append((entry_path, name))
            elif is_file and name in WORLD_ONLY_CONFIG_FILES:
                items.append((entry_path, name))
        else:
            if is_dir or is_file:
                items.append((entry_path, name))
    return items


def _snapshot_size_bytes(path: Path) -> int:
    """Compute snapshot size safely without following symlinks."""
    try:
        lst = os.lstat(path)
    except OSError:
        return 0
    if stat.S_ISLNK(lst.st_mode):
        return 0
    if stat.S_ISREG(lst.st_mode):
        return max(0, lst.st_size)
    if not stat.S_ISDIR(lst.st_mode):
        return 0

    total = 0
    stack = [path]
    while stack:
        cur = stack.pop()
        try:
            with os.scandir(cur) as it:
                for entry in it:
                    try:
                        if entry.is_symlink():
                            continue
                        st = entry.stat(follow_symlinks=False)
                        if stat.S_ISDIR(st.st_mode):
                            stack.append(Path(entry.path))
                        elif stat.S_ISREG(st.st_mode):
                            total += max(0, st.st_size)
                    except OSError:
                        continue
        except OSError:
            continue
    return total


def _snapshot_sort_key(name: str) -> str:
    return name.removesuffix(".tar.gz")


def _remove_snapshot_entry(resolved: Path, root_resolved: Path) -> bool:
    if resolved.parent != root_resolved or resolved == root_resolved:
        return False
    try:
        lst = os.lstat(resolved)
    except OSError:
        return False
    if stat.S_ISLNK(lst.st_mode):
        return False
    try:
        if stat.S_ISDIR(lst.st_mode):
            shutil.rmtree(resolved)
            return True
        if stat.S_ISREG(lst.st_mode):
            os.unlink(resolved)
            return True
    except OSError:
        return False
    return False


def delete_backup_snapshot(
    snapshot_path: Path | str,
    backup_root: Path | str,
) -> tuple[bool, str]:
    """Safely delete a single snapshot directory or .tar.gz archive strictly inside backup_root."""
    if not str(snapshot_path).strip() or not str(backup_root).strip():
        return False, "Snapshot path and backup root are required."

    root_path = Path(backup_root)
    snap_path = Path(snapshot_path)
    try:
        root_lst = os.lstat(root_path)
    except OSError as exc:
        return False, f"Backup root is inaccessible: {exc}"
    if stat.S_ISLNK(root_lst.st_mode) or not stat.S_ISDIR(root_lst.st_mode):
        return False, "Refusing to delete inside a symlinked or invalid backup root."

    try:
        snap_lst = os.lstat(snap_path)
    except FileNotFoundError:
        return False, "Snapshot no longer exists."
    except OSError as exc:
        return False, f"Snapshot is inaccessible: {exc}"

    if stat.S_ISLNK(snap_lst.st_mode):
        return False, "Refusing to delete a symlinked snapshot path."
    if not (stat.S_ISDIR(snap_lst.st_mode) or stat.S_ISREG(snap_lst.st_mode)):
        return False, "Snapshot must be a regular directory or archive file."
    if stat.S_ISREG(snap_lst.st_mode) and not snap_path.name.endswith(".tar.gz"):
        return False, "Refusing to delete a non-archive file."

    try:
        root_resolved = root_path.resolve(strict=True)
        snap_resolved = snap_path.resolve(strict=True)
    except OSError as exc:
        return False, f"Unable to resolve backup paths: {exc}"

    if snap_resolved == root_resolved or not _is_within_root(root_resolved, snap_resolved):
        return False, "Refusing to delete a path outside the configured backup folder."

    # Also verify no parent segment between root and snap is a symlink.
    try:
        rel_parts = snap_path.relative_to(root_path).parts
    except ValueError:
        try:
            rel_parts = snap_resolved.relative_to(root_resolved).parts
        except ValueError:
            return False, "Snapshot is outside the configured backup folder."
    cur = root_resolved
    for part in rel_parts:
        cur = cur / part
        try:
            if os.path.islink(cur):
                return False, "Refusing to traverse symlink inside backup folder."
        except OSError:
            return False, "Unable to inspect snapshot path."

    try:
        if stat.S_ISDIR(snap_lst.st_mode):
            shutil.rmtree(snap_resolved)
        else:
            os.unlink(snap_resolved)
    except OSError as exc:
        return False, f"Failed to delete snapshot: {exc}"

    return True, f"Deleted snapshot: {snap_path.name}"


def prune_old_standalone_snapshots(
    backup_root: Path,
    keep_count: int,
    protected_path: Path | None = None,
    *,
    max_storage_gib: int = 0,
) -> tuple[str, ...]:
    """Remove the oldest timestamped snapshots beyond keep_count and/or max_storage_gib.

    Only direct, non-symlink child directories matching ``YYYYMMDD-HHMMSS`` or
    regular archive files matching ``YYYYMMDD-HHMMSS.tar.gz`` are considered.
    ``protected_path`` and any non-matching entries are never removed.
    """
    max_bytes = _clamp_max_storage_gib(max_storage_gib) * (1024 ** 3)
    if keep_count <= 0 and max_bytes <= 0:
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
                is_dir_match = bool(_SNAPSHOT_DIR_RE.fullmatch(entry.name))
                is_tar_match = bool(_SNAPSHOT_TAR_RE.fullmatch(entry.name))
                if not (is_dir_match or is_tar_match):
                    continue
                try:
                    if entry.is_symlink():
                        continue
                    if is_dir_match and not entry.is_dir(follow_symlinks=False):
                        continue
                    if is_tar_match and not entry.is_file(follow_symlinks=False):
                        continue
                except OSError:
                    continue
                candidates.append(root_resolved / entry.name)
    except OSError:
        return ()

    candidates.sort(key=lambda p: _snapshot_sort_key(p.name))
    removed: list[str] = []
    remaining: list[Path] = list(candidates)

    # 1. Enforce retention count
    if keep_count > 0 and len(remaining) > keep_count:
        excess = len(remaining) - keep_count
        to_check = list(remaining[:excess])
        for candidate in to_check:
            try:
                if candidate.is_symlink():
                    continue
                resolved = candidate.resolve(strict=True)
            except OSError:
                continue
            if protected_resolved is not None and resolved == protected_resolved:
                continue
            if _remove_snapshot_entry(resolved, root_resolved):
                removed.append(candidate.name)
                if candidate in remaining:
                    remaining.remove(candidate)

    # 2. Enforce optional total storage cap (GiB)
    if max_bytes > 0 and remaining:
        sizes = {p: _snapshot_size_bytes(p) for p in remaining}
        total_bytes = sum(sizes.values())
        for candidate in list(remaining):
            if total_bytes <= max_bytes:
                break
            try:
                if candidate.is_symlink():
                    continue
                resolved = candidate.resolve(strict=True)
            except OSError:
                continue
            if protected_resolved is not None and resolved == protected_resolved:
                continue
            if _remove_snapshot_entry(resolved, root_resolved):
                removed.append(candidate.name)
                total_bytes -= sizes.get(candidate, 0)
                remaining.remove(candidate)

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


def _copy_selective_dir(
    source_dir: Path,
    dest_dir: Path,
    *,
    scope: str,
    exclude_patterns: tuple[str, ...],
) -> tuple[bool, str]:
    """Copy selected server items safely without symlinks or forbidden secret files."""
    items = collect_backup_items(
        source_dir,
        scope=scope,
        exclude_patterns=exclude_patterns,
    )
    if not items:
        return False, "No files matched the selected backup scope and exclude patterns."

    dest_parent = dest_dir.parent
    tmp_dir = dest_parent / f".{dest_dir.name}.tmp"
    if tmp_dir.exists() or tmp_dir.is_symlink():
        try:
            if tmp_dir.is_symlink() or tmp_dir.is_file():
                os.unlink(tmp_dir)
            else:
                shutil.rmtree(tmp_dir)
        except OSError as exc:
            return False, f"Unable to prepare temporary backup folder: {exc}"

    effective_excludes = (
        tuple(dict.fromkeys((*WORLD_ONLY_DEFAULT_EXCLUDES, *exclude_patterns)))
        if scope == "world_only"
        else exclude_patterns
    )

    def _ignore(_cur_dir: str, names: list[str]) -> set[str]:
        ignored: set[str] = set()
        for nm in names:
            if _matches_exclude(nm, effective_excludes):
                ignored.add(nm)
        return ignored

    try:
        tmp_dir.mkdir(parents=False, exist_ok=False)
        for src_item, rel_name in items:
            target_item = tmp_dir / rel_name
            if src_item.is_dir():
                shutil.copytree(
                    src_item,
                    target_item,
                    symlinks=False,
                    ignore=_ignore,
                    ignore_dangling_symlinks=True,
                )
            else:
                shutil.copy2(src_item, target_item, follow_symlinks=False)
        os.rename(tmp_dir, dest_dir)
        return True, ""
    except OSError as exc:
        if tmp_dir.exists():
            shutil.rmtree(tmp_dir, ignore_errors=True)
        return False, f"Backup copy failed: {exc}"


def _archive_tar_gz(
    source_dir: Path,
    dest_file: Path,
    *,
    scope: str,
    exclude_patterns: tuple[str, ...],
) -> tuple[bool, str]:
    """Create a compressed .tar.gz archive atomically without symlinks or secret files."""
    items = collect_backup_items(
        source_dir,
        scope=scope,
        exclude_patterns=exclude_patterns,
    )
    if not items:
        return False, "No files matched the selected backup scope and exclude patterns."

    effective_excludes = (
        tuple(dict.fromkeys((*WORLD_ONLY_DEFAULT_EXCLUDES, *exclude_patterns)))
        if scope == "world_only"
        else exclude_patterns
    )

    def _tar_filter(info: tarfile.TarInfo) -> tarfile.TarInfo | None:
        base = os.path.basename(info.name.rstrip("/"))
        if info.issym() or info.islnk():
            return None
        if base and _matches_exclude(base, effective_excludes):
            return None
        return info

    tmp_file = dest_file.parent / f".{dest_file.name}.tmp"
    try:
        if tmp_file.exists() or tmp_file.is_symlink():
            os.unlink(tmp_file)
        with tarfile.open(tmp_file, mode="w:gz") as tf:
            for src_item, rel_name in items:
                tf.add(src_item, arcname=rel_name, recursive=True, filter=_tar_filter)
        os.replace(tmp_file, dest_file)
        return True, ""
    except (OSError, tarfile.TarError) as exc:
        if tmp_file.exists():
            try:
                os.unlink(tmp_file)
            except OSError:
                pass
        return False, f"Backup archive failed: {exc}"


class _BackupWorkerSignals(QObject):
    finished = Signal(bool, str)


class _PythonBackupRunnable(QRunnable):
    def __init__(
        self,
        *,
        source_dir: Path,
        dest: Path,
        scope: str,
        compression: str,
        exclude_patterns: tuple[str, ...],
        signals: _BackupWorkerSignals,
    ):
        super().__init__()
        self._source_dir = source_dir
        self._dest = dest
        self._scope = scope
        self._compression = compression
        self._exclude_patterns = exclude_patterns
        self._signals = signals
        self.setAutoDelete(True)

    def run(self) -> None:
        try:
            if self._compression == "tar_gz":
                ok, err = _archive_tar_gz(
                    self._source_dir,
                    self._dest,
                    scope=self._scope,
                    exclude_patterns=self._exclude_patterns,
                )
            else:
                ok, err = _copy_selective_dir(
                    self._source_dir,
                    self._dest,
                    scope=self._scope,
                    exclude_patterns=self._exclude_patterns,
                )
        except Exception as exc:
            ok, err = False, f"Unexpected backup error: {exc}"
        try:
            self._signals.finished.emit(ok, err)
        except RuntimeError:
            pass


class StandaloneBackupService(QObject):
    """Creates non-destructive timestamped reflink copies or compressed .tar.gz archives."""

    backup_finished = Signal(object)

    def __init__(
        self,
        parent: QObject | None = None,
        *,
        default_backup_base: Path | None = None,
        min_free_bytes: int = LOW_DISK_THRESHOLD_BYTES,
        available_bytes_fn=None,
        retention_count: int = DEFAULT_STANDALONE_BACKUP_RETENTION,
        backup_scope: str = DEFAULT_BACKUP_SCOPE,
        backup_exclude_patterns: str = DEFAULT_BACKUP_EXCLUDE_PATTERNS,
        backup_max_storage_gib: int = DEFAULT_BACKUP_MAX_STORAGE_GIB,
        backup_compression: str = DEFAULT_BACKUP_COMPRESSION,
    ):
        super().__init__(parent)
        self._runner = AsyncCommandRunner(self)
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(1)
        self._default_backup_base = default_backup_base
        self._min_free_bytes = max(0, int(min_free_bytes))
        self._available_bytes_fn = available_bytes_fn or read_path_available_bytes
        self._retention_count = _clamp_retention_count(retention_count)
        self._backup_scope = (
            backup_scope if backup_scope in VALID_BACKUP_SCOPES else DEFAULT_BACKUP_SCOPE
        )
        self._exclude_patterns = parse_exclude_patterns(backup_exclude_patterns)
        self._max_storage_gib = _clamp_max_storage_gib(backup_max_storage_gib)
        self._backup_compression = (
            backup_compression
            if backup_compression in VALID_BACKUP_COMPRESSIONS
            else DEFAULT_BACKUP_COMPRESSION
        )
        self._in_flight = False
        self._active_signals: _BackupWorkerSignals | None = None

    @property
    def retention_count(self) -> int:
        return self._retention_count

    @property
    def backup_scope(self) -> str:
        return self._backup_scope

    @property
    def exclude_patterns(self) -> tuple[str, ...]:
        return self._exclude_patterns

    @property
    def max_storage_gib(self) -> int:
        return self._max_storage_gib

    @property
    def backup_compression(self) -> str:
        return self._backup_compression

    def set_retention_count(self, keep_count: int) -> None:
        self._retention_count = _clamp_retention_count(keep_count)

    def set_options(
        self,
        *,
        retention_count: int | None = None,
        backup_scope: str | None = None,
        backup_exclude_patterns: str | tuple[str, ...] | None = None,
        backup_max_storage_gib: int | None = None,
        backup_compression: str | None = None,
    ) -> None:
        if retention_count is not None:
            self._retention_count = _clamp_retention_count(retention_count)
        if backup_scope is not None:
            self._backup_scope = (
                backup_scope if backup_scope in VALID_BACKUP_SCOPES else DEFAULT_BACKUP_SCOPE
            )
        if backup_exclude_patterns is not None:
            self._exclude_patterns = parse_exclude_patterns(backup_exclude_patterns)
        if backup_max_storage_gib is not None:
            self._max_storage_gib = _clamp_max_storage_gib(backup_max_storage_gib)
        if backup_compression is not None:
            self._backup_compression = (
                backup_compression
                if backup_compression in VALID_BACKUP_COMPRESSIONS
                else DEFAULT_BACKUP_COMPRESSION
            )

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
        """Validate safety invariants and back up server_dir into a fresh timestamped snapshot."""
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

        is_tar = self._backup_compression == "tar_gz"
        dest = backup_root / (f"{stamp}.tar.gz" if is_tar else stamp)
        if dest.exists() or dest.is_symlink():
            self.backup_finished.emit(
                StandaloneBackupResult(
                    success=False,
                    message=f"Snapshot {dest.name} already exists; refusing to overwrite.",
                    skipped_reason="snapshot_exists",
                )
            )
            return False

        self._in_flight = True

        def finalize(ok: bool, err: str) -> None:
            self._in_flight = False
            self._active_signals = None
            if ok:
                pruned = prune_old_standalone_snapshots(
                    backup_root,
                    self._retention_count,
                    protected_path=dest,
                    max_storage_gib=self._max_storage_gib,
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
                        message=err or "Backup copy failed.",
                        skipped_reason="copy_failed",
                    )
                )

        # Use fast allowlisted reflink cp when doing an unfiltered full_server directory copy.
        if (
            not is_tar
            and self._backup_scope == "full_server"
            and not self._exclude_patterns
        ):
            return self._runner.run(
                "cp",
                ["-a", "--reflink=auto", "-T", "--", str(source_dir), str(dest)],
                lambda res: finalize(res.succeeded, res.stderr.strip()),
                timeout_ms=300000,
            )

        # Selective/excluded copy or tar.gz archive runs off the UI thread.
        signals = _BackupWorkerSignals(self)
        self._active_signals = signals
        signals.finished.connect(finalize)
        self._pool.start(
            _PythonBackupRunnable(
                source_dir=source_dir,
                dest=dest,
                scope=self._backup_scope,
                compression=self._backup_compression,
                exclude_patterns=self._exclude_patterns,
                signals=signals,
            )
        )
        return True

    def cleanup(self) -> None:
        self._runner.terminate_all()
        self._pool.clear()
        self._pool.waitForDone(5000)
        self._active_signals = None
        self._in_flight = False
