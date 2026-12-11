from dataclasses import dataclass
from enum import StrEnum


class OperationOutcome(StrEnum):
    VERIFIED = "verified"
    FAILED_STATE = "failed_state"
    COMMAND_FAILED = "command_failed"
    UNCERTAIN_TIMEOUT = "uncertain_timeout"


@dataclass(frozen=True)
class OperationResult:
    """Structured result for guarded server lifecycle operations."""

    action: str
    success: bool
    outcome: OperationOutcome
    message: str
    verified_state: str = "unknown"


@dataclass(frozen=True)
class ServerStatus:
    """Normalized systemd unit status for the LeoWorld Minecraft server."""

    unit_name: str = "leoworld-26.4.service"
    description: str = ""
    load_state: str = "unknown"
    active_state: str = "unknown"
    sub_state: str = "unknown"
    unit_file_state: str = "unknown"
    main_pid: str = "0"
    exec_main_status: str = ""
    exec_main_code: str = ""
    result: str = ""
    active_enter_timestamp: str = ""
    inactive_enter_timestamp: str = ""

    @property
    def is_active(self) -> bool:
        return self.active_state == "active"

    @property
    def is_failed(self) -> bool:
        return self.active_state == "failed"

    @property
    def display_pid(self) -> str:
        if not self.main_pid or self.main_pid == "0":
            return "—"
        return self.main_pid

    @property
    def display_started(self) -> str:
        return self.active_enter_timestamp or "—"

    @property
    def display_stopped(self) -> str:
        return self.inactive_enter_timestamp or "—"

    @property
    def display_exit_status(self) -> str:
        if not self.exec_main_status and not self.result:
            return "—"
        if self.exec_main_status and self.result:
            return f"{self.exec_main_status} ({self.result})"
        return self.exec_main_status or self.result

    @classmethod
    def from_properties(
        cls,
        props: dict[str, str],
        unit_name: str = "leoworld-26.4.service",
    ) -> "ServerStatus":
        return cls(
            unit_name=props.get("Id", unit_name) or unit_name,
            description=props.get("Description", ""),
            load_state=props.get("LoadState", "unknown") or "unknown",
            active_state=props.get("ActiveState", "unknown") or "unknown",
            sub_state=props.get("SubState", "unknown") or "unknown",
            unit_file_state=props.get("UnitFileState", "unknown") or "unknown",
            main_pid=props.get("MainPID", "0") or "0",
            exec_main_status=props.get("ExecMainStatus", ""),
            exec_main_code=props.get("ExecMainCode", ""),
            result=props.get("Result", ""),
            active_enter_timestamp=props.get("ActiveEnterTimestamp", ""),
            inactive_enter_timestamp=props.get("InactiveEnterTimestamp", ""),
        )
