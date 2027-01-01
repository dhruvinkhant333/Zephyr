"""Non-destructive safe world restore with hard preflight checks and automatic rollback."""

from datetime import datetime
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tarfile
from typing import Callable

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal

from zephyr.core.backup import LOW_DISK_THRESHOLD_BYTES
from zephyr.core.backup_verify import (
    _check_safe_subpath,
    _is_within_root,
    read_path_available_bytes,
    verify_backup_snapshot,
)
from zephyr.core.process import ALLOWED_EXECUTABLES, format_bytes
from zephyr.models.backup_status import BackupVerificationState
from zephyr.models.restore import SafeRestorePlan, SafeRestoreResult

_TIMESTAMP_STAMP_RE = re.compile(r"^\d{8}-\d{6}$")
_COPY_TIMEOUT_SECONDS = 300

CopyFn = Callable[[Path, Path], tuple[bool, str]]


def _paths_overlap(a: Path, b: Path) -> bool:
    """Return True if two resolved paths are equal or one contains the other."""
    try:
        common = Path(os.path.commonpath([str(a), str(b)]))
    except ValueError:
        return False
    return common == a or common == b


def _inspect_real_directory(path: Path, label: str) -> tuple[Path | None, str]:
    """Ensure `path` exists, is not a symlink, and is a directory."""
    try:
        lst = os.lstat(path)
    except FileNotFoundError:
        return None, f"{label} does not exist: {path}"
    except OSError as exc:
        return None, f"{label} is inaccessible: {exc}"

    if stat.S_ISLNK(lst.st_mode):
        return None, f"{label} must not be a symlink: {path}"
    if not stat.S_ISDIR(lst.st_mode):
        return None, f"{label} must be a directory: {path}"

    try:
        resolved = path.resolve(strict=True)
    except OSError as exc:
        return None, f"Unable to resolve {label}: {exc}"
    return resolved, ""


def _inspect_real_snapshot(path: Path, label: str) -> tuple[Path | None, str]:
    """Ensure snapshot exists, is not a symlink, and is a directory or .tar.gz regular file."""
    try:
        lst = os.lstat(path)
    except FileNotFoundError:
        return None, f"{label} does not exist: {path}"
    except OSError as exc:
        return None, f"{label} is inaccessible: {exc}"

    if stat.S_ISLNK(lst.st_mode):
        return None, f"{label} must not be a symlink: {path}"
    if not (
        stat.S_ISDIR(lst.st_mode)
        or (stat.S_ISREG(lst.st_mode) and path.name.endswith(".tar.gz"))
    ):
        return None, f"{label} must be a directory or .tar.gz archive: {path}"

    try:
        resolved = path.resolve(strict=True)
    except OSError as exc:
        return None, f"Unable to resolve {label}: {exc}"
    return resolved, ""


def _extract_tar_gz_safe(archive_path: Path, target_dir: Path) -> tuple[bool, str]:
    """Extract a verified .tar.gz snapshot archive safely without traversal or links."""
    try:
        target_dir.mkdir(parents=False, exist_ok=False)
        with tarfile.open(archive_path, mode="r:gz") as tf:
            for member in tf.getmembers():
                raw = member.name.replace("\\", "/")
                if raw.startswith("/") or ".." in Path(raw).parts:
                    return False, f"Unsafe archive path rejected: {raw}"
                if member.issym() or member.islnk() or member.isdev():
                    return False, f"Unsafe link/device entry rejected: {raw}"
            tf.extractall(path=target_dir, filter="data")
        return True, ""
    except (OSError, tarfile.TarError) as exc:
        return False, f"Failed to extract tar.gz archive: {exc}"


def _run_allowlisted_cp(
    snapshot_path: Path,
    target_dir: Path,
    *,
    timeout_sec: int = _COPY_TIMEOUT_SECONDS,
) -> tuple[bool, str]:
    """Restore a verified snapshot directory via allowlisted `cp` or safe tar.gz extraction."""
    if snapshot_path.is_file() and snapshot_path.name.endswith(".tar.gz"):
        return _extract_tar_gz_safe(snapshot_path, target_dir)

    program = "cp"
    if program not in ALLOWED_EXECUTABLES:
        return False, f"Executable '{program}' is not allowlisted."

    cmd = [
        program,
        "-a",
        "--reflink=auto",
        "-T",
        "--",
        str(snapshot_path),
        str(target_dir),
    ]
    try:
        proc = subprocess.run(
            cmd,
            shell=False,
            capture_output=True,
            text=True,
            timeout=timeout_sec,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return False, "Restore copy timed out."
    except OSError as exc:
        return False, f"Unable to execute cp: {exc}"

    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip()
        return False, err or f"cp exited with status {proc.returncode}."
    return True, ""


def _rollback_after_copy_failure(
    target_dir: Path,
    safety_backup_path: Path,
    expected_parent: Path,
) -> tuple[bool, str]:
    """Clean any partial restored target and atomically restore the safety copy."""
    try:
        resolved_parent = expected_parent.resolve(strict=True)
    except OSError as exc:
        return False, f"Unable to resolve parent directory during rollback: {exc}"

    try:
        lst = os.lstat(target_dir)
    except FileNotFoundError:
        lst = None
    except OSError as exc:
        return False, f"Unable to inspect partial target during rollback: {exc}"

    if lst is not None:
        if stat.S_ISLNK(lst.st_mode):
            return (
                False,
                f"Refusing to remove unexpected symlink at {target_dir} during rollback.",
            )
        try:
            resolved_target = target_dir.resolve(strict=True)
        except OSError as exc:
            return False, f"Unable to resolve partial target during rollback: {exc}"
        if resolved_target.parent != resolved_parent or resolved_target == resolved_parent:
            return (
                False,
                f"Refusing to remove partial target outside {resolved_parent}.",
            )
        try:
            if stat.S_ISDIR(lst.st_mode):
                shutil.rmtree(resolved_target)
            else:
                os.unlink(resolved_target)
        except OSError as exc:
            return False, f"Failed to clean partial restored directory: {exc}"

    try:
        safety_lst = os.lstat(safety_backup_path)
    except OSError as exc:
        return False, f"Safety backup missing during rollback: {exc}"
    if stat.S_ISLNK(safety_lst.st_mode):
        return False, f"Refusing to restore symlinked safety backup: {safety_backup_path}"

    try:
        os.rename(safety_backup_path, target_dir)
    except OSError as exc:
        return False, f"Failed to move safety backup back to {target_dir}: {exc}"

    return True, ""


def validate_safe_restore_plan(
    *,
    snapshot_path: Path | str,
    target_dir: Path | str,
    backup_root: Path | str,
    is_running: bool,
    port_listening: bool | None,
    available_bytes_fn: Callable[[Path], int | None] | None = None,
    min_free_bytes: int = LOW_DISK_THRESHOLD_BYTES,
    timestamp: str | None = None,
    estimated_bytes: int | None = None,
) -> tuple[SafeRestorePlan | None, str]:
    """Validate all hard safety invariants before allowing a restore."""
    if is_running:
        return None, "Stop the server before restoring a snapshot."
    if port_listening is True:
        return None, "Minecraft port is still listening; wait until stopped before restoring."

    if not str(snapshot_path).strip():
        return None, "Snapshot path is required."
    if not str(target_dir).strip():
        return None, "Target directory path is required."
    if not str(backup_root).strip():
        return None, "Backup root directory is required."

    snap = Path(snapshot_path)
    target = Path(target_dir)
    b_root = Path(backup_root)

    resolved_backup_root, err = _inspect_real_directory(b_root, "Backup root")
    if resolved_backup_root is None:
        return None, err

    resolved_snap, err = _inspect_real_snapshot(snap, "Snapshot")
    if resolved_snap is None:
        return None, err

    resolved_target, err = _inspect_real_directory(target, "Target directory")
    if resolved_target is None:
        return None, err

    if resolved_target.parent == resolved_target:
        return None, "Refusing to restore over the filesystem root directory."

    # Snapshot must resolve strictly inside backup_root and have no escaping symlink segments.
    if resolved_snap == resolved_backup_root or not _is_within_root(
        resolved_backup_root, resolved_snap
    ):
        return None, "Snapshot path must reside strictly inside the configured backup root."

    try:
        snap.relative_to(b_root)
    except ValueError:
        pass
    else:
        sub_ok, sub_reason = _check_safe_subpath(b_root, snap)
        if not sub_ok:
            return None, f"Snapshot path failed symlink safety check ({sub_reason})."

    # Target directory must not overlap backup_root or snapshot_path.
    if _paths_overlap(resolved_target, resolved_backup_root):
        return None, "Target directory must not overlap the backup root."
    if _paths_overlap(resolved_target, resolved_snap):
        return None, "Target directory must not overlap the snapshot directory."

    # Run existing structural verifier (includes MC 26.x dimensions/minecraft/overworld/region/).
    verification = verify_backup_snapshot(
        resolved_snap,
        backup_name=resolved_snap.name,
        size_bytes=estimated_bytes,
    )
    if verification.state != BackupVerificationState.VERIFIED_STRUCTURE:
        return None, f"Snapshot verification failed: {verification.summary}"

    # Verify destination filesystem free space meets the safety threshold.
    avail_fn = available_bytes_fn or read_path_available_bytes
    avail = avail_fn(resolved_target.parent)
    if avail is None:
        return None, "Unable to determine free disk space on the destination filesystem."
    if avail < max(0, int(min_free_bytes)):
        return (
            None,
            f"Insufficient free disk space on destination ({format_bytes(avail)} free; "
            f"at least {format_bytes(min_free_bytes)} required).",
        )

    # Compute a non-existing sibling safety copy path.
    stamp = (timestamp or datetime.now().strftime("%Y%m%d-%H%M%S")).strip()
    if not _TIMESTAMP_STAMP_RE.fullmatch(stamp):
        return None, "Invalid safety backup timestamp (expected YYYYMMDD-HHMMSS)."

    safety_path = resolved_target.parent / f"{resolved_target.name}.pre-restore-{stamp}"
    if safety_path.exists() or safety_path.is_symlink():
        return (
            None,
            f"Safety backup path already exists; refusing to overwrite: {safety_path}",
        )

    warnings = list(verification.warnings)
    if verification.layout_type == "full_server_nested":
        warnings.append(
            "Snapshot uses nested server/ layout; verify server folder contents after restore."
        )

    return (
        SafeRestorePlan(
            snapshot_path=str(resolved_snap),
            target_dir=str(resolved_target),
            safety_backup_path=str(safety_path),
            verified_structure=True,
            estimated_bytes=estimated_bytes,
            warnings=tuple(warnings),
        ),
        "",
    )


def execute_safe_restore(
    *,
    snapshot_path: Path | str,
    target_dir: Path | str,
    backup_root: Path | str,
    is_running: bool,
    port_listening: bool | None,
    available_bytes_fn: Callable[[Path], int | None] | None = None,
    min_free_bytes: int = LOW_DISK_THRESHOLD_BYTES,
    timestamp: str | None = None,
    estimated_bytes: int | None = None,
    copy_fn: CopyFn | None = None,
) -> SafeRestoreResult:
    """Re-validate, preserve live target aside, copy snapshot, and roll back on failure."""
    plan, err = validate_safe_restore_plan(
        snapshot_path=snapshot_path,
        target_dir=target_dir,
        backup_root=backup_root,
        is_running=is_running,
        port_listening=port_listening,
        available_bytes_fn=available_bytes_fn,
        min_free_bytes=min_free_bytes,
        timestamp=timestamp,
        estimated_bytes=estimated_bytes,
    )
    if plan is None:
        return SafeRestoreResult(
            success=False,
            restored_from=str(snapshot_path),
            target_dir=str(target_dir),
            safety_backup_path="",
            rolled_back=False,
            message=err,
            error=err,
        )

    snap = Path(plan.snapshot_path)
    target = Path(plan.target_dir)
    safety_path = Path(plan.safety_backup_path)

    # Atomic rename preserves existing world/server directory before any copy begins.
    try:
        os.rename(target, safety_path)
    except OSError as exc:
        err_msg = f"Failed to preserve current directory as safety copy: {exc}"
        return SafeRestoreResult(
            success=False,
            restored_from=str(snap),
            target_dir=str(target),
            safety_backup_path=str(safety_path),
            rolled_back=False,
            message=err_msg,
            error=err_msg,
        )

    runner = copy_fn or _run_allowlisted_cp
    copy_ok = False
    copy_err = ""
    try:
        copy_ok, copy_err = runner(snap, target)
    except Exception as exc:
        copy_ok = False
        copy_err = str(exc) or exc.__class__.__name__

    if copy_ok:
        try:
            restored_lst = os.lstat(target)
        except OSError as exc:
            copy_ok = False
            copy_err = f"Restored directory missing after copy: {exc}"
        else:
            if stat.S_ISLNK(restored_lst.st_mode) or not stat.S_ISDIR(
                restored_lst.st_mode
            ):
                copy_ok = False
                copy_err = "Restored target is not a real directory after copy."

    if not copy_ok:
        rolled_back, rb_err = _rollback_after_copy_failure(
            target, safety_path, target.parent
        )
        if rolled_back:
            msg = (
                f"Restore failed and your original world was automatically rolled back. "
                f"Reason: {copy_err or 'copy failed'}"
            )
            return SafeRestoreResult(
                success=False,
                restored_from=str(snap),
                target_dir=str(target),
                safety_backup_path=str(safety_path),
                rolled_back=True,
                message=msg,
                error=copy_err or "copy failed",
            )
        msg = (
            f"Restore failed ({copy_err or 'copy failed'}) and automatic rollback could not "
            f"complete ({rb_err}). Your previous world is preserved at {safety_path}."
        )
        return SafeRestoreResult(
            success=False,
            restored_from=str(snap),
            target_dir=str(target),
            safety_backup_path=str(safety_path),
            rolled_back=False,
            message=msg,
            error=f"{copy_err or 'copy failed'}; rollback error: {rb_err}",
        )

    return SafeRestoreResult(
        success=True,
        restored_from=str(snap),
        target_dir=str(target),
        safety_backup_path=str(safety_path),
        rolled_back=False,
        message=(
            f"Restored snapshot {snap.name}. "
            f"Previous world preserved at {safety_path}."
        ),
        error="",
    )


class _SafeRestoreSignals(QObject):
    finished = Signal(object)


class _SafeRestoreRunnable(QRunnable):
    def __init__(
        self,
        kwargs: dict[str, object],
        signals: _SafeRestoreSignals,
    ) -> None:
        super().__init__()
        self._kwargs = kwargs
        self._signals = signals
        self.setAutoDelete(True)

    def run(self) -> None:
        try:
            result = execute_safe_restore(**self._kwargs)  # type: ignore[arg-type]
        except Exception as exc:
            result = SafeRestoreResult(
                success=False,
                restored_from=str(self._kwargs.get("snapshot_path", "")),
                target_dir=str(self._kwargs.get("target_dir", "")),
                rolled_back=False,
                message=f"Unexpected restore error: {exc}",
                error=str(exc),
            )
        try:
            self._signals.finished.emit(result)
        except RuntimeError:
            pass


class SafeRestoreService(QObject):
    """Runs non-destructive restores off the UI thread via a single-worker QThreadPool."""

    restore_finished = Signal(object)

    def __init__(
        self,
        parent: QObject | None = None,
        *,
        available_bytes_fn: Callable[[Path], int | None] | None = None,
        min_free_bytes: int = LOW_DISK_THRESHOLD_BYTES,
        copy_fn: CopyFn | None = None,
    ) -> None:
        super().__init__(parent)
        self._available_bytes_fn = available_bytes_fn
        self._min_free_bytes = max(0, int(min_free_bytes))
        self._copy_fn = copy_fn
        self._in_flight = False
        self._shutting_down = False
        self._signals = _SafeRestoreSignals(self)
        self._signals.finished.connect(self._on_worker_finished)
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(1)

    @property
    def is_running(self) -> bool:
        return self._in_flight

    @property
    def has_running_tasks(self) -> bool:
        return self._in_flight

    def start_restore(
        self,
        *,
        snapshot_path: Path | str,
        target_dir: Path | str,
        backup_root: Path | str,
        is_running: bool,
        port_listening: bool | None,
        timestamp: str | None = None,
        estimated_bytes: int | None = None,
    ) -> bool:
        """Queue a non-destructive safe restore on the single background worker."""
        if self._shutting_down or self._in_flight:
            return False

        self._in_flight = True
        kwargs: dict[str, object] = {
            "snapshot_path": snapshot_path,
            "target_dir": target_dir,
            "backup_root": backup_root,
            "is_running": is_running,
            "port_listening": port_listening,
            "available_bytes_fn": self._available_bytes_fn,
            "min_free_bytes": self._min_free_bytes,
            "timestamp": timestamp,
            "estimated_bytes": estimated_bytes,
            "copy_fn": self._copy_fn,
        }
        self._pool.start(_SafeRestoreRunnable(kwargs, self._signals))
        return True

    def _on_worker_finished(self, result: SafeRestoreResult) -> None:
        self._in_flight = False
        if not self._shutting_down:
            self.restore_finished.emit(result)

    def cleanup(self) -> None:
        self._shutting_down = True
        self._pool.clear()
        if self._pool.waitForDone(5000):
            self._in_flight = False
