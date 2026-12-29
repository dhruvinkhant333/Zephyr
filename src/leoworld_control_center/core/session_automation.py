"""Session automation helpers: Keep-Awake guard, Auto-Stop on Empty, and Backup-on-Stop."""

import shutil
import time
from typing import Callable

from PySide6.QtCore import QObject, QProcess, Signal

from leoworld_control_center.models.session import (
    EmptyServerCountdown,
    KeepAwakeState,
    KeepAwakeStatus,
)

INHIBIT_PROGRAM = "systemd-inhibit"
INHIBIT_ARGS: tuple[str, ...] = (
    "--what=sleep",
    "--who=LeoWorld Control Center",
    "--why=Minecraft Host+Play session active",
    "--mode=block",
    "sleep",
    "infinity",
)


class KeepAwakeGuard(QObject):
    """Holds a systemd-inhibit sleep lock while a Host+Play server session is active."""

    status_changed = Signal(object)

    def __init__(
        self,
        parent: QObject | None = None,
        *,
        which_fn: Callable[[str], str | None] | None = None,
    ):
        super().__init__(parent)
        self._which_fn = which_fn or shutil.which
        self._process: QProcess | None = None
        self._stopping = False
        self._status = KeepAwakeStatus(state=KeepAwakeState.INACTIVE, detail="Idle")

    @property
    def status(self) -> KeepAwakeStatus:
        return self._status

    @property
    def is_holding(self) -> bool:
        return (
            self._process is not None
            and self._process.state() != QProcess.ProcessState.NotRunning
        )

    def _set_status(self, state: KeepAwakeState, detail: str = "") -> None:
        updated = KeepAwakeStatus(state=state, detail=detail)
        if updated != self._status:
            self._status = updated
            self.status_changed.emit(updated)

    def sync_state(self, *, enabled: bool, session_active: bool) -> KeepAwakeStatus:
        """Start or release the sleep inhibit lock according to settings and server state."""
        should_hold = bool(enabled and session_active)
        if should_hold:
            self._start_lock()
        else:
            self._release_lock(
                detail="Disabled" if not enabled else "Idle (server stopped)"
            )
        return self._status

    def _start_lock(self) -> None:
        if self.is_holding:
            return

        resolved = self._which_fn(INHIBIT_PROGRAM)
        if not resolved:
            self._set_status(
                KeepAwakeState.UNAVAILABLE,
                "systemd-inhibit not found; host sleep guard unavailable.",
            )
            return

        self._stopping = False
        proc = QProcess(self)
        self._process = proc

        def on_finished(code: int, status: QProcess.ExitStatus) -> None:
            was_stopping = self._stopping
            if self._process is proc:
                self._process = None
            self._stopping = False
            proc.deleteLater()
            if not was_stopping:
                if code != 0 or status != QProcess.ExitStatus.NormalExit:
                    self._set_status(
                        KeepAwakeState.ERROR,
                        f"systemd-inhibit exited unexpectedly (code {code}).",
                    )
                else:
                    self._set_status(KeepAwakeState.INACTIVE, "Released")

        def on_error(error: QProcess.ProcessError) -> None:
            if error == QProcess.ProcessError.FailedToStart:
                if self._process is proc:
                    self._process = None
                self._stopping = False
                proc.deleteLater()
                self._set_status(
                    KeepAwakeState.UNAVAILABLE,
                    proc.errorString() or "Failed to start systemd-inhibit.",
                )

        proc.finished.connect(on_finished)
        proc.errorOccurred.connect(on_error)
        proc.start(resolved, list(INHIBIT_ARGS))
        self._set_status(
            KeepAwakeState.ACTIVE,
            "Preventing host sleep while Minecraft session is active.",
        )

    def _release_lock(self, detail: str = "Idle") -> None:
        proc = self._process
        if proc is None:
            self._set_status(KeepAwakeState.INACTIVE, detail)
            return

        self._stopping = True
        if proc.state() != QProcess.ProcessState.NotRunning:
            proc.terminate()
            if not proc.waitForFinished(500):
                proc.kill()
                proc.waitForFinished(500)
        if self._process is proc:
            self._process = None
        self._stopping = False
        self._set_status(KeepAwakeState.INACTIVE, detail)

    def cleanup(self) -> None:
        self._release_lock(detail="Stopped on exit")


class EmptyServerTracker:
    """Monotonic tracker that triggers auto-stop only when SLP verifies 0 players online."""

    def __init__(self, clock: Callable[[], float] | None = None):
        self._clock = clock or time.monotonic
        self._empty_since: float | None = None
        self._triggered: bool = False

    def reset(self) -> None:
        self._empty_since = None
        self._triggered = False

    def update(
        self,
        *,
        server_active: bool,
        slp_available: bool | None,
        players_online: int | None,
        threshold_minutes: int,
    ) -> EmptyServerCountdown:
        threshold = max(0, int(threshold_minutes))
        if threshold == 0:
            self.reset()
            return EmptyServerCountdown(
                active=False,
                threshold_minutes=0,
                reason="Auto-stop disabled",
            )

        if not server_active:
            self.reset()
            return EmptyServerCountdown(
                active=False,
                threshold_minutes=threshold,
                reason="Server not active",
            )

        if slp_available is not True or players_online is None:
            self.reset()
            return EmptyServerCountdown(
                active=False,
                threshold_minutes=threshold,
                reason="Paused (SLP unavailable)",
            )

        if players_online > 0:
            self.reset()
            return EmptyServerCountdown(
                active=False,
                threshold_minutes=threshold,
                reason=f"{players_online} player(s) online",
            )

        now = self._clock()
        if self._empty_since is None:
            self._empty_since = now
            self._triggered = False

        elapsed = max(0.0, now - self._empty_since)
        target_sec = threshold * 60.0
        remaining = max(0, int(target_sec - elapsed + 0.999))

        if elapsed >= target_sec:
            if not self._triggered:
                self._triggered = True
                return EmptyServerCountdown(
                    active=True,
                    remaining_seconds=0,
                    threshold_minutes=threshold,
                    expired=True,
                    reason="Empty timer expired — stopping gracefully",
                )
            return EmptyServerCountdown(
                active=True,
                remaining_seconds=0,
                threshold_minutes=threshold,
                expired=False,
                reason="Stop already requested",
            )

        return EmptyServerCountdown(
            active=True,
            remaining_seconds=remaining,
            threshold_minutes=threshold,
            expired=False,
            reason="Server empty",
        )


class BackupOnStopCoordinator:
    """One-shot coordinator ensuring backup-on-stop waits for inactive state and free port."""

    def __init__(self):
        self._armed = False

    @property
    def is_armed(self) -> bool:
        return self._armed

    def arm(self) -> None:
        self._armed = True

    def cancel(self) -> None:
        self._armed = False

    def should_trigger(
        self,
        *,
        enabled: bool,
        server_active_state: str,
        port_listening: bool | None,
    ) -> bool:
        if not enabled:
            self._armed = False
            return False
        if not self._armed:
            return False
        if server_active_state != "inactive":
            return False
        if port_listening is not False:
            return False
        self._armed = False
        return True
