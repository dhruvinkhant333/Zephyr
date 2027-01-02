import platform
import sys

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
)

from zephyr import __version__
from zephyr.core.host_resources import (
    DEFAULT_HOST_PLAY_MIN_AVAILABLE_BYTES,
    evaluate_host_play_headroom,
)
from zephyr.core.process import format_bytes
from zephyr.core.remote_access import assess_remote_access
from zephyr.core.server_config import (
    OFFLINE_MODE_WARNING,
    ServerConfigInfo,
)
from zephyr.models.backup_status import (
    BackupInventory,
    BackupServiceStatus,
    BackupTimerStatus,
)
from zephyr.models.notifications import AlertEvent
from zephyr.models.diagnostics import (
    NetworkStatus,
    RemoteAccessAssessment,
    RemoteAccessState,
    StorageStatus,
)
from zephyr.models.performance import (
    HostMemoryStatus,
    HostPlayHeadroomStatus,
    OverloadSeverity,
    PerformanceSnapshot,
)
from zephyr.models.players import PlayerDataState, PlayerInventory
from zephyr.models.server_status import (
    ServerProcessHealth,
    ServerReadiness,
    ServerStatus,
    format_duration_seconds,
)
from zephyr.models.session import (
    AutoWakeStatus,
    CrossplayStatus,
    EmptyServerCountdown,
    KeepAwakeState,
    KeepAwakeStatus,
)
from zephyr.models.settings import HARDWARE_PROFILE_LABELS
from zephyr.models.tunnel import TunnelState, TunnelStatus
from zephyr.ui.components import (
    Card,
    InfoBanner,
    KeyValueGrid,
    MetricTile,
    StatusBadge,
)
from zephyr.ui.components.invite_dialog import InviteFriendsDialog
from zephyr.ui.pages.base import BasePage
from zephyr.ui.pages.helpers import (
    configure_readonly_table,
    systemd_tone,
)


READINESS_DISPLAY: dict[ServerReadiness, tuple[str, str]] = {
    ServerReadiness.STOPPED: ("Stopped", "neutral"),
    ServerReadiness.STARTING_LOADING_WORLD: ("Loading World...", "warning"),
    ServerReadiness.READY_FOR_PLAYERS: ("Ready for Players", "success"),
    ServerReadiness.STOPPING: ("Stopping...", "warning"),
    ServerReadiness.FAILED: ("Failed", "danger"),
    ServerReadiness.UNKNOWN: ("Unknown", "neutral"),
}


class OverviewPage(BasePage):
    """Host+Play Session Hub summarizing server readiness, host RAM, join address, and health."""

    refresh_requested = Signal()
    control_requested = Signal(str)
    clear_alerts_requested = Signal()
    join_address_copied = Signal(str)
    backup_on_stop_toggled = Signal(bool)
    addons_requested = Signal()
    start_tunnel_requested = Signal()
    stop_tunnel_requested = Signal()
    diagnose_issue_requested = Signal()
    save_world_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(
            "Overview",
            "Host+Play Session Hub for server readiness, free RAM, join address, and host health.",
            parent,
        )

        self._join_address = "127.0.0.1:25565"
        self._join_mode = "Local-Only"
        self._server_port = "25565"
        self._remote_access: RemoteAccessAssessment | None = None
        self._host_ram_warn_bytes = DEFAULT_HOST_PLAY_MIN_AVAILABLE_BYTES
        self._online_mode: bool | None = None
        self._whitelist_enabled: bool | None = None
        self._crossplay = CrossplayStatus()
        self._tunnel_status = TunnelStatus(state=TunnelState.NOT_INSTALLED)
        self._tunnel_allowed = True
        self._tunnel_block_reason = ""
        self._active_invite_dialog: InviteFriendsDialog | None = None
        self._advanced_mode = False
        self._privacy_mode = False
        self._last_readiness = ServerReadiness.UNKNOWN

        self.refresh_button = QPushButton("Refresh")
        self.refresh_button.setAccessibleName("Refresh dashboard")
        self.refresh_button.setAccessibleDescription(
            "Refresh server, player, backup, storage, and network diagnostics."
        )
        self.refresh_button.clicked.connect(self.refresh_requested.emit)
        self.header.add_action(self.refresh_button)

        self.server_badge = StatusBadge("Unknown", "neutral")
        self.server_card = Card("PLAY SESSION HUB", accessory=self.server_badge)

        top_row = QHBoxLayout()
        top_row.setSpacing(10)
        self.server_state_label = QLabel("Unknown")
        self.server_state_label.setObjectName("metric")
        top_row.addWidget(self.server_state_label)
        top_row.addStretch()

        self.hardware_preset_badge = StatusBadge(
            HARDWARE_PROFILE_LABELS["laptop_host_play"], "info"
        )
        self.hardware_preset_badge.setAccessibleName("Active hardware preset")
        self.hardware_preset_badge.setAccessibleDescription(
            "Currently selected Host+Play hardware profile preset."
        )
        top_row.addWidget(self.hardware_preset_badge)

        self.host_ram_badge = StatusBadge("RAM Checking", "neutral")
        self.host_ram_badge.setAccessibleName("Host RAM headroom status")
        self.host_ram_badge.setAccessibleDescription(
            "Indicates whether free host RAM provides sufficient headroom for hosting and playing."
        )
        top_row.addWidget(self.host_ram_badge)
        self.server_card.body_layout.addLayout(top_row)

        join_row = QHBoxLayout()
        join_row.setSpacing(10)
        join_title = QLabel("Join Address:")
        join_title.setObjectName("muted")
        self.join_address_label = QLabel(self._join_address)
        self.join_address_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self.join_mode_badge = StatusBadge("Local-Only", "neutral")
        self.join_mode_badge.setAccessibleName("Join address visibility mode")
        self.join_mode_badge.setAccessibleDescription(
            "Indicates whether the join address is local-only or exposed privately via Tailscale Serve."
        )
        self.copy_join_button = QPushButton("Copy Join Address")
        self.copy_join_button.setAccessibleName("Copy join address")
        self.copy_join_button.setAccessibleDescription(
            "Copy the verified Tailscale join address when configured, or 127.0.0.1 loopback address otherwise."
        )
        self.copy_join_button.clicked.connect(self._copy_join_address)

        self.invite_friends_button = QPushButton("Invite Friends")
        self.invite_friends_button.setAccessibleName("Invite friends guide")
        self.invite_friends_button.setAccessibleDescription(
            "Open cross-platform friend invite steps, safety warnings, and crossplay notes."
        )
        self.invite_friends_button.clicked.connect(self.open_invite_dialog)

        self.addons_button = QPushButton("Boosters && Add-ons")
        self.addons_button.setAccessibleName("Open curated add-ons")
        self.addons_button.setAccessibleDescription(
            "Open curated Modrinth essentials for performance, crossplay, and offline safety."
        )
        self.addons_button.clicked.connect(self.addons_requested.emit)

        self.crossplay_badge = StatusBadge("Crossplay", "info")
        self.crossplay_badge.setAccessibleName("GeyserMC crossplay status")
        self.crossplay_badge.setAccessibleDescription(
            "Indicates whether GeyserMC crossplay JAR was detected in mods or plugins."
        )
        self.crossplay_badge.hide()

        self.tunnel_active_badge = StatusBadge("Tunnel Active", "success")
        self.tunnel_active_badge.setAccessibleName("Built-in playit tunnel status")
        self.tunnel_active_badge.setAccessibleDescription(
            "Indicates when a playit.gg tunnel is connected for friends."
        )
        self.tunnel_active_badge.hide()

        join_row.addWidget(join_title)
        join_row.addWidget(self.join_address_label)
        join_row.addWidget(self.join_mode_badge)
        join_row.addWidget(self.tunnel_active_badge)
        join_row.addWidget(self.crossplay_badge)
        join_row.addStretch()
        join_row.addWidget(self.copy_join_button)
        join_row.addWidget(self.addons_button)
        join_row.addWidget(self.invite_friends_button)
        self.server_card.body_layout.addLayout(join_row)

        auto_row = QHBoxLayout()
        auto_row.setSpacing(10)
        self.keep_awake_badge = StatusBadge("Keep-Awake: Idle", "neutral")
        self.keep_awake_badge.setAccessibleName("Host keep-awake status")
        self.keep_awake_badge.setAccessibleDescription(
            "Shows whether systemd-inhibit is blocking sleep during the active session."
        )
        self.auto_stop_badge = StatusBadge("Auto-Stop: Off", "neutral")
        self.auto_stop_badge.setAccessibleName("Auto-stop on empty countdown")
        self.auto_stop_badge.setAccessibleDescription(
            "Shows remaining countdown before stopping an SLP-verified empty server."
        )
        self.auto_wake_badge = StatusBadge("Auto-Wake: Off", "neutral")
        self.auto_wake_badge.setAccessibleName("Auto-Wake listener status")
        self.auto_wake_badge.setAccessibleDescription(
            "Shows whether the lightweight localhost auto-wake proxy is ready while the server is stopped."
        )
        self.backup_on_stop_check = QCheckBox("Backup on Stop")
        self.backup_on_stop_check.setAccessibleName("Backup on stop toggle")
        self.backup_on_stop_check.setAccessibleDescription(
            "Automatically trigger minecraft-backup.service once after the server stops and port 25565 is free."
        )
        self.backup_on_stop_check.toggled.connect(self.backup_on_stop_toggled.emit)

        auto_row.addWidget(self.keep_awake_badge)
        auto_row.addWidget(self.auto_stop_badge)
        auto_row.addWidget(self.auto_wake_badge)
        auto_row.addWidget(self.backup_on_stop_check)
        auto_row.addStretch()
        self.server_card.body_layout.addLayout(auto_row)

        self.server_kv = KeyValueGrid()
        self.server_kv.add_row("unit", "Systemd Unit", "minecraft-server.service")
        self.server_kv.add_row("pid", "Process ID")
        self.server_kv.add_row("started", "Started")
        self.server_kv.add_row("endpoint", "Local Bind", "127.0.0.1:25565 (max 5 players)")
        self.server_kv.add_row("auth", "Player Auth (online-mode)", "Checking...")
        self.server_kv.add_row("load", "Load & Overload Status", "Checking...")
        self.server_card.body_layout.addWidget(self.server_kv)

        health_strip = QGridLayout()
        health_strip.setSpacing(10)
        self.uptime_tile = MetricTile("UPTIME", "—")
        self.memory_tile = MetricTile("MEMORY", "—")
        self.cpu_tile = MetricTile("CPU / THREADS", "—")
        self.players_tile = MetricTile("PLAYERS", "—")
        self.host_ram_tile = MetricTile("HOST FREE RAM", "—", "Checking /proc/meminfo")
        health_strip.addWidget(self.uptime_tile, 0, 0)
        health_strip.addWidget(self.memory_tile, 0, 1)
        health_strip.addWidget(self.cpu_tile, 0, 2)
        health_strip.addWidget(self.players_tile, 0, 3)
        health_strip.addWidget(self.host_ram_tile, 0, 4)
        self.server_card.body_layout.addLayout(health_strip)

        self.auth_banner = InfoBanner("", "warning")
        self.auth_banner.hide()
        self.server_card.body_layout.addWidget(self.auth_banner)

        self.operation_banner = InfoBanner("", "info")
        self.operation_banner.hide()
        self.server_card.body_layout.addWidget(self.operation_banner)

        controls = QHBoxLayout()
        controls.setSpacing(10)
        self.start_button = QPushButton("Start Session")
        self.start_button.setAccessibleName("Start Minecraft server")
        self.start_button.setAccessibleDescription(
            "Check host RAM headroom, prompt for confirmation, and start the managed Minecraft server service."
        )
        self.start_button.setProperty("variant", "primary")
        self.stop_button = QPushButton("Stop Session")
        self.stop_button.setAccessibleName("Stop Minecraft server")
        self.stop_button.setAccessibleDescription(
            "Prompt for confirmation and stop the managed Minecraft server service."
        )
        self.stop_button.setProperty("variant", "danger")
        self.restart_button = QPushButton("Restart")
        self.restart_button.setAccessibleName("Restart Minecraft server")
        self.restart_button.setAccessibleDescription(
            "Prompt for confirmation and restart the managed Minecraft server service."
        )

        self.save_world_button = QPushButton("Save World")
        self.save_world_button.setEnabled(False)
        self.save_world_button.setVisible(False)
        self.save_world_button.setAccessibleName("Save world now")
        self.save_world_button.setAccessibleDescription(
            "Send allowlisted save-all command to the running managed Minecraft server."
        )
        self.save_world_button.clicked.connect(self.save_world_requested.emit)

        self.diagnose_button = QPushButton("Diagnose Issue")
        self.diagnose_button.setVisible(False)
        self.diagnose_button.setAccessibleName("Diagnose server issue")
        self.diagnose_button.setAccessibleDescription(
            "Inspect logs/latest.log and the newest crash report read-only for common errors."
        )
        self.diagnose_button.clicked.connect(self.diagnose_issue_requested.emit)

        self.start_button.clicked.connect(lambda: self.control_requested.emit("start"))
        self.stop_button.clicked.connect(lambda: self.control_requested.emit("stop"))
        self.restart_button.clicked.connect(lambda: self.control_requested.emit("restart"))

        controls.addWidget(self.start_button)
        controls.addWidget(self.stop_button)
        controls.addWidget(self.restart_button)
        controls.addWidget(self.save_world_button)
        controls.addWidget(self.diagnose_button)
        controls.addStretch()
        self.server_card.body_layout.addLayout(controls)
        self.page_layout.addWidget(self.server_card)

        self._summary_grid = QGridLayout()
        grid = self._summary_grid
        grid.setSpacing(16)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)

        self.backup_badge = StatusBadge("Checking", "neutral")
        self.backup_card = Card("AUTOMATED BACKUPS", accessory=self.backup_badge)
        self.backup_kv = KeyValueGrid()
        self.backup_kv.add_row("timer", "Timer State", "Checking timer...")
        self.backup_kv.add_row("next", "Next Execution")
        self.backup_kv.add_row("last", "Last Service Run")
        self.backup_kv.add_row("inventory", "Snapshots")
        self.backup_card.body_layout.addWidget(self.backup_kv)
        self.backup_card.body_layout.addStretch()

        self.storage_badge = StatusBadge("Checking", "neutral")
        self.storage_card = Card("STORAGE", accessory=self.storage_badge)
        self.storage_kv = KeyValueGrid()
        self.storage_kv.add_row("filesystem", "Filesystem")
        self.storage_kv.add_row("capacity", "Used / Total")
        self.storage_kv.add_row("available", "Available")
        self.storage_kv.add_row("backups", "Backup Footprint")
        self.storage_card.body_layout.addWidget(self.storage_kv)
        self.storage_card.body_layout.addStretch()

        self.network_badge = StatusBadge("Checking", "neutral")
        self.network_card = Card("NETWORK & ACCESS", accessory=self.network_badge)
        self.network_kv = KeyValueGrid()
        self.network_kv.add_row("tailscale", "Tailscale")
        self.network_kv.add_row("ts_ip", "Tailnet Address")
        self.network_kv.add_row("listener", "Local Listener (25565)")
        self.network_kv.add_row("reachability", "Remote Tailscale Access")
        self.network_card.body_layout.addWidget(self.network_kv)
        self.network_card.body_layout.addStretch()

        self.app_card = Card("APPLICATION & ENVIRONMENT")
        self.app_kv = KeyValueGrid()
        self.app_kv.add_row("version", "Zephyr", f"v{__version__}")
        self.app_kv.add_row("minecraft", "Server Runtime", "Fabric 26.4 · Loader 0.20.1 · OpenJDK 25")
        self.app_kv.add_row(
            "platform",
            "Host Platform",
            f"Linux {platform.release()} · KDE / Qt {self._qt_version()}",
        )
        self.app_kv.add_row(
            "python",
            "Python Runtime",
            f"Python {sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
        )
        self.app_card.body_layout.addWidget(self.app_kv)
        self.app_card.body_layout.addStretch()

        grid.addWidget(self.backup_card, 0, 0)
        grid.addWidget(self.storage_card, 0, 1)
        grid.addWidget(self.network_card, 1, 0)
        grid.addWidget(self.app_card, 1, 1)
        self.page_layout.addLayout(grid)

        self.alerts_badge = StatusBadge("0 alerts", "neutral")
        self.alerts_card = Card("RECENT ALERTS", accessory=self.alerts_badge)
        self.alerts_table = QTableWidget()
        self.alerts_table.setAccessibleName("Recent server and host alerts")
        self.alerts_table.setAccessibleDescription(
            "Read-only table of recent sanitized server, backup, storage, network, and performance alerts."
        )
        configure_readonly_table(
            self.alerts_table,
            ["Time", "Severity", "Alert", "Summary"],
        )
        hdr = self.alerts_table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.alerts_table.setMaximumHeight(165)
        self.alerts_card.body_layout.addWidget(self.alerts_table)

        alert_actions = QHBoxLayout()
        self.clear_alerts_button = QPushButton("Clear Alerts")
        self.clear_alerts_button.setAccessibleName("Clear recent alert history")
        self.clear_alerts_button.setAccessibleDescription(
            "Clear recorded alerts from the in-app recent alerts list."
        )
        self.clear_alerts_button.clicked.connect(self.clear_alerts_requested.emit)
        alert_actions.addStretch()
        alert_actions.addWidget(self.clear_alerts_button)
        self.alerts_card.body_layout.addLayout(alert_actions)
        self.alerts_card.hide()
        self.page_layout.addWidget(self.alerts_card)

        self._footer_notice = QLabel(
            "Read-only monitoring is active. Refreshing the dashboard never edits "
            "server configuration, world files, or backup data."
        )
        self._footer_notice.setObjectName("muted")
        self._footer_notice.setWordWrap(True)
        self.page_layout.addWidget(self._footer_notice)
        self.page_layout.addStretch()

        self.set_advanced_mode(False)

    @staticmethod
    def _qt_version() -> str:
        from PySide6.QtCore import qVersion

        return qVersion()

    def set_advanced_mode(self, enabled: bool) -> None:
        adv = bool(enabled)
        self._advanced_mode = adv
        if hasattr(self, "addons_button"):
            self.addons_button.setText(
                "Modrinth Essentials" if adv else "Boosters && Add-ons"
            )
        self.app_card.setVisible(adv)
        self._footer_notice.setVisible(adv)
        for key in ("unit", "pid", "endpoint"):
            self.server_kv.set_row_visible(key, adv)
        self.storage_kv.set_row_visible("filesystem", adv)
        self.network_kv.set_row_visible("listener", adv)
        self.network_kv.set_row_visible("ts_ip", adv)

        # Avoid bottom-right empty hole in Simple Mode by spanning Network card across both columns.
        self._summary_grid.removeWidget(self.network_card)
        self._summary_grid.removeWidget(self.app_card)
        if adv:
            self._summary_grid.addWidget(self.network_card, 1, 0, 1, 1)
            self._summary_grid.addWidget(self.app_card, 1, 1, 1, 1)
        else:
            self._summary_grid.addWidget(self.network_card, 1, 0, 1, 2)

        # Plain gamer wording in Simple Mode; original technical labels in Advanced Mode.
        self.server_kv.set_label("auth", "Player Auth (online-mode)" if adv else "Login Check")
        self.server_kv.set_label("load", "Load & Overload Status" if adv else "Server Health")
        self.backup_kv.set_label("timer", "Timer State" if adv else "Auto Backup")
        self.backup_kv.set_label("next", "Next Execution" if adv else "Next Backup")
        self.backup_kv.set_label("last", "Last Service Run" if adv else "Last Backup")
        self.backup_kv.set_label("inventory", "Snapshots" if adv else "Saved Copies")
        self.network_kv.set_label(
            "reachability", "Remote Tailscale Access" if adv else "Friends Access"
        )
        if self._online_mode is False:
            self.auth_banner.setVisible(adv)
            self.server_kv.set_value(
                "auth",
                "Disabled (online-mode=false — no Mojang/Microsoft verification)"
                if adv
                else "Offline mode (use Friends-Only list)",
            )
        else:
            self.auth_banner.hide()
        self._sync_diagnose_button()

    def _sync_diagnose_button(self) -> None:
        if not hasattr(self, "diagnose_button"):
            return
        is_failed = self._last_readiness == ServerReadiness.FAILED
        self.diagnose_button.setVisible(is_failed or self._advanced_mode)
        self.diagnose_button.setProperty("variant", "danger" if is_failed else "")
        style = self.diagnose_button.style()
        if style is not None:
            style.unpolish(self.diagnose_button)
            style.polish(self.diagnose_button)

    def set_managed_quick_actions(self, *, is_managed: bool, running: bool) -> None:
        show = bool(is_managed and running)
        self.save_world_button.setVisible(show)
        self.save_world_button.setEnabled(show)

    def set_privacy_mode(self, enabled: bool) -> None:
        self._privacy_mode = bool(enabled)
        self._refresh_join_address()
        if self._privacy_mode:
            self.network_badge.set_state("Privacy Mode", "neutral")
            self.network_kv.set_value("tailscale", "Disabled (Privacy Mode)")
            self.network_kv.set_value("ts_ip", "Hidden (Privacy Mode)")
            self.network_kv.set_value("reachability", "Disabled (Privacy Mode)")

    def build_invite_dialog(self) -> InviteFriendsDialog:
        dialog = InviteFriendsDialog(
            join_address=self._join_address,
            join_mode=self._join_mode,
            online_mode=self._online_mode,
            whitelist_enabled=self._whitelist_enabled,
            crossplay=self._crossplay,
            tunnel_status=self._tunnel_status,
            tunnel_allowed=self._tunnel_allowed and not self._privacy_mode,
            tunnel_block_reason=(
                "Disabled while Strict Privacy Mode is active."
                if self._privacy_mode
                else self._tunnel_block_reason
            ),
            privacy_mode=self._privacy_mode,
            simple_mode=not self._advanced_mode,
            parent=self,
        )
        dialog.address_copied.connect(self.join_address_copied.emit)
        dialog.start_tunnel_requested.connect(self.start_tunnel_requested.emit)
        dialog.stop_tunnel_requested.connect(self.stop_tunnel_requested.emit)
        return dialog

    def open_invite_dialog(self) -> None:
        dialog = self.build_invite_dialog()
        self._active_invite_dialog = dialog
        try:
            dialog.exec()
        finally:
            self._active_invite_dialog = None

    def update_tunnel_status(
        self,
        status: TunnelStatus,
        *,
        allowed: bool = True,
        block_reason: str = "",
    ) -> None:
        self._tunnel_status = status
        self._tunnel_allowed = allowed
        self._tunnel_block_reason = block_reason
        self.tunnel_active_badge.setVisible(
            status.state == TunnelState.CONNECTED and bool(status.public_address)
        )
        self._refresh_join_address()
        if self._active_invite_dialog is not None:
            self._active_invite_dialog.update_tunnel_status(
                status, allowed=allowed, block_reason=block_reason
            )

    def update_crossplay(self, status: CrossplayStatus) -> None:
        self._crossplay = status
        if status.geyser_detected:
            self.crossplay_badge.set_state(
                f"Java TCP {status.java_port} + Bedrock UDP {status.bedrock_udp_port}",
                "info",
            )
            self.crossplay_badge.setToolTip(status.note)
            self.crossplay_badge.show()
        else:
            self.crossplay_badge.hide()

    def update_keep_awake(self, status: KeepAwakeStatus) -> None:
        labels = {
            KeepAwakeState.ACTIVE: ("Keep-Awake: Active", "success"),
            KeepAwakeState.INACTIVE: ("Keep-Awake: Idle", "neutral"),
            KeepAwakeState.UNAVAILABLE: ("Keep-Awake: Unavailable", "warning"),
            KeepAwakeState.ERROR: ("Keep-Awake: Error", "danger"),
        }
        text, tone = labels.get(status.state, ("Keep-Awake: Idle", "neutral"))
        self.keep_awake_badge.set_state(text, tone)
        if status.detail:
            self.keep_awake_badge.setToolTip(status.detail)

    def update_empty_countdown(self, countdown: EmptyServerCountdown) -> None:
        if countdown.threshold_minutes == 0:
            self.auto_stop_badge.set_state("Auto-Stop: Off", "neutral")
        elif countdown.active and countdown.remaining_seconds is not None:
            mins, secs = divmod(max(0, countdown.remaining_seconds), 60)
            tone = "warning" if mins < 5 else "info"
            self.auto_stop_badge.set_state(f"Auto-Stop: {mins}m {secs:02d}s", tone)
        else:
            self.auto_stop_badge.set_state(
                f"Auto-Stop: {countdown.threshold_minutes}m ({countdown.reason or 'Waiting'})",
                "neutral",
            )

    def set_auto_wake_status(self, status: AutoWakeStatus) -> None:
        if status.listening:
            self.auto_wake_badge.set_state("Auto-Wake: Ready", "success")
        elif status.enabled:
            self.auto_wake_badge.set_state("Auto-Wake: Standby", "neutral")
        else:
            self.auto_wake_badge.set_state("Auto-Wake: Off", "neutral")
        if status.detail:
            self.auto_wake_badge.setToolTip(status.detail)

    def set_backup_on_stop_checked(self, enabled: bool) -> None:
        self.backup_on_stop_check.blockSignals(True)
        try:
            self.backup_on_stop_check.setChecked(bool(enabled))
        finally:
            self.backup_on_stop_check.blockSignals(False)

    def _copy_join_address(self) -> None:
        clipboard = QApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(self._join_address)
        self.join_address_copied.emit(self._join_address)

    def _refresh_join_address(self) -> None:
        if self._privacy_mode:
            self._join_address = f"127.0.0.1:{self._server_port}"
            self._join_mode = "Local-Only"
            self.join_mode_badge.set_state("Privacy Mode", "neutral")
            self.join_address_label.setText(self._join_address)
            return
        if (
            self._tunnel_status.state == TunnelState.CONNECTED
            and self._tunnel_status.public_address
        ):
            self._join_address = self._tunnel_status.public_address
            self._join_mode = "Public Tunnel (playit.gg)"
            self.join_mode_badge.set_state("Public Tunnel (playit.gg)", "success")
        elif (
            self._remote_access is not None
            and self._remote_access.state
            == RemoteAccessState.PRIVATE_TAILNET_CONFIGURED
            and self._remote_access.tailnet_endpoint
        ):
            self._join_address = self._remote_access.tailnet_endpoint
            self._join_mode = "Private Tailnet"
            self.join_mode_badge.set_state("Private Tailnet", "success")
        else:
            self._join_address = f"127.0.0.1:{self._server_port}"
            self._join_mode = "Local-Only"
            self.join_mode_badge.set_state("Local-Only", "neutral")
        self.join_address_label.setText(self._join_address)

    def set_hardware_profile(self, profile: str, host_ram_warn_gib: int = 4) -> None:
        label = HARDWARE_PROFILE_LABELS.get(
            profile, HARDWARE_PROFILE_LABELS["laptop_host_play"]
        )
        tone = "info" if profile == "laptop_host_play" else "neutral"
        self.hardware_preset_badge.set_state(label, tone)
        self._host_ram_warn_bytes = max(1, int(host_ram_warn_gib)) * 1024 ** 3

    def update_readiness(self, readiness: ServerReadiness) -> None:
        self._last_readiness = readiness
        label, tone = READINESS_DISPLAY.get(readiness, ("Unknown", "neutral"))
        self.server_state_label.setText(label)
        self.server_badge.set_state(label, tone)
        self._sync_diagnose_button()

    def update_host_memory(
        self,
        memory: HostMemoryStatus,
        headroom: HostPlayHeadroomStatus | None = None,
    ) -> None:
        resolved = headroom or evaluate_host_play_headroom(
            memory, min_available_bytes=self._host_ram_warn_bytes
        )
        if not memory.is_available:
            self.host_ram_tile.set_value("Unavailable", memory.error or "No /proc/meminfo")
            self.host_ram_badge.set_state("RAM Unknown", "neutral")
            return

        avail_gib = memory.available_gib or 0.0
        total_gib = memory.total_gib or 0.0
        self.host_ram_tile.set_value(f"{avail_gib:.2f} / {total_gib:.2f} GiB")

        if resolved.sufficient is False:
            self.host_ram_badge.set_state(
                f"Low RAM ({avail_gib:.1f} GiB free)", "danger"
            )
            self.host_ram_tile.set_value(
                f"{avail_gib:.2f} / {total_gib:.2f} GiB",
                "Close heavy apps before start",
            )
        elif (
            memory.available_bytes is not None
            and memory.available_bytes < resolved.min_available_bytes + 2 * 1024 ** 3
        ):
            self.host_ram_badge.set_state(
                f"Moderate RAM ({avail_gib:.1f} GiB free)", "warning"
            )
            self.host_ram_tile.set_value(
                f"{avail_gib:.2f} / {total_gib:.2f} GiB",
                "Near Host+Play threshold",
            )
        else:
            self.host_ram_badge.set_state(
                f"RAM OK ({avail_gib:.1f} GiB free)", "success"
            )
            self.host_ram_tile.set_value(
                f"{avail_gib:.2f} / {total_gib:.2f} GiB",
                "Good Host+Play headroom",
            )

    def update_server(self, status: ServerStatus) -> None:
        is_managed = status.unit_file_state == "managed_process"
        self.server_kv.set_label(
            "unit", "Server Runner" if is_managed else "Systemd Unit"
        )
        self.server_kv.set_value("unit", status.unit_name)
        self.server_kv.set_value("pid", status.display_pid)
        self.server_kv.set_label(
            "started", "Started" if status.is_active else "Last Started"
        )
        self.server_kv.set_value("started", status.display_started)
        if status.memory_current_bytes is not None:
            self.memory_tile.set_value(format_bytes(status.memory_current_bytes))
        elif status.active_state == "activating":
            self.memory_tile.set_value("Starting...", "")
            self.uptime_tile.set_value("Starting...", "")
            self.cpu_tile.set_value("Starting...", "")
        elif not status.is_active:
            self.memory_tile.set_value("Inactive", "")
            self.uptime_tile.set_value("Inactive", "")
            self.cpu_tile.set_value("Inactive", "")

    def update_server_health(self, health: ServerProcessHealth) -> None:
        if health.uptime_seconds is not None:
            self.uptime_tile.set_value(
                format_duration_seconds(health.uptime_seconds)
            )
        else:
            self.uptime_tile.set_value("Unavailable")

        if health.rss_bytes is not None:
            pct = (
                f"{health.mem_percent:.1f}% RSS"
                if health.mem_percent is not None
                else "RSS"
            )
            self.memory_tile.set_value(format_bytes(health.rss_bytes), pct)

        if health.cpu_percent is not None:
            threads = (
                f"{health.threads} threads"
                if health.threads is not None
                else ""
            )
            self.cpu_tile.set_value(f"{health.cpu_percent:.1f}%", threads)
        else:
            self.cpu_tile.set_value("Unavailable", "")

        if health.slp_available and health.players_online is not None:
            max_p = health.players_max if health.players_max is not None else "?"
            self.players_tile.set_value(
                f"{health.players_online} / {max_p}",
                health.slp_version or "Verified SLP",
            )
        elif health.slp_available is False:
            self.players_tile.set_value("Unavailable", health.slp_note or "Offline")
        else:
            self.players_tile.set_value("Unavailable", health.slp_note or "")

    def update_players(self, inv: PlayerInventory) -> None:
        if inv.data_state == PlayerDataState.CACHED_OFFLINE:
            self.players_tile.set_value(
                "0 (Offline)",
                f"{len(inv.whitelist)} whitelisted · {len(inv.usercache)} cached",
            )
            return

        if inv.online_count is not None:
            max_p = inv.max_players if inv.max_players is not None else "?"
            sub = inv.state_label
            if inv.identity_warnings:
                sub = f"{inv.state_label} · {len(inv.identity_warnings)} notice(s)"
            self.players_tile.set_value(f"{inv.online_count} / {max_p}", sub)
            return

        self.players_tile.set_value("Unavailable", inv.state_label)

    def update_performance(self, snapshot: PerformanceSnapshot) -> None:
        latest = snapshot.latest_sample
        if latest is not None and latest.active_state == "active":
            if latest.instant_cpu_percent is not None:
                threads = (
                    f"{latest.threads} threads"
                    if latest.threads is not None
                    else ""
                )
                cum = (
                    f" · Cum: {format_duration_seconds(latest.cumulative_cpu_seconds)}"
                    if latest.cumulative_cpu_seconds is not None
                    else ""
                )
                self.cpu_tile.set_value(
                    f"{latest.instant_cpu_percent:.1f}%",
                    f"{threads}{cum}".strip(" ·"),
                )
            if latest.effective_memory_bytes is not None:
                peak = format_bytes(latest.cgroup_memory_peak_bytes)
                self.memory_tile.set_value(
                    format_bytes(latest.effective_memory_bytes),
                    f"Peak: {peak}" if peak != "—" else latest.memory_source,
                )

        if snapshot.overall_severity == OverloadSeverity.CRITICAL:
            self.server_kv.set_value("load", f"CRITICAL — {snapshot.overall_summary}")
        elif snapshot.overall_severity == OverloadSeverity.ELEVATED:
            self.server_kv.set_value("load", f"ELEVATED — {snapshot.overall_summary}")
        elif snapshot.overall_severity == OverloadSeverity.RECOVERED:
            self.server_kv.set_value("load", f"RECOVERED — {snapshot.overall_summary}")
        elif snapshot.overall_severity == OverloadSeverity.NORMAL:
            restarts = (
                f" · {latest.n_restarts} restart(s)"
                if (latest and latest.n_restarts is not None)
                else ""
            )
            self.server_kv.set_value(
                "load", f"{snapshot.overall_summary}{restarts}"
            )
        else:
            self.server_kv.set_value("load", snapshot.overall_summary)

    def update_server_config(self, config: ServerConfigInfo) -> None:
        self._online_mode = config.online_mode if config.exists else None
        self._whitelist_enabled = config.whitelist if config.exists else None
        if not config.exists:
            self.server_kv.set_value("auth", "Unavailable (server.properties not found)")
            self.auth_banner.hide()
            return

        ip = config.server_ip or "0.0.0.0"
        self._server_port = config.server_port or "25565"
        self._refresh_join_address()
        max_p = f"max {config.max_players} players" if config.max_players else "default limits"
        self.server_kv.set_value("endpoint", f"{ip}:{self._server_port} ({max_p})")

        if config.online_mode is False:
            self.server_kv.set_value(
                "auth",
                "Disabled (online-mode=false — no Mojang/Microsoft verification)"
                if self._advanced_mode
                else "Offline mode (use Friends-Only list)",
            )
            self.auth_banner.set_message(OFFLINE_MODE_WARNING, "warning")
            self.auth_banner.setVisible(self._advanced_mode)
        elif config.online_mode is True:
            self.server_kv.set_value(
                "auth",
                "Enabled (online-mode=true)" if self._advanced_mode else "Online (Mojang verified)",
            )
            self.auth_banner.hide()
        else:
            self.server_kv.set_value("auth", "Unknown")
            self.auth_banner.hide()

    def set_controls_enabled(self, can_start: bool, can_stop: bool) -> None:
        self.start_button.setEnabled(can_start)
        self.stop_button.setEnabled(can_stop)
        self.restart_button.setEnabled(can_stop)

    def set_operation_feedback(self, message: str, tone: str = "info") -> None:
        if not message:
            self.operation_banner.hide()
            return
        self.operation_banner.set_message(message, tone)
        self.operation_banner.show()

    def set_backup_mode(self, *, standalone: bool, compression: str = "reflink") -> None:
        self._standalone_backup_mode = bool(standalone)
        if self._standalone_backup_mode:
            self.backup_badge.set_state("Standalone", "info")
            self.backup_kv.set_value("timer", "Built-in (no systemd timer)")
            self.backup_kv.set_value("next", "Manual or on-stop")
            label = (
                "Built-in .tar.gz archives"
                if compression == "tar_gz"
                else "Built-in reflink backups"
            )
            self.backup_kv.set_value("last", label)

    def update_backup_timer(self, timer: BackupTimerStatus) -> None:
        if getattr(self, "_standalone_backup_mode", False) and timer.active_state == "unknown":
            return
        self.backup_badge.set_state(
            timer.active_state.upper(),
            systemd_tone(timer.active_state),
        )
        self.backup_kv.set_value(
            "timer", f"{timer.active_state.upper()} · {timer.sub_state}"
        )
        self.backup_kv.set_value("next", timer.next_elapse or "—")

    def update_backup_service(self, service: BackupServiceStatus) -> None:
        if getattr(self, "_standalone_backup_mode", False) and service.active_state == "unknown":
            return
        suffix = f" ({service.result})" if service.result else ""
        self.backup_kv.set_value("last", f"{service.last_execution}{suffix}")

    def update_backup_inventory(self, inventory: BackupInventory) -> None:
        if not inventory.root_exists:
            self.backup_kv.set_value("inventory", "Directory unavailable")
            return
        total = format_bytes(inventory.total_size_bytes)
        self.backup_kv.set_value(
            "inventory", f"{len(inventory.entries)} entries · {total}"
        )

    def update_storage(self, storage: StorageStatus) -> None:
        if storage.error and storage.total_bytes is None:
            self.storage_badge.set_state("Unavailable", "warning")
            self.storage_kv.set_value("filesystem", "Unavailable")
            return

        pct_text = (
            f"{storage.usage_percent:.1f}%"
            if storage.usage_percent is not None
            else "—"
        )
        tone = "success"
        if storage.usage_percent is not None:
            if storage.usage_percent >= 90:
                tone = "danger"
            elif storage.usage_percent >= 80:
                tone = "warning"
        self.storage_badge.set_state(f"{pct_text} used", tone)

        comp = (
            f" ({storage.compression})"
            if storage.compression and storage.compression != "unavailable"
            else ""
        )
        self.storage_kv.set_value(
            "filesystem", f"{storage.filesystem_type}{comp}"
        )
        self.storage_kv.set_value(
            "capacity",
            f"{format_bytes(storage.used_bytes)} / {format_bytes(storage.total_bytes)}",
        )
        self.storage_kv.set_value(
            "available", format_bytes(storage.available_bytes)
        )
        self.storage_kv.set_value(
            "backups", format_bytes(storage.backup_dir_bytes)
        )

    def update_network(
        self,
        net: NetworkStatus,
        assessment: RemoteAccessAssessment | None = None,
    ) -> None:
        resolved = assessment or assess_remote_access(net)
        self._remote_access = resolved
        self._refresh_join_address()

        short_badges = {
            RemoteAccessState.LOCAL_ONLY: "Local-Only",
            RemoteAccessState.PRIVATE_TAILNET_CONFIGURED: "Tailnet Ready",
            RemoteAccessState.REMOTE_UNAVAILABLE: "Remote Off",
            RemoteAccessState.PUBLIC_EXPOSURE_DETECTED: "Public Risk",
            RemoteAccessState.POTENTIAL_LAN_EXPOSURE: "LAN Risk",
            RemoteAccessState.UNKNOWN_INCOMPLETE: "Incomplete",
        }
        self.network_badge.set_state(
            short_badges.get(resolved.state, resolved.state_label),
            resolved.severity,
        )

        if net.privacy_mode or self._privacy_mode:
            self.network_badge.set_state("Privacy Mode", "neutral")
            self.network_kv.set_value("tailscale", "Disabled (Privacy Mode)")
            self.network_kv.set_value("ts_ip", "Hidden (Privacy Mode)")
            if net.server_listening is True:
                addrs = ", ".join(net.server_bind_addresses) or "listening"
                self.network_kv.set_value("listener", f"Listening ({addrs})")
            elif net.server_listening is False:
                self.network_kv.set_value("listener", "Not listening")
            else:
                self.network_kv.set_value("listener", "Unavailable")
            self.network_kv.set_value("reachability", "Disabled (Privacy Mode)")
            return

        if not net.tailscale_installed:
            self.network_kv.set_value(
                "tailscale",
                "Check failed" if net.tailscale_check_failed else "Not installed / unavailable",
            )
        elif net.tailscale_running:
            self.network_kv.set_value(
                "tailscale",
                f"Running · v{net.tailscale_version}",
            )
        else:
            self.network_kv.set_value(
                "tailscale",
                f"{net.backend_state} · v{net.tailscale_version}",
            )

        ip_text = ", ".join(net.tailscale_ips) if net.tailscale_ips else "—"
        self.network_kv.set_value("ts_ip", ip_text)

        if net.server_listening is True:
            addrs = ", ".join(net.server_bind_addresses) or "listening"
            self.network_kv.set_value("listener", f"Listening ({addrs})")
        elif net.server_listening is False:
            self.network_kv.set_value("listener", "Not listening")
        else:
            self.network_kv.set_value("listener", "Unavailable")

        if resolved.state == RemoteAccessState.PRIVATE_TAILNET_CONFIGURED:
            remote_summary = f"Serve active ({resolved.tailnet_endpoint})"
        elif resolved.state == RemoteAccessState.LOCAL_ONLY:
            remote_summary = "Local-only (Serve not configured)"
        else:
            remote_summary = resolved.headline or resolved.state_label
        self.network_kv.set_value("reachability", remote_summary)

    def update_alerts(self, alerts: tuple[AlertEvent, ...]) -> None:
        if not alerts:
            self.alerts_table.setRowCount(0)
            self.alerts_badge.set_state("0 alerts", "neutral")
            self.alerts_card.hide()
            return

        shown = alerts[:8]
        has_critical = any(a.severity == "critical" for a in shown)
        self.alerts_badge.set_state(
            f"{len(alerts)} alert(s)",
            "danger" if has_critical else "warning",
        )
        self.alerts_table.setRowCount(len(shown))
        for row, event in enumerate(shown):
            self.alerts_table.setItem(row, 0, QTableWidgetItem(event.timestamp))
            self.alerts_table.setItem(row, 1, QTableWidgetItem(event.severity.upper()))
            self.alerts_table.setItem(row, 2, QTableWidgetItem(event.title))
            self.alerts_table.setItem(row, 3, QTableWidgetItem(event.message))
        self.alerts_card.show()
