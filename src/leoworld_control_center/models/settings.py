from dataclasses import dataclass


VALID_THEMES = ("obsidian", "slate")
VALID_REFRESH_INTERVALS = (5, 10, 15, 30, 60)
VALID_LOG_LIMITS = (200, 500, 1000, 2000)


@dataclass(frozen=True)
class AppSettings:
    """Validated local application preferences (no secrets)."""

    theme: str = "obsidian"
    refresh_interval_seconds: int = 5
    log_history_lines: int = 500
    log_auto_follow: bool = True
    log_wrap_lines: bool = False

    @classmethod
    def from_mapping(cls, raw: dict) -> "AppSettings":
        theme = raw.get("theme", "obsidian")
        if theme not in VALID_THEMES:
            theme = "obsidian"

        refresh = raw.get("refresh_interval_seconds", 5)
        if not isinstance(refresh, int) or refresh not in VALID_REFRESH_INTERVALS:
            refresh = 5

        log_lines = raw.get("log_history_lines", 500)
        if not isinstance(log_lines, int) or log_lines not in VALID_LOG_LIMITS:
            log_lines = 500

        auto_follow = raw.get("log_auto_follow", True)
        if not isinstance(auto_follow, bool):
            auto_follow = True

        wrap_lines = raw.get("log_wrap_lines", False)
        if not isinstance(wrap_lines, bool):
            wrap_lines = False

        return cls(
            theme=theme,
            refresh_interval_seconds=refresh,
            log_history_lines=log_lines,
            log_auto_follow=auto_follow,
            log_wrap_lines=wrap_lines,
        )

    def to_dict(self) -> dict[str, object]:
        return {
            "theme": self.theme,
            "refresh_interval_seconds": self.refresh_interval_seconds,
            "log_history_lines": self.log_history_lines,
            "log_auto_follow": self.log_auto_follow,
            "log_wrap_lines": self.log_wrap_lines,
        }
