from dataclasses import dataclass
import re


VALID_THEMES = ("obsidian", "slate")
VALID_UI_MODES = ("simple", "advanced")
VALID_HARDWARE_PROFILES = ("laptop_host_play", "dedicated_high_spec")
HARDWARE_PROFILE_LABELS: dict[str, str] = {
    "laptop_host_play": "Host+Play Laptop (5-8 Players)",
    "dedicated_high_spec": "Dedicated / High-Spec",
}
VALID_HOST_RAM_WARN_GIB = (2, 3, 4, 6, 8)
VALID_AUTO_STOP_EMPTY_MINUTES = (0, 15, 20, 30, 45, 60)
VALID_REFRESH_INTERVALS = (5, 10, 15, 30, 60)
VALID_LOG_LIMITS = (200, 500, 1000, 2000)
VALID_PERF_HISTORY_LIMITS = (120, 360, 720, 1440)
VALID_CPU_WARN_THRESHOLDS = (70, 80, 85, 90, 95)
VALID_CPU_CRIT_THRESHOLDS = (80, 90, 95, 100, 120)
VALID_MEM_WARN_MIB = (1024, 1536, 1800, 2048, 3072)
VALID_MEM_CRIT_MIB = (1536, 2048, 2200, 2560, 4096)
VALID_SUSTAINED_SAMPLES = (2, 3, 5, 10)
VALID_NOTIFICATION_COOLDOWNS = (60, 300, 900, 1800)
DEFAULT_STANDALONE_BACKUP_RETENTION = 7
MIN_STANDALONE_BACKUP_RETENTION = 0
MAX_STANDALONE_BACKUP_RETENTION = 100
VALID_BACKUP_SCOPES = ("world_only", "full_server")
DEFAULT_BACKUP_SCOPE = "full_server"
VALID_BACKUP_COMPRESSIONS = ("reflink", "tar_gz")
DEFAULT_BACKUP_COMPRESSION = "reflink"
DEFAULT_BACKUP_EXCLUDE_PATTERNS = "logs,cache,libraries,versions,crash-reports"
MIN_BACKUP_MAX_STORAGE_GIB = 0
MAX_BACKUP_MAX_STORAGE_GIB = 500
DEFAULT_BACKUP_MAX_STORAGE_GIB = 0
DEFAULT_AUTO_WAKE_COOLDOWN_SECONDS = 30
MIN_AUTO_WAKE_COOLDOWN_SECONDS = 10
MAX_AUTO_WAKE_COOLDOWN_SECONDS = 300
DEFAULT_OWNER_USERNAME = ""
_MC_USERNAME_RE = re.compile(r"^[A-Za-z0-9_]{1,32}$")


@dataclass(frozen=True)
class AppSettings:
    """Validated local application preferences (no secrets)."""

    theme: str = "obsidian"
    ui_mode: str = "simple"
    hardware_profile: str = "laptop_host_play"
    host_ram_warn_gib: int = 4
    keep_awake_during_session: bool = True
    auto_stop_empty_minutes: int = 0
    backup_on_stop_enabled: bool = False
    auto_wake_enabled: bool = False
    auto_wake_whitelist_only: bool = True
    auto_wake_cooldown_seconds: int = DEFAULT_AUTO_WAKE_COOLDOWN_SECONDS
    standalone_backup_retention: int = DEFAULT_STANDALONE_BACKUP_RETENTION
    backup_scope: str = DEFAULT_BACKUP_SCOPE
    backup_exclude_patterns: str = DEFAULT_BACKUP_EXCLUDE_PATTERNS
    backup_max_storage_gib: int = DEFAULT_BACKUP_MAX_STORAGE_GIB
    backup_compression: str = DEFAULT_BACKUP_COMPRESSION
    privacy_mode_enabled: bool = False
    refresh_interval_seconds: int = 5
    log_history_lines: int = 500
    log_auto_follow: bool = True
    log_wrap_lines: bool = False
    perf_history_max_samples: int = 360
    perf_cpu_warn_percent: int = 85
    perf_cpu_crit_percent: int = 95
    perf_mem_warn_mib: int = 1800
    perf_mem_crit_mib: int = 2200
    perf_sustained_samples: int = 3
    owner_minecraft_username: str = DEFAULT_OWNER_USERNAME
    notifications_enabled: bool = True
    tray_icon_enabled: bool = False
    notification_cooldown_seconds: int = 300
    notify_server_crash: bool = True
    notify_backup_failure: bool = True
    notify_low_disk: bool = True
    notify_exposure: bool = True
    notify_overload: bool = True

    @classmethod
    def from_mapping(cls, raw: dict) -> "AppSettings":
        theme = raw.get("theme", "obsidian")
        if theme not in VALID_THEMES:
            theme = "obsidian"

        ui_mode = raw.get("ui_mode", "simple")
        if ui_mode not in VALID_UI_MODES:
            ui_mode = "simple"

        hardware_profile = raw.get("hardware_profile", "laptop_host_play")
        if hardware_profile not in VALID_HARDWARE_PROFILES:
            hardware_profile = "laptop_host_play"

        host_ram_warn = raw.get("host_ram_warn_gib", 4)
        if (
            not isinstance(host_ram_warn, int)
            or isinstance(host_ram_warn, bool)
            or host_ram_warn not in VALID_HOST_RAM_WARN_GIB
        ):
            host_ram_warn = 4

        auto_stop_empty = raw.get("auto_stop_empty_minutes", 0)
        if (
            not isinstance(auto_stop_empty, int)
            or isinstance(auto_stop_empty, bool)
            or auto_stop_empty not in VALID_AUTO_STOP_EMPTY_MINUTES
        ):
            auto_stop_empty = 0

        refresh = raw.get("refresh_interval_seconds", 5)
        if not isinstance(refresh, int) or isinstance(refresh, bool) or refresh not in VALID_REFRESH_INTERVALS:
            refresh = 5

        log_lines = raw.get("log_history_lines", 500)
        if not isinstance(log_lines, int) or isinstance(log_lines, bool) or log_lines not in VALID_LOG_LIMITS:
            log_lines = 500

        auto_follow = raw.get("log_auto_follow", True)
        if not isinstance(auto_follow, bool):
            auto_follow = True

        wrap_lines = raw.get("log_wrap_lines", False)
        if not isinstance(wrap_lines, bool):
            wrap_lines = False

        perf_limit = raw.get("perf_history_max_samples", 360)
        if not isinstance(perf_limit, int) or isinstance(perf_limit, bool) or perf_limit not in VALID_PERF_HISTORY_LIMITS:
            perf_limit = 360

        cpu_warn = raw.get("perf_cpu_warn_percent", 85)
        if not isinstance(cpu_warn, int) or isinstance(cpu_warn, bool) or cpu_warn not in VALID_CPU_WARN_THRESHOLDS:
            cpu_warn = 85

        cpu_crit = raw.get("perf_cpu_crit_percent", 95)
        if not isinstance(cpu_crit, int) or isinstance(cpu_crit, bool) or cpu_crit not in VALID_CPU_CRIT_THRESHOLDS:
            cpu_crit = 95
        if cpu_crit < cpu_warn:
            cpu_crit = next((v for v in VALID_CPU_CRIT_THRESHOLDS if v >= cpu_warn), 120)

        mem_warn = raw.get("perf_mem_warn_mib", 1800)
        if not isinstance(mem_warn, int) or isinstance(mem_warn, bool) or mem_warn not in VALID_MEM_WARN_MIB:
            mem_warn = 1800

        mem_crit = raw.get("perf_mem_crit_mib", 2200)
        if not isinstance(mem_crit, int) or isinstance(mem_crit, bool) or mem_crit not in VALID_MEM_CRIT_MIB:
            mem_crit = 2200
        if mem_crit < mem_warn:
            mem_crit = next((v for v in VALID_MEM_CRIT_MIB if v >= mem_warn), 4096)

        sustained = raw.get("perf_sustained_samples", 3)
        if not isinstance(sustained, int) or isinstance(sustained, bool) or sustained not in VALID_SUSTAINED_SAMPLES:
            sustained = 3

        raw_owner = raw.get("owner_minecraft_username", DEFAULT_OWNER_USERNAME)
        if isinstance(raw_owner, str):
            trimmed_owner = raw_owner.strip()
            if trimmed_owner == "":
                owner_username = ""
            elif _MC_USERNAME_RE.match(trimmed_owner):
                # Preserve exact case: offline UUIDs depend on exact username casing.
                owner_username = trimmed_owner
            else:
                owner_username = DEFAULT_OWNER_USERNAME
        else:
            owner_username = DEFAULT_OWNER_USERNAME

        def _bool_pref(key: str, default: bool) -> bool:
            val = raw.get(key, default)
            return val if isinstance(val, bool) else default

        cooldown = raw.get("notification_cooldown_seconds", 300)
        if (
            not isinstance(cooldown, int)
            or isinstance(cooldown, bool)
            or cooldown not in VALID_NOTIFICATION_COOLDOWNS
        ):
            cooldown = 300

        raw_retention = raw.get(
            "standalone_backup_retention", DEFAULT_STANDALONE_BACKUP_RETENTION
        )
        if not isinstance(raw_retention, int) or isinstance(raw_retention, bool):
            standalone_retention = DEFAULT_STANDALONE_BACKUP_RETENTION
        else:
            standalone_retention = max(
                MIN_STANDALONE_BACKUP_RETENTION,
                min(raw_retention, MAX_STANDALONE_BACKUP_RETENTION),
            )

        raw_wake_cooldown = raw.get(
            "auto_wake_cooldown_seconds", DEFAULT_AUTO_WAKE_COOLDOWN_SECONDS
        )
        if not isinstance(raw_wake_cooldown, int) or isinstance(raw_wake_cooldown, bool):
            auto_wake_cooldown = DEFAULT_AUTO_WAKE_COOLDOWN_SECONDS
        else:
            auto_wake_cooldown = max(
                MIN_AUTO_WAKE_COOLDOWN_SECONDS,
                min(raw_wake_cooldown, MAX_AUTO_WAKE_COOLDOWN_SECONDS),
            )

        raw_scope = raw.get("backup_scope", DEFAULT_BACKUP_SCOPE)
        backup_scope = raw_scope if raw_scope in VALID_BACKUP_SCOPES else DEFAULT_BACKUP_SCOPE

        raw_compression = raw.get("backup_compression", DEFAULT_BACKUP_COMPRESSION)
        backup_compression = (
            raw_compression
            if raw_compression in VALID_BACKUP_COMPRESSIONS
            else DEFAULT_BACKUP_COMPRESSION
        )

        raw_excludes = raw.get("backup_exclude_patterns", DEFAULT_BACKUP_EXCLUDE_PATTERNS)
        if isinstance(raw_excludes, str):
            clean_parts: list[str] = []
            for part in raw_excludes.split(","):
                item = part.strip()
                if not item or item in {".", ".."} or "/" in item or "\\" in item:
                    continue
                if item not in clean_parts:
                    clean_parts.append(item)
            backup_exclude_patterns = ",".join(clean_parts[:32])
        else:
            backup_exclude_patterns = DEFAULT_BACKUP_EXCLUDE_PATTERNS

        raw_max_gib = raw.get("backup_max_storage_gib", DEFAULT_BACKUP_MAX_STORAGE_GIB)
        if not isinstance(raw_max_gib, int) or isinstance(raw_max_gib, bool):
            backup_max_storage_gib = DEFAULT_BACKUP_MAX_STORAGE_GIB
        else:
            backup_max_storage_gib = max(
                MIN_BACKUP_MAX_STORAGE_GIB,
                min(raw_max_gib, MAX_BACKUP_MAX_STORAGE_GIB),
            )

        return cls(
            theme=theme,
            ui_mode=ui_mode,
            hardware_profile=hardware_profile,
            host_ram_warn_gib=host_ram_warn,
            keep_awake_during_session=_bool_pref("keep_awake_during_session", True),
            auto_stop_empty_minutes=auto_stop_empty,
            backup_on_stop_enabled=_bool_pref("backup_on_stop_enabled", False),
            auto_wake_enabled=_bool_pref("auto_wake_enabled", False),
            auto_wake_whitelist_only=_bool_pref("auto_wake_whitelist_only", True),
            auto_wake_cooldown_seconds=auto_wake_cooldown,
            standalone_backup_retention=standalone_retention,
            backup_scope=backup_scope,
            backup_exclude_patterns=backup_exclude_patterns,
            backup_max_storage_gib=backup_max_storage_gib,
            backup_compression=backup_compression,
            privacy_mode_enabled=_bool_pref("privacy_mode_enabled", False),
            refresh_interval_seconds=refresh,
            log_history_lines=log_lines,
            log_auto_follow=auto_follow,
            log_wrap_lines=wrap_lines,
            perf_history_max_samples=perf_limit,
            perf_cpu_warn_percent=cpu_warn,
            perf_cpu_crit_percent=cpu_crit,
            perf_mem_warn_mib=mem_warn,
            perf_mem_crit_mib=mem_crit,
            perf_sustained_samples=sustained,
            owner_minecraft_username=owner_username,
            notifications_enabled=_bool_pref("notifications_enabled", True),
            tray_icon_enabled=_bool_pref("tray_icon_enabled", False),
            notification_cooldown_seconds=cooldown,
            notify_server_crash=_bool_pref("notify_server_crash", True),
            notify_backup_failure=_bool_pref("notify_backup_failure", True),
            notify_low_disk=_bool_pref("notify_low_disk", True),
            notify_exposure=_bool_pref("notify_exposure", True),
            notify_overload=_bool_pref("notify_overload", True),
        )

    def to_dict(self) -> dict[str, object]:
        return {
            "theme": self.theme,
            "ui_mode": self.ui_mode,
            "hardware_profile": self.hardware_profile,
            "host_ram_warn_gib": self.host_ram_warn_gib,
            "keep_awake_during_session": self.keep_awake_during_session,
            "auto_stop_empty_minutes": self.auto_stop_empty_minutes,
            "backup_on_stop_enabled": self.backup_on_stop_enabled,
            "auto_wake_enabled": self.auto_wake_enabled,
            "auto_wake_whitelist_only": self.auto_wake_whitelist_only,
            "auto_wake_cooldown_seconds": self.auto_wake_cooldown_seconds,
            "standalone_backup_retention": self.standalone_backup_retention,
            "backup_scope": self.backup_scope,
            "backup_exclude_patterns": self.backup_exclude_patterns,
            "backup_max_storage_gib": self.backup_max_storage_gib,
            "backup_compression": self.backup_compression,
            "privacy_mode_enabled": self.privacy_mode_enabled,
            "refresh_interval_seconds": self.refresh_interval_seconds,
            "log_history_lines": self.log_history_lines,
            "log_auto_follow": self.log_auto_follow,
            "log_wrap_lines": self.log_wrap_lines,
            "perf_history_max_samples": self.perf_history_max_samples,
            "perf_cpu_warn_percent": self.perf_cpu_warn_percent,
            "perf_cpu_crit_percent": self.perf_cpu_crit_percent,
            "perf_mem_warn_mib": self.perf_mem_warn_mib,
            "perf_mem_crit_mib": self.perf_mem_crit_mib,
            "perf_sustained_samples": self.perf_sustained_samples,
            "owner_minecraft_username": self.owner_minecraft_username,
            "notifications_enabled": self.notifications_enabled,
            "tray_icon_enabled": self.tray_icon_enabled,
            "notification_cooldown_seconds": self.notification_cooldown_seconds,
            "notify_server_crash": self.notify_server_crash,
            "notify_backup_failure": self.notify_backup_failure,
            "notify_low_disk": self.notify_low_disk,
            "notify_exposure": self.notify_exposure,
            "notify_overload": self.notify_overload,
        }
