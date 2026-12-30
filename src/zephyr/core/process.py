from dataclasses import dataclass
import re
from typing import Callable

from PySide6.QtCore import QObject, QProcess, QTimer

ALLOWED_EXECUTABLES = frozenset({
    "systemctl",
    "journalctl",
    "du",
    "df",
    "findmnt",
    "btrfs",
    "tailscale",
    "ss",
    "ps",
    "firewall-cmd",
    "cp",
})

DEFAULT_COMMAND_TIMEOUT_MS = 15000

_SENSITIVE_TEXT_PATTERNS = (
    re.compile(
        r"(?i)(?<![\w/])/(?:login|register|changepassword|changepass)(?:\s+[^;|\r\n]+)"
    ),
    re.compile(r"(?i)tskey-[A-Za-z0-9_-]+"),
    re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]+"),
    re.compile(
        r"""(?i)\bpassphrase\s*[:=]\s*(?:"[^"]*"|'[^']*'|[^,;|\r\n]+)"""
    ),
    re.compile(
        r"""(?i)\b(?:password|secret|token|api[-_]?key)\s*[:=]\s*(?:"[^"]*"|'[^']*'|\S+)"""
    ),
)

_AUTH_FILENAME_PATTERN = re.compile(r"(?i)offline-utils(?:-auth)?\.json\b")


def redact_sensitive_text(
    text: str,
    *,
    include_auth_filenames: bool = False,
    collapse_whitespace: bool = False,
    max_length: int | None = None,
) -> str:
    """Redact auth commands, tokens, passphrases, credentials, and optional auth filenames."""
    raw = text or ""
    if not raw:
        return ""

    patterns = (
        (*_SENSITIVE_TEXT_PATTERNS, _AUTH_FILENAME_PATTERN)
        if include_auth_filenames
        else _SENSITIVE_TEXT_PATTERNS
    )

    if collapse_whitespace:
        redacted_lines: list[str] = []
        for line in raw.splitlines():
            cleaned_line = " ".join(line.split())
            for pattern in patterns:
                cleaned_line = pattern.sub("[redacted]", cleaned_line)
            if cleaned_line:
                redacted_lines.append(cleaned_line)
        cleaned = " ".join(redacted_lines)
    else:
        lines = raw.splitlines(keepends=True)
        out_parts: list[str] = []
        for line in lines:
            cleaned_line = line
            for pattern in patterns:
                cleaned_line = pattern.sub("[redacted]", cleaned_line)
            out_parts.append(cleaned_line)
        cleaned = "".join(out_parts)

    if max_length is not None and max_length >= 0:
        return cleaned[:max_length]
    return cleaned


def format_bytes(num_bytes: int | None) -> str:
    """Format a byte count into human-readable binary units."""
    if num_bytes is None or num_bytes < 0:
        return "—"

    value = float(num_bytes)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if value < 1024.0 or unit == "TiB":
            if unit == "B":
                return f"{int(value)} B"
            return f"{value:.2f} {unit}"
        value /= 1024.0
    return f"{num_bytes} B"


@dataclass(frozen=True)
class CommandResult:
    """Structured result of an asynchronous QProcess command execution."""

    program: str
    args: tuple[str, ...]
    exit_code: int
    exit_status: QProcess.ExitStatus | None
    stdout: str
    stderr: str
    timed_out: bool = False
    startup_error: str = ""

    @property
    def succeeded(self) -> bool:
        return (
            not self.timed_out
            and not self.startup_error
            and self.exit_code == 0
            and self.exit_status == QProcess.ExitStatus.NormalExit
        )


class AsyncCommandRunner(QObject):
    """Shared asynchronous QProcess runner with explicit executable allowlist."""

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self._processes: list[QProcess] = []

    @property
    def has_running_processes(self) -> bool:
        return any(
            proc.state() != QProcess.ProcessState.NotRunning
            for proc in self._processes
        )

    def run(
        self,
        program: str,
        args: list[str],
        callback: Callable[[CommandResult], None],
        timeout_ms: int = DEFAULT_COMMAND_TIMEOUT_MS,
    ) -> bool:
        if program not in ALLOWED_EXECUTABLES:
            callback(
                CommandResult(
                    program=program,
                    args=tuple(args),
                    exit_code=-1,
                    exit_status=None,
                    stdout="",
                    stderr=f"Command '{program}' is not in the allowlist.",
                    startup_error="Disallowed executable",
                )
            )
            return False

        process = QProcess(self)
        self._processes.append(process)

        timeout = QTimer(process)
        timeout.setSingleShot(True)

        completed = False
        timed_out = False

        def finish(
            code: int,
            status: QProcess.ExitStatus | None,
            startup_error: str = "",
        ) -> None:
            nonlocal completed
            if completed:
                return
            completed = True
            timeout.stop()

            stdout = bytes(process.readAllStandardOutput()).decode(
                "utf-8", errors="replace"
            )
            stderr = bytes(process.readAllStandardError()).decode(
                "utf-8", errors="replace"
            )

            if timed_out:
                stderr = f"Command timed out after {timeout_ms / 1000:g} seconds."
            elif startup_error and not stderr.strip():
                stderr = startup_error
            elif (
                code != 0 or status != QProcess.ExitStatus.NormalExit
            ) and not stderr.strip():
                if status == QProcess.ExitStatus.CrashExit:
                    stderr = f"{program} terminated unexpectedly."
                else:
                    stderr = f"{program} exited with code {code}."

            result = CommandResult(
                program=program,
                args=tuple(args),
                exit_code=code,
                exit_status=status,
                stdout=stdout,
                stderr=stderr,
                timed_out=timed_out,
                startup_error=startup_error,
            )

            try:
                callback(result)
            finally:
                if process in self._processes:
                    self._processes.remove(process)
                process.deleteLater()

        def on_timeout() -> None:
            nonlocal timed_out
            if completed:
                return
            timed_out = True
            process.kill()

        def on_finished(code: int, status: QProcess.ExitStatus) -> None:
            finish(code, status)

        def on_error(error: QProcess.ProcessError) -> None:
            if error == QProcess.ProcessError.FailedToStart:
                finish(
                    -1,
                    QProcess.ExitStatus.CrashExit,
                    process.errorString(),
                )

        process.finished.connect(on_finished)
        process.errorOccurred.connect(on_error)
        timeout.timeout.connect(on_timeout)

        timeout.start(timeout_ms)
        process.start(program, list(args))
        return True

    def terminate_all(self) -> None:
        for proc in list(self._processes):
            proc.blockSignals(True)
            if proc.state() != QProcess.ProcessState.NotRunning:
                proc.terminate()
                if not proc.waitForFinished(500):
                    proc.kill()
                    proc.waitForFinished(500)
            proc.blockSignals(False)
            if proc in self._processes:
                self._processes.remove(proc)
