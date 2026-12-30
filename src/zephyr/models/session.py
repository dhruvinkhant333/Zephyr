"""Immutable domain models for Host+Play session automation and crossplay status."""

from dataclasses import dataclass, field
from enum import StrEnum


class KeepAwakeState(StrEnum):
    """Status of the systemd-inhibit sleep guard during active sessions."""

    INACTIVE = "inactive"
    ACTIVE = "active"
    UNAVAILABLE = "unavailable"
    ERROR = "error"


@dataclass(frozen=True)
class KeepAwakeStatus:
    """Read-only state report for the host keep-awake guard."""

    state: KeepAwakeState = KeepAwakeState.INACTIVE
    detail: str = ""


@dataclass(frozen=True)
class EmptyServerCountdown:
    """Snapshot of the monotonic auto-stop-when-empty countdown tracker."""

    active: bool = False
    remaining_seconds: int | None = None
    threshold_minutes: int = 0
    expired: bool = False
    reason: str = ""


@dataclass(frozen=True)
class CrossplayStatus:
    """Filename-only GeyserMC crossplay detection status."""

    geyser_detected: bool = False
    detected_files: tuple[str, ...] = field(default_factory=tuple)
    java_port: int = 25565
    bedrock_udp_port: int = 19132
    note: str = ""


@dataclass(frozen=True)
class AutoWakeStatus:
    """Status snapshot for the lightweight localhost idle auto-wake proxy."""

    enabled: bool = False
    listening: bool = False
    port: int | None = None
    last_woken_by: str = ""
    detail: str = ""
