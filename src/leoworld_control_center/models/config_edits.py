"""Immutable domain models for guarded server config and whitelist edits."""

from dataclasses import dataclass, field

VALID_DIFFICULTIES: tuple[str, ...] = ("peaceful", "easy", "normal", "hard")
MIN_MAX_PLAYERS = 1
MAX_MAX_PLAYERS = 100
LAPTOP_RECOMMENDED_MAX_PLAYERS = 8
MIN_VIEW_DISTANCE = 4
MAX_VIEW_DISTANCE = 16
MIN_SIMULATION_DISTANCE = 4
MAX_SIMULATION_DISTANCE = 12


@dataclass(frozen=True)
class SafeServerTuning:
    """Narrow allowlisted subset of safe gameplay and load-tuning properties."""

    max_players: int | None = None
    view_distance: int | None = None
    simulation_distance: int | None = None
    difficulty: str | None = None
    white_list: bool | None = None
    enforce_whitelist: bool | None = None
    enforce_secure_profile: bool | None = None


LAPTOP_HOST_PLAY_PRESET = SafeServerTuning(
    max_players=8,
    view_distance=8,
    simulation_distance=6,
)


@dataclass(frozen=True)
class ConfigDiffLine:
    """Single key-level change preview comparing current vs proposed value."""

    key: str
    current: str
    proposed: str


@dataclass(frozen=True)
class ConfigWritePlan:
    """Validated preview plan required before any config or whitelist mutation."""

    target_path: str
    operation: str
    summary: str
    diffs: tuple[ConfigDiffLine, ...] = field(default_factory=tuple)
    warnings: tuple[str, ...] = field(default_factory=tuple)
    requires_restart: bool = False
    diff_text: str = ""
    proposed_content: str = ""

    @property
    def has_changes(self) -> bool:
        return bool(self.diffs)


@dataclass(frozen=True)
class ConfigWriteResult:
    """Verified outcome of an atomic config or whitelist write."""

    success: bool
    target_path: str
    backup_path: str = ""
    message: str = ""
    verified: bool = False
    warnings: tuple[str, ...] = field(default_factory=tuple)
