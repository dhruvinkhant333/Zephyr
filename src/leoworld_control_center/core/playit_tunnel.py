"""Built-in playitd --ipc stdio tunnel controller with strict whitelist safety gate."""

import json
import os
from pathlib import Path
import shutil
import stat

from PySide6.QtCore import QObject, QProcess, QStandardPaths, QTimer, Signal

from leoworld_control_center.core.logs import split_log_lines
from leoworld_control_center.core.process import redact_sensitive_text
from leoworld_control_center.core.server_config import ServerConfigInfo
from leoworld_control_center.models.profile import validate_profile_id
from leoworld_control_center.models.tunnel import TunnelState, TunnelStatus

_SECRET_KEY_TOKENS = ("secret", "token", "password", "api_key", "apikey", "auth", "credential")
DEFAULT_STOP_TIMEOUT_MS = 4000
DEFAULT_KILL_TIMEOUT_MS = 2000


def default_tunnels_root() -> Path:
    config_dir = QStandardPaths.writableLocation(
        QStandardPaths.StandardLocation.GenericConfigLocation
    )
    if not config_dir:
        config_dir = os.environ.get("XDG_CONFIG_HOME", "")
    base = Path(config_dir) if config_dir else (Path.home() / ".config")
    return base / "leoworld-control-center" / "tunnels"


def find_playit_binary(configured_path: str = "") -> str:
    """Locate an installed playit/playitd binary without auto-downloading unverified binaries."""
    cfg = (configured_path or "").strip()
    if cfg:
        if cfg.startswith("-") or "\x00" in cfg:
            return ""
        p = Path(cfg)
        try:
            st = os.stat(p)
        except OSError:
            return ""
        if stat.S_ISREG(st.st_mode) and os.access(p, os.X_OK):
            return str(p)
        return ""

    for name in ("playit", "playitd"):
        found = shutil.which(name)
        if found:
            return found
    return ""


def evaluate_tunnel_safety_gate(
    server_config: ServerConfigInfo | None,
) -> tuple[bool, str]:
    """Refuse public tunnel exposure when online-mode=false and whitelist is not enabled."""
    if server_config is None or not server_config.exists:
        return True, ""
    if server_config.online_mode is False and server_config.whitelist is not True:
        return (
            False,
            "Friends-Only Mode (whitelist) is OFF on an offline-mode server. "
            "Enable Friends-Only Mode in Settings and add your friends before "
            "starting a public playit.gg tunnel.",
        )
    return True, ""


def _scrub_secret_fields(obj: object) -> object:
    if isinstance(obj, dict):
        cleaned: dict[str, object] = {}
        for k, v in obj.items():
            key_str = str(k)
            if any(tok in key_str.lower() for tok in _SECRET_KEY_TOKENS):
                continue
            cleaned[key_str] = _scrub_secret_fields(v)
        return cleaned
    if isinstance(obj, list):
        return [_scrub_secret_fields(item) for item in obj]
    if isinstance(obj, str):
        return redact_sensitive_text(obj, include_auth_filenames=True)
    return obj


def _extract_first_str(payload: dict[str, object], keys: tuple[str, ...]) -> str:
    for key in keys:
        val = payload.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return ""


def parse_playit_ipc_line(line: str) -> dict[str, object] | None:
    """Defensively parse one newline-delimited JSON event from playitd --ipc stdio."""
    text = (line or "").strip()
    if not text or not text.startswith("{"):
        return None
    try:
        raw = json.loads(text)
    except ValueError:
        return None
    if not isinstance(raw, dict):
        return None

    sanitized = _scrub_secret_fields(raw)
    if not isinstance(sanitized, dict):
        return None

    event_name = _extract_first_str(sanitized, ("event", "type", "state", "status")).lower()
    message = _extract_first_str(sanitized, ("message", "msg", "detail"))
    claim_url = _extract_first_str(sanitized, ("claim_url", "url", "claimUrl"))
    public_addr = _extract_first_str(
        sanitized, ("public_address", "address", "domain", "assigned_domain", "publicAddress")
    )

    nested = sanitized.get("data")
    if isinstance(nested, dict):
        if not event_name:
            event_name = _extract_first_str(nested, ("event", "type", "state", "status")).lower()
        if not message:
            message = _extract_first_str(nested, ("message", "msg", "detail"))
        if not claim_url:
            claim_url = _extract_first_str(nested, ("claim_url", "url", "claimUrl"))
        if not public_addr:
            public_addr = _extract_first_str(
                nested, ("public_address", "address", "domain", "assigned_domain", "publicAddress")
            )

    # Guard claim_url to https:// only for safe display/copy.
    if claim_url and not claim_url.lower().startswith("https://"):
        claim_url = ""

    return {
        "event": event_name,
        "message": message,
        "claim_url": claim_url,
        "public_address": public_addr,
    }


class PlayitTunnelService(QObject):
    """Per-profile playitd --ipc stdio controller (never reads playit.toml contents)."""

    status_changed = Signal(object)

    def __init__(
        self,
        parent: QObject | None = None,
        *,
        tunnels_root: Path | None = None,
        configured_binary: str = "",
        stop_timeout_ms: int = DEFAULT_STOP_TIMEOUT_MS,
        kill_timeout_ms: int = DEFAULT_KILL_TIMEOUT_MS,
    ):
        super().__init__(parent)
        self._tunnels_root = (
            Path(tunnels_root) if tunnels_root is not None else default_tunnels_root()
        )
        self._configured_binary = configured_binary
        self._stop_timeout_ms = max(200, int(stop_timeout_ms))
        self._kill_timeout_ms = max(200, int(kill_timeout_ms))
        self._profile_id = ""
        self._process: QProcess | None = None
        self._stdout_remainder = ""
        self._stderr_remainder = ""
        self._stop_stage = ""

        self._stop_timer = QTimer(self)
        self._stop_timer.setSingleShot(True)
        self._stop_timer.timeout.connect(self._on_stop_timeout)

        binary = find_playit_binary(self._configured_binary)
        self._status = TunnelStatus(
            state=TunnelState.STOPPED if binary else TunnelState.NOT_INSTALLED,
            binary_path=binary,
            status_message=(
                "Ready to start playit.gg tunnel."
                if binary
                else "playit / playitd binary not found in PATH."
            ),
        )

    @property
    def status(self) -> TunnelStatus:
        return self._status

    @property
    def is_running(self) -> bool:
        return (
            self._process is not None
            and self._process.state() != QProcess.ProcessState.NotRunning
        )

    def set_profile_id(self, profile_id: str) -> None:
        """Switch active profile tunnel context, stopping any running tunnel first."""
        if self.is_running:
            self.cleanup()
        self._profile_id = validate_profile_id(profile_id) if profile_id else ""
        self.refresh_binary()

    def refresh_binary(self) -> TunnelStatus:
        if self.is_running:
            return self._status
        binary = find_playit_binary(self._configured_binary)
        self._emit_status(
            TunnelStatus(
                state=TunnelState.STOPPED if binary else TunnelState.NOT_INSTALLED,
                binary_path=binary,
                status_message=(
                    "Ready to start playit.gg tunnel."
                    if binary
                    else "playit / playitd is not installed on this PC."
                ),
            )
        )
        return self._status

    def _profile_tunnel_paths(self, profile_id: str) -> tuple[Path, Path]:
        safe_id = validate_profile_id(profile_id)
        prof_dir = self._tunnels_root / safe_id
        if prof_dir.is_symlink():
            raise ValueError("Refusing to use symlinked tunnel directory.")
        prof_dir.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(prof_dir, 0o700)
        except OSError:
            pass
        return prof_dir / "playit.toml", prof_dir / "playit.log"

    def start_tunnel(
        self,
        profile_id: str,
        *,
        server_config: ServerConfigInfo | None = None,
    ) -> bool:
        """Start playitd --ipc stdio after verifying binary and whitelist safety gate."""
        allowed, reason = evaluate_tunnel_safety_gate(server_config)
        if not allowed:
            self._emit_status(
                TunnelStatus(
                    state=TunnelState.ERROR,
                    binary_path=find_playit_binary(self._configured_binary),
                    error=reason,
                    status_message=reason,
                )
            )
            return False

        binary = find_playit_binary(self._configured_binary)
        if not binary:
            self._emit_status(
                TunnelStatus(
                    state=TunnelState.NOT_INSTALLED,
                    status_message="Install playit.gg (playit / playitd) first to enable built-in tunnels.",
                )
            )
            return False

        if self.is_running:
            return True

        try:
            secret_path, log_path = self._profile_tunnel_paths(profile_id)
        except ValueError as exc:
            self._emit_status(
                TunnelStatus(
                    state=TunnelState.ERROR,
                    binary_path=binary,
                    error=str(exc),
                    status_message=str(exc),
                )
            )
            return False

        self._profile_id = validate_profile_id(profile_id)
        self._stdout_remainder = ""
        self._stderr_remainder = ""
        self._stop_stage = ""

        proc = QProcess(self)
        proc.readyReadStandardOutput.connect(self._on_stdout)
        proc.readyReadStandardError.connect(self._on_stderr)
        proc.finished.connect(self._on_finished)
        proc.errorOccurred.connect(self._on_error)
        self._process = proc

        self._emit_status(
            TunnelStatus(
                state=TunnelState.STARTING,
                binary_path=binary,
                status_message="Starting playit.gg tunnel...",
            )
        )
        # Never open, read, or log playit.toml contents; pass path strictly as CLI argument.
        args = [
            "--ipc",
            "stdio",
            "--secret-path",
            str(secret_path),
            "--log-path",
            str(log_path),
        ]
        proc.start(binary, args)
        return True

    def stop_tunnel(self) -> None:
        if not self.is_running or self._process is None:
            self.refresh_binary()
            return
        if self._stop_stage:
            return
        self._stop_stage = "close_stdin"
        self._emit_status(
            TunnelStatus(
                state=TunnelState.STOPPING,
                binary_path=self._status.binary_path,
                public_address=self._status.public_address,
                status_message="Stopping playit.gg tunnel...",
            )
        )
        self._process.closeWriteChannel()
        self._stop_timer.start(self._stop_timeout_ms)

    def _on_stop_timeout(self) -> None:
        if not self.is_running or self._process is None:
            return
        if self._stop_stage == "close_stdin":
            self._stop_stage = "terminate"
            self._process.terminate()
            self._stop_timer.start(self._kill_timeout_ms)
        elif self._stop_stage == "terminate":
            self._stop_stage = "kill"
            self._process.kill()

    def _on_stdout(self) -> None:
        if self._process is None:
            return
        chunk = bytes(self._process.readAllStandardOutput()).decode("utf-8", errors="replace")
        lines, self._stdout_remainder = split_log_lines(self._stdout_remainder, chunk)
        for line in lines:
            self._handle_ipc_line(line)

    def _on_stderr(self) -> None:
        if self._process is None:
            return
        chunk = bytes(self._process.readAllStandardError()).decode("utf-8", errors="replace")
        lines, self._stderr_remainder = split_log_lines(self._stderr_remainder, chunk)
        for line in lines:
            # Redact anything stderr emits; never surface secret file contents.
            parsed = parse_playit_ipc_line(line)
            if parsed is not None:
                self._handle_parsed_event(parsed)

    def _handle_ipc_line(self, line: str) -> None:
        parsed = parse_playit_ipc_line(line)
        if parsed is not None:
            self._handle_parsed_event(parsed)

    def _handle_parsed_event(self, parsed: dict[str, object]) -> None:
        ev = str(parsed.get("event") or "")
        msg = str(parsed.get("message") or "")
        claim_url = str(parsed.get("claim_url") or "")
        public_addr = str(parsed.get("public_address") or "")

        if ev in ("claim_required", "claim", "setup_required") or (claim_url and not public_addr):
            self._emit_status(
                TunnelStatus(
                    state=TunnelState.CLAIM_REQUIRED,
                    binary_path=self._status.binary_path,
                    claim_url=claim_url,
                    status_message=msg or "Open the claim link in your browser to link this tunnel.",
                )
            )
            return

        if ev in ("connected", "ready", "tunnel_ready", "active") or public_addr:
            self._emit_status(
                TunnelStatus(
                    state=TunnelState.CONNECTED,
                    binary_path=self._status.binary_path,
                    public_address=public_addr or self._status.public_address,
                    status_message=msg or "Tunnel connected and ready for friends.",
                )
            )
            return

        if ev in ("error", "failed"):
            self._emit_status(
                TunnelStatus(
                    state=TunnelState.ERROR,
                    binary_path=self._status.binary_path,
                    error=msg or "Tunnel reported an error.",
                    status_message=msg or "Tunnel reported an error.",
                )
            )
            return

        if ev in ("stopped", "closed"):
            self._emit_status(
                TunnelStatus(
                    state=TunnelState.STOPPED,
                    binary_path=self._status.binary_path,
                    status_message=msg or "Tunnel stopped.",
                )
            )

    def _on_error(self, error: QProcess.ProcessError) -> None:
        if error != QProcess.ProcessError.FailedToStart:
            return
        self._stop_timer.stop()
        err = self._process.errorString() if self._process else "Failed to start playitd."
        self._process = None
        self._emit_status(
            TunnelStatus(
                state=TunnelState.ERROR,
                binary_path=self._status.binary_path,
                error=redact_sensitive_text(err, include_auth_filenames=True),
                status_message=redact_sensitive_text(err, include_auth_filenames=True),
            )
        )

    def _on_finished(self, exit_code: int, exit_status: QProcess.ExitStatus) -> None:
        self._stop_timer.stop()
        if self._process is not None:
            self._on_stdout()
            self._on_stderr()
        if self._stdout_remainder.strip():
            self._handle_ipc_line(self._stdout_remainder)
            self._stdout_remainder = ""
        self._stderr_remainder = ""

        was_stopping = bool(self._stop_stage)
        self._stop_stage = ""
        old = self._process
        self._process = None
        if old is not None:
            old.deleteLater()

        binary = find_playit_binary(self._configured_binary)
        if was_stopping or (exit_status == QProcess.ExitStatus.NormalExit and exit_code == 0):
            self._emit_status(
                TunnelStatus(
                    state=TunnelState.STOPPED if binary else TunnelState.NOT_INSTALLED,
                    binary_path=binary,
                    status_message="Tunnel stopped.",
                )
            )
        else:
            self._emit_status(
                TunnelStatus(
                    state=TunnelState.ERROR,
                    binary_path=binary,
                    error=f"playitd exited unexpectedly (code {exit_code}).",
                    status_message=f"playitd exited unexpectedly (code {exit_code}).",
                )
            )

    def _emit_status(self, status: TunnelStatus) -> None:
        self._status = status
        self.status_changed.emit(status)

    def cleanup(self) -> None:
        """Unconditionally stop any running playitd process during exit or profile switch."""
        self._stop_timer.stop()
        proc = self._process
        if proc is None or proc.state() == QProcess.ProcessState.NotRunning:
            self._process = None
            return
        self._stop_stage = "close_stdin"
        proc.closeWriteChannel()
        if not proc.waitForFinished(min(self._stop_timeout_ms, 2000)):
            proc.terminate()
            if not proc.waitForFinished(min(self._kill_timeout_ms, 1000)):
                proc.kill()
                proc.waitForFinished(1000)
        self._process = None
        self._stop_stage = ""
        binary = find_playit_binary(self._configured_binary)
        self._emit_status(
            TunnelStatus(
                state=TunnelState.STOPPED if binary else TunnelState.NOT_INSTALLED,
                binary_path=binary,
                status_message="Tunnel stopped.",
            )
        )
