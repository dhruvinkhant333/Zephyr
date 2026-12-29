from PySide6.QtCore import QObject, QTimer, Signal

from leoworld_control_center.core.process import AsyncCommandRunner, CommandResult
from leoworld_control_center.models.profile import (
    validate_service_unit,
    validate_timer_unit,
)
from leoworld_control_center.models.server_status import (
    OperationOutcome,
    OperationResult,
)

SERVER_UNIT = "leoworld-26.4.service"
BACKUP_TIMER = "leoworld-backup.timer"
BACKUP_SERVICE = "leoworld-backup.service"

ALLOWED_UNITS = frozenset({
    SERVER_UNIT,
    BACKUP_TIMER,
    BACKUP_SERVICE,
})
ALLOWED_SERVER_ACTIONS = frozenset({"start", "stop", "restart"})

POLL_INTERVAL_MS = 1000
COMMAND_TIMEOUT_MS = 15000
START_VERIFY_TIMEOUT_MS = 60000
STOP_VERIFY_TIMEOUT_MS = 210000
TIMEOUT_RECOVERY_VERIFY_MS = 30000


def parse_properties(output: str) -> dict[str, str]:
    result = {}

    for line in output.splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            result[key] = value

    return result


class SystemdClient(QObject):
    status_received = Signal(dict)
    backup_timer_received = Signal(dict)
    backup_service_received = Signal(dict)
    backup_triggered = Signal(bool, str)
    operation_finished = Signal(str, bool, str)
    operation_result = Signal(object)
    operation_state_changed = Signal(str, str)
    error_occurred = Signal(str)

    def __init__(
        self,
        parent=None,
        *,
        server_unit: str = SERVER_UNIT,
        backup_timer: str = BACKUP_TIMER,
        backup_service: str = BACKUP_SERVICE,
    ):
        super().__init__(parent)

        self._runner = AsyncCommandRunner(self)
        self._server_unit = ""
        self._backup_timer = ""
        self._backup_service = ""
        self._allowed_units: frozenset[str] = frozenset()

        self._server_refresh_in_flight = False
        self._server_refresh_callbacks = []

        self._backup_refresh_in_flight = False
        self._backup_service_refresh_in_flight = False
        self._backup_trigger_in_flight = False

        self._active_operation = None
        self._target_state = None
        self._pending_outcome = None
        self._pending_verified_state = "unknown"

        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(POLL_INTERVAL_MS)
        self._poll_timer.timeout.connect(self._poll_operation)

        self._operation_timeout = QTimer(self)
        self._operation_timeout.setSingleShot(True)
        self._operation_timeout.timeout.connect(
            self._verification_timeout
        )

        self.set_units(
            server_unit=server_unit,
            backup_timer=backup_timer,
            backup_service=backup_service,
        )

    @property
    def server_unit(self) -> str:
        return self._server_unit

    @property
    def backup_timer(self) -> str:
        return self._backup_timer

    @property
    def backup_service(self) -> str:
        return self._backup_service

    @property
    def allowed_units(self) -> frozenset[str]:
        return self._allowed_units

    def set_units(
        self,
        *,
        server_unit: str = "",
        backup_timer: str = "",
        backup_service: str = "",
    ) -> None:
        """Rebind active profile systemd units strictly after validation."""
        s_unit = validate_service_unit(server_unit, allow_empty=True)
        b_timer = validate_timer_unit(backup_timer, allow_empty=True)
        b_svc = validate_service_unit(backup_service, allow_empty=True)
        self._server_unit = s_unit
        self._backup_timer = b_timer
        self._backup_service = b_svc
        self._allowed_units = frozenset(
            u for u in (s_unit, b_timer, b_svc) if u
        )
        self._poll_timer.stop()
        self._operation_timeout.stop()
        self._active_operation = None
        self._target_state = None
        self._pending_outcome = None
        self._pending_verified_state = "unknown"
        self._server_refresh_in_flight = False
        self._server_refresh_callbacks = []
        self._backup_refresh_in_flight = False
        self._backup_service_refresh_in_flight = False
        self._backup_trigger_in_flight = False

    @property
    def operation_pending(self):
        return self._active_operation is not None

    @property
    def has_running_processes(self):
        return self._runner.has_running_processes

    def cleanup(self) -> None:
        self._poll_timer.stop()
        self._operation_timeout.stop()
        self._runner.terminate_all()

    def refresh_server(self, callback=None):
        if not self._server_unit or self._server_unit not in self._allowed_units:
            if callback is not None:
                callback(None)
            return

        if callback is not None:
            self._server_refresh_callbacks.append(callback)

        if self._server_refresh_in_flight:
            return

        self._server_refresh_in_flight = True

        args = [
            "--user",
            "show",
            self._server_unit,
            "--property=Id",
            "--property=LoadState",
            "--property=ActiveState",
            "--property=SubState",
            "--property=UnitFileState",
            "--property=MainPID",
            "--property=ExecMainStatus",
            "--property=ExecMainCode",
            "--property=Result",
            "--property=ActiveEnterTimestamp",
            "--property=InactiveEnterTimestamp",
            "--property=Description",
            "--property=MemoryCurrent",
            "--property=MemoryPeak",
            "--property=CPUUsageNSec",
            "--property=TasksCurrent",
            "--property=NRestarts",
        ]

        def complete(result: CommandResult) -> None:
            self._server_refresh_in_flight = False

            data = None

            if result.succeeded:
                data = parse_properties(result.stdout)
                self.status_received.emit(data)
            else:
                self.error_occurred.emit(
                    result.stderr.strip() or "Unable to inspect server."
                )

            callbacks = self._server_refresh_callbacks
            self._server_refresh_callbacks = []

            for pending_callback in callbacks:
                pending_callback(data)

        self._runner.run(
            "systemctl", args, complete, timeout_ms=COMMAND_TIMEOUT_MS
        )

    def refresh_backup_timer(self):
        if not self._backup_timer or self._backup_timer not in self._allowed_units:
            return
        if self._backup_refresh_in_flight:
            return

        self._backup_refresh_in_flight = True

        args = [
            "--user",
            "show",
            self._backup_timer,
            "--property=Id",
            "--property=Description",
            "--property=LoadState",
            "--property=ActiveState",
            "--property=SubState",
            "--property=UnitFileState",
            "--property=NextElapseUSecRealtime",
            "--property=LastTriggerUSec",
            "--property=Result",
        ]

        def complete(result: CommandResult) -> None:
            self._backup_refresh_in_flight = False

            if result.succeeded:
                self.backup_timer_received.emit(
                    parse_properties(result.stdout)
                )
            else:
                self.error_occurred.emit(
                    result.stderr.strip() or "Unable to inspect backup timer."
                )

        self._runner.run(
            "systemctl", args, complete, timeout_ms=COMMAND_TIMEOUT_MS
        )

    def refresh_backup_service(self):
        if not self._backup_service or self._backup_service not in self._allowed_units:
            return
        if self._backup_service_refresh_in_flight:
            return

        self._backup_service_refresh_in_flight = True

        args = [
            "--user",
            "show",
            self._backup_service,
            "--property=Id",
            "--property=Description",
            "--property=LoadState",
            "--property=ActiveState",
            "--property=SubState",
            "--property=UnitFileState",
            "--property=ActiveEnterTimestamp",
            "--property=InactiveEnterTimestamp",
            "--property=ExecMainStatus",
            "--property=Result",
        ]

        def complete(result: CommandResult) -> None:
            self._backup_service_refresh_in_flight = False

            if result.succeeded:
                self.backup_service_received.emit(
                    parse_properties(result.stdout)
                )
            else:
                self.error_occurred.emit(
                    result.stderr.strip() or "Unable to inspect backup service."
                )

        self._runner.run(
            "systemctl", args, complete, timeout_ms=COMMAND_TIMEOUT_MS
        )

    def trigger_backup(self) -> bool:
        """Start the active profile's allowlisted backup service unit once."""
        unit = self._backup_service
        if not unit or unit not in self._allowed_units:
            self.operation_state_changed.emit(
                "rejected",
                "No backup service unit is configured for the active profile.",
            )
            return False
        if self._backup_trigger_in_flight:
            self.operation_state_changed.emit(
                "rejected",
                "A backup trigger request is already in progress.",
            )
            return False

        self._backup_trigger_in_flight = True

        def complete(result: CommandResult) -> None:
            self._backup_trigger_in_flight = False
            if result.succeeded:
                self.backup_triggered.emit(
                    True,
                    f"Triggered {unit}.",
                )
            else:
                msg = (
                    result.stderr.strip()
                    or f"Failed to trigger {unit}."
                )
                self.backup_triggered.emit(False, msg)
                self.error_occurred.emit(msg)

        self._runner.run(
            "systemctl",
            ["--user", "start", unit],
            complete,
            timeout_ms=COMMAND_TIMEOUT_MS,
        )
        return True

    def control_server(self, action: str):
        if action not in ALLOWED_SERVER_ACTIONS:
            self.error_occurred.emit(
                "Unsupported server operation."
            )
            return False

        if not self._server_unit or self._server_unit not in self._allowed_units:
            self.operation_state_changed.emit(
                "rejected",
                "Direct start/stop requires a configured systemd --user unit.",
            )
            return False

        if self.operation_pending:
            self.operation_state_changed.emit(
                "rejected",
                "Another server operation is already in progress.",
            )
            return False

        self._active_operation = action
        self._target_state = (
            "inactive" if action == "stop" else "active"
        )
        self._pending_outcome = None
        self._pending_verified_state = "unknown"

        self.operation_state_changed.emit(
            "requesting",
            f"Requesting server {action}...",
        )

        timeout_ms = (
            STOP_VERIFY_TIMEOUT_MS
            if action in {"stop", "restart"}
            else START_VERIFY_TIMEOUT_MS
        )

        self._runner.run(
            "systemctl",
            ["--user", action, self._server_unit],
            lambda result: self._control_command_done(
                action, result
            ),
            timeout_ms=timeout_ms,
        )

        return True

    def _control_command_done(self, action: str, result: CommandResult):
        if self._active_operation != action:
            return

        # Killing the systemctl client does not prove that systemd
        # cancelled the underlying job. Inspect the actual unit state.
        if result.timed_out:
            self.operation_state_changed.emit(
                "verifying",
                "systemctl client timed out; checking the actual server state...",
            )
            self._operation_timeout.start(TIMEOUT_RECOVERY_VERIFY_MS)
            self._poll_operation()
            return

        if not result.succeeded:
            self._pending_outcome = OperationOutcome.COMMAND_FAILED
            self._pending_verified_state = "unknown"
            self._finish_operation(
                False,
                result.stderr.strip() or f"Server {action} command failed.",
            )
            return

        self.operation_state_changed.emit(
            "verifying",
            f"systemd accepted {action}; verifying server state...",
        )

        timeout_ms = (
            STOP_VERIFY_TIMEOUT_MS
            if action in {"stop", "restart"}
            else START_VERIFY_TIMEOUT_MS
        )

        self._operation_timeout.start(timeout_ms)
        self._poll_operation()

    def _poll_operation(self):
        if not self.operation_pending:
            return

        self.refresh_server(self._verify_server_state)

    def _verify_server_state(self, data):
        if not self.operation_pending:
            return

        if data is None:
            self._poll_timer.start()
            return

        state = data.get("ActiveState", "unknown")

        if state == self._target_state:
            self._pending_outcome = OperationOutcome.VERIFIED
            self._pending_verified_state = state
            self._finish_operation(
                True,
                f"Server state verified: {state}.",
            )
            return

        if state == "failed" and self._target_state == "active":
            exit_status = data.get("ExecMainStatus", "unknown")
            self._pending_outcome = OperationOutcome.FAILED_STATE
            self._pending_verified_state = state
            self._finish_operation(
                False,
                f"Server entered failed state. Exit status: {exit_status}.",
            )
            return

        self._poll_timer.start()

    def _verification_timeout(self):
        if not self.operation_pending:
            return

        action = self._active_operation
        self._pending_outcome = OperationOutcome.UNCERTAIN_TIMEOUT
        self._pending_verified_state = "unknown"

        self._finish_operation(
            False,
            f"Server {action} outcome could not be verified before "
            "the timeout. Check the actual systemd service state.",
        )

    def _finish_operation(self, success, message):
        action = self._active_operation

        if action is None:
            return

        self._poll_timer.stop()
        self._operation_timeout.stop()

        outcome = self._pending_outcome or (
            OperationOutcome.VERIFIED
            if success
            else OperationOutcome.COMMAND_FAILED
        )
        verified_state = self._pending_verified_state

        self._active_operation = None
        self._target_state = None
        self._pending_outcome = None
        self._pending_verified_state = "unknown"

        result = OperationResult(
            action=action,
            success=success,
            outcome=outcome,
            message=message,
            verified_state=verified_state,
        )

        self.operation_state_changed.emit(
            "completed" if success else "failed",
            message,
        )

        self.operation_result.emit(result)
        self.operation_finished.emit(
            action,
            success,
            message,
        )

        self.refresh_server()
