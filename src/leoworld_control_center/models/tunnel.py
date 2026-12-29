"""Immutable domain models for built-in tunnel control and standalone reflink backups."""

from dataclasses import dataclass
from enum import StrEnum


class TunnelState(StrEnum):
    """Normalized state for an optional host-side playit.gg IPC tunnel."""

    NOT_INSTALLED = "not_installed"
    STOPPED = "stopped"
    STARTING = "starting"
    CLAIM_REQUIRED = "claim_required"
    CONNECTED = "connected"
    STOPPING = "stopping"
    ERROR = "error"


@dataclass(frozen=True)
class TunnelStatus:
    """Read-only status snapshot for a per-profile playit.gg tunnel (never contains secrets)."""

    state: TunnelState = TunnelState.STOPPED
    provider: str = "playit"
    binary_path: str = ""
    public_address: str = ""
    claim_url: str = ""
    status_message: str = ""
    error: str = ""

    @property
    def is_running(self) -> bool:
        return self.state in {
            TunnelState.STARTING,
            TunnelState.CLAIM_REQUIRED,
            TunnelState.CONNECTED,
            TunnelState.STOPPING,
        }


@dataclass(frozen=True)
class StandaloneBackupResult:
    """Structured outcome of a non-destructive standalone reflink backup copy."""

    success: bool
    snapshot_path: str = ""
    message: str = ""
    skipped_reason: str = ""
