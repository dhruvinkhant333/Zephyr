from pathlib import Path
import time

from PySide6.QtCore import QEvent, QTimer
from PySide6.QtGui import QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QMainWindow,
    QMessageBox,
    QStackedWidget,
    QStatusBar,
    QWidget,
)

from zephyr.core.auto_wake import AutoWakeProxyService
from zephyr.core.backup import BackupService, DEFAULT_BACKUP_ROOT
from zephyr.core.backup_verify import (
    BackupVerificationService,
    read_path_available_bytes,
)
from zephyr.core.config_writer import (
    apply_config_plan,
    plan_laptop_host_play_preset,
    plan_server_properties_edit,
    plan_whitelist_add,
    plan_whitelist_remove,
)
from zephyr.core.crash_explainer import analyze_server_crash
from zephyr.core.crossplay import detect_geyser_crossplay
from zephyr.core.host_resources import (
    classify_server_readiness,
    evaluate_host_play_headroom,
    read_host_memory,
)
from zephyr.core.logs import JournalLogClient
from zephyr.core.managed_runner import ManagedServerRunner
from zephyr.core.modrinth_addons import ModrinthAddonService
from zephyr.core.network import NetworkService
from zephyr.core.notifications import NotificationService
from zephyr.core.performance_history import PerformanceHistoryService
from zephyr.core.players import PlayerInventoryService
from zephyr.core.playit_tunnel import (
    PlayitTunnelService,
    evaluate_tunnel_safety_gate,
)
from zephyr.core.profiles import ProfileManager
from zephyr.core.remote_access import assess_remote_access
from zephyr.core.server_config import (
    DEFAULT_SERVER_DIR,
    ServerConfigInfo,
    read_server_config,
)
from zephyr.core.safe_restore import (
    SafeRestoreService,
    validate_safe_restore_plan,
)
from zephyr.core.server_creator import ServerCreationService
from zephyr.core.standalone_backup import (
    StandaloneBackupService,
    default_standalone_backup_root,
    delete_backup_snapshot,
)
from zephyr.core.server_diagnostics import ServerDiagnosticsService
from zephyr.core.session_automation import (
    BackupOnStopCoordinator,
    EmptyServerTracker,
    KeepAwakeGuard,
)
from zephyr.core.settings import SettingsManager
from zephyr.core.storage import StorageService
from zephyr.core.systemd import SystemdClient
from zephyr.models.backup_status import (
    BackupInventory,
    BackupServiceStatus,
    BackupTimerStatus,
    BackupVerificationResult,
)
from zephyr.models.config_edits import (
    ConfigWritePlan,
    SafeServerTuning,
)
from zephyr.models.diagnostics import (
    NetworkStatus,
    RemoteAccessAssessment,
    StorageStatus,
)
from zephyr.models.notifications import NotificationPreferences
from zephyr.models.performance import (
    HostMemoryStatus,
    OverloadIncident,
    OverloadSeverity,
    PerformanceSnapshot,
    PerformanceThresholds,
)
from zephyr.models.players import PlayerDataState, PlayerInventory
from zephyr.models.profile import ServerProfile
from zephyr.models.restore import SafeRestoreResult
from zephyr.models.server_status import (
    OperationOutcome,
    OperationResult,
    ServerProcessHealth,
    ServerReadiness,
    ServerStatus,
)
from zephyr.models.session import AutoWakeStatus, KeepAwakeStatus
from zephyr.models.settings import AppSettings
from zephyr.models.tunnel import StandaloneBackupResult, TunnelStatus
from zephyr.ui.components.addons_dialog import AddonsDialog
from zephyr.ui.components.crash_dialog import CrashExplainerDialog
from zephyr.ui.components.create_server_dialog import (
    CreateServerDialog,
)
from zephyr.ui.components.profile_dialog import ImportServerDialog
from zephyr.ui.components.restore_confirm_dialog import (
    SafeRestoreConfirmDialog,
)
from zephyr.ui.navigation import (
    NAV_ITEMS,
    SIMPLE_NAV_KEYS,
    SidebarNav,
)

HEAVY_REFRESH_INTERVAL_SEC = 90.0
IDLE_REFRESH_MIN_SECONDS = 30
HEAVY_SCAN_PAGES: frozenset[str] = frozenset({"backups", "storage", "restore"})
from zephyr.ui.pages import (
    BackupsPage,
    ConsolePage,
    GuidePage,
    NetworkPage,
    OverviewPage,
    PerformancePage,
    PlayersPage,
    RestorePage,
    ServerPage,
    SettingsPage,
    StoragePage,
)
from zephyr.ui.styles import build_stylesheet
from zephyr.ui.styles.theme import get_palette


class MainWindow(QMainWindow):
    def __init__(
        self,
        settings_manager: SettingsManager | None = None,
        auto_start: bool = True,
        server_dir: Path | None = None,
        profile_manager: ProfileManager | None = None,
    ):
        super().__init__()

        self.setWindowTitle("Host+Play Hub")
        self.resize(1140, 760)
        self.setMinimumSize(780, 560)

        self.settings_manager = settings_manager or SettingsManager(parent=self)
        self._settings: AppSettings = self.settings_manager.load()

        if profile_manager is not None:
            self.profile_manager = profile_manager
        elif settings_manager is not None:
            self.profile_manager = ProfileManager(
                profiles_path=settings_manager.config_path.parent / "profiles.json",
                parent=self,
            )
        else:
            self.profile_manager = ProfileManager(parent=self)

        active_profile = self.profile_manager.load()
        if server_dir is not None:
            active_profile = ServerProfile.from_mapping({
                **active_profile.to_dict(),
                "server_dir": str(Path(server_dir)),
            })
            self.profile_manager.add_profile(
                active_profile, set_active=True, persist=False
            )
        self._active_profile: ServerProfile = active_profile
        self._server_dir = Path(active_profile.server_dir)

        managed_unit = (
            active_profile.systemd_unit if active_profile.is_systemd_managed else ""
        )
        active_backup_timer = (
            active_profile.backup_timer if active_profile.is_systemd_managed else ""
        )
        active_backup_service = (
            active_profile.backup_service if active_profile.is_systemd_managed else ""
        )
        self.systemd = SystemdClient(
            self,
            server_unit=managed_unit,
            backup_timer=active_backup_timer,
            backup_service=active_backup_service,
        )
        self.managed_runner = ManagedServerRunner(self)
        self.managed_runner.set_profile(active_profile)
        self.logs = JournalLogClient(self, unit_name=managed_unit)
        self.backup_service = BackupService(
            backup_root=Path(active_profile.backup_dir) if active_profile.backup_dir else None,
            backup_service=active_backup_service,
            parent=self,
        )
        if not active_profile.backup_dir:
            self.backup_service.set_context("", backup_service=active_backup_service)
        self.backup_verifier = BackupVerificationService(parent=self)
        self.storage_service = StorageService(
            target_path=self._server_dir,
            backup_dir=Path(active_profile.backup_dir) if active_profile.backup_dir else None,
            parent=self,
        )
        if not active_profile.backup_dir:
            self.storage_service.set_paths(self._server_dir, "")
        self.network_service = NetworkService(
            parent=self,
            minecraft_port=active_profile.port,
            privacy_mode=self._settings.privacy_mode_enabled,
        )
        self.server_diagnostics = ServerDiagnosticsService(self)
        self.player_service = PlayerInventoryService(
            server_dir=self._server_dir,
            unit_name=managed_unit,
            owner_username=self._settings.owner_minecraft_username,
            parent=self,
        )
        self.performance_service = PerformanceHistoryService(
            thresholds=self._build_perf_thresholds(self._settings, active_profile),
            max_samples=self._settings.perf_history_max_samples,
            parent=self,
        )
        self._app_icon = QIcon()
        self.notification_service = NotificationService(
            preferences=self._build_notification_prefs(self._settings),
            icon=self._app_icon,
            parent=self,
        )
        self.keep_awake_guard = KeepAwakeGuard(parent=self)
        self.empty_tracker = EmptyServerTracker()
        self.backup_on_stop = BackupOnStopCoordinator()
        self.creation_service = ServerCreationService(parent=self)
        self.addons_service = ModrinthAddonService(parent=self)
        self.tunnel_service = PlayitTunnelService(
            parent=self,
            tunnels_root=(
                settings_manager.config_path.parent / "tunnels"
                if settings_manager is not None
                else None
            ),
        )
        self.tunnel_service.set_profile_id(active_profile.profile_id)
        self.standalone_backup_service = StandaloneBackupService(
            parent=self,
            retention_count=self._settings.standalone_backup_retention,
            backup_scope=self._settings.backup_scope,
            backup_exclude_patterns=self._settings.backup_exclude_patterns,
            backup_max_storage_gib=self._settings.backup_max_storage_gib,
            backup_compression=self._settings.backup_compression,
        )
        self.safe_restore_service = SafeRestoreService(parent=self)
        self.auto_wake_service = AutoWakeProxyService(
            parent=self,
            server_dir=self._server_dir,
            whitelist_only=self._settings.auto_wake_whitelist_only,
            cooldown_seconds=self._settings.auto_wake_cooldown_seconds,
        )

        self._auto_start = auto_start
        self._operation_busy = False
        self._server_active: bool | None = None
        self._console_initialized = False
        self._window_idle = False
        self._last_heavy_refresh_mono: float = 0.0
        self._server_config = ServerConfigInfo(
            server_dir="", properties_path=""
        )
        self._network_status: NetworkStatus | None = None
        self._remote_access: RemoteAccessAssessment | None = None
        self._last_health: ServerProcessHealth | None = None
        self._last_server_status: ServerStatus | None = None
        self._last_host_memory: HostMemoryStatus | None = None
        self._current_page_key: str = "overview"
        self._last_backup_service: BackupServiceStatus | None = None
        self._last_backup_inventory: BackupInventory | None = None
        self._last_backup_verifications: dict[str, BackupVerificationResult] = {}
        self._backup_available_bytes: int | None = None
        self._storage_available_bytes: int | None = None
        self._last_storage_available: int | None = None

        self._connect_signals()
        self._build_ui()
        self._apply_settings(self._settings)

        self.refresh_timer = QTimer(self)
        self.refresh_timer.timeout.connect(self.refresh)
        self.refresh_timer.setInterval(
            self._settings.refresh_interval_seconds * 1000
        )

        if auto_start:
            self.update_performance(self.performance_service.load())
            self.refresh_timer.start()
            self.refresh_all()
        else:
            self.refresh_server_config()

    @staticmethod
    def _build_perf_thresholds(
        settings: AppSettings,
        profile: ServerProfile | None = None,
    ) -> PerformanceThresholds:
        mem_warn = float(settings.perf_mem_warn_mib)
        mem_crit = float(settings.perf_mem_crit_mib)
        if (
            profile is not None
            and profile.is_process_managed
            and settings.perf_mem_warn_mib == 1800
            and settings.perf_mem_crit_mib == 2200
            and profile.max_ram_mib > 2048
        ):
            mem_warn = float(max(1800, int(round(profile.max_ram_mib * 0.85))))
            mem_crit = float(max(2200, int(round(profile.max_ram_mib * 1.0))))
            if mem_crit < mem_warn:
                mem_crit = mem_warn
        return PerformanceThresholds(
            cpu_warn_percent=float(settings.perf_cpu_warn_percent),
            cpu_crit_percent=float(settings.perf_cpu_crit_percent),
            mem_warn_mib=mem_warn,
            mem_crit_mib=mem_crit,
            sustained_samples=settings.perf_sustained_samples,
        )

    @staticmethod
    def _build_notification_prefs(settings: AppSettings) -> NotificationPreferences:
        return NotificationPreferences(
            desktop_notifications_enabled=settings.notifications_enabled,
            tray_icon_enabled=settings.tray_icon_enabled,
            cooldown_seconds=settings.notification_cooldown_seconds,
            notify_server_crash=settings.notify_server_crash,
            notify_backup_failure=settings.notify_backup_failure,
            notify_low_disk=settings.notify_low_disk,
            notify_exposure=settings.notify_exposure,
            notify_overload=settings.notify_overload,
        )

    def set_app_icon(self, icon: QIcon) -> None:
        self._app_icon = icon
        if not icon.isNull():
            self.setWindowIcon(icon)
        if hasattr(self, "notification_service"):
            self.notification_service.configure(
                self._build_notification_prefs(self._settings),
                icon=self._app_icon,
                tray_parent=self,
            )

    def _connect_signals(self) -> None:
        self.systemd.status_received.connect(self.update_server)
        self.systemd.backup_timer_received.connect(self.update_backup)
        self.systemd.backup_service_received.connect(self.update_backup_service)
        self.systemd.backup_triggered.connect(self._on_backup_triggered)
        self.systemd.operation_finished.connect(self.operation_finished)
        self.systemd.operation_result.connect(self._on_operation_result)
        self.systemd.operation_state_changed.connect(self.update_operation_state)
        self.systemd.error_occurred.connect(self.show_error)

        self.backup_service.inventory_received.connect(self.update_backup_inventory)
        self.backup_service.error_occurred.connect(self._on_background_notice)
        self.backup_verifier.verifications_received.connect(
            self.update_backup_verifications
        )

        self.storage_service.storage_received.connect(self.update_storage)
        self.network_service.network_received.connect(self.update_network)
        self.server_diagnostics.diagnostics_received.connect(
            self.update_server_health
        )
        self.player_service.inventory_received.connect(self.update_players)
        self.performance_service.snapshot_received.connect(self.update_performance)
        self.performance_service.incident_alert.connect(self._on_overload_alert)
        self.notification_service.history_changed.connect(
            self._on_alerts_changed
        )
        self.notification_service.activate_window_requested.connect(
            self.activate_from_external
        )
        self.notification_service.refresh_requested.connect(self.refresh_all)
        self.notification_service.quit_requested.connect(self._quit_from_tray)

        self.logs.history_loaded.connect(self._on_log_history_loaded)
        self.logs.lines_received.connect(self._on_log_lines_received)
        self.logs.follow_state_changed.connect(self._on_follow_state_changed)
        self.logs.error_occurred.connect(self._on_background_notice)

        self.managed_runner.server_status_received.connect(self._on_managed_server_status)
        self.managed_runner.operation_state_changed.connect(self._on_managed_operation_state)
        self.managed_runner.operation_result_received.connect(self._on_managed_operation_result)
        self.managed_runner.operation_finished.connect(self._on_managed_operation_finished)
        self.managed_runner.history_loaded.connect(self._on_managed_history_loaded)
        self.managed_runner.lines_received.connect(self._on_managed_lines_received)
        self.managed_runner.error_occurred.connect(self._on_managed_error)

        self.keep_awake_guard.status_changed.connect(self._on_keep_awake_status)
        self.tunnel_service.status_changed.connect(self._on_tunnel_status_changed)
        self.standalone_backup_service.backup_finished.connect(
            self._on_standalone_backup_finished
        )
        self.safe_restore_service.restore_finished.connect(
            self._on_safe_restore_finished
        )
        self.auto_wake_service.status_changed.connect(
            self._on_auto_wake_status_changed
        )
        self.auto_wake_service.wake_requested.connect(self._on_auto_wake_requested)

    def _build_ui(self) -> None:
        central = QWidget()
        central.setObjectName("centralWidget")
        root = QHBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self.sidebar = SidebarNav()
        self.sidebar.page_selected.connect(self.navigate_to)
        self.sidebar.advanced_mode_toggled.connect(self._on_advanced_mode_toggled)
        self.sidebar.profile_selected.connect(self._on_profile_selected)
        self.sidebar.import_profile_requested.connect(self._on_import_profile_requested)
        self.sidebar.create_profile_requested.connect(self._on_create_profile_requested)
        self.sidebar.set_profiles(
            self.profile_manager.profiles,
            self._active_profile.profile_id,
        )
        self.profile_manager.profiles_changed.connect(self.sidebar.set_profiles)

        self.stack = QStackedWidget()
        self.stack.setObjectName("pageHost")

        self.overview_page = OverviewPage()
        self.server_page = ServerPage()
        self.performance_page = PerformancePage()
        self.console_page = ConsolePage(
            max_lines=self._settings.log_history_lines
        )
        self.players_page = PlayersPage()
        self.backups_page = BackupsPage()
        self.restore_page = RestorePage()
        self.storage_page = StoragePage()
        self.network_page = NetworkPage()
        self.settings_page = SettingsPage(
            config_path=str(self.settings_manager.config_path)
        )
        self.guide_page = GuidePage()

        self._pages: dict[str, QWidget] = {
            "overview": self.overview_page,
            "server": self.server_page,
            "performance": self.performance_page,
            "console": self.console_page,
            "players": self.players_page,
            "backups": self.backups_page,
            "restore": self.restore_page,
            "storage": self.storage_page,
            "network": self.network_page,
            "settings": self.settings_page,
            "guide": self.guide_page,
        }
        for page in self._pages.values():
            self.stack.addWidget(page)

        self.overview_page.refresh_requested.connect(self.refresh_all)
        self.overview_page.control_requested.connect(self.control)
        self.overview_page.clear_alerts_requested.connect(
            self.notification_service.clear_history
        )
        self.overview_page.join_address_copied.connect(
            lambda addr: self.statusBar().showMessage(f"Copied join address: {addr}")
        )
        self.overview_page.backup_on_stop_toggled.connect(
            self._on_backup_on_stop_toggled
        )
        self.overview_page.addons_requested.connect(self._on_addons_requested)
        self.overview_page.start_tunnel_requested.connect(self._on_start_tunnel_requested)
        self.overview_page.stop_tunnel_requested.connect(self._on_stop_tunnel_requested)
        self.overview_page.diagnose_issue_requested.connect(
            self._on_diagnose_issue_requested
        )
        self.overview_page.save_world_requested.connect(self._on_save_world_requested)

        self.server_page.refresh_requested.connect(self._refresh_server_and_config)
        self.server_page.control_requested.connect(self.control)

        self.performance_page.refresh_requested.connect(self._refresh_server_and_config)
        self.performance_page.clear_history_requested.connect(
            self._clear_performance_history
        )

        self.console_page.reload_requested.connect(self._reload_console)
        self.console_page.follow_toggled.connect(self._toggle_console_follow)
        self.console_page.save_world_requested.connect(self._on_save_world_requested)
        self.console_page.reload_whitelist_requested.connect(
            self._on_reload_whitelist_requested
        )
        self.console_page.list_players_requested.connect(
            self._on_list_players_requested
        )
        self.console_page.diagnose_issue_requested.connect(
            self._on_diagnose_issue_requested
        )

        self.players_page.refresh_requested.connect(self._refresh_players)
        self.players_page.whitelist_add_requested.connect(self._on_whitelist_add)
        self.players_page.whitelist_remove_requested.connect(self._on_whitelist_remove)
        self.backups_page.refresh_requested.connect(self._refresh_backups)
        self.backups_page.verify_requested.connect(self._verify_backups)
        self.backups_page.backup_now_requested.connect(self._on_backup_now_requested)
        self.backups_page.restore_requested.connect(self._on_restore_requested)
        self.backups_page.delete_requested.connect(self._on_delete_backup_requested)
        self.backups_page.backup_policy_saved.connect(self._on_backup_policy_saved)
        self.restore_page.refresh_requested.connect(self._refresh_backups)
        self.restore_page.restore_requested.connect(self._on_restore_requested)
        self.storage_page.refresh_requested.connect(self.storage_service.refresh)
        self.network_page.refresh_requested.connect(self.network_service.refresh)
        self.network_page.privacy_mode_toggled.connect(self._on_privacy_mode_toggled)
        self.network_page.command_copied.connect(
            lambda cmd: self.statusBar().showMessage(f"Copied command: {cmd}")
        )

        self.settings_page.load_settings(self._settings)
        self.settings_page.settings_submitted.connect(self._save_settings)
        self.settings_page.reset_requested.connect(self._reset_settings)
        self.settings_page.tuning_apply_requested.connect(self._on_apply_tuning)
        self.settings_page.laptop_preset_requested.connect(
            self._on_apply_laptop_preset
        )
        self.settings_page.runtime_profile_updated.connect(
            self._on_runtime_profile_updated
        )
        self.settings_page.open_backup_policy_requested.connect(self._open_backup_policy)
        self.settings_page.open_network_requested.connect(self._open_network_page)
        self.settings_page.set_active_profile(
            self._active_profile, probe_java=self._auto_start
        )
        self.console_page.set_source_mode(
            self._active_profile.is_process_managed,
            (
                self._active_profile.name
                if self._active_profile.is_process_managed
                else self._active_profile.systemd_unit
            ),
        )
        self.performance_page.set_source_mode(self._active_profile.is_process_managed)
        self.network_page.set_runner_mode(
            is_managed=self._active_profile.is_process_managed
        )
        self.sidebar.set_console_mode(self._active_profile.is_process_managed)

        root.addWidget(self.sidebar)
        root.addWidget(self.stack, 1)

        self.setCentralWidget(central)
        self.setStatusBar(QStatusBar())
        self.statusBar().showMessage("Ready")

        self._setup_shortcuts()
        self._sync_backup_mode_ui()
        self.restore_page.update_preflight_context(
            target_dir=self._server_dir,
            unit_name=(
                self._active_profile.systemd_unit
                if self._active_profile.is_systemd_managed
                else ""
            ),
            port=self._active_profile.port,
        )
        self.navigate_to("overview")

    def _setup_shortcuts(self) -> None:
        self._shortcuts: list[QShortcut] = []
        for seq in ("Ctrl+R", "F5"):
            sc = QShortcut(QKeySequence(seq), self)
            sc.activated.connect(self.refresh_all)
            self._shortcuts.append(sc)
        for idx, (key, _label, _desc) in enumerate(NAV_ITEMS, start=1):
            if idx <= 9:
                seq = f"Alt+{idx}"
            elif idx == 10:
                seq = "Alt+0"
            else:
                continue
            sc = QShortcut(QKeySequence(seq), self)
            sc.activated.connect(lambda k=key: self.navigate_to(k))
            self._shortcuts.append(sc)

    def _on_advanced_mode_toggled(self, enabled: bool) -> None:
        updated = AppSettings.from_mapping({
            **self._settings.to_dict(),
            "ui_mode": "advanced" if enabled else "simple",
        })
        self.settings_page.load_settings(updated)
        self._save_settings(updated)

    def _on_create_profile_requested(self) -> None:
        if hasattr(self, "safe_restore_service") and self.safe_restore_service.is_running:
            QMessageBox.warning(
                self,
                "Zephyr",
                "A safe world restore is currently in progress.\n\n"
                "Wait for the restore to finish before creating a new server.",
            )
            return
        if self.managed_runner.is_running:
            QMessageBox.warning(
                self,
                "Zephyr",
                f"{self._active_profile.name} is currently running.\n\n"
                "Stop the managed server before creating and switching to a new server.",
            )
            return
        existing_ids = frozenset(p.profile_id for p in self.profile_manager.profiles)
        dlg = CreateServerDialog(
            self.creation_service,
            existing_ids=existing_ids,
            default_hardware_profile=self._settings.hardware_profile,
            parent=self,
        )
        if dlg.exec() == dlg.DialogCode.Accepted and dlg.created_profile is not None:
            new_profile = dlg.created_profile
            if self.profile_manager.add_profile(new_profile, set_active=True):
                self._apply_active_profile(new_profile)
                self.statusBar().showMessage(f"Created server profile: {new_profile.name}")
            else:
                self.show_error("Unable to save profiles.json.")

    def _on_addons_requested(self) -> None:
        dlg = AddonsDialog(
            self.addons_service,
            self._server_dir,
            mc_version=self._active_profile.minecraft_version,
            advanced_mode=(self._settings.ui_mode == "advanced"),
            parent=self,
        )
        dlg.addons_changed.connect(self.refresh_server_config)
        dlg.exec()

    def _on_import_profile_requested(self) -> None:
        existing_ids = frozenset(p.profile_id for p in self.profile_manager.profiles)
        dlg = ImportServerDialog(existing_ids=existing_ids, parent=self)
        if dlg.exec() == dlg.DialogCode.Accepted and dlg.created_profile is not None:
            new_profile = dlg.created_profile
            if self.profile_manager.add_profile(new_profile, set_active=True):
                self._apply_active_profile(new_profile)
                self.statusBar().showMessage(f"Imported server profile: {new_profile.name}")
            else:
                self.show_error("Unable to save profiles.json.")

    def _on_runtime_profile_updated(self, updated: ServerProfile) -> None:
        if hasattr(self, "safe_restore_service") and self.safe_restore_service.is_running:
            self.settings_page.show_saved_feedback(
                "Wait for the active safe restore to finish before changing runtime settings.",
                "warning",
            )
            return
        if self.managed_runner.is_running:
            self.settings_page.show_saved_feedback(
                "Stop the running managed server before changing runtime settings.",
                "warning",
            )
            return
        if self.profile_manager.add_profile(updated, set_active=True):
            self._active_profile = updated
            self.managed_runner.set_profile(updated)
            if hasattr(self, "performance_service"):
                self.performance_service.configure(
                    self._build_perf_thresholds(self._settings, updated),
                    self._settings.perf_history_max_samples,
                )
                self.update_performance(
                    self.performance_service.current_snapshot(
                        backup_service=self._last_backup_service,
                        backup_inventory=self._last_backup_inventory,
                    )
                )
            self.settings_page.show_saved_feedback(
                "Runtime settings saved. Changes apply on next server start.",
                "success",
            )
            self.statusBar().showMessage("Runtime settings saved.")
        else:
            self.settings_page.show_saved_feedback(
                "Unable to save profiles.json.", "danger"
            )

    def _on_profile_selected(self, profile_id: str) -> None:
        if profile_id == self._active_profile.profile_id:
            return
        if hasattr(self, "safe_restore_service") and self.safe_restore_service.is_running:
            QMessageBox.warning(
                self,
                "Zephyr",
                "A safe world restore is currently in progress.\n\n"
                "Wait for the restore to finish before switching profiles.",
            )
            self.sidebar.set_profiles(
                self.profile_manager.profiles, self._active_profile.profile_id
            )
            return
        if self.managed_runner.is_running:
            QMessageBox.warning(
                self,
                "Zephyr",
                f"{self._active_profile.name} is currently running.\n\n"
                "Stop the managed server before switching profiles so it is not orphaned.",
            )
            self.sidebar.set_profiles(
                self.profile_manager.profiles, self._active_profile.profile_id
            )
            return
        profile = self.profile_manager.get_profile(profile_id)
        if profile is None:
            return
        self.profile_manager.set_active_profile(profile_id, persist=self._auto_start)
        self._apply_active_profile(profile)
        self.statusBar().showMessage(f"Switched active server: {profile.name}")

    def _apply_active_profile(self, profile: ServerProfile) -> None:
        """Cleanly stop in-flight checks, clear stale state, and rebind services to profile."""
        self._active_profile = profile
        self._server_dir = Path(profile.server_dir)
        managed_unit = profile.systemd_unit if profile.is_systemd_managed else ""

        self.logs.stop_follow()
        self._console_initialized = False
        self.console_page.clear_view()
        self.console_page.set_source_mode(
            profile.is_process_managed,
            profile.name if profile.is_process_managed else profile.systemd_unit,
        )
        self.performance_page.set_source_mode(profile.is_process_managed)
        self.network_page.set_runner_mode(is_managed=profile.is_process_managed)
        self.sidebar.set_console_mode(profile.is_process_managed)
        self.settings_page.set_active_profile(profile, probe_java=self._auto_start)
        self.managed_runner.set_profile(profile)
        self.tunnel_service.set_profile_id(profile.profile_id)

        self.keep_awake_guard.sync_state(enabled=False, session_active=False)
        self.empty_tracker.reset()
        self.backup_on_stop.cancel()
        if hasattr(self, "auto_wake_service"):
            self.auto_wake_service.stop_listening()

        active_backup_timer = (
            profile.backup_timer if profile.is_systemd_managed else ""
        )
        active_backup_service = (
            profile.backup_service if profile.is_systemd_managed else ""
        )
        self.systemd.set_units(
            server_unit=managed_unit,
            backup_timer=active_backup_timer,
            backup_service=active_backup_service,
        )
        self.logs.set_unit_name(managed_unit)
        self.network_service.set_minecraft_port(profile.port)
        self.backup_service.set_context(
            profile.backup_dir, backup_service=active_backup_service
        )
        self._sync_backup_mode_ui()
        self.storage_service.set_paths(self._server_dir, profile.backup_dir)
        self.player_service.set_server_context(self._server_dir, managed_unit)
        if hasattr(self, "performance_service"):
            self.performance_service.configure(
                self._build_perf_thresholds(self._settings, profile),
                self._settings.perf_history_max_samples,
            )
            self.update_performance(
                self.performance_service.current_snapshot(
                    backup_service=None,
                    backup_inventory=None,
                )
            )

        # Clear cached state from previous profile so zero data leaks across servers.
        self._operation_busy = False
        self._server_active = None
        self._last_server_status = None
        self._last_health = None
        self._network_status = None
        self._remote_access = None
        self._last_backup_service = None
        self._last_backup_inventory = None
        self._last_backup_verifications = {}
        self._backup_available_bytes = None
        self._storage_available_bytes = None
        self._last_storage_available = None
        self._last_heavy_refresh_mono = 0.0

        empty_status = (
            self.managed_runner.current_status()
            if profile.is_process_managed
            else ServerStatus(
                unit_name=managed_unit or f"{profile.name} (standalone)",
                active_state="unknown",
                sub_state="read-only" if not profile.is_systemd_managed else "checking",
            )
        )
        self.overview_page.update_server(empty_status)
        self.overview_page.update_readiness(ServerReadiness.UNKNOWN)
        self.overview_page.update_server_health(ServerProcessHealth())
        self.overview_page.update_players(
            PlayerInventory(
                server_dir=str(self._server_dir),
                directory_exists=self._server_dir.is_dir(),
                data_state=PlayerDataState.UNAVAILABLE,
                state_label="Checking",
                data_source_note="Switching server profile...",
            )
        )
        self.players_page.update_players(
            PlayerInventory(
                server_dir=str(self._server_dir),
                directory_exists=self._server_dir.is_dir(),
                data_state=PlayerDataState.UNAVAILABLE,
                state_label="Checking",
                data_source_note="Switching server profile...",
            )
        )
        self.server_page.update_server(empty_status)
        self.restore_page.update_preflight_context(
            server_status=None,
            network_status=None,
            available_bytes=None,
            dest_available_bytes=None,
            target_dir=self._server_dir,
            unit_name=managed_unit,
            port=profile.port,
        )
        self.sidebar.set_profiles(
            self.profile_manager.profiles, profile.profile_id
        )
        self._update_control_buttons()
        self.refresh_server_config()
        if self._auto_start:
            self.refresh_all()

    def navigate_to(self, key: str) -> None:
        page = self._pages.get(key)
        if page is None:
            return

        if (
            self._settings.ui_mode != "advanced"
            and key not in SIMPLE_NAV_KEYS
        ):
            label = dict((k, lbl) for k, lbl, _d in NAV_ITEMS).get(key, key)
            self.statusBar().showMessage(
                f"Enable Advanced Mode to open {label}."
            )
            return

        self._current_page_key = key
        self.stack.setCurrentWidget(page)
        self.sidebar.set_current_page(key)

        if key == "console" and not self._console_initialized:
            self._console_initialized = True
            self._reload_console()
            if (
                not self._active_profile.is_process_managed
                and self._settings.log_auto_follow
            ):
                self.logs.start_follow(initial_lines=0)
        elif key in HEAVY_SCAN_PAGES and getattr(self, "_auto_start", False):
            self._refresh_heavy_scans()

    def _on_keep_awake_status(self, status: KeepAwakeStatus) -> None:
        if hasattr(self, "overview_page"):
            self.overview_page.update_keep_awake(status)

    def _on_auto_wake_status_changed(self, status: AutoWakeStatus) -> None:
        if hasattr(self, "overview_page"):
            self.overview_page.set_auto_wake_status(status)

    def _sync_auto_wake(self) -> None:
        if not hasattr(self, "auto_wake_service"):
            return
        max_players = (
            int(self._server_config.max_players)
            if self._server_config.max_players.isdigit()
            else 8
        )
        self.auto_wake_service.configure(
            enabled=self._settings.auto_wake_enabled,
            server_dir=self._server_dir,
            whitelist_only=self._settings.auto_wake_whitelist_only,
            cooldown_seconds=self._settings.auto_wake_cooldown_seconds,
            max_players=max_players,
        )
        state = (
            self._last_server_status.active_state
            if self._last_server_status is not None
            else ""
        )
        restore_running = (
            hasattr(self, "safe_restore_service")
            and self.safe_restore_service.is_running
        )
        port = self._active_profile.port
        port_busy_externally = (
            not self.auto_wake_service.is_listening
            and self._network_status is not None
            and self._network_status.server_listening is True
        )
        should_listen = (
            self._settings.auto_wake_enabled
            and state == "inactive"
            and not self._operation_busy
            and not restore_running
            and not port_busy_externally
            and 1 <= port <= 65535
        )
        if should_listen:
            self.auto_wake_service.start_listening(port)
        else:
            self.auto_wake_service.stop_listening()
        if hasattr(self, "overview_page"):
            self.overview_page.set_auto_wake_status(self.auto_wake_service.status)

    def _on_auto_wake_requested(self, username: str) -> None:
        if hasattr(self, "auto_wake_service"):
            self.auto_wake_service.stop_listening()
        if hasattr(self, "safe_restore_service") and self.safe_restore_service.is_running:
            self.statusBar().showMessage(
                f"Auto-Wake request from {username} ignored while restore is running."
            )
            return
        if self._server_active is True or self._operation_busy:
            return
        msg = f"Auto-Wake triggered by {username} — starting server..."
        self.statusBar().showMessage(msg)
        self.overview_page.set_operation_feedback(msg, "info")
        if hasattr(self, "notification_service"):
            self.notification_service.mark_intentional_server_action("start")
        if hasattr(self, "backup_on_stop"):
            self.backup_on_stop.cancel()
        runner = (
            self.managed_runner
            if self._active_profile.is_process_managed
            else self.systemd
        )
        runner.control_server("start")

    def _on_backup_triggered(self, success: bool, message: str) -> None:
        if success:
            self.statusBar().showMessage(message)
            self.overview_page.set_operation_feedback(message, "success")
        else:
            self.overview_page.set_operation_feedback(message, "danger")

    def _on_backup_on_stop_toggled(self, enabled: bool) -> None:
        if enabled == self._settings.backup_on_stop_enabled:
            return
        updated = AppSettings.from_mapping({
            **self._settings.to_dict(),
            "backup_on_stop_enabled": bool(enabled),
        })
        self.settings_page.load_settings(updated)
        self._save_settings(updated)

    def _on_backup_policy_saved(self, payload: dict[str, object]) -> None:
        updated = AppSettings.from_mapping({
            **self._settings.to_dict(),
            **payload,
        })
        self.settings_page.load_settings(updated)
        self._save_settings(updated)
        self.statusBar().showMessage("Backup policy saved.")
        if hasattr(self, "overview_page"):
            self.overview_page.set_operation_feedback("Backup policy saved.", "success")

    def _on_privacy_mode_toggled(self, enabled: bool) -> None:
        enabled_bool = bool(enabled)
        if enabled_bool == self._settings.privacy_mode_enabled:
            return
        updated = AppSettings.from_mapping({
            **self._settings.to_dict(),
            "privacy_mode_enabled": enabled_bool,
        })
        self.settings_page.load_settings(updated)
        self._save_settings(updated)

    def _open_backup_policy(self) -> None:
        self.navigate_to("backups")
        if hasattr(self, "backups_page"):
            self.backups_page.policy_section.set_expanded(True)

    def _open_network_page(self) -> None:
        if self._settings.ui_mode != "advanced":
            self._on_advanced_mode_toggled(True)
        self.navigate_to("network")

    def _sync_keep_awake(self) -> None:
        if not hasattr(self, "keep_awake_guard"):
            return
        state = (
            self._last_server_status.active_state
            if self._last_server_status is not None
            else ""
        )
        session_active = state in {"active", "activating", "reloading"}
        status = self.keep_awake_guard.sync_state(
            enabled=self._settings.keep_awake_during_session,
            session_active=session_active,
        )
        if hasattr(self, "overview_page"):
            self.overview_page.update_keep_awake(status)

    def _on_tunnel_status_changed(self, status: TunnelStatus) -> None:
        if hasattr(self, "overview_page"):
            allowed, reason = evaluate_tunnel_safety_gate(self._server_config)
            self.overview_page.update_tunnel_status(
                status, allowed=allowed, block_reason=reason
            )

    def _on_start_tunnel_requested(self) -> None:
        if self._settings.privacy_mode_enabled:
            self.show_error(
                "Strict Privacy Mode is enabled. Turn off Privacy Mode in Settings before starting an external tunnel."
            )
            return
        self.tunnel_service.start_tunnel(
            self._active_profile.profile_id,
            server_config=self._server_config,
        )

    def _on_stop_tunnel_requested(self) -> None:
        self.tunnel_service.stop_tunnel()

    def _on_diagnose_issue_requested(self) -> None:
        analysis = analyze_server_crash(self._server_dir)
        dlg = CrashExplainerDialog(
            analysis,
            advanced_mode=(self._settings.ui_mode == "advanced"),
            parent=self,
        )
        dlg.exec()

    def _on_save_world_requested(self) -> None:
        if (
            self._active_profile.is_process_managed
            and self.managed_runner.send_save_all()
        ):
            self.statusBar().showMessage("Sent save-all to managed server.")
            self.overview_page.set_operation_feedback(
                "World save command sent (`save-all`). Check Live Console for confirmation.",
                "success",
            )
        else:
            self.statusBar().showMessage(
                "Save World is only available while a managed server is running."
            )

    def _on_reload_whitelist_requested(self) -> None:
        if (
            self._active_profile.is_process_managed
            and self.managed_runner.send_whitelist_reload()
        ):
            self.statusBar().showMessage("Sent whitelist reload to managed server.")
        else:
            self.statusBar().showMessage(
                "Reload Whitelist is only available while a managed server is running."
            )

    def _on_list_players_requested(self) -> None:
        if (
            self._active_profile.is_process_managed
            and self.managed_runner.send_list_players()
        ):
            self.statusBar().showMessage(
                "Sent player list command (`list`) — check Live Console for output."
            )
        else:
            self.statusBar().showMessage(
                "List Players is only available while a managed server is running."
            )

    def _update_live_quick_actions(self) -> None:
        is_managed = (
            hasattr(self, "_active_profile")
            and self._active_profile.is_process_managed
        )
        running = (
            is_managed
            and hasattr(self, "managed_runner")
            and self.managed_runner.is_running
            and self._server_active is True
        )
        if hasattr(self, "overview_page"):
            self.overview_page.set_managed_quick_actions(
                is_managed=is_managed, running=running
            )
        if hasattr(self, "console_page"):
            self.console_page.set_server_active(running)

    def _on_standalone_backup_finished(self, result: StandaloneBackupResult) -> None:
        self._update_backup_now_button()
        if result.success:
            self.statusBar().showMessage(result.message)
            self.overview_page.set_operation_feedback(result.message, "success")
            if self._auto_start:
                self._refresh_heavy_scans()
        else:
            self.overview_page.set_operation_feedback(result.message, "warning")
            self.statusBar().showMessage(result.message)

    def _can_backup_now(self) -> tuple[bool, str]:
        if hasattr(self, "safe_restore_service") and self.safe_restore_service.is_running:
            return False, "Wait for the current safe restore to finish."
        if self._server_active is True:
            return False, "Stop the server before creating a backup snapshot."
        if self._network_status is not None and self._network_status.server_listening is True:
            return False, f"Port {self._active_profile.port} is still listening."
        if self._active_profile.is_systemd_managed:
            if not self._active_profile.backup_service:
                return False, "No backup service unit configured for this profile."
            return True, f"Run {self._active_profile.backup_service} now."
        if self.standalone_backup_service.is_running:
            return False, "A backup snapshot is currently running."
        return (
            True,
            "Create a built-in non-destructive standalone snapshot (no external script required).",
        )

    def _sync_backup_mode_ui(self) -> None:
        profile = getattr(self, "_active_profile", None)
        standalone = (
            profile is None
            or profile.is_process_managed
            or not bool(profile.backup_service)
        )
        if hasattr(self, "backups_page"):
            self.backups_page.set_backup_mode(
                standalone=standalone,
                retention_count=self._settings.standalone_backup_retention,
            )
            self.backups_page.set_backup_policy_summary(
                scope=self._settings.backup_scope,
                compression=self._settings.backup_compression,
                retention_count=self._settings.standalone_backup_retention,
                max_storage_gib=self._settings.backup_max_storage_gib,
            )
        if hasattr(self, "overview_page"):
            self.overview_page.set_backup_mode(
                standalone=standalone,
                compression=self._settings.backup_compression,
            )

    def _effective_backup_root(self) -> Path:
        inv = self._last_backup_inventory
        if inv is not None and inv.backup_root.strip():
            return Path(inv.backup_root.strip())
        if self._active_profile.backup_dir.strip():
            return Path(self._active_profile.backup_dir.strip())
        if self._active_profile.is_process_managed:
            return default_standalone_backup_root(self._active_profile)
        return DEFAULT_BACKUP_ROOT

    def _can_restore_now(self) -> tuple[bool, str]:
        if hasattr(self, "safe_restore_service") and self.safe_restore_service.is_running:
            return False, "A safe restore is currently in progress."
        if self._operation_busy:
            return False, "Wait for the current server operation to finish."
        if self._server_active is True:
            return False, "Stop the server before restoring a snapshot."
        if self._server_active is None:
            return False, "Waiting for server status before enabling restore."
        if self._network_status is None or self._network_status.server_listening is None:
            return False, f"Checking whether port {self._active_profile.port} is free."
        if self._network_status.server_listening is True:
            return False, f"Port {self._active_profile.port} is still listening."
        return (
            True,
            "Restore the selected snapshot safely (your current world is saved as a safety copy first).",
        )

    def _update_restore_controls(self) -> None:
        restore_running = (
            hasattr(self, "safe_restore_service")
            and self.safe_restore_service.is_running
        )
        if hasattr(self, "backups_page"):
            allowed, reason = self._can_restore_now()
            self.backups_page.set_restore_allowed(allowed, reason)
            backup_running = (
                hasattr(self, "standalone_backup_service")
                and self.standalone_backup_service.is_running
            )
            if restore_running:
                self.backups_page.set_delete_allowed(
                    False, "Wait for the current safe restore to finish."
                )
            elif backup_running:
                self.backups_page.set_delete_allowed(
                    False, "Wait for the current backup to finish."
                )
            else:
                self.backups_page.set_delete_allowed(True)
        if hasattr(self, "restore_page"):
            self.restore_page.set_restore_in_progress(restore_running)

    def _on_delete_backup_requested(self, snapshot_path: str) -> None:
        if hasattr(self, "safe_restore_service") and self.safe_restore_service.is_running:
            self.show_error("Wait for the current safe restore to finish before deleting snapshots.")
            return
        if (
            hasattr(self, "standalone_backup_service")
            and self.standalone_backup_service.is_running
        ):
            self.show_error("Wait for the current backup to finish before deleting snapshots.")
            return
        snap_name = Path(snapshot_path).name or snapshot_path
        answer = QMessageBox.question(
            self,
            "Confirm Delete Snapshot",
            f"Permanently delete backup snapshot '{snap_name}'?\n\n"
            "This cannot be undone and frees disk space inside the backup folder.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        backup_root = self._effective_backup_root()
        ok, message = delete_backup_snapshot(snapshot_path, backup_root)
        if ok:
            self.statusBar().showMessage(message)
            self.overview_page.set_operation_feedback(message, "success")
            self._refresh_heavy_scans()
        else:
            self.show_error(message)

    def _on_restore_requested(self, snapshot_path: str) -> None:
        allowed, reason = self._can_restore_now()
        if not allowed:
            self.show_error(reason)
            return

        backup_root = self._effective_backup_root()
        port_listening = (
            self._network_status.server_listening
            if self._network_status is not None
            else None
        )

        entry_name = Path(snapshot_path).name
        entry_size: int | None = None
        if self._last_backup_inventory is not None:
            for item in self._last_backup_inventory.entries:
                if item.path == snapshot_path:
                    entry_name = item.name
                    entry_size = item.size_bytes
                    break

        ver = self._last_backup_verifications.get(snapshot_path)
        ver_summary = ver.summary if ver is not None else ""

        plan, err = validate_safe_restore_plan(
            snapshot_path=snapshot_path,
            target_dir=self._server_dir,
            backup_root=backup_root,
            is_running=(self._server_active is True),
            port_listening=port_listening,
            estimated_bytes=entry_size,
        )
        if plan is None:
            self.show_error(err)
            return

        dlg = SafeRestoreConfirmDialog(
            plan,
            snapshot_name=entry_name,
            verification_summary=ver_summary,
            advanced_mode=(self._settings.ui_mode == "advanced"),
            parent=self,
        )
        if dlg.exec() != dlg.DialogCode.Accepted:
            return

        stamp = ""
        marker = ".pre-restore-"
        safety_name = Path(plan.safety_backup_path).name
        if marker in safety_name:
            stamp = safety_name.rsplit(marker, 1)[-1]

        if hasattr(self, "auto_wake_service"):
            self.auto_wake_service.stop_listening()

        started = self.safe_restore_service.start_restore(
            snapshot_path=plan.snapshot_path,
            target_dir=plan.target_dir,
            backup_root=backup_root,
            is_running=(self._server_active is True),
            port_listening=port_listening,
            timestamp=stamp or None,
            estimated_bytes=plan.estimated_bytes,
        )
        if not started:
            self.show_error("Unable to start restore because another restore is already running.")
            return

        self._update_control_buttons()
        self._update_backup_now_button()
        self.statusBar().showMessage("Restoring snapshot safely — please wait...")
        self.overview_page.set_operation_feedback(
            "Restoring snapshot safely — saving current world as a safety copy first...",
            "info",
        )

    def _on_safe_restore_finished(self, result: SafeRestoreResult) -> None:
        self._update_control_buttons()
        self._update_backup_now_button()
        self._sync_auto_wake()
        self.refresh_server_config()
        if self._auto_start:
            self._refresh_players()
            self._refresh_heavy_scans()

        if result.success:
            self.statusBar().showMessage(result.message)
            self.overview_page.set_operation_feedback(result.message, "success")
            snap_name = Path(result.restored_from).name or result.restored_from
            QMessageBox.information(
                self,
                "Restore Complete",
                f"Restored snapshot: {snap_name}\n\n"
                f"Your previous world was preserved intact at:\n{result.safety_backup_path}",
            )
        else:
            self.overview_page.set_operation_feedback(result.message, "danger")
            self.show_error(result.message)

    def _update_backup_now_button(self) -> None:
        if hasattr(self, "backups_page"):
            enabled, reason = self._can_backup_now()
            self.backups_page.set_backup_now_enabled(enabled, reason)
        self._update_restore_controls()

    def _on_backup_now_requested(self) -> None:
        allowed, reason = self._can_backup_now()
        if not allowed:
            self.show_error(reason)
            return
        label = (
            self._active_profile.backup_service
            if self._active_profile.is_systemd_managed
            else "a timestamped backup snapshot"
        )
        answer = QMessageBox.question(
            self,
            "Confirm Backup Now",
            f"Create {label} for {self._active_profile.name}?\n\n"
            "Existing snapshots will never be overwritten.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        if self._active_profile.is_systemd_managed:
            self.systemd.trigger_backup()
        else:
            port_listening = (
                self._network_status.server_listening
                if self._network_status is not None
                else None
            )
            self.standalone_backup_service.trigger_backup(
                self._active_profile,
                server_running=(self._server_active is True),
                port_listening=port_listening,
            )
            self._update_backup_now_button()

    def _maybe_trigger_backup_on_stop(self) -> None:
        if not hasattr(self, "backup_on_stop"):
            return
        active_state = (
            self._last_server_status.active_state
            if self._last_server_status is not None
            else "unknown"
        )
        port_listening = (
            self._network_status.server_listening
            if self._network_status is not None
            else None
        )
        if self.backup_on_stop.should_trigger(
            enabled=self._settings.backup_on_stop_enabled,
            server_active_state=active_state,
            port_listening=port_listening,
        ):
            if self._active_profile.is_process_managed:
                self.standalone_backup_service.trigger_backup(
                    self._active_profile,
                    server_running=False,
                    port_listening=port_listening,
                )
            elif hasattr(self.systemd, "trigger_backup"):
                self.systemd.trigger_backup()

    def _evaluate_empty_server(self) -> None:
        if not hasattr(self, "empty_tracker"):
            return
        countdown = self.empty_tracker.update(
            server_active=self._server_active is True,
            slp_available=(
                self._last_health.slp_available
                if self._last_health is not None
                else None
            ),
            players_online=(
                self._last_health.players_online
                if self._last_health is not None
                else None
            ),
            threshold_minutes=self._settings.auto_stop_empty_minutes,
        )
        if hasattr(self, "overview_page"):
            self.overview_page.update_empty_countdown(countdown)
        if countdown.expired and not self._operation_busy:
            if hasattr(self, "notification_service"):
                self.notification_service.mark_intentional_server_action("stop")
                self.notification_service.set_intentional_operation_pending(True)
            if self._settings.backup_on_stop_enabled and hasattr(self, "backup_on_stop"):
                self.backup_on_stop.arm()
            if self._active_profile.is_process_managed:
                if not self.managed_runner.control_server("stop"):
                    if hasattr(self, "notification_service"):
                        self.notification_service.set_intentional_operation_pending(False)
                    if hasattr(self, "backup_on_stop"):
                        self.backup_on_stop.cancel()
            elif not self.systemd.control_server("stop"):
                if hasattr(self, "notification_service"):
                    self.notification_service.set_intentional_operation_pending(False)
                if hasattr(self, "backup_on_stop"):
                    self.backup_on_stop.cancel()

    def _desired_refresh_interval_ms(self) -> int:
        base = self._settings.refresh_interval_seconds
        if self._window_idle:
            return max(IDLE_REFRESH_MIN_SECONDS, base) * 1000
        return base * 1000

    def _set_idle_mode(self, idle: bool) -> None:
        new_idle = bool(idle)
        if new_idle == self._window_idle:
            return
        self._window_idle = new_idle
        if hasattr(self, "refresh_timer"):
            self.refresh_timer.setInterval(self._desired_refresh_interval_ms())
        if not new_idle and getattr(self, "_auto_start", False):
            self.refresh()

    def changeEvent(self, event) -> None:
        if event is not None and event.type() in (
            QEvent.Type.WindowStateChange,
            QEvent.Type.ActivationChange,
        ):
            if self.isVisible():
                self._set_idle_mode(self.isMinimized() or not self.isActiveWindow())
        super().changeEvent(event)

    def activate_from_external(self) -> None:
        """Raise and focus the existing window when launched again."""
        if self.isMinimized():
            self.showNormal()
        self.show()
        self.raise_()
        self.activateWindow()

    def refresh(self) -> None:
        if not self._operation_busy:
            self.statusBar().showMessage("Refreshing system information...")

        profile = getattr(self, "_active_profile", None)
        if profile is not None and profile.is_process_managed:
            self.managed_runner.emit_status()
        else:
            self.systemd.refresh_server()
        self.systemd.refresh_backup_timer()
        if hasattr(self.systemd, "refresh_backup_service"):
            self.systemd.refresh_backup_service()
        if getattr(self, "_auto_start", False):
            self._refresh_host_memory()
            if not self._window_idle and (
                time.monotonic() - self._last_heavy_refresh_mono
                >= HEAVY_REFRESH_INTERVAL_SEC
            ):
                self._refresh_heavy_scans()

    def _refresh_heavy_scans(self) -> None:
        self._last_heavy_refresh_mono = time.monotonic()
        if hasattr(self, "backup_service"):
            self.backup_service.refresh_inventory()
        if hasattr(self, "storage_service"):
            self.storage_service.refresh()

    def _refresh_host_memory(self) -> None:
        self.update_host_memory(read_host_memory())

    def update_host_memory(self, memory: HostMemoryStatus) -> None:
        self._last_host_memory = memory
        headroom = evaluate_host_play_headroom(
            memory,
            min_available_bytes=self._settings.host_ram_warn_gib * 1024 ** 3,
        )
        if hasattr(self, "overview_page"):
            self.overview_page.update_host_memory(memory, headroom)

    def _refresh_readiness(self) -> None:
        if not hasattr(self, "overview_page"):
            return
        port_listening = (
            self._network_status.server_listening
            if self._network_status is not None
            else None
        )
        readiness = classify_server_readiness(
            self._last_server_status,
            self._last_health,
            port_listening=port_listening,
        )
        self.overview_page.update_readiness(readiness)

    def refresh_server_config(self) -> None:
        cfg = read_server_config(self._server_dir)
        self.update_server_config(cfg)
        if hasattr(self, "overview_page"):
            try:
                j_port = int(cfg.server_port or 25565)
            except ValueError:
                j_port = 25565
            self.overview_page.update_crossplay(
                detect_geyser_crossplay(self._server_dir, java_port=j_port)
            )

    def _refresh_server_and_config(self) -> None:
        self.refresh()
        self.refresh_server_config()

    def refresh_all(self) -> None:
        self.refresh()
        self.refresh_server_config()
        self._refresh_players()
        self._refresh_heavy_scans()
        self.network_service.refresh()

    def _refresh_players(self) -> None:
        if hasattr(self, "player_service"):
            self.player_service.refresh(
                server_active=self._server_active,
                process_health=self._last_health,
                server_config=self._server_config,
            )

    def _refresh_backups(self) -> None:
        self.systemd.refresh_backup_timer()
        self.systemd.refresh_backup_service()
        self.backup_service.refresh_inventory()
        if not self._operation_busy:
            self.statusBar().showMessage("Refreshing backup status...")

    def _verify_backups(self) -> None:
        if self._last_backup_inventory is not None:
            if hasattr(self.backup_verifier, "verify_entries_async"):
                self.backup_verifier.verify_entries_async(
                    self._last_backup_inventory.entries
                )
                self.statusBar().showMessage("Verifying backup snapshot structures...")
            else:
                self.backup_verifier.verify_entries(
                    self._last_backup_inventory.entries
                )
                self.statusBar().showMessage("Backup snapshot structures verified.")
        else:
            self._refresh_backups()

    def _reload_console(self) -> None:
        if self._active_profile.is_process_managed:
            self.managed_runner.reload_history()
            return
        self.logs.fetch_history(self._settings.log_history_lines)

    def _toggle_console_follow(self, enabled: bool) -> None:
        if self._active_profile.is_process_managed:
            return
        if enabled:
            self.logs.start_follow(initial_lines=0)
        else:
            self.logs.stop_follow()

    def _on_managed_server_status(self, status: ServerStatus) -> None:
        if self._active_profile.is_process_managed:
            self._apply_server_status(status)

    def _on_managed_operation_state(self, state: str, message: str) -> None:
        if self._active_profile.is_process_managed:
            self.update_operation_state(state, message)

    def _on_managed_operation_result(self, result: OperationResult) -> None:
        if self._active_profile.is_process_managed:
            self._on_operation_result(result)

    def _on_managed_operation_finished(
        self, action: str, success: bool, message: str
    ) -> None:
        if self._active_profile.is_process_managed:
            self.operation_finished(action, success, message)

    def _on_managed_history_loaded(self, lines: list[str]) -> None:
        if self._active_profile.is_process_managed:
            self.console_page.set_history(lines)
            if hasattr(self, "performance_service"):
                self.performance_service.ingest_journal_lines(lines, replace=True)
                self.update_performance(
                    self.performance_service.current_snapshot(
                        backup_service=self._last_backup_service,
                        backup_inventory=self._last_backup_inventory,
                    )
                )

    def _on_managed_lines_received(self, lines: list[str]) -> None:
        if self._active_profile.is_process_managed:
            self.console_page.append_lines(lines)
            if hasattr(self, "performance_service"):
                self.performance_service.ingest_journal_lines(lines, replace=False)

    def _on_managed_error(self, message: str) -> None:
        if self._active_profile.is_process_managed:
            self.show_error(message)

    def _on_log_history_loaded(self, lines: list[str]) -> None:
        self.console_page.set_history(lines)
        if hasattr(self, "performance_service"):
            self.performance_service.ingest_journal_lines(lines, replace=True)
            self.update_performance(
                self.performance_service.current_snapshot(
                    backup_service=self._last_backup_service,
                    backup_inventory=self._last_backup_inventory,
                )
            )

    def _on_log_lines_received(self, lines: list[str]) -> None:
        self.console_page.append_lines(lines)
        if hasattr(self, "performance_service"):
            self.performance_service.ingest_journal_lines(lines, replace=False)

    def _on_follow_state_changed(self, active: bool) -> None:
        self.console_page.set_follow_active(active)

    def update_server(self, data: dict[str, str]) -> None:
        if self._active_profile.is_process_managed:
            return
        self._apply_server_status(ServerStatus.from_properties(data))

    def _apply_server_status(self, status: ServerStatus) -> None:
        self._last_server_status = status
        self._server_active = status.is_active
        try:
            self.overview_page.update_server(status)
            self.server_page.update_server(status)
            self._refresh_readiness()
            if hasattr(self, "tunnel_service"):
                self._on_tunnel_status_changed(self.tunnel_service.status)
            self._update_backup_now_button()
        finally:
            self._update_control_buttons()
            self._sync_keep_awake()
            self._sync_auto_wake()

        if status.is_active and hasattr(self, "backup_on_stop"):
            self.backup_on_stop.cancel()
        else:
            if (
                status.active_state == "inactive"
                and hasattr(self, "tunnel_service")
                and self.tunnel_service.status.is_running
            ):
                self.tunnel_service.stop_tunnel()
            armed_before = (
                hasattr(self, "backup_on_stop")
                and self.backup_on_stop.is_armed
                and self._settings.backup_on_stop_enabled
            )
            self._maybe_trigger_backup_on_stop()
            # If still armed after entering inactive, immediately refresh network
            # (bypassing idle throttle) so port 25565 free is verified promptly.
            if (
                armed_before
                and status.active_state == "inactive"
                and self.backup_on_stop.is_armed
                and hasattr(self, "network_service")
            ):
                self.network_service.refresh()

        default_port = (
            self._active_profile.port
            if hasattr(self, "_active_profile") and 1 <= self._active_profile.port <= 65535
            else 25565
        )
        try:
            port = int(self._server_config.server_port or default_port)
        except ValueError:
            port = default_port
        if not (1 <= port <= 65535):
            port = default_port
        if hasattr(self, "server_diagnostics"):
            self.server_diagnostics.refresh(
                main_pid=status.numeric_pid,
                is_active=status.is_active,
                port=port,
                enable_status=self._server_config.enable_status,
            )

        self.restore_page.update_preflight_context(server_status=status, port=port)
        if not self._operation_busy:
            self.statusBar().showMessage("System information updated.")

        if hasattr(self, "notification_service"):
            self.notification_service.evaluate_server_status(status)

    def update_server_health(self, health: ServerProcessHealth) -> None:
        self._last_health = health
        self.overview_page.update_server_health(health)
        self.server_page.update_server_health(health)
        self._refresh_readiness()
        if hasattr(self, "tunnel_service"):
            self._on_tunnel_status_changed(self.tunnel_service.status)
        self._update_backup_now_button()
        self._evaluate_empty_server()
        if (
            hasattr(self, "performance_service")
            and self._last_server_status is not None
        ):
            self.performance_service.record_observation(
                self._last_server_status,
                health,
                backup_service=self._last_backup_service,
                backup_inventory=self._last_backup_inventory,
                persist=self._auto_start,
            )
        if self._auto_start:
            self._refresh_players()

    def update_performance(self, snapshot: PerformanceSnapshot) -> None:
        self.overview_page.update_performance(snapshot)
        self.performance_page.update_performance(snapshot)
        if (
            hasattr(self, "notification_service")
            and snapshot.overall_severity
            in {OverloadSeverity.NORMAL, OverloadSeverity.RECOVERED}
        ):
            self.notification_service.clear_overload_conditions()

    def _clear_performance_history(self) -> None:
        self.performance_service.clear_history(persist=self._auto_start)
        self.statusBar().showMessage("Performance history cleared.")

    def _on_overload_alert(self, incident: OverloadIncident) -> None:
        self.statusBar().showMessage(incident.summary)
        if hasattr(self, "notification_service"):
            self.notification_service.evaluate_overload_incident(incident)

    def _on_alerts_changed(self, alerts) -> None:
        if hasattr(self, "overview_page"):
            self.overview_page.update_alerts(alerts)

    def _quit_from_tray(self) -> None:
        if not self.close():
            return
        app = QApplication.instance()
        if app is not None:
            app.quit()

    def update_players(self, inventory: PlayerInventory) -> None:
        self.overview_page.update_players(inventory)
        self.server_page.update_players(inventory)
        self.players_page.update_players(inventory)

    def update_backup(self, data: dict[str, str]) -> None:
        timer = BackupTimerStatus.from_properties(data)
        self.overview_page.update_backup_timer(timer)
        self.backups_page.update_timer(timer)

    def update_backup_service(self, data: dict[str, str]) -> None:
        service = BackupServiceStatus.from_properties(data)
        self._last_backup_service = service
        self.overview_page.update_backup_service(service)
        self.backups_page.update_service(service)
        if hasattr(self, "notification_service"):
            self.notification_service.evaluate_backup_service(service)

    def update_backup_inventory(self, inventory: BackupInventory) -> None:
        self._last_backup_inventory = inventory
        self._backup_available_bytes = inventory.available_bytes
        self._last_storage_available = (
            self._storage_available_bytes
            if self._storage_available_bytes is not None
            else self._backup_available_bytes
        )
        self.overview_page.update_backup_inventory(inventory)
        self.backups_page.update_inventory(inventory)
        self.restore_page.update_inventory(inventory)
        dest_available = (
            read_path_available_bytes(self._server_dir)
            if self._auto_start
            else None
        )
        self.restore_page.update_preflight_context(
            server_status=self._last_server_status,
            network_status=self._network_status,
            available_bytes=self._last_storage_available,
            dest_available_bytes=dest_available,
        )
        if hasattr(self, "notification_service"):
            self.notification_service.evaluate_backup_inventory(inventory)
            self.notification_service.evaluate_disk_space(
                backup_available_bytes=self._backup_available_bytes
            )
        if not inventory.entries:
            self.update_backup_verifications({})
        elif self._auto_start and hasattr(self, "backup_verifier"):
            if hasattr(self.backup_verifier, "verify_entries_async"):
                self.backup_verifier.verify_entries_async(inventory.entries)
            else:
                self.backup_verifier.verify_entries(inventory.entries)

    def update_backup_verifications(
        self, verifications: dict[str, BackupVerificationResult]
    ) -> None:
        self._last_backup_verifications = dict(verifications)
        self.backups_page.update_verifications(verifications)
        self.restore_page.update_verifications(verifications)

    def update_storage(self, storage: StorageStatus) -> None:
        self._storage_available_bytes = storage.available_bytes
        self._last_storage_available = (
            self._storage_available_bytes
            if self._storage_available_bytes is not None
            else self._backup_available_bytes
        )
        self.overview_page.update_storage(storage)
        self.storage_page.update_storage(storage)
        dest_available = (
            read_path_available_bytes(self._server_dir)
            if self._auto_start
            else None
        )
        self.restore_page.update_preflight_context(
            available_bytes=self._last_storage_available,
            dest_available_bytes=dest_available,
        )
        if hasattr(self, "notification_service"):
            self.notification_service.evaluate_disk_space(
                storage=storage,
                backup_available_bytes=self._backup_available_bytes,
            )

    def update_network(self, network: NetworkStatus) -> None:
        self._network_status = network
        assessment = assess_remote_access(
            network,
            self._server_config,
            is_managed=self._active_profile.is_process_managed,
        )
        self._remote_access = assessment
        self.overview_page.update_network(network, assessment)
        self.network_page.update_network(network, assessment)
        self.restore_page.update_preflight_context(network_status=network)
        self._refresh_readiness()
        if hasattr(self, "tunnel_service"):
            self._on_tunnel_status_changed(self.tunnel_service.status)
        self._update_backup_now_button()
        self._maybe_trigger_backup_on_stop()
        self._sync_auto_wake()
        if hasattr(self, "notification_service"):
            self.notification_service.evaluate_remote_access(assessment)

    def update_server_config(self, config: ServerConfigInfo) -> None:
        self._server_config = config
        self.overview_page.update_server_config(config)
        self.server_page.update_server_config(config)
        self.players_page.update_server_config(config)
        self.network_page.update_server_config(config)
        if hasattr(self, "settings_page"):
            self.settings_page.update_server_config(config)
        if hasattr(self, "restore_page") and config.exists and config.server_port.strip().isdigit():
            cfg_port = int(config.server_port.strip())
            if 1 <= cfg_port <= 65535:
                self.restore_page.update_preflight_context(port=cfg_port)
        if self._network_status is not None:
            assessment = assess_remote_access(
                self._network_status,
                config,
                is_managed=self._active_profile.is_process_managed,
            )
            self._remote_access = assessment
            self.overview_page.update_network(self._network_status, assessment)
            if hasattr(self, "notification_service"):
                self.notification_service.evaluate_remote_access(assessment)

    def _confirm_config_plan(self, title: str, plan: ConfigWritePlan) -> bool:
        if not plan.has_changes:
            msg = plan.summary
            if plan.warnings:
                msg += "\n\n" + "\n".join(f"• {w}" for w in plan.warnings)
            QMessageBox.information(self, title, msg)
            return False

        parts = [plan.summary, "", "Planned changes:", plan.diff_text]
        if plan.warnings:
            parts.extend(["", "Warnings:"])
            parts.extend(f"• {w}" for w in plan.warnings)
        parts.extend(
            [
                "",
                "A .pre-change backup will be saved before replacing the file atomically.",
            ]
        )
        answer = QMessageBox.question(
            self,
            title,
            "\n".join(parts),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        return answer == QMessageBox.StandardButton.Yes

    def _on_whitelist_add(self, username: str) -> None:
        try:
            plan = plan_whitelist_add(
                self._server_dir,
                username,
                online_mode=(
                    self._server_config.online_mode
                    if self._server_config.exists
                    else None
                ),
            )
        except ValueError as exc:
            self.show_error(str(exc))
            return

        if not self._confirm_config_plan("Confirm Whitelist Addition", plan):
            return

        result = apply_config_plan(self._server_dir, plan)
        if result.success:
            self.players_page.friend_username_edit.clear()
            msg = result.message
            if (
                self._active_profile.is_process_managed
                and self.managed_runner.is_running
                and self.managed_runner.send_whitelist_reload()
            ):
                msg = "Whitelist saved and reloaded live."
            self.statusBar().showMessage(msg)
            self._refresh_players()
        else:
            self.show_error(result.message)

    def _on_whitelist_remove(self, username: str) -> None:
        try:
            plan = plan_whitelist_remove(self._server_dir, username)
        except ValueError as exc:
            self.show_error(str(exc))
            return

        if not self._confirm_config_plan("Confirm Whitelist Removal", plan):
            return

        result = apply_config_plan(self._server_dir, plan)
        if result.success:
            msg = result.message
            if (
                self._active_profile.is_process_managed
                and self.managed_runner.is_running
                and self.managed_runner.send_whitelist_reload()
            ):
                msg = "Whitelist saved and reloaded live."
            self.statusBar().showMessage(msg)
            self._refresh_players()
        else:
            self.show_error(result.message)

    def _on_apply_tuning(self, tuning: SafeServerTuning) -> None:
        try:
            plan = plan_server_properties_edit(
                self._server_dir,
                tuning,
                hardware_profile=self._settings.hardware_profile,
            )
        except ValueError as exc:
            self.settings_page.show_saved_feedback(str(exc), "danger")
            self.show_error(str(exc))
            return

        if not self._confirm_config_plan("Confirm Server Tuning Changes", plan):
            return

        result = apply_config_plan(self._server_dir, plan)
        if result.success:
            self.settings_page.show_saved_feedback(result.message, "success")
            self.statusBar().showMessage(result.message)
            self.refresh_server_config()
        else:
            self.settings_page.show_saved_feedback(result.message, "danger")
            self.show_error(result.message)

    def _on_apply_laptop_preset(self) -> None:
        try:
            plan = plan_laptop_host_play_preset(
                self._server_dir,
                hardware_profile=self._settings.hardware_profile,
            )
        except ValueError as exc:
            self.settings_page.show_saved_feedback(str(exc), "danger")
            self.show_error(str(exc))
            return

        if not self._confirm_config_plan(
            "Apply Laptop Host+Play Preset (5-8 Players)", plan
        ):
            return

        result = apply_config_plan(self._server_dir, plan)
        if result.success:
            self.settings_page.show_saved_feedback(result.message, "success")
            self.statusBar().showMessage(result.message)
            self.refresh_server_config()
        else:
            self.settings_page.show_saved_feedback(result.message, "danger")
            self.show_error(result.message)

    def control(self, action: str) -> None:
        if hasattr(self, "safe_restore_service") and self.safe_restore_service.is_running:
            self.show_error(
                "A safe world restore is currently in progress. "
                "Wait for it to finish before controlling the server."
            )
            return
        is_managed = self._active_profile.is_process_managed
        target_name = self._active_profile.name if is_managed else "Minecraft Server"
        start_message = (
            f"Start {target_name} directly with Zephyr?"
            if is_managed
            else "Start the configured Minecraft systemd service?"
        )
        if action == "start":
            mem = self._last_host_memory
            if mem is None and getattr(self, "_auto_start", False):
                mem = read_host_memory()
                self.update_host_memory(mem)
            if mem is not None:
                headroom = evaluate_host_play_headroom(
                    mem,
                    min_available_bytes=self._settings.host_ram_warn_gib * 1024 ** 3,
                )
                if headroom.sufficient is False:
                    start_message = (
                        f"{start_message}\n\n"
                        f"WARNING: {headroom.warning}\n"
                        "Consider closing heavy apps or browsers before starting so "
                        "hosting and playing together does not stutter or run out of memory."
                    )

        messages = {
            "start": start_message,
            "stop": (
                f"Stop {target_name} gracefully?\n\n"
                "This disconnects any connected players."
            ),
            "restart": (
                f"Restart {target_name}?\n\n"
                "Connected players will be disconnected."
            ),
        }

        if action not in messages:
            return

        answer = QMessageBox.question(
            self,
            f"Confirm {action}",
            messages[action],
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )

        if answer != QMessageBox.StandardButton.Yes:
            return

        if hasattr(self, "notification_service"):
            self.notification_service.mark_intentional_server_action(action)
            if action in {"stop", "restart"}:
                self.notification_service.set_intentional_operation_pending(True)
        if action == "stop" and self._settings.backup_on_stop_enabled and hasattr(self, "backup_on_stop"):
            self.backup_on_stop.arm()
        elif action in {"start", "restart"} and hasattr(self, "backup_on_stop"):
            self.backup_on_stop.cancel()

        if action in {"start", "restart"} and hasattr(self, "auto_wake_service"):
            self.auto_wake_service.stop_listening()

        runner = self.managed_runner if is_managed else self.systemd
        if not runner.control_server(action):
            if hasattr(self, "notification_service"):
                self.notification_service.set_intentional_operation_pending(False)
            if action == "stop" and hasattr(self, "backup_on_stop"):
                self.backup_on_stop.cancel()

    def _update_control_buttons(self) -> None:
        profile_ready = hasattr(self, "_active_profile") and (
            self._active_profile.is_systemd_managed
            or self._active_profile.is_process_managed
        )
        restore_running = (
            hasattr(self, "safe_restore_service")
            and self.safe_restore_service.is_running
        )
        last_state = (
            self._last_server_status.active_state
            if self._last_server_status is not None
            else ""
        )
        transitioning = last_state in {"activating", "deactivating", "reloading"}
        enabled = (
            (not self._operation_busy)
            and (not transitioning)
            and (not restore_running)
            and profile_ready
        )
        active = self._server_active is True

        can_start = enabled and not active
        can_stop = enabled and active
        self.overview_page.set_controls_enabled(can_start, can_stop)
        self.server_page.set_controls_enabled(can_start, can_stop)
        self._update_live_quick_actions()

    def update_operation_state(self, state: str, message: str) -> None:
        if state in {"requesting", "verifying"}:
            self._operation_busy = True
            if hasattr(self, "auto_wake_service"):
                self.auto_wake_service.stop_listening()
            self._update_control_buttons()
            self._update_restore_controls()
            self.overview_page.set_operation_feedback(message, "info")
            self.server_page.set_operation_feedback(message, "info")
            self.statusBar().showMessage(message)
        elif state in {"completed", "failed"}:
            self._operation_busy = False
            if hasattr(self, "notification_service"):
                self.notification_service.set_intentional_operation_pending(False)
            self._update_control_buttons()
            self._update_restore_controls()
            self._sync_auto_wake()
            self.statusBar().showMessage(message)
        elif state == "rejected":
            self.statusBar().showMessage(message)

    def _on_operation_result(self, result: OperationResult) -> None:
        tone_map = {
            OperationOutcome.VERIFIED: "success",
            OperationOutcome.UNCERTAIN_TIMEOUT: "warning",
            OperationOutcome.FAILED_STATE: "danger",
            OperationOutcome.COMMAND_FAILED: "danger",
        }
        tone = tone_map.get(result.outcome, "info")
        self.overview_page.set_operation_feedback(result.message, tone)
        self.server_page.set_operation_feedback(result.message, tone)

    def operation_finished(self, action: str, success: bool, message: str) -> None:
        if success:
            self.statusBar().showMessage(message)
            if (
                action == "stop"
                and self._settings.backup_on_stop_enabled
                and hasattr(self, "backup_on_stop")
                and self.backup_on_stop.is_armed
                and hasattr(self, "network_service")
            ):
                self.network_service.refresh()
        else:
            self.show_error(message or f"Server {action} failed.")

    def _save_settings(self, settings: AppSettings) -> None:
        if self.settings_manager.save(settings):
            self._apply_settings(self.settings_manager.current)
            self.settings_page.show_saved_feedback(
                "Preferences saved locally.", "success"
            )
            self.statusBar().showMessage("Preferences saved.")
        else:
            self.settings_page.show_saved_feedback(
                "Unable to write preferences file.", "danger"
            )

    def _reset_settings(self) -> None:
        answer = QMessageBox.question(
            self,
            "Confirm Reset to Defaults",
            "Reset all local application preferences to their default values?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        defaults = self.settings_manager.reset()
        self.settings_page.load_settings(defaults)
        self._apply_settings(defaults)
        self.settings_page.show_saved_feedback(
            "Preferences reset to defaults.", "info"
        )
        self.statusBar().showMessage("Preferences reset to defaults.")

    def _apply_navigation_mode(self, is_advanced: bool) -> None:
        if hasattr(self, "sidebar"):
            self.sidebar.set_advanced_mode(is_advanced)
        if hasattr(self, "overview_page"):
            self.overview_page.set_advanced_mode(is_advanced)
        if hasattr(self, "players_page"):
            self.players_page.set_advanced_mode(is_advanced)
        if hasattr(self, "backups_page"):
            self.backups_page.set_advanced_mode(is_advanced)
        if hasattr(self, "settings_page"):
            self.settings_page.set_advanced_mode(is_advanced)
        if not is_advanced and self._current_page_key not in SIMPLE_NAV_KEYS:
            self.navigate_to("overview")

    def _apply_settings(self, settings: AppSettings) -> None:
        self._settings = settings
        self.setStyleSheet(build_stylesheet(settings.theme))
        self._apply_navigation_mode(settings.ui_mode == "advanced")
        if hasattr(self, "overview_page"):
            self.overview_page.set_hardware_profile(
                settings.hardware_profile,
                settings.host_ram_warn_gib,
            )
            self.overview_page.set_backup_on_stop_checked(
                settings.backup_on_stop_enabled
            )
            if self._last_host_memory is not None:
                headroom = evaluate_host_play_headroom(
                    self._last_host_memory,
                    min_available_bytes=settings.host_ram_warn_gib * 1024 ** 3,
                )
                self.overview_page.update_host_memory(
                    self._last_host_memory, headroom
                )
        if not settings.backup_on_stop_enabled and hasattr(self, "backup_on_stop"):
            self.backup_on_stop.cancel()
        if hasattr(self, "standalone_backup_service"):
            self.standalone_backup_service.set_options(
                retention_count=settings.standalone_backup_retention,
                backup_scope=settings.backup_scope,
                backup_exclude_patterns=settings.backup_exclude_patterns,
                backup_max_storage_gib=settings.backup_max_storage_gib,
                backup_compression=settings.backup_compression,
            )
        prev_privacy = (
            self.network_service.privacy_mode
            if hasattr(self, "network_service")
            else None
        )
        if hasattr(self, "network_service"):
            self.network_service.set_privacy_mode(settings.privacy_mode_enabled)
        if hasattr(self, "backups_page"):
            self.backups_page.load_backup_policy(settings)
        if hasattr(self, "network_page"):
            self.network_page.set_privacy_mode_checked(settings.privacy_mode_enabled)
        if hasattr(self, "overview_page"):
            self.overview_page.set_privacy_mode(settings.privacy_mode_enabled)
        if (
            prev_privacy is not None
            and prev_privacy != settings.privacy_mode_enabled
            and self._auto_start
            and hasattr(self, "network_service")
        ):
            self.network_service.refresh()
        self._sync_backup_mode_ui()
        self._sync_keep_awake()
        self._sync_auto_wake()
        self._evaluate_empty_server()
        if hasattr(self, "refresh_timer"):
            self.refresh_timer.setInterval(self._desired_refresh_interval_ms())
        if hasattr(self, "console_page"):
            self.console_page.apply_preferences(
                settings.log_history_lines,
                settings.log_wrap_lines,
            )
        if hasattr(self, "player_service"):
            self.player_service.set_owner_username(settings.owner_minecraft_username)
            if self._auto_start:
                self._refresh_players()
        if hasattr(self, "performance_service"):
            self.performance_service.configure(
                self._build_perf_thresholds(settings, getattr(self, "_active_profile", None)),
                settings.perf_history_max_samples,
            )
            self.update_performance(
                self.performance_service.current_snapshot(
                    backup_service=self._last_backup_service,
                    backup_inventory=self._last_backup_inventory,
                )
            )
        if hasattr(self, "performance_page"):
            pal = get_palette(settings.theme)
            self.performance_page.cpu_chart.set_palette_colors(
                pal.accent, pal.warning, pal.danger
            )
            self.performance_page.mem_chart.set_palette_colors(
                pal.success, pal.warning, pal.danger
            )
        if hasattr(self, "notification_service"):
            self.notification_service.configure(
                self._build_notification_prefs(settings),
                icon=getattr(self, "_app_icon", QIcon()),
                tray_parent=self,
            )

    def _on_background_notice(self, message: str) -> None:
        if message:
            self.statusBar().showMessage(message)

    def closeEvent(self, event) -> None:
        backup_busy = getattr(
            getattr(self, "backup_service", None),
            "has_running_processes",
            False,
        )
        storage_busy = getattr(
            getattr(self, "storage_service", None),
            "has_running_processes",
            False,
        )
        network_busy = getattr(
            getattr(self, "network_service", None),
            "has_running_processes",
            False,
        )
        player_busy = getattr(
            getattr(self, "player_service", None),
            "has_running_processes",
            False,
        )
        verifier_busy = getattr(
            getattr(self, "backup_verifier", None),
            "has_running_tasks",
            False,
        )
        restore_busy = getattr(
            getattr(self, "safe_restore_service", None),
            "has_running_tasks",
            False,
        )

        managed_running = (
            hasattr(self, "managed_runner") and self.managed_runner.is_running
        )
        if managed_running:
            answer = QMessageBox.question(
                self,
                "Stop Running Managed Server?",
                f"{self._active_profile.name} is running directly under Zephyr.\n\n"
                "Closing Zephyr will gracefully stop the server and disconnect players. "
                "Stop the server and exit?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel,
            )
            if answer != QMessageBox.StandardButton.Yes:
                event.ignore()
                return

        if (
            self.systemd.operation_pending
            or self.systemd.has_running_processes
            or backup_busy
            or storage_busy
            or network_busy
            or player_busy
            or verifier_busy
            or restore_busy
        ):
            self.statusBar().showMessage(
                "Please wait for background tasks to finish before closing."
            )
            event.ignore()
            return

        self.refresh_timer.stop()
        if hasattr(self, "managed_runner"):
            self.managed_runner.cleanup()
        if hasattr(self, "performance_service"):
            self.performance_service.cleanup(
                persist=getattr(self, "_auto_start", False)
            )
        if hasattr(self.systemd, "cleanup"):
            self.systemd.cleanup()
        if hasattr(self, "logs"):
            self.logs.cleanup()
        if hasattr(self, "server_diagnostics"):
            self.server_diagnostics.cleanup()
        if hasattr(self, "player_service"):
            self.player_service.cleanup()
        if hasattr(self, "backup_service"):
            self.backup_service.cleanup()
        if hasattr(self, "backup_verifier"):
            self.backup_verifier.cleanup()
        if hasattr(self, "storage_service"):
            self.storage_service.cleanup()
        if hasattr(self, "network_service"):
            self.network_service.cleanup()
        if hasattr(self, "keep_awake_guard"):
            self.keep_awake_guard.cleanup()
        if hasattr(self, "creation_service"):
            self.creation_service.cleanup()
        if hasattr(self, "addons_service"):
            self.addons_service.cleanup()
        if hasattr(self, "tunnel_service"):
            self.tunnel_service.cleanup()
        if hasattr(self, "standalone_backup_service"):
            self.standalone_backup_service.cleanup()
        if hasattr(self, "safe_restore_service"):
            self.safe_restore_service.cleanup()
        if hasattr(self, "auto_wake_service"):
            self.auto_wake_service.cleanup()
        if hasattr(self, "notification_service"):
            self.notification_service.cleanup()
        event.accept()

    def show_error(self, message: str) -> None:
        self.statusBar().showMessage("An operation needs attention.")
        QMessageBox.warning(self, "Zephyr", message)
