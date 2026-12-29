import pytest

from leoworld_control_center.core.systemd import parse_properties


def test_parse_properties():
    result = parse_properties(
        "ActiveState=active\n"
        "SubState=running\n"
        "MainPID=95506\n"
    )

    assert result["ActiveState"] == "active"
    assert result["SubState"] == "running"
    assert result["MainPID"] == "95506"


def test_parse_empty_properties():
    assert parse_properties("") == {}


def test_parse_value_with_equals():
    result = parse_properties("Description=Server = LeoWorld")
    assert result["Description"] == "Server = LeoWorld"


def test_command_result_succeeded_requires_normal_exit_and_no_timeout():
    from PySide6.QtCore import QProcess
    from leoworld_control_center.core.process import CommandResult

    ok = CommandResult(
        program="systemctl",
        args=("--user", "show"),
        exit_code=0,
        exit_status=QProcess.ExitStatus.NormalExit,
        stdout="",
        stderr="",
    )
    assert ok.succeeded is True
    assert CommandResult(
        program="systemctl",
        args=(),
        exit_code=1,
        exit_status=QProcess.ExitStatus.NormalExit,
        stdout="",
        stderr="",
    ).succeeded is False
    assert CommandResult(
        program="systemctl",
        args=(),
        exit_code=0,
        exit_status=QProcess.ExitStatus.CrashExit,
        stdout="",
        stderr="",
    ).succeeded is False
    assert CommandResult(
        program="systemctl",
        args=(),
        exit_code=0,
        exit_status=QProcess.ExitStatus.NormalExit,
        stdout="",
        stderr="",
        timed_out=True,
    ).succeeded is False


def test_failed_to_start_cleans_up_process(tmp_path, monkeypatch):
    from PySide6.QtCore import QCoreApplication, QEventLoop, QTimer
    from leoworld_control_center.core.systemd import SystemdClient

    app = QCoreApplication.instance() or QCoreApplication([])

    # Empty PATH ensures that the systemctl executable cannot be found.
    monkeypatch.setenv("PATH", str(tmp_path))

    client = SystemdClient()
    result = []
    loop = QEventLoop()

    def completed(res):
        result.append(res)
        loop.quit()

    client._runner.run("systemctl", ["--version"], completed)

    QTimer.singleShot(3000, loop.quit)
    loop.exec()

    assert result, "QProcess did not report its startup failure."
    assert result[0].exit_code == -1
    assert result[0].stderr, "Expected a useful startup error message."
    assert client._runner._processes == []
    assert client.has_running_processes is False

    client.deleteLater()
    app.processEvents()




def test_duplicate_server_operation_is_rejected():
    from leoworld_control_center.core.systemd import SystemdClient

    client = SystemdClient()
    client._active_operation = "start"

    assert client.control_server("stop") is False
    assert client._active_operation == "start"


def test_invalid_server_operation_is_rejected():
    from leoworld_control_center.core.systemd import SystemdClient

    client = SystemdClient()

    assert client.control_server("delete") is False
    assert client.operation_pending is False


@pytest.mark.parametrize(
    ("action", "expected_target", "expected_timeout"),
    [
        ("start", "active", 60000),
        ("stop", "inactive", 210000),
        ("restart", "active", 210000),
    ],
)
def test_control_server_uses_expected_command(
    action, expected_target, expected_timeout, monkeypatch
):
    from leoworld_control_center.core.systemd import (
        SERVER_UNIT,
        START_VERIFY_TIMEOUT_MS,
        STOP_VERIFY_TIMEOUT_MS,
        SystemdClient,
    )

    client = SystemdClient()
    captured = []

    def fake_run(program, args, callback, timeout_ms=15000):
        captured.append((program, args, callback, timeout_ms))
        return True

    monkeypatch.setattr(client._runner, "run", fake_run)

    assert client.control_server(action) is True

    assert client._active_operation == action
    assert client._target_state == expected_target
    assert client.operation_pending is True

    assert len(captured) == 1
    program, args, callback, timeout_ms = captured[0]

    assert program == "systemctl"
    assert args == ["--user", action, SERVER_UNIT]
    assert callable(callback)
    assert timeout_ms == expected_timeout

    assert timeout_ms == (
        STOP_VERIFY_TIMEOUT_MS
        if action in {"stop", "restart"}
        else START_VERIFY_TIMEOUT_MS
    )


def test_finish_operation_clears_pending_state(monkeypatch):
    from leoworld_control_center.core.systemd import SystemdClient

    client = SystemdClient()
    client._active_operation = "start"
    client._target_state = "active"

    # Never launch a real systemctl process from this unit test.
    monkeypatch.setattr(client, "refresh_server", lambda callback=None: None)

    results = []
    client.operation_finished.connect(
        lambda *args: results.append(args)
    )

    client._finish_operation(True, "Server state verified: active.")

    assert client.operation_pending is False
    assert client._target_state is None
    assert results == [
        ("start", True, "Server state verified: active.")
    ]


def test_verification_timeout_reports_unverified_outcome(monkeypatch):
    from leoworld_control_center.core.systemd import SystemdClient

    client = SystemdClient()
    client._active_operation = "start"
    client._target_state = "active"

    # _finish_operation refreshes status; keep this test host-independent.
    monkeypatch.setattr(client, "refresh_server", lambda callback=None: None)

    results = []
    client.operation_finished.connect(
        lambda *args: results.append(args)
    )

    client._verification_timeout()

    assert client.operation_pending is False
    assert results
    assert results[0][1] is False
    assert "could not be verified" in results[0][2]


def test_command_success_starts_state_verification(monkeypatch):
    from PySide6.QtCore import QProcess
    from leoworld_control_center.core.process import CommandResult
    from leoworld_control_center.core.systemd import (
        START_VERIFY_TIMEOUT_MS,
        SystemdClient,
    )

    client = SystemdClient()
    client._active_operation = "start"
    client._target_state = "active"

    polls = []
    states = []

    monkeypatch.setattr(
        client, "_poll_operation", lambda: polls.append(True)
    )
    client.operation_state_changed.connect(
        lambda *args: states.append(args)
    )

    client._control_command_done(
        "start",
        CommandResult(
            program="systemctl",
            args=("--user", "start"),
            exit_code=0,
            exit_status=QProcess.ExitStatus.NormalExit,
            stdout="",
            stderr="",
        ),
    )

    assert polls == [True]
    assert states[-1][0] == "verifying"
    assert client._operation_timeout.interval() == START_VERIFY_TIMEOUT_MS
    client._operation_timeout.stop()


def test_command_failure_finishes_operation(monkeypatch):
    from PySide6.QtCore import QProcess
    from leoworld_control_center.core.process import CommandResult
    from leoworld_control_center.core.systemd import SystemdClient

    client = SystemdClient()
    client._active_operation = "start"
    client._target_state = "active"

    results = []
    monkeypatch.setattr(
        client, "_finish_operation",
        lambda success, message: results.append((success, message)),
    )

    client._control_command_done(
        "start",
        CommandResult(
            program="systemctl",
            args=("--user", "start"),
            exit_code=1,
            exit_status=QProcess.ExitStatus.NormalExit,
            stdout="",
            stderr="Unit start failed",
        ),
    )

    assert results == [(False, "Unit start failed")]


def test_verify_target_state_completes_operation(monkeypatch):
    from leoworld_control_center.core.systemd import SystemdClient

    client = SystemdClient()
    client._active_operation = "start"
    client._target_state = "active"

    results = []
    monkeypatch.setattr(
        client, "_finish_operation",
        lambda success, message: results.append((success, message)),
    )

    client._verify_server_state({"ActiveState": "active"})

    assert results == [(True, "Server state verified: active.")]


def test_verify_failed_state_reports_exit_status(monkeypatch):
    from leoworld_control_center.core.systemd import SystemdClient

    client = SystemdClient()
    client._active_operation = "start"
    client._target_state = "active"

    results = []
    monkeypatch.setattr(
        client, "_finish_operation",
        lambda success, message: results.append((success, message)),
    )

    client._verify_server_state({
        "ActiveState": "failed",
        "ExecMainStatus": "1",
    })

    assert len(results) == 1
    assert results[0][0] is False
    assert "failed state" in results[0][1]
    assert "Exit status: 1" in results[0][1]


def test_verify_transition_keeps_operation_pending():
    from leoworld_control_center.core.systemd import SystemdClient

    client = SystemdClient()
    client._active_operation = "start"
    client._target_state = "active"

    client._verify_server_state({"ActiveState": "activating"})

    assert client.operation_pending is True
    assert client._active_operation == "start"
    assert client._target_state == "active"
    assert client._poll_timer.isActive()

    client._poll_timer.stop()


def test_command_timeout_checks_actual_server_state(monkeypatch):
    from leoworld_control_center.core.process import CommandResult
    from leoworld_control_center.core.systemd import (
        TIMEOUT_RECOVERY_VERIFY_MS,
        SystemdClient,
    )

    client = SystemdClient()
    client._active_operation = "start"
    client._target_state = "active"

    polls = []
    states = []

    monkeypatch.setattr(
        client, "_poll_operation", lambda: polls.append(True)
    )
    client.operation_state_changed.connect(
        lambda *args: states.append(args)
    )

    client._control_command_done(
        "start",
        CommandResult(
            program="systemctl",
            args=("--user", "start"),
            exit_code=-1,
            exit_status=None,
            stdout="",
            stderr="Command timed out after 60 seconds.",
            timed_out=True,
        ),
    )

    assert client.operation_pending is True
    assert client._active_operation == "start"
    assert client._target_state == "active"
    assert polls == [True]
    assert states[-1][0] == "verifying"
    assert "checking the actual server state" in states[-1][1]
    assert client._operation_timeout.interval() == TIMEOUT_RECOVERY_VERIFY_MS

    client._operation_timeout.stop()


def test_concurrent_refresh_timeout_does_not_corrupt_control_command(monkeypatch):
    from PySide6.QtCore import QProcess
    from leoworld_control_center.core.process import CommandResult
    from leoworld_control_center.core.systemd import SystemdClient

    client = SystemdClient()
    callbacks = []

    def fake_run(program, args, callback, timeout_ms=15000):
        callbacks.append((args, callback))
        return True

    monkeypatch.setattr(client._runner, "run", fake_run)
    monkeypatch.setattr(client, "refresh_server", lambda callback=None: None)

    assert client.control_server("start") is True
    assert len(callbacks) == 1
    _args, control_cb = callbacks[0]

    # A separate command timing out must not taint the control command's result.
    results = []
    client.operation_finished.connect(lambda *a: results.append(a))

    control_cb(
        CommandResult(
            program="systemctl",
            args=("--user", "start"),
            exit_code=1,
            exit_status=QProcess.ExitStatus.NormalExit,
            stdout="",
            stderr="Permission denied",
            timed_out=False,
        )
    )

    assert results == [("start", False, "Permission denied")]


def test_systemd_cleanup_stops_timers_and_terminates_processes(monkeypatch):
    from unittest.mock import Mock
    from leoworld_control_center.core.systemd import SystemdClient

    client = SystemdClient()
    client._poll_timer.start()
    client._operation_timeout.start(5000)
    terminate_mock = Mock()
    monkeypatch.setattr(client._runner, "terminate_all", terminate_mock)

    client.cleanup()

    assert client._poll_timer.isActive() is False
    assert client._operation_timeout.isActive() is False
    terminate_mock.assert_called_once()


def test_structured_operation_result_emitted_for_timeout(monkeypatch):
    from leoworld_control_center.core.systemd import SystemdClient
    from leoworld_control_center.models.server_status import OperationOutcome

    client = SystemdClient()
    client._active_operation = "restart"
    client._target_state = "active"
    monkeypatch.setattr(client, "refresh_server", lambda callback=None: None)

    structured = []
    client.operation_result.connect(structured.append)

    client._verification_timeout()

    assert len(structured) == 1
    assert structured[0].action == "restart"
    assert structured[0].success is False
    assert structured[0].outcome == OperationOutcome.UNCERTAIN_TIMEOUT


def test_refresh_backup_service_uses_allowlisted_unit(monkeypatch):
    from leoworld_control_center.core.systemd import BACKUP_SERVICE, SystemdClient

    client = SystemdClient()
    captured = []
    monkeypatch.setattr(
        client._runner,
        "run",
        lambda program, args, callback, timeout_ms=15000: captured.append((program, args)) or True,
    )

    client.refresh_backup_service()

    assert len(captured) == 1
    assert captured[0][0] == "systemctl"
    assert captured[0][1][0] == "--user"
    assert captured[0][1][1] == "show"
    assert captured[0][1][2] == BACKUP_SERVICE


def test_server_status_model_from_properties():
    from leoworld_control_center.models.server_status import ServerStatus

    status = ServerStatus.from_properties(
        {
            "ActiveState": "active",
            "SubState": "running",
            "MainPID": "95506",
            "ExecMainStatus": "0",
            "Result": "success",
        }
    )
    assert status.is_active is True
    assert status.display_pid == "95506"
    assert status.display_exit_status == "0 (success)"
