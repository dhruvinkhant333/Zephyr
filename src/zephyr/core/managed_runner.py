"""Direct managed Java Minecraft server runner with safe pre-launch checks and redacted output."""

from collections import deque
from datetime import datetime
import os
from pathlib import Path
import shutil
import stat

from PySide6.QtCore import QObject, QProcess, QTimer, Signal

from zephyr.core.java_runtime import (
    build_jvm_args,
    discover_java_runtimes,
    parse_java_version_output,
    required_java_major,
    select_java_runtime,
)
from zephyr.core.logs import split_log_lines
from zephyr.core.process import redact_sensitive_text
from zephyr.core.server_diagnostics import read_proc_metrics
from zephyr.models.profile import ServerProfile, validate_server_jar
from zephyr.models.runtime import JavaRuntimeInfo
from zephyr.models.server_status import (
    OperationOutcome,
    OperationResult,
    ServerStatus,
)

DEFAULT_GRACEFUL_STOP_TIMEOUT_MS = 30000
DEFAULT_TERMINATE_TIMEOUT_MS = 5000
DEFAULT_HISTORY_BUFFER_LINES = 1000


def _iso_now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _check_eula_accepted(server_dir: Path) -> tuple[bool, str]:
    """Read-only symlink-safe check for eula=true without modifying eula.txt."""
    eula_path = server_dir / "eula.txt"
    try:
        st = os.lstat(eula_path)
    except FileNotFoundError:
        return False, (
            "eula.txt was not found in the server folder. Create eula.txt with "
            "'eula=true' after reviewing the Minecraft EULA."
        )
    except OSError as exc:
        return False, f"Unable to inspect eula.txt: {exc}"

    if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
        return False, "Refusing to read symlinked or non-regular eula.txt."

    try:
        text = eula_path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return False, f"Unable to read eula.txt: {exc}"

    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, val = stripped.split("=", 1)
        if key.strip().lower() == "eula" and val.strip().lower() == "true":
            return True, ""

    return False, (
        "Minecraft EULA is not accepted yet (eula=true not found in eula.txt). "
        "Please edit eula.txt manually before starting the server."
    )


class ManagedServerRunner(QObject):
    """Runs one standalone local Java Minecraft server process directly via QProcess."""

    server_status_received = Signal(object)
    operation_state_changed = Signal(str, str)
    operation_result_received = Signal(object)
    operation_finished = Signal(str, bool, str)
    lines_received = Signal(list)
    history_loaded = Signal(list)
    error_occurred = Signal(str)

    def __init__(
        self,
        parent: QObject | None = None,
        *,
        graceful_timeout_ms: int = DEFAULT_GRACEFUL_STOP_TIMEOUT_MS,
        terminate_timeout_ms: int = DEFAULT_TERMINATE_TIMEOUT_MS,
        history_size: int = DEFAULT_HISTORY_BUFFER_LINES,
    ):
        super().__init__(parent)
        self._profile: ServerProfile | None = None
        self._process: QProcess | None = None
        self._graceful_timeout_ms = max(500, int(graceful_timeout_ms))
        self._terminate_timeout_ms = max(200, int(terminate_timeout_ms))

        self._active_state = "inactive"
        self._sub_state = "stopped"
        self._active_enter_ts = ""
        self._inactive_enter_ts = ""
        self._exec_main_status = ""
        self._result = ""
        self._last_pid: int | None = None

        self._pending_action: str | None = None
        self._restart_after_stop = False
        self._stop_stage = ""
        self._stdout_remainder = ""
        self._stderr_remainder = ""
        self._history: deque[str] = deque(maxlen=max(50, history_size))

        self._stop_timer = QTimer(self)
        self._stop_timer.setSingleShot(True)
        self._stop_timer.timeout.connect(self._on_stop_timer_expired)

    @property
    def profile(self) -> ServerProfile | None:
        return self._profile

    @property
    def is_running(self) -> bool:
        return (
            self._process is not None
            and self._process.state() != QProcess.ProcessState.NotRunning
        )

    @property
    def operation_pending(self) -> bool:
        return self._pending_action is not None

    @property
    def has_running_processes(self) -> bool:
        return self.is_running

    @property
    def active_state(self) -> str:
        return self._active_state

    def set_profile(self, profile: ServerProfile | None) -> bool:
        """Bind runner to a profile. Returns False if a different managed server is still running."""
        if (
            self.is_running
            and self._profile is not None
            and (profile is None or profile.profile_id != self._profile.profile_id)
        ):
            return False
        self._profile = profile
        if not self.is_running:
            self._history.clear()
            self._stdout_remainder = ""
            self._stderr_remainder = ""
            self._active_state = "inactive"
            self._sub_state = "stopped"
            self._last_pid = None
            self._exec_main_status = ""
            self._result = ""
        return True

    def current_status(self) -> ServerStatus:
        name = self._profile.name if self._profile is not None else "Managed Server"
        pid = self._last_pid if self.is_running else None
        cpu_nsec: int | None = None
        tasks_current: int | None = None
        if pid is not None and pid > 0:
            proc_info = read_proc_metrics(pid)
            raw_cpu = proc_info.get("cpu_usage_nsec")
            if isinstance(raw_cpu, int):
                cpu_nsec = raw_cpu
            raw_threads = proc_info.get("threads")
            if isinstance(raw_threads, int):
                tasks_current = raw_threads
        return ServerStatus(
            unit_name=f"{name} (managed)",
            description="Direct managed Java server process",
            load_state="loaded",
            active_state=self._active_state,
            sub_state=self._sub_state,
            unit_file_state="managed_process",
            main_pid=str(pid) if (pid is not None and pid > 0) else "0",
            active_enter_timestamp=self._active_enter_ts,
            inactive_enter_timestamp=self._inactive_enter_ts,
            exec_main_status=self._exec_main_status,
            result=self._result,
            cpu_usage_nsec=cpu_nsec,
            tasks_current=tasks_current,
        )

    def emit_status(self) -> None:
        self.server_status_received.emit(self.current_status())

    def get_history(self) -> list[str]:
        return list(self._history)

    def reload_history(self) -> None:
        self.history_loaded.emit(list(self._history))

    def _validate_launch(
        self, profile: ServerProfile
    ) -> tuple[bool, str, Path | None, Path | None, JavaRuntimeInfo | None]:
        server_dir = Path(profile.server_dir)
        try:
            dir_st = os.lstat(server_dir)
        except OSError:
            return False, f"Server directory does not exist: {server_dir}", None, None, None
        if stat.S_ISLNK(dir_st.st_mode) or not stat.S_ISDIR(dir_st.st_mode):
            return False, "Refusing to launch from a symlinked or invalid server directory.", None, None, None

        try:
            jar_rel = validate_server_jar(profile.server_jar)
        except ValueError as exc:
            return False, str(exc), None, None, None
        if not jar_rel:
            return False, "No server JAR configured for this profile. Choose one in Settings.", None, None, None

        jar_path = server_dir / jar_rel
        try:
            jar_st = os.lstat(jar_path)
        except FileNotFoundError:
            return False, f"Configured server JAR not found: {jar_rel}", None, None, None
        except OSError as exc:
            return False, f"Unable to inspect server JAR: {exc}", None, None, None
        if not stat.S_ISREG(jar_st.st_mode):
            return False, f"Server JAR must be a regular file inside the server folder: {jar_rel}", None, None, None

        dir_real = os.path.realpath(server_dir)
        jar_real = os.path.realpath(jar_path)
        try:
            if os.path.commonpath([dir_real, jar_real]) != dir_real:
                return False, "Server JAR resolves outside the server directory.", None, None, None
        except ValueError:
            return False, "Server JAR resolves outside the server directory.", None, None, None

        eula_ok, eula_err = _check_eula_accepted(server_dir)
        if not eula_ok:
            return False, eula_err, None, None, None

        runtime: JavaRuntimeInfo | None = None
        if profile.java_path:
            java_p = Path(profile.java_path)
            if not java_p.is_file() or not os.access(java_p, os.X_OK):
                return False, f"Configured Java binary is missing or not executable: {profile.java_path}", None, None, None
            discovered = discover_java_runtimes(
                configured_java_path=profile.java_path,
                candidate_paths=[(profile.java_path, "configured")],
            )
            if discovered:
                runtime = discovered[0]
            else:
                runtime = JavaRuntimeInfo(
                    path=profile.java_path,
                    major_version=None,
                    source="configured",
                )
        else:
            runtimes = discover_java_runtimes()
            runtime = select_java_runtime(runtimes, mc_version=profile.minecraft_version)
            if runtime is None:
                return False, "No compatible Java runtime was detected on this system.", None, None, None

        req = required_java_major(profile.minecraft_version)
        if req is not None and runtime.major_version is not None and runtime.major_version < req:
            return (
                False,
                (
                    f"Minecraft {profile.minecraft_version} requires Java {req}+, "
                    f"but selected runtime is Java {runtime.major_version} ({runtime.path})."
                ),
                None,
                None,
                None,
            )

        return True, "", server_dir, Path(jar_rel), runtime

    def _build_command(
        self,
        profile: ServerProfile,
        jar_rel: Path,
        runtime: JavaRuntimeInfo,
    ) -> tuple[str, list[str]]:
        jvm_args = build_jvm_args(profile, runtime.major_version)
        java_args = [*jvm_args, "-jar", str(jar_rel), "--nogui"]
        nice_bin = shutil.which("nice") if profile.cpu_nice > 0 else None
        if nice_bin:
            return nice_bin, ["-n", str(profile.cpu_nice), runtime.path, *java_args]
        return runtime.path, java_args

    def control_server(self, action: str) -> bool:
        if action not in {"start", "stop", "restart"}:
            self.operation_state_changed.emit("rejected", f"Unsupported action: {action}")
            return False
        if self._profile is None or not self._profile.is_process_managed:
            self.operation_state_changed.emit(
                "rejected", "Active profile is not a managed standalone server."
            )
            return False
        if self._pending_action is not None:
            self.operation_state_changed.emit(
                "rejected", f"Server operation '{self._pending_action}' is already in progress."
            )
            return False

        if action == "start":
            return self._start_process()
        if action == "stop":
            return self._stop_process(restart=False)
        # restart
        if self.is_running:
            return self._stop_process(restart=True)
        return self._start_process()

    def _start_process(self, *, action_label: str = "start") -> bool:
        if self.is_running or self._active_state in {"activating", "active", "deactivating"}:
            self.operation_state_changed.emit("rejected", "Managed server is already running.")
            return False
        assert self._profile is not None
        ok, err, server_dir, jar_rel, runtime = self._validate_launch(self._profile)
        if not ok or server_dir is None or jar_rel is None or runtime is None:
            self._finish_operation(
                action_label,
                OperationOutcome.COMMAND_FAILED,
                err,
                success=False,
            )
            return False

        program, args = self._build_command(self._profile, jar_rel, runtime)
        proc = QProcess(self)
        proc.setWorkingDirectory(str(server_dir))
        proc.readyReadStandardOutput.connect(self._on_ready_stdout)
        proc.readyReadStandardError.connect(self._on_ready_stderr)
        proc.started.connect(self._on_process_started)
        proc.finished.connect(self._on_process_finished)
        proc.errorOccurred.connect(self._on_process_error)

        self._process = proc
        self._stdout_remainder = ""
        self._stderr_remainder = ""
        self._pending_action = action_label
        self._restart_after_stop = False
        self._stop_stage = ""
        self._active_state = "activating"
        self._sub_state = "starting"
        self._exec_main_status = ""
        self._result = ""

        verb = "Restarting" if action_label == "restart" else "Starting"
        self.operation_state_changed.emit(
            "requesting", f"{verb} {self._profile.name}..."
        )
        self.emit_status()
        proc.start(program, args)
        return True

    def _stop_process(self, *, restart: bool) -> bool:
        if not self.is_running or self._process is None:
            self._active_state = "inactive"
            self._sub_state = "stopped"
            self.emit_status()
            self._finish_operation(
                "stop",
                OperationOutcome.VERIFIED,
                "Managed server is already stopped.",
                success=True,
            )
            return True

        self._pending_action = "restart" if restart else "stop"
        self._restart_after_stop = restart
        self._stop_stage = "graceful"
        self._active_state = "deactivating"
        self._sub_state = "stopping"
        label = "Restarting" if restart else "Stopping"
        name = self._profile.name if self._profile else "server"
        self.operation_state_changed.emit("requesting", f"{label} {name} gracefully...")
        self.emit_status()

        try:
            self._process.write(b"stop\n")
            self._process.waitForBytesWritten(250)
        except OSError:
            pass
        self._stop_timer.start(self._graceful_timeout_ms)
        return True

    def _on_stop_timer_expired(self) -> None:
        if not self.is_running or self._process is None:
            return
        if self._stop_stage == "graceful":
            self._stop_stage = "terminate"
            self._process.terminate()
            self._stop_timer.start(self._terminate_timeout_ms)
        elif self._stop_stage == "terminate":
            self._stop_stage = "kill"
            self._process.kill()

    def _send_allowlisted_stdin(self, command: bytes) -> bool:
        """Write only one of the hardcoded parameterless stdin commands when active."""
        if command not in {b"whitelist reload\n", b"save-all\n", b"list\n"}:
            return False
        if not self.is_running or self._process is None or self._active_state != "active":
            return False
        written = self._process.write(command)
        return written > 0

    def send_whitelist_reload(self) -> bool:
        """Strictly allowlisted stdin command: writes literal 'whitelist reload\\n' only."""
        return self._send_allowlisted_stdin(b"whitelist reload\n")

    def send_save_all(self) -> bool:
        """Strictly allowlisted stdin command: writes literal 'save-all\\n' only."""
        return self._send_allowlisted_stdin(b"save-all\n")

    def send_list_players(self) -> bool:
        """Strictly allowlisted stdin command: writes literal 'list\\n' only."""
        return self._send_allowlisted_stdin(b"list\n")

    def _ingest_chunk(self, raw_bytes: bytes, *, is_stderr: bool) -> None:
        text = raw_bytes.decode("utf-8", errors="replace")
        buf = self._stderr_remainder if is_stderr else self._stdout_remainder
        lines, remainder = split_log_lines(buf, text)
        if is_stderr:
            self._stderr_remainder = remainder
        else:
            self._stdout_remainder = remainder

        if not lines:
            return
        redacted = [redact_sensitive_text(line) for line in lines]
        self._history.extend(redacted)
        self.lines_received.emit(redacted)

    def _flush_remainders(self) -> None:
        flushed: list[str] = []
        for rem in (self._stdout_remainder, self._stderr_remainder):
            cleaned = rem.strip("\r\n")
            if cleaned:
                flushed.append(redact_sensitive_text(cleaned))
        self._stdout_remainder = ""
        self._stderr_remainder = ""
        if flushed:
            self._history.extend(flushed)
            self.lines_received.emit(flushed)

    def _on_ready_stdout(self) -> None:
        if self._process is not None:
            self._ingest_chunk(bytes(self._process.readAllStandardOutput()), is_stderr=False)

    def _on_ready_stderr(self) -> None:
        if self._process is not None:
            self._ingest_chunk(bytes(self._process.readAllStandardError()), is_stderr=True)

    def _on_process_started(self) -> None:
        if self._process is None:
            return
        pid = int(self._process.processId() or 0)
        self._last_pid = pid if pid > 0 else None
        self._active_state = "active"
        self._sub_state = "running"
        self._active_enter_ts = _iso_now()
        self.emit_status()
        if self._pending_action in {"start", "restart"}:
            action = self._pending_action
            name = self._profile.name if self._profile else "Managed server"
            verb = "Restarted" if action == "restart" else "Started"
            self._finish_operation(
                action,
                OperationOutcome.VERIFIED,
                f"{verb} {name} (PID {self._last_pid})." if self._last_pid else f"{verb} {name}.",
                success=True,
            )

    def _on_process_error(self, error: QProcess.ProcessError) -> None:
        if error != QProcess.ProcessError.FailedToStart:
            return
        self._stop_timer.stop()
        old_proc = self._process
        err_text = old_proc.errorString() if old_proc else "Process failed to start."
        self._active_state = "failed"
        self._sub_state = "failed"
        self._result = "exit-code"
        self._exec_main_status = "-1"
        self._inactive_enter_ts = _iso_now()
        self._process = None
        self._last_pid = None
        if old_proc is not None:
            old_proc.deleteLater()
        self.emit_status()
        self._finish_operation(
            self._pending_action or "start",
            OperationOutcome.COMMAND_FAILED,
            f"Failed to launch server process: {err_text}",
            success=False,
        )

    def _on_process_finished(
        self, exit_code: int, exit_status: QProcess.ExitStatus
    ) -> None:
        self._stop_timer.stop()
        if self._process is not None:
            self._on_ready_stdout()
            self._on_ready_stderr()
        self._flush_remainders()

        self._exec_main_status = str(exit_code)
        self._inactive_enter_ts = _iso_now()
        was_intentional_stop = self._stop_stage != "" or self._pending_action in {
            "stop",
            "restart",
        }
        should_restart = self._restart_after_stop
        self._restart_after_stop = False
        old_proc = self._process
        self._process = None
        self._last_pid = None
        if old_proc is not None:
            old_proc.deleteLater()

        clean_exit = (
            exit_status == QProcess.ExitStatus.NormalExit and exit_code == 0
        )
        if clean_exit or (was_intentional_stop and self._stop_stage in {"graceful", "terminate"}):
            self._active_state = "inactive"
            self._sub_state = "stopped"
            self._result = "success" if clean_exit else "stopped"
        else:
            self._active_state = "failed"
            self._sub_state = "failed"
            self._result = (
                "signal" if exit_status == QProcess.ExitStatus.CrashExit else "exit-code"
            )

        self.emit_status()

        if should_restart:
            self._stop_stage = ""
            self._pending_action = None
            self._start_process(action_label="restart")
            return

        action = self._pending_action or "stop"
        if was_intentional_stop:
            outcome = (
                OperationOutcome.VERIFIED
                if self._active_state == "inactive"
                else OperationOutcome.FAILED_STATE
            )
            msg = (
                "Managed server stopped."
                if outcome == OperationOutcome.VERIFIED
                else f"Managed server exited with code {exit_code}."
            )
            self._stop_stage = ""
            self._finish_operation(action, outcome, msg, success=(outcome == OperationOutcome.VERIFIED))
        elif self._active_state == "failed":
            msg = f"Managed server exited unexpectedly (code {exit_code})."
            if self._pending_action is not None:
                self._finish_operation(
                    self._pending_action, OperationOutcome.FAILED_STATE, msg, success=False
                )
            else:
                self.error_occurred.emit(msg)
        else:
            self._pending_action = None

    def _finish_operation(
        self,
        action: str,
        outcome: OperationOutcome,
        message: str,
        *,
        success: bool,
    ) -> None:
        self._pending_action = None
        self._stop_stage = ""
        res = OperationResult(
            action=action,
            outcome=outcome,
            success=success,
            message=message,
            verified_state=self._active_state,
        )
        self.operation_result_received.emit(res)
        self.operation_state_changed.emit("completed" if success else "failed", message)
        self.operation_finished.emit(action, success, message)

    def cleanup(self) -> None:
        """Gracefully stop/terminate the running managed server during app shutdown."""
        self._stop_timer.stop()
        self._restart_after_stop = False
        proc = self._process
        if proc is None or proc.state() == QProcess.ProcessState.NotRunning:
            self._process = None
            return
        try:
            proc.write(b"stop\n")
            proc.waitForBytesWritten(250)
        except OSError:
            pass
        if not proc.waitForFinished(min(self._graceful_timeout_ms, 5000)):
            proc.terminate()
            if not proc.waitForFinished(min(self._terminate_timeout_ms, 2000)):
                proc.kill()
                proc.waitForFinished(1000)
        self._flush_remainders()
        self._process = None
        self._last_pid = None
        self._active_state = "inactive"
        self._sub_state = "stopped"
