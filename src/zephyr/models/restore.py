"""Immutable domain models for non-destructive safe world restore."""

from dataclasses import dataclass


@dataclass(frozen=True)
class SafeRestorePlan:
    """Validated, read-only plan describing a non-destructive restore."""

    snapshot_path: str
    target_dir: str
    safety_backup_path: str
    verified_structure: bool
    estimated_bytes: int | None = None
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class SafeRestoreResult:
    """Outcome of executing (or refusing) a non-destructive safe restore."""

    success: bool
    restored_from: str = ""
    target_dir: str = ""
    safety_backup_path: str = ""
    rolled_back: bool = False
    message: str = ""
    error: str = ""
