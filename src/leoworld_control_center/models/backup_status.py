from dataclasses import dataclass, field


@dataclass(frozen=True)
class BackupTimerStatus:
    """Normalized systemd timer status for automated backups."""

    unit_name: str = "leoworld-backup.timer"
    description: str = ""
    load_state: str = "unknown"
    active_state: str = "unknown"
    sub_state: str = "unknown"
    unit_file_state: str = "unknown"
    next_elapse: str = ""
    last_trigger: str = ""
    result: str = ""

    @classmethod
    def from_properties(cls, props: dict[str, str]) -> "BackupTimerStatus":
        return cls(
            unit_name=props.get("Id", "leoworld-backup.timer")
            or "leoworld-backup.timer",
            description=props.get("Description", ""),
            load_state=props.get("LoadState", "unknown") or "unknown",
            active_state=props.get("ActiveState", "unknown") or "unknown",
            sub_state=props.get("SubState", "unknown") or "unknown",
            unit_file_state=props.get("UnitFileState", "unknown") or "unknown",
            next_elapse=props.get("NextElapseUSecRealtime", ""),
            last_trigger=props.get("LastTriggerUSec", ""),
            result=props.get("Result", ""),
        )


@dataclass(frozen=True)
class BackupServiceStatus:
    """Normalized systemd service status for backup executions."""

    unit_name: str = "leoworld-backup.service"
    description: str = ""
    load_state: str = "unknown"
    active_state: str = "unknown"
    sub_state: str = "unknown"
    unit_file_state: str = "unknown"
    active_enter_timestamp: str = ""
    inactive_enter_timestamp: str = ""
    exec_main_status: str = ""
    result: str = ""

    @property
    def last_execution(self) -> str:
        return (
            self.inactive_enter_timestamp
            or self.active_enter_timestamp
            or "—"
        )

    @classmethod
    def from_properties(cls, props: dict[str, str]) -> "BackupServiceStatus":
        return cls(
            unit_name=props.get("Id", "leoworld-backup.service")
            or "leoworld-backup.service",
            description=props.get("Description", ""),
            load_state=props.get("LoadState", "unknown") or "unknown",
            active_state=props.get("ActiveState", "unknown") or "unknown",
            sub_state=props.get("SubState", "unknown") or "unknown",
            unit_file_state=props.get("UnitFileState", "unknown") or "unknown",
            active_enter_timestamp=props.get("ActiveEnterTimestamp", ""),
            inactive_enter_timestamp=props.get("InactiveEnterTimestamp", ""),
            exec_main_status=props.get("ExecMainStatus", ""),
            result=props.get("Result", ""),
        )


@dataclass(frozen=True)
class BackupEntry:
    """Read-only metadata describing a single backup directory."""

    name: str
    category: str
    path: str
    timestamp_display: str
    sort_timestamp: float
    size_bytes: int | None = None
    has_world_level: bool = False


@dataclass(frozen=True)
class BackupRunRecord:
    """Summary of a single leoworld-backup.service execution from journalctl."""

    timestamp: str
    status: str
    summary: str
    reported_size: str = ""


@dataclass(frozen=True)
class BackupHealthSummary:
    """Computed read-only health and storage trend diagnostics for backups."""

    health_state: str = "Unknown"
    summary_text: str = ""
    daily_count: int = 0
    weekly_count: int = 0
    manual_count: int = 0
    newest_timestamp: str = "—"
    oldest_timestamp: str = "—"
    latest_size_bytes: int | None = None
    average_size_bytes: int | None = None
    size_trend_text: str = "—"


@dataclass(frozen=True)
class BackupInventory:
    """Complete read-only backup directory inventory and capacity summary."""

    backup_root: str
    script_path: str
    script_exists: bool
    root_exists: bool
    entries: tuple[BackupEntry, ...] = field(default_factory=tuple)
    total_size_bytes: int | None = None
    available_bytes: int | None = None
    filesystem_total_bytes: int | None = None
    recent_runs: tuple[BackupRunRecord, ...] = field(default_factory=tuple)
    health: BackupHealthSummary | None = None
    error: str = ""
