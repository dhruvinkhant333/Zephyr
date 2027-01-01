import platform
import sys

from PySide6.QtCore import Qt, Signal, qVersion
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
)

from zephyr import __version__
from zephyr.core.java_runtime import (
    describe_jvm_args,
    detect_server_jars,
    discover_java_runtimes,
    select_java_runtime,
)
from zephyr.core.server_config import ServerConfigInfo
from zephyr.models.config_edits import (
    MAX_MAX_PLAYERS,
    MAX_SIMULATION_DISTANCE,
    MAX_VIEW_DISTANCE,
    MIN_MAX_PLAYERS,
    MIN_SIMULATION_DISTANCE,
    MIN_VIEW_DISTANCE,
    VALID_DIFFICULTIES,
    SafeServerTuning,
)
from zephyr.models.profile import ServerProfile, validate_server_jar
from zephyr.models.runtime import JvmPreset
from zephyr.models.settings import (
    DEFAULT_AUTO_WAKE_COOLDOWN_SECONDS,
    DEFAULT_BACKUP_COMPRESSION,
    DEFAULT_BACKUP_EXCLUDE_PATTERNS,
    DEFAULT_BACKUP_MAX_STORAGE_GIB,
    DEFAULT_BACKUP_SCOPE,
    DEFAULT_STANDALONE_BACKUP_RETENTION,
    HARDWARE_PROFILE_LABELS,
    MAX_AUTO_WAKE_COOLDOWN_SECONDS,
    MAX_BACKUP_MAX_STORAGE_GIB,
    MAX_STANDALONE_BACKUP_RETENTION,
    MIN_AUTO_WAKE_COOLDOWN_SECONDS,
    MIN_BACKUP_MAX_STORAGE_GIB,
    MIN_STANDALONE_BACKUP_RETENTION,
    VALID_AUTO_STOP_EMPTY_MINUTES,
    VALID_CPU_CRIT_THRESHOLDS,
    VALID_CPU_WARN_THRESHOLDS,
    VALID_HARDWARE_PROFILES,
    VALID_HOST_RAM_WARN_GIB,
    VALID_LOG_LIMITS,
    VALID_MEM_CRIT_MIB,
    VALID_MEM_WARN_MIB,
    VALID_NOTIFICATION_COOLDOWNS,
    VALID_PERF_HISTORY_LIMITS,
    VALID_REFRESH_INTERVALS,
    VALID_SUSTAINED_SAMPLES,
    VALID_THEMES,
    VALID_UI_MODES,
    AppSettings,
)
from zephyr.ui.components import Card, InfoBanner, KeyValueGrid
from zephyr.ui.pages.base import BasePage
from zephyr.ui.styles.theme import THEMES


class SettingsPage(BasePage):
    """Local application preferences, Host+Play presets, safe tuning, and diagnostics."""

    settings_submitted = Signal(object)
    reset_requested = Signal()
    tuning_apply_requested = Signal(object)
    laptop_preset_requested = Signal()
    runtime_profile_updated = Signal(object)

    def __init__(self, config_path: str = "", parent=None):
        super().__init__(
            "Settings",
            "Configure Host+Play mode, presets, safe server tuning, and preferences.",
            parent,
        )
        self._active_profile: ServerProfile | None = None
        self._detected_java_major: int | None = None

        self._updating_widgets = False

        self.status_banner = InfoBanner("", "success")
        self.status_banner.hide()
        self.page_layout.addWidget(self.status_banner)

        host_card = Card("HOST+PLAY MODE & PRESETS")
        host_form = QFormLayout()
        host_form.setContentsMargins(0, 0, 0, 0)
        host_form.setSpacing(12)
        host_form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)

        self.ui_mode_combo = QComboBox()
        self.ui_mode_combo.setAccessibleName("Interface mode")
        self.ui_mode_combo.setAccessibleDescription(
            "Choose between Simple Mode (Play Hub, Players, Backups, Settings) and Advanced Mode (all diagnostic tabs)."
        )
        ui_mode_labels = {
            "simple": "Simple Mode (Play Hub)",
            "advanced": "Advanced Mode (All Diagnostics)",
        }
        for key in VALID_UI_MODES:
            self.ui_mode_combo.addItem(ui_mode_labels[key], key)
        self.ui_mode_combo.currentIndexChanged.connect(self._emit_settings)

        self.hardware_profile_combo = QComboBox()
        self.hardware_profile_combo.setAccessibleName("Hardware profile preset")
        self.hardware_profile_combo.setAccessibleDescription(
            "Select the hardware profile used for Host+Play player-count warnings and presets."
        )
        for key in VALID_HARDWARE_PROFILES:
            self.hardware_profile_combo.addItem(HARDWARE_PROFILE_LABELS[key], key)
        self.hardware_profile_combo.currentIndexChanged.connect(self._emit_settings)

        self.host_ram_warn_combo = QComboBox()
        self.host_ram_warn_combo.setAccessibleName("Host RAM warning threshold")
        self.host_ram_warn_combo.setAccessibleDescription(
            "Warn before starting the server if available host RAM drops below this GiB threshold."
        )
        for gib in VALID_HOST_RAM_WARN_GIB:
            self.host_ram_warn_combo.addItem(f"{gib} GiB free minimum", gib)
        self.host_ram_warn_combo.currentIndexChanged.connect(self._emit_settings)

        host_form.addRow("Navigation Mode", self.ui_mode_combo)
        host_form.addRow("Hardware Preset", self.hardware_profile_combo)
        host_form.addRow("Pre-Start RAM Warning", self.host_ram_warn_combo)
        host_card.body_layout.addLayout(host_form)
        self.page_layout.addWidget(host_card)

        self.session_auto_card = Card("SESSION AUTOMATION")
        self.auto_form = QFormLayout()
        auto_form = self.auto_form
        auto_form.setContentsMargins(0, 0, 0, 0)
        auto_form.setSpacing(10)
        auto_form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)

        self.keep_awake_check = QCheckBox(
            "Keep host awake while server session is active (systemd-inhibit)"
        )
        self.keep_awake_check.setAccessibleName("Keep host awake during session")
        self.keep_awake_check.setAccessibleDescription(
            "Hold a systemd sleep inhibit lock while the Minecraft server is active or starting."
        )
        self.keep_awake_check.toggled.connect(self._emit_settings)

        self.auto_stop_empty_combo = QComboBox()
        self.auto_stop_empty_combo.setAccessibleName("Auto-stop when empty")
        self.auto_stop_empty_combo.setAccessibleDescription(
            "Gracefully stop the server after SLP verifies zero players online for this duration."
        )
        for mins in VALID_AUTO_STOP_EMPTY_MINUTES:
            label = "Disabled" if mins == 0 else f"After {mins} minutes empty"
            self.auto_stop_empty_combo.addItem(label, mins)
        self.auto_stop_empty_combo.currentIndexChanged.connect(self._emit_settings)

        self.backup_on_stop_check = QCheckBox(
            "Trigger minecraft-backup.service automatically after server stops"
        )
        self.backup_on_stop_check.setAccessibleName("Backup on stop")
        self.backup_on_stop_check.setAccessibleDescription(
            "Run the existing minecraft-backup.service unit once after the server stops and port 25565 is free."
        )
        self.backup_on_stop_check.toggled.connect(self._emit_settings)

        self.standalone_retention_spin = QSpinBox()
        self.standalone_retention_spin.setRange(
            MIN_STANDALONE_BACKUP_RETENTION,
            MAX_STANDALONE_BACKUP_RETENTION,
        )
        self.standalone_retention_spin.setValue(DEFAULT_STANDALONE_BACKUP_RETENTION)
        self.standalone_retention_spin.setSpecialValueText("Keep all (disabled)")
        self.standalone_retention_spin.setSuffix(" snapshots")
        self.standalone_retention_spin.setAccessibleName("Standalone backup retention")
        self.standalone_retention_spin.setAccessibleDescription(
            "Maximum number of timestamped standalone backup snapshots to keep per managed server (0 keeps all snapshots)."
        )
        self.standalone_retention_spin.valueChanged.connect(self._emit_settings)

        self.backup_scope_combo = QComboBox()
        self.backup_scope_combo.setAccessibleName("Backup scope")
        self.backup_scope_combo.setAccessibleDescription(
            "Choose whether standalone backups save only worlds and core config files or the full server folder."
        )
        self.backup_scope_combo.addItem("Full Server (all files except excludes)", "full_server")
        self.backup_scope_combo.addItem("World + Configs Only (smaller backups)", "world_only")
        self.backup_scope_combo.currentIndexChanged.connect(self._emit_settings)

        self.backup_compression_combo = QComboBox()
        self.backup_compression_combo.setAccessibleName("Backup format")
        self.backup_compression_combo.setAccessibleDescription(
            "Choose fast reflink directory copies or compressed .tar.gz archives to save disk space."
        )
        self.backup_compression_combo.addItem("Fast Reflink Copy (directory)", "reflink")
        self.backup_compression_combo.addItem("Compressed Archive (.tar.gz)", "tar_gz")
        self.backup_compression_combo.currentIndexChanged.connect(self._emit_settings)

        self.backup_exclude_edit = QLineEdit()
        self.backup_exclude_edit.setPlaceholderText(DEFAULT_BACKUP_EXCLUDE_PATTERNS)
        self.backup_exclude_edit.setAccessibleName("Backup exclude patterns")
        self.backup_exclude_edit.setAccessibleDescription(
            "Comma-separated folder or file names to skip during standalone backups (e.g. logs,cache,libraries,versions)."
        )
        self.backup_exclude_edit.editingFinished.connect(self._emit_settings)

        self.backup_max_storage_spin = QSpinBox()
        self.backup_max_storage_spin.setRange(
            MIN_BACKUP_MAX_STORAGE_GIB,
            MAX_BACKUP_MAX_STORAGE_GIB,
        )
        self.backup_max_storage_spin.setValue(DEFAULT_BACKUP_MAX_STORAGE_GIB)
        self.backup_max_storage_spin.setSpecialValueText("Unlimited")
        self.backup_max_storage_spin.setSuffix(" GiB")
        self.backup_max_storage_spin.setAccessibleName("Maximum backup storage cap")
        self.backup_max_storage_spin.setAccessibleDescription(
            "Optional total storage cap in GiB for standalone snapshots (0 = unlimited). Oldest snapshots prune automatically."
        )
        self.backup_max_storage_spin.valueChanged.connect(self._emit_settings)

        self.auto_wake_check = QCheckBox(
            "Auto-Wake on Join — keep a tiny listener active while stopped so whitelisted friends can wake the server automatically"
        )
        self.auto_wake_check.setAccessibleName("Auto-Wake on Join")
        self.auto_wake_check.setAccessibleDescription(
            "Run a lightweight 127.0.0.1 listener while the server is stopped so allowed friends can wake it by joining."
        )
        self.auto_wake_check.toggled.connect(self._emit_settings)

        self.auto_wake_whitelist_check = QCheckBox("Whitelist-Only Wake (Recommended)")
        self.auto_wake_whitelist_check.setChecked(True)
        self.auto_wake_whitelist_check.setAccessibleName("Whitelist-only auto-wake")
        self.auto_wake_whitelist_check.setAccessibleDescription(
            "Only allow players listed in whitelist.json to trigger auto-wake."
        )
        self.auto_wake_whitelist_check.toggled.connect(self._emit_settings)

        self.auto_wake_cooldown_spin = QSpinBox()
        self.auto_wake_cooldown_spin.setRange(
            MIN_AUTO_WAKE_COOLDOWN_SECONDS,
            MAX_AUTO_WAKE_COOLDOWN_SECONDS,
        )
        self.auto_wake_cooldown_spin.setValue(DEFAULT_AUTO_WAKE_COOLDOWN_SECONDS)
        self.auto_wake_cooldown_spin.setSuffix(" s")
        self.auto_wake_cooldown_spin.setAccessibleName("Auto-wake cooldown seconds")
        self.auto_wake_cooldown_spin.setAccessibleDescription(
            "Minimum cooldown in seconds between automatic wake triggers (10-300)."
        )
        self.auto_wake_cooldown_spin.valueChanged.connect(self._emit_settings)

        auto_form.addRow("Sleep Protection", self.keep_awake_check)
        auto_form.addRow("Auto-Stop on Empty", self.auto_stop_empty_combo)
        auto_form.addRow("Backup on Stop", self.backup_on_stop_check)
        auto_form.addRow("Auto-Wake on Join", self.auto_wake_check)
        auto_form.addRow("Wake Access", self.auto_wake_whitelist_check)
        auto_form.addRow("Wake Cooldown", self.auto_wake_cooldown_spin)
        auto_form.addRow("Standalone Backup Retention", self.standalone_retention_spin)
        auto_form.addRow("Backup Scope", self.backup_scope_combo)
        auto_form.addRow("Backup Format", self.backup_compression_combo)
        auto_form.addRow("Exclude Folders / Files", self.backup_exclude_edit)
        auto_form.addRow("Max Backup Storage", self.backup_max_storage_spin)
        self.session_auto_card.body_layout.addLayout(auto_form)
        self.page_layout.addWidget(self.session_auto_card)

        self.tuning_card = Card("HOST+PLAY SERVER TUNING (server.properties)")
        tuning_card = self.tuning_card
        self.tuning_note = QLabel(
            "Changes show a diff preview, require confirmation, create a .pre-change backup, "
            "and write atomically. server-ip and authentication files are never modified."
        )
        tuning_note = self.tuning_note
        tuning_note.setObjectName("muted")
        tuning_note.setWordWrap(True)
        tuning_card.body_layout.addWidget(tuning_note)

        tuning_form = QFormLayout()
        tuning_form.setContentsMargins(0, 0, 0, 0)
        tuning_form.setSpacing(10)
        tuning_form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)

        self.tuning_max_players_spin = QSpinBox()
        self.tuning_max_players_spin.setRange(MIN_MAX_PLAYERS, MAX_MAX_PLAYERS)
        self.tuning_max_players_spin.setValue(8)
        self.tuning_max_players_spin.setAccessibleName("Max players")
        self.tuning_max_players_spin.setAccessibleDescription(
            "Maximum player slots for server.properties (1-100; warns above 8 on Host+Play Laptop)."
        )

        self.tuning_view_dist_spin = QSpinBox()
        self.tuning_view_dist_spin.setRange(MIN_VIEW_DISTANCE, MAX_VIEW_DISTANCE)
        self.tuning_view_dist_spin.setValue(8)
        self.tuning_view_dist_spin.setAccessibleName("View distance")
        self.tuning_view_dist_spin.setAccessibleDescription(
            "Chunk view distance in server.properties (4-16)."
        )

        self.tuning_sim_dist_spin = QSpinBox()
        self.tuning_sim_dist_spin.setRange(MIN_SIMULATION_DISTANCE, MAX_SIMULATION_DISTANCE)
        self.tuning_sim_dist_spin.setValue(6)
        self.tuning_sim_dist_spin.setAccessibleName("Simulation distance")
        self.tuning_sim_dist_spin.setAccessibleDescription(
            "Chunk simulation distance in server.properties (4-12)."
        )

        self.tuning_difficulty_combo = QComboBox()
        self.tuning_difficulty_combo.setAccessibleName("Game difficulty")
        self.tuning_difficulty_combo.setAccessibleDescription(
            "Minecraft game difficulty stored in server.properties."
        )
        for diff in VALID_DIFFICULTIES:
            self.tuning_difficulty_combo.addItem(diff.title(), diff)

        self.tuning_whitelist_check = QCheckBox("Require whitelist (white-list=true)")
        self.tuning_whitelist_check.setAccessibleName("Require server whitelist")
        self.tuning_whitelist_check.setAccessibleDescription(
            "Enable or disable white-list enforcement in server.properties."
        )

        self.tuning_enforce_wl_check = QCheckBox(
            "Enforce whitelist immediately (enforce-whitelist=true)"
        )
        self.tuning_enforce_wl_check.setAccessibleName("Enforce whitelist immediately")
        self.tuning_enforce_wl_check.setAccessibleDescription(
            "Kick non-whitelisted players immediately when the whitelist reloads."
        )

        self._secure_profile_online_mode: bool | None = None
        self._secure_profile_value: bool = True
        self.tuning_secure_profile_check = QCheckBox(
            "Allow offline/non-Mojang chat (disable secure profile)"
        )
        self.tuning_secure_profile_check.setAccessibleName("Offline chat secure profile toggle")
        self.tuning_secure_profile_check.setAccessibleDescription(
            "Toggle enforce-secure-profile in server.properties so Minecraft 1.19+ offline clients can chat without Mojang signature errors."
        )
        self.tuning_secure_profile_check.toggled.connect(
            self._on_secure_profile_toggled
        )

        self.tuning_secure_profile_warning = InfoBanner(
            "Note: online-mode=false while enforce-secure-profile=true — Minecraft 1.19+ offline clients may see chat or join errors.",
            "warning",
        )
        self.tuning_secure_profile_warning.hide()

        tuning_form.addRow("Max Players", self.tuning_max_players_spin)
        tuning_form.addRow("View Distance (chunks)", self.tuning_view_dist_spin)
        tuning_form.addRow("Simulation Distance (chunks)", self.tuning_sim_dist_spin)
        tuning_form.addRow("Difficulty", self.tuning_difficulty_combo)
        tuning_form.addRow("Whitelist", self.tuning_whitelist_check)
        tuning_form.addRow("", self.tuning_enforce_wl_check)
        tuning_form.addRow("Signed Chat", self.tuning_secure_profile_check)
        tuning_card.body_layout.addLayout(tuning_form)
        tuning_card.body_layout.addWidget(self.tuning_secure_profile_warning)

        tuning_actions = QHBoxLayout()
        tuning_actions.setSpacing(10)
        self.apply_laptop_preset_button = QPushButton(
            "Apply Laptop Host+Play Preset (5-8 Players)"
        )
        self.apply_laptop_preset_button.setAccessibleName(
            "Apply Laptop Host+Play Preset"
        )
        self.apply_laptop_preset_button.setAccessibleDescription(
            "Preview and apply recommended max-players=8, view-distance=8, simulation-distance=6."
        )
        self.apply_laptop_preset_button.clicked.connect(
            self.laptop_preset_requested.emit
        )

        self.apply_tuning_button = QPushButton("Preview && Apply Tuning")
        self.apply_tuning_button.setProperty("variant", "primary")
        self.apply_tuning_button.setAccessibleName("Preview and apply server tuning")
        self.apply_tuning_button.setAccessibleDescription(
            "Review diff and confirm safe server.properties tuning changes."
        )
        self.apply_tuning_button.clicked.connect(self._emit_tuning_request)

        tuning_actions.addWidget(self.apply_laptop_preset_button)
        tuning_actions.addWidget(self.apply_tuning_button)
        tuning_actions.addStretch()
        tuning_card.body_layout.addLayout(tuning_actions)

        self.tuning_status_label = QLabel(
            "Restart required after applying server.properties changes."
        )
        self.tuning_status_label.setObjectName("muted")
        self.tuning_status_label.setWordWrap(True)
        tuning_card.body_layout.addWidget(self.tuning_status_label)
        self.page_layout.addWidget(tuning_card)

        self.pref_card = Card("APPLICATION PREFERENCES")
        self.pref_form = QFormLayout()
        form = self.pref_form
        form.setContentsMargins(0, 0, 0, 0)
        form.setSpacing(12)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)

        self.theme_combo = QComboBox()
        self.theme_combo.setAccessibleName("Application theme")
        self.theme_combo.setAccessibleDescription(
            "Select the dark color theme used across Zephyr."
        )
        for key in VALID_THEMES:
            self.theme_combo.addItem(THEMES[key].label, key)
        self.theme_combo.currentIndexChanged.connect(self._emit_settings)

        self.refresh_combo = QComboBox()
        self.refresh_combo.setAccessibleName("Status refresh interval")
        self.refresh_combo.setAccessibleDescription(
            "Select how frequently background diagnostics refresh automatically."
        )
        for seconds in VALID_REFRESH_INTERVALS:
            self.refresh_combo.addItem(f"Every {seconds} seconds", seconds)
        self.refresh_combo.currentIndexChanged.connect(self._emit_settings)

        self.log_limit_combo = QComboBox()
        self.log_limit_combo.setAccessibleName("Log buffer limit")
        self.log_limit_combo.setAccessibleDescription(
            "Maximum number of journal lines buffered in the Live Console viewer."
        )
        for limit in VALID_LOG_LIMITS:
            self.log_limit_combo.addItem(f"{limit} lines", limit)
        self.log_limit_combo.currentIndexChanged.connect(self._emit_settings)

        self.auto_follow_check = QCheckBox(
            "Automatically start live follow when opening Live Console"
        )
        self.auto_follow_check.setAccessibleName("Auto-follow Live Console")
        self.auto_follow_check.setAccessibleDescription(
            "Start streaming new journal lines automatically when opening the Live Console page."
        )
        self.auto_follow_check.toggled.connect(self._emit_settings)

        self.wrap_lines_check = QCheckBox(
            "Wrap long log lines in Live Console"
        )
        self.wrap_lines_check.setAccessibleName("Wrap Live Console log lines")
        self.wrap_lines_check.setAccessibleDescription(
            "Wrap long log lines to fit the Live Console viewport width."
        )
        self.wrap_lines_check.toggled.connect(self._emit_settings)

        self.owner_username_edit = QLineEdit()
        self.owner_username_edit.setPlaceholderText("Exact case, e.g. PlayerOne")
        self.owner_username_edit.setAccessibleName("Owner Minecraft username")
        self.owner_username_edit.setAccessibleDescription(
            "Authoritative owner Minecraft username in exact casing for read-only identity checks."
        )
        self.owner_username_edit.editingFinished.connect(self._emit_settings)

        self.privacy_mode_check = QCheckBox(
            "Strict Privacy Mode — disable Tailscale checks and hide Tailnet IPs"
        )
        self.privacy_mode_check.setAccessibleName("Strict Privacy Mode")
        self.privacy_mode_check.setAccessibleDescription(
            "Stop all Tailscale CLI checks, hide Tailnet addresses/devices, and disable external sharing tunnels."
        )
        self.privacy_mode_check.toggled.connect(self._emit_settings)

        form.addRow("Theme", self.theme_combo)
        form.addRow("Status Refresh Interval", self.refresh_combo)
        form.addRow("Log Buffer Limit", self.log_limit_combo)
        form.addRow("Live Console Behavior", self.auto_follow_check)
        form.addRow("", self.wrap_lines_check)
        form.addRow("Owner Minecraft Username", self.owner_username_edit)
        form.addRow("Privacy / Offline-Only", self.privacy_mode_check)
        self.pref_card.body_layout.addLayout(form)

        actions = QHBoxLayout()
        actions.addStretch()
        self.reset_button = QPushButton("Reset to Defaults")
        self.reset_button.setAccessibleName("Reset preferences to defaults")
        self.reset_button.setAccessibleDescription(
            "Prompt for confirmation and restore all local application preferences to their default values."
        )
        self.reset_button.clicked.connect(self.reset_requested.emit)
        actions.addWidget(self.reset_button)
        self.pref_card.body_layout.addLayout(actions)
        self.page_layout.addWidget(self.pref_card)

        self.perf_card = Card("PERFORMANCE MONITORING & OVERLOAD ALERTS")
        perf_form = QFormLayout()
        perf_form.setContentsMargins(0, 0, 0, 0)
        perf_form.setSpacing(12)
        perf_form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)

        self.perf_limit_combo = QComboBox()
        self.perf_limit_combo.setAccessibleName("Performance history retention")
        self.perf_limit_combo.setAccessibleDescription(
            "Maximum number of performance telemetry samples retained locally."
        )
        for count in VALID_PERF_HISTORY_LIMITS:
            self.perf_limit_combo.addItem(f"{count} samples (bounded)", count)
        self.perf_limit_combo.currentIndexChanged.connect(self._emit_settings)

        self.cpu_warn_combo = QComboBox()
        self.cpu_warn_combo.setAccessibleName("CPU warning threshold")
        self.cpu_warn_combo.setAccessibleDescription(
            "CPU usage percentage that triggers an elevated overload warning when sustained."
        )
        for pct in VALID_CPU_WARN_THRESHOLDS:
            self.cpu_warn_combo.addItem(f"{pct}%", pct)
        self.cpu_warn_combo.currentIndexChanged.connect(self._emit_settings)

        self.cpu_crit_combo = QComboBox()
        self.cpu_crit_combo.setAccessibleName("CPU critical threshold")
        self.cpu_crit_combo.setAccessibleDescription(
            "CPU usage percentage that triggers a critical overload alert when sustained."
        )
        for pct in VALID_CPU_CRIT_THRESHOLDS:
            self.cpu_crit_combo.addItem(f"{pct}%", pct)
        self.cpu_crit_combo.currentIndexChanged.connect(self._emit_settings)

        self.mem_warn_combo = QComboBox()
        self.mem_warn_combo.setAccessibleName("Memory warning threshold")
        self.mem_warn_combo.setAccessibleDescription(
            "Memory usage in MiB that triggers an elevated overload warning when sustained."
        )
        for mib in VALID_MEM_WARN_MIB:
            self.mem_warn_combo.addItem(f"{mib} MiB", mib)
        self.mem_warn_combo.currentIndexChanged.connect(self._emit_settings)

        self.mem_crit_combo = QComboBox()
        self.mem_crit_combo.setAccessibleName("Memory critical threshold")
        self.mem_crit_combo.setAccessibleDescription(
            "Memory usage in MiB that triggers a critical overload alert when sustained."
        )
        for mib in VALID_MEM_CRIT_MIB:
            self.mem_crit_combo.addItem(f"{mib} MiB", mib)
        self.mem_crit_combo.currentIndexChanged.connect(self._emit_settings)

        self.sustained_combo = QComboBox()
        self.sustained_combo.setAccessibleName("Sustained overload window")
        self.sustained_combo.setAccessibleDescription(
            "Number of consecutive threshold-breaching samples required before raising an overload incident."
        )
        for count in VALID_SUSTAINED_SAMPLES:
            self.sustained_combo.addItem(f"{count} consecutive samples", count)
        self.sustained_combo.currentIndexChanged.connect(self._emit_settings)

        perf_form.addRow("History Retention", self.perf_limit_combo)
        perf_form.addRow("CPU Warning Threshold", self.cpu_warn_combo)
        perf_form.addRow("CPU Critical Threshold", self.cpu_crit_combo)
        perf_form.addRow("Memory Warning Threshold", self.mem_warn_combo)
        perf_form.addRow("Memory Critical Threshold", self.mem_crit_combo)
        perf_form.addRow("Sustained Overload Window", self.sustained_combo)
        self.perf_card.body_layout.addLayout(perf_form)
        self.page_layout.addWidget(self.perf_card)

        self.notif_card = Card("DESKTOP NOTIFICATIONS & SYSTEM TRAY")
        self.notif_form = QFormLayout()
        notif_form = self.notif_form
        notif_form.setContentsMargins(0, 0, 0, 0)
        notif_form.setSpacing(10)
        notif_form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)

        self.notifications_enabled_check = QCheckBox(
            "Enable deduplicated KDE desktop notifications for critical alerts"
        )
        self.notifications_enabled_check.setAccessibleName("Enable desktop notifications")
        self.notifications_enabled_check.setAccessibleDescription(
            "Emit deduplicated desktop notifications via the system tray when supported."
        )
        self.notifications_enabled_check.toggled.connect(self._emit_settings)

        self.tray_icon_enabled_check = QCheckBox(
            "Show system tray icon when supported by the desktop session"
        )
        self.tray_icon_enabled_check.setAccessibleName("Show system tray icon")
        self.tray_icon_enabled_check.setAccessibleDescription(
            "Display a persistent system tray icon with quick actions when supported."
        )
        self.tray_icon_enabled_check.toggled.connect(self._emit_settings)

        self.notif_cooldown_combo = QComboBox()
        self.notif_cooldown_combo.setAccessibleName("Alert cooldown window")
        self.notif_cooldown_combo.setAccessibleDescription(
            "Minimum interval before repeating an active alert notification."
        )
        for sec in VALID_NOTIFICATION_COOLDOWNS:
            label = f"{sec // 60} minute(s)" if sec >= 60 else f"{sec} seconds"
            self.notif_cooldown_combo.addItem(label, sec)
        self.notif_cooldown_combo.currentIndexChanged.connect(self._emit_settings)

        self.notify_server_crash_check = QCheckBox(
            "Unexpected server stop or failed systemd state"
        )
        self.notify_server_crash_check.setAccessibleName("Notify on unexpected server stop or failure")
        self.notify_server_crash_check.setAccessibleDescription(
            "Emit alerts when the managed server enters a failed state or stops unexpectedly."
        )
        self.notify_server_crash_check.toggled.connect(self._emit_settings)

        self.notify_backup_failure_check = QCheckBox(
            "Automated backup failures"
        )
        self.notify_backup_failure_check.setAccessibleName("Notify on backup failure")
        self.notify_backup_failure_check.setAccessibleDescription(
            "Emit alerts when the automated backup service or backup run reports an error."
        )
        self.notify_backup_failure_check.toggled.connect(self._emit_settings)

        self.notify_low_disk_check = QCheckBox(
            "Low disk space warnings (< 5 GiB free)"
        )
        self.notify_low_disk_check.setAccessibleName("Notify on low disk space")
        self.notify_low_disk_check.setAccessibleDescription(
            "Emit alerts when free space on monitored storage drops below 5 GiB."
        )
        self.notify_low_disk_check.toggled.connect(self._emit_settings)

        self.notify_exposure_check = QCheckBox(
            "Tailscale Funnel or non-loopback LAN exposure alerts"
        )
        self.notify_exposure_check.setAccessibleName("Notify on network exposure")
        self.notify_exposure_check.setAccessibleDescription(
            "Emit alerts when public Tailscale Funnel or non-loopback server binds are detected."
        )
        self.notify_exposure_check.toggled.connect(self._emit_settings)

        self.notify_overload_check = QCheckBox(
            "Sustained CPU / memory overload incidents"
        )
        self.notify_overload_check.setAccessibleName("Notify on resource overload")
        self.notify_overload_check.setAccessibleDescription(
            "Emit alerts when sustained CPU or memory overload incidents occur."
        )
        self.notify_overload_check.toggled.connect(self._emit_settings)

        notif_form.addRow("Desktop Alerts", self.notifications_enabled_check)
        notif_form.addRow("System Tray", self.tray_icon_enabled_check)
        notif_form.addRow("Repeat Alert Cooldown", self.notif_cooldown_combo)
        notif_form.addRow("Alert Categories", self.notify_server_crash_check)
        notif_form.addRow("", self.notify_backup_failure_check)
        notif_form.addRow("", self.notify_low_disk_check)
        notif_form.addRow("", self.notify_exposure_check)
        notif_form.addRow("", self.notify_overload_check)
        self.notif_card.body_layout.addLayout(notif_form)
        self.page_layout.addWidget(self.notif_card)

        self.runtime_card = Card("MANAGED JAVA RUNTIME & JVM TUNING")
        self.runtime_form = QFormLayout()
        self.runtime_form.setContentsMargins(0, 0, 0, 0)
        self.runtime_form.setSpacing(10)
        self.runtime_form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)

        self.runtime_java_label = QLabel("Auto-detect pending")
        self.runtime_java_label.setWordWrap(True)

        self.runtime_jar_combo = QComboBox()
        self.runtime_jar_combo.setEditable(True)
        self.runtime_jar_combo.setAccessibleName("Managed server JAR")
        self.runtime_jar_combo.setAccessibleDescription(
            "Relative server JAR filename inside the active profile's directory."
        )

        self.runtime_min_ram_spin = QSpinBox()
        self.runtime_min_ram_spin.setRange(512, 32768)
        self.runtime_min_ram_spin.setSingleStep(512)
        self.runtime_min_ram_spin.setSuffix(" MiB")
        self.runtime_min_ram_spin.setAccessibleName("Managed server minimum RAM")
        self.runtime_min_ram_spin.setAccessibleDescription(
            "Initial JVM heap size (-Xms) in MiB."
        )

        self.runtime_max_ram_spin = QSpinBox()
        self.runtime_max_ram_spin.setRange(512, 65536)
        self.runtime_max_ram_spin.setSingleStep(512)
        self.runtime_max_ram_spin.setSuffix(" MiB")
        self.runtime_max_ram_spin.setAccessibleName("Managed server maximum RAM")
        self.runtime_max_ram_spin.setAccessibleDescription(
            "Maximum JVM heap size (-Xmx) in MiB."
        )

        self.runtime_preset_combo = QComboBox()
        self.runtime_preset_combo.setAccessibleName("Managed server JVM preset")
        self.runtime_preset_combo.setAccessibleDescription(
            "Select Host+Play ZGC, Aikar G1GC, or Minimal JVM flags."
        )
        self.runtime_preset_combo.addItem("Host+Play ZGC (Recommended)", "host_play_zgc")
        self.runtime_preset_combo.addItem("Aikar G1GC", "aikar_g1gc")
        self.runtime_preset_combo.addItem("Minimal", "minimal")
        self.runtime_preset_combo.currentIndexChanged.connect(self._update_jvm_preview)
        self.runtime_min_ram_spin.valueChanged.connect(self._update_jvm_preview)
        self.runtime_max_ram_spin.valueChanged.connect(self._update_jvm_preview)

        self.runtime_smooth_priority_check = QCheckBox(
            "Smooth gaming priority (let your game stay responsive)"
        )
        self.runtime_smooth_priority_check.setAccessibleName("Smooth gaming CPU priority")
        self.runtime_smooth_priority_check.setAccessibleDescription(
            "Run the managed Java server at nice priority 5 so the local game client stays smooth."
        )
        self.runtime_smooth_priority_check.toggled.connect(self._on_smooth_priority_toggled)

        self.runtime_nice_spin = QSpinBox()
        self.runtime_nice_spin.setRange(0, 19)
        self.runtime_nice_spin.setAccessibleName("CPU nice priority")
        self.runtime_nice_spin.setAccessibleDescription(
            "Unprivileged Linux nice priority (0 normal, 5 recommended for Host+Play, 19 lowest)."
        )

        self.runtime_preview_label = QLabel("")
        self.runtime_preview_label.setObjectName("muted")
        self.runtime_preview_label.setWordWrap(True)

        self.runtime_save_button = QPushButton("Save Runtime Settings")
        self.runtime_save_button.setProperty("variant", "primary")
        self.runtime_save_button.setAccessibleName("Save managed runtime settings")
        self.runtime_save_button.setAccessibleDescription(
            "Persist server JAR, RAM limits, JVM preset, and CPU priority to profiles.json."
        )
        self.runtime_save_button.clicked.connect(self._emit_runtime_profile)

        self.runtime_form.addRow("Detected Java", self.runtime_java_label)
        self.runtime_form.addRow("Server JAR", self.runtime_jar_combo)
        self.runtime_form.addRow("Min RAM", self.runtime_min_ram_spin)
        self.runtime_form.addRow("Max RAM", self.runtime_max_ram_spin)
        self.runtime_form.addRow("JVM Preset", self.runtime_preset_combo)
        self.runtime_form.addRow("Priority", self.runtime_smooth_priority_check)
        self.runtime_form.addRow("CPU Nice (0-19)", self.runtime_nice_spin)
        self.runtime_card.body_layout.addLayout(self.runtime_form)
        self.runtime_card.body_layout.addWidget(self.runtime_preview_label)
        self.runtime_card.body_layout.addWidget(self.runtime_save_button, 0, Qt.AlignmentFlag.AlignLeft)
        self.runtime_card.hide()
        self.page_layout.addWidget(self.runtime_card)

        self.diag_card = Card("APPLICATION & DIAGNOSTICS")
        self.diag_kv = KeyValueGrid()
        self.diag_kv.add_row("app", "Application", f"Zephyr v{__version__}")
        self.diag_kv.add_row("config", "Settings Storage", config_path or "—")
        self.diag_kv.add_row(
            "python",
            "Python",
            f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
        )
        self.diag_kv.add_row("qt", "PySide6 / Qt", qVersion())
        self.diag_kv.add_row(
            "platform",
            "Kernel / OS",
            f"{platform.system()} {platform.release()} ({platform.machine()})",
        )
        self.diag_kv.add_row(
            "units",
            "Allowlisted Units",
            "minecraft-server.service · minecraft-backup.timer · minecraft-backup.service",
        )
        self.diag_kv.add_row(
            "secrets",
            "Authentication Policy",
            "Never reads, stores, or logs server authentication secrets.",
        )
        self.diag_card.body_layout.addWidget(self.diag_kv)
        self.page_layout.addWidget(self.diag_card)
        self.page_layout.addStretch()

        self.set_advanced_mode(False)

    def set_advanced_mode(self, enabled: bool) -> None:
        adv = bool(enabled)
        self._advanced_mode = adv
        self.perf_card.setVisible(adv)
        self.diag_card.setVisible(adv)
        self.runtime_form.setRowVisible(self.runtime_nice_spin, adv)
        self.runtime_form.setRowVisible(self.runtime_smooth_priority_check, not adv)
        self.runtime_preview_label.setVisible(adv)
        self._update_jvm_preview()
        for field in (self.log_limit_combo, self.auto_follow_check, self.wrap_lines_check):
            self.pref_form.setRowVisible(field, adv)
        self.auto_form.setRowVisible(self.auto_wake_whitelist_check, adv)
        self.auto_form.setRowVisible(self.auto_wake_cooldown_spin, adv)
        self.notif_form.setRowVisible(self.notif_cooldown_combo, adv)

        owner_label = self.pref_form.labelForField(self.owner_username_edit)
        if adv:
            self.keep_awake_check.setText(
                "Keep host awake while server session is active (systemd-inhibit)"
            )
            self.backup_on_stop_check.setText(
                "Trigger minecraft-backup.service automatically after server stops"
            )
            self.tuning_card.set_heading("HOST+PLAY SERVER TUNING (server.properties)")
            self.tuning_note.setText(
                "Changes show a diff preview, require confirmation, create a .pre-change backup, "
                "and write atomically. server-ip and authentication files are never modified."
            )
            self.tuning_whitelist_check.setText("Require whitelist (white-list=true)")
            self.tuning_enforce_wl_check.setText(
                "Enforce whitelist immediately (enforce-whitelist=true)"
            )
            self.tuning_secure_profile_check.setText(
                "Enforce Mojang signed chat (enforce-secure-profile=true)"
            )
            if owner_label is not None:
                owner_label.setText("Owner Minecraft Username")
            self.notifications_enabled_check.setText(
                "Enable deduplicated KDE desktop notifications for critical alerts"
            )
            self.notify_server_crash_check.setText(
                "Unexpected server stop or failed systemd state"
            )
            self.notify_exposure_check.setText(
                "Tailscale Funnel or non-loopback LAN exposure alerts"
            )
            self.notify_overload_check.setText(
                "Sustained CPU / memory overload incidents"
            )
        else:
            self.keep_awake_check.setText("Keep PC awake while playing")
            self.backup_on_stop_check.setText(
                "Automatically back up world after stopping"
            )
            self.tuning_card.set_heading("WORLD & PERFORMANCE TUNING")
            self.tuning_note.setText(
                "Changes are previewed and backed up before saving. Restart the server after applying."
            )
            self.tuning_whitelist_check.setText(
                "Friends-only mode (only listed friends can join)"
            )
            self.tuning_enforce_wl_check.setText("Kick unlisted players immediately")
            self.tuning_secure_profile_check.setText(
                "Allow offline/non-Mojang chat (disable secure profile)"
            )
            if owner_label is not None:
                owner_label.setText("Your Minecraft Username")
            self.notifications_enabled_check.setText(
                "Enable desktop notifications for important alerts"
            )
            self.notify_server_crash_check.setText(
                "Unexpected server stop or crash"
            )
            self.notify_exposure_check.setText(
                "Public / LAN exposure safety warnings"
            )
            self.notify_overload_check.setText(
                "High CPU or memory warnings"
            )
        self._sync_secure_profile_checkbox()

    def set_active_profile(self, profile: ServerProfile, *, probe_java: bool = True) -> None:
        """Show/populate managed runtime card only for managed_process profiles."""
        from pathlib import Path

        self._active_profile = profile
        is_managed = profile.is_process_managed
        self.runtime_card.setVisible(is_managed)
        if not is_managed:
            return

        detected_jars = detect_server_jars(Path(profile.server_dir))
        self.runtime_jar_combo.blockSignals(True)
        self.runtime_jar_combo.clear()
        for jar in detected_jars:
            self.runtime_jar_combo.addItem(jar)
        if profile.server_jar:
            if profile.server_jar not in detected_jars:
                self.runtime_jar_combo.addItem(profile.server_jar)
            self.runtime_jar_combo.setCurrentText(profile.server_jar)
        elif detected_jars:
            self.runtime_jar_combo.setCurrentIndex(0)
        self.runtime_jar_combo.blockSignals(False)

        self.runtime_min_ram_spin.blockSignals(True)
        self.runtime_max_ram_spin.blockSignals(True)
        self.runtime_min_ram_spin.setValue(profile.min_ram_mib)
        self.runtime_max_ram_spin.setValue(profile.max_ram_mib)
        self.runtime_min_ram_spin.blockSignals(False)
        self.runtime_max_ram_spin.blockSignals(False)

        preset_idx = self.runtime_preset_combo.findData(profile.jvm_preset)
        self.runtime_preset_combo.setCurrentIndex(preset_idx if preset_idx >= 0 else 0)

        self.runtime_nice_spin.setValue(profile.cpu_nice)
        self.runtime_smooth_priority_check.blockSignals(True)
        self.runtime_smooth_priority_check.setChecked(profile.cpu_nice > 0)
        self.runtime_smooth_priority_check.blockSignals(False)

        if probe_java:
            runtimes = discover_java_runtimes(configured_java_path=profile.java_path)
            selected = select_java_runtime(
                runtimes,
                mc_version=profile.minecraft_version,
                configured_path=profile.java_path,
            )
            if selected is not None:
                self._detected_java_major = selected.major_version
                self.runtime_java_label.setText(selected.display_label)
            else:
                self._detected_java_major = None
                self.runtime_java_label.setText("No Java runtime detected")
        else:
            self._detected_java_major = None
            self.runtime_java_label.setText("Auto-detect ready (runs on launch)")
        self._update_jvm_preview()

    def _on_smooth_priority_toggled(self, checked: bool) -> None:
        self.runtime_nice_spin.setValue(5 if checked else 0)

    def _update_jvm_preview(self) -> None:
        if self._active_profile is None or not self._active_profile.is_process_managed:
            return
        min_ram = self.runtime_min_ram_spin.value()
        max_ram = max(min_ram, self.runtime_max_ram_spin.value())
        raw_preset = str(self.runtime_preset_combo.currentData() or "host_play_zgc")
        preset: JvmPreset = (
            "aikar_g1gc"
            if raw_preset == "aikar_g1gc"
            else ("minimal" if raw_preset == "minimal" else "host_play_zgc")
        )
        try:
            preview_profile = ServerProfile.from_mapping({
                **self._active_profile.to_dict(),
                "min_ram_mib": min_ram,
                "max_ram_mib": max_ram,
                "jvm_preset": preset,
            })
            args, note = describe_jvm_args(preview_profile, self._detected_java_major)
        except ValueError as exc:
            self.runtime_preview_label.setText(str(exc))
            return
        self.runtime_preview_label.setText(f"{note}\nFlags: {' '.join(args)}")

    def _emit_runtime_profile(self) -> None:
        if self._active_profile is None or not self._active_profile.is_process_managed:
            return
        min_ram = self.runtime_min_ram_spin.value()
        max_ram = self.runtime_max_ram_spin.value()
        if max_ram < min_ram:
            self.show_saved_feedback("Max RAM must be greater than or equal to Min RAM.", "danger")
            return
        try:
            jar = validate_server_jar(self.runtime_jar_combo.currentText())
            raw_preset = str(self.runtime_preset_combo.currentData() or "host_play_zgc")
            nice_val = (
                self.runtime_nice_spin.value()
                if getattr(self, "_advanced_mode", False)
                else (5 if self.runtime_smooth_priority_check.isChecked() else 0)
            )
            updated = ServerProfile.from_mapping({
                **self._active_profile.to_dict(),
                "server_jar": jar,
                "min_ram_mib": min_ram,
                "max_ram_mib": max_ram,
                "jvm_preset": raw_preset,
                "cpu_nice": nice_val,
            })
        except ValueError as exc:
            self.show_saved_feedback(str(exc), "danger")
            return
        self._active_profile = updated
        self.runtime_profile_updated.emit(updated)

    def _sync_secure_profile_checkbox(self) -> None:
        self.tuning_secure_profile_check.blockSignals(True)
        try:
            adv = getattr(self, "_advanced_mode", False)
            # Advanced checkbox directly represents enforce-secure-profile=true.
            # Simple checkbox represents "Allow offline/non-Mojang chat" (inverse).
            self.tuning_secure_profile_check.setChecked(
                self._secure_profile_value if adv else (not self._secure_profile_value)
            )
        finally:
            self.tuning_secure_profile_check.blockSignals(False)
        self._update_secure_profile_warning()

    def _on_secure_profile_toggled(self, checked: bool) -> None:
        adv = getattr(self, "_advanced_mode", False)
        self._secure_profile_value = bool(checked) if adv else (not bool(checked))
        self._update_secure_profile_warning()

    def _update_secure_profile_warning(self) -> None:
        show_warn = (
            self._secure_profile_online_mode is False
            and self._secure_profile_value is True
        )
        self.tuning_secure_profile_warning.setVisible(show_warn)

    def load_settings(self, settings: AppSettings) -> None:
        self._updating_widgets = True
        try:
            idx = self.theme_combo.findData(settings.theme)
            if idx >= 0:
                self.theme_combo.setCurrentIndex(idx)

            idx = self.refresh_combo.findData(settings.refresh_interval_seconds)
            if idx >= 0:
                self.refresh_combo.setCurrentIndex(idx)

            idx = self.log_limit_combo.findData(settings.log_history_lines)
            if idx >= 0:
                self.log_limit_combo.setCurrentIndex(idx)

            self.auto_follow_check.setChecked(settings.log_auto_follow)
            self.wrap_lines_check.setChecked(settings.log_wrap_lines)
            self.owner_username_edit.setText(settings.owner_minecraft_username)

            for combo, val in (
                (self.ui_mode_combo, settings.ui_mode),
                (self.hardware_profile_combo, settings.hardware_profile),
                (self.host_ram_warn_combo, settings.host_ram_warn_gib),
                (self.auto_stop_empty_combo, settings.auto_stop_empty_minutes),
                (self.perf_limit_combo, settings.perf_history_max_samples),
                (self.cpu_warn_combo, settings.perf_cpu_warn_percent),
                (self.cpu_crit_combo, settings.perf_cpu_crit_percent),
                (self.mem_warn_combo, settings.perf_mem_warn_mib),
                (self.mem_crit_combo, settings.perf_mem_crit_mib),
                (self.sustained_combo, settings.perf_sustained_samples),
                (self.notif_cooldown_combo, settings.notification_cooldown_seconds),
            ):
                c_idx = combo.findData(val)
                if c_idx >= 0:
                    combo.setCurrentIndex(c_idx)

            self.keep_awake_check.setChecked(settings.keep_awake_during_session)
            self.backup_on_stop_check.setChecked(settings.backup_on_stop_enabled)
            self.auto_wake_check.setChecked(settings.auto_wake_enabled)
            self.auto_wake_whitelist_check.setChecked(settings.auto_wake_whitelist_only)
            self.auto_wake_cooldown_spin.setValue(settings.auto_wake_cooldown_seconds)
            self.standalone_retention_spin.setValue(settings.standalone_backup_retention)
            for combo, val in (
                (self.backup_scope_combo, settings.backup_scope),
                (self.backup_compression_combo, settings.backup_compression),
            ):
                b_idx = combo.findData(val)
                if b_idx >= 0:
                    combo.setCurrentIndex(b_idx)
            self.backup_exclude_edit.setText(settings.backup_exclude_patterns)
            self.backup_max_storage_spin.setValue(settings.backup_max_storage_gib)
            self.privacy_mode_check.setChecked(settings.privacy_mode_enabled)
            self.notifications_enabled_check.setChecked(settings.notifications_enabled)
            self.tray_icon_enabled_check.setChecked(settings.tray_icon_enabled)
            self.notify_server_crash_check.setChecked(settings.notify_server_crash)
            self.notify_backup_failure_check.setChecked(settings.notify_backup_failure)
            self.notify_low_disk_check.setChecked(settings.notify_low_disk)
            self.notify_exposure_check.setChecked(settings.notify_exposure)
            self.notify_overload_check.setChecked(settings.notify_overload)
        finally:
            self._updating_widgets = False

    def show_saved_feedback(self, message: str, tone: str = "success") -> None:
        if not message:
            self.status_banner.hide()
            return
        self.status_banner.set_message(message, tone)
        self.status_banner.show()

    def update_server_config(self, config: ServerConfigInfo) -> None:
        if not config.exists:
            self.tuning_status_label.setText(
                "server.properties not found; safe tuning controls require an existing server directory."
            )
            return
        if config.max_players.isdigit():
            val = max(MIN_MAX_PLAYERS, min(int(config.max_players), MAX_MAX_PLAYERS))
            self.tuning_max_players_spin.setValue(val)
        if config.view_distance.isdigit():
            val = max(MIN_VIEW_DISTANCE, min(int(config.view_distance), MAX_VIEW_DISTANCE))
            self.tuning_view_dist_spin.setValue(val)
        if config.simulation_distance.isdigit():
            val = max(
                MIN_SIMULATION_DISTANCE,
                min(int(config.simulation_distance), MAX_SIMULATION_DISTANCE),
            )
            self.tuning_sim_dist_spin.setValue(val)
        if config.difficulty:
            idx = self.tuning_difficulty_combo.findData(config.difficulty.strip().lower())
            if idx >= 0:
                self.tuning_difficulty_combo.setCurrentIndex(idx)
        if config.whitelist is not None:
            self.tuning_whitelist_check.setChecked(config.whitelist)
        if config.enforce_whitelist is not None:
            self.tuning_enforce_wl_check.setChecked(config.enforce_whitelist)
        self._secure_profile_online_mode = config.online_mode
        if config.enforce_secure_profile is not None:
            self._secure_profile_value = config.enforce_secure_profile
        self._sync_secure_profile_checkbox()
        self.tuning_status_label.setText(
            "Current values loaded from server.properties. Restart required after applying changes."
            if getattr(self, "_advanced_mode", False)
            else "Restart server after saving for changes to take effect."
        )

    def _emit_tuning_request(self) -> None:
        tuning = SafeServerTuning(
            max_players=self.tuning_max_players_spin.value(),
            view_distance=self.tuning_view_dist_spin.value(),
            simulation_distance=self.tuning_sim_dist_spin.value(),
            difficulty=str(self.tuning_difficulty_combo.currentData() or "normal"),
            white_list=self.tuning_whitelist_check.isChecked(),
            enforce_whitelist=self.tuning_enforce_wl_check.isChecked(),
            enforce_secure_profile=self._secure_profile_value,
        )
        self.tuning_apply_requested.emit(tuning)

    def _emit_settings(self) -> None:
        if self._updating_widgets:
            return
        settings = AppSettings.from_mapping({
            "theme": str(self.theme_combo.currentData() or "obsidian"),
            "ui_mode": str(self.ui_mode_combo.currentData() or "simple"),
            "hardware_profile": str(
                self.hardware_profile_combo.currentData() or "laptop_host_play"
            ),
            "host_ram_warn_gib": int(self.host_ram_warn_combo.currentData() or 4),
            "keep_awake_during_session": self.keep_awake_check.isChecked(),
            "auto_stop_empty_minutes": int(
                self.auto_stop_empty_combo.currentData() or 0
            ),
            "backup_on_stop_enabled": self.backup_on_stop_check.isChecked(),
            "auto_wake_enabled": self.auto_wake_check.isChecked(),
            "auto_wake_whitelist_only": self.auto_wake_whitelist_check.isChecked(),
            "auto_wake_cooldown_seconds": self.auto_wake_cooldown_spin.value(),
            "standalone_backup_retention": self.standalone_retention_spin.value(),
            "backup_scope": str(
                self.backup_scope_combo.currentData() or DEFAULT_BACKUP_SCOPE
            ),
            "backup_compression": str(
                self.backup_compression_combo.currentData() or DEFAULT_BACKUP_COMPRESSION
            ),
            "backup_exclude_patterns": self.backup_exclude_edit.text(),
            "backup_max_storage_gib": self.backup_max_storage_spin.value(),
            "privacy_mode_enabled": self.privacy_mode_check.isChecked(),
            "refresh_interval_seconds": int(self.refresh_combo.currentData() or 5),
            "log_history_lines": int(self.log_limit_combo.currentData() or 500),
            "log_auto_follow": self.auto_follow_check.isChecked(),
            "log_wrap_lines": self.wrap_lines_check.isChecked(),
            "perf_history_max_samples": int(self.perf_limit_combo.currentData() or 360),
            "perf_cpu_warn_percent": int(self.cpu_warn_combo.currentData() or 85),
            "perf_cpu_crit_percent": int(self.cpu_crit_combo.currentData() or 95),
            "perf_mem_warn_mib": int(self.mem_warn_combo.currentData() or 1800),
            "perf_mem_crit_mib": int(self.mem_crit_combo.currentData() or 2200),
            "perf_sustained_samples": int(self.sustained_combo.currentData() or 3),
            "owner_minecraft_username": self.owner_username_edit.text(),
            "notifications_enabled": self.notifications_enabled_check.isChecked(),
            "tray_icon_enabled": self.tray_icon_enabled_check.isChecked(),
            "notification_cooldown_seconds": int(
                self.notif_cooldown_combo.currentData() or 300
            ),
            "notify_server_crash": self.notify_server_crash_check.isChecked(),
            "notify_backup_failure": self.notify_backup_failure_check.isChecked(),
            "notify_low_disk": self.notify_low_disk_check.isChecked(),
            "notify_exposure": self.notify_exposure_check.isChecked(),
            "notify_overload": self.notify_overload_check.isChecked(),
        })
        self.settings_submitted.emit(settings)
