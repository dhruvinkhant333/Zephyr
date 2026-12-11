from PySide6.QtCore import Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton

from leoworld_control_center.core.server_config import (
    OFFLINE_MODE_WARNING,
    ServerConfigInfo,
)
from leoworld_control_center.models.server_status import ServerStatus
from leoworld_control_center.ui.components import (
    Card,
    InfoBanner,
    KeyValueGrid,
    StatusBadge,
)
from leoworld_control_center.ui.pages.base import BasePage
from leoworld_control_center.ui.pages.helpers import systemd_tone


class ServerPage(BasePage):
    """Detailed systemd unit view and guarded server lifecycle controls."""

    refresh_requested = Signal()
    control_requested = Signal(str)

    def __init__(self, parent=None):
        super().__init__(
            "Server",
            "Inspect systemd unit state and run guarded Start, Stop, or Restart operations.",
            parent,
        )

        self.refresh_button = QPushButton("Refresh")
        self.refresh_button.clicked.connect(self.refresh_requested.emit)
        self.header.add_action(self.refresh_button)

        self.state_badge = StatusBadge("Checking", "neutral")
        self.control_card = Card("SERVICE LIFECYCLE", accessory=self.state_badge)

        self.state_heading = QLabel("Checking service...")
        self.state_heading.setObjectName("metric")
        self.control_card.body_layout.addWidget(self.state_heading)

        self.operation_banner = InfoBanner(
            "Idle. All lifecycle controls require confirmation and verify systemd state.",
            "info",
        )
        self.control_card.body_layout.addWidget(self.operation_banner)

        buttons = QHBoxLayout()
        buttons.setSpacing(10)
        self.start_button = QPushButton("Start Server")
        self.start_button.setProperty("variant", "primary")
        self.stop_button = QPushButton("Graceful Stop")
        self.stop_button.setProperty("variant", "danger")
        self.restart_button = QPushButton("Restart Server")

        self.start_button.clicked.connect(lambda: self.control_requested.emit("start"))
        self.stop_button.clicked.connect(lambda: self.control_requested.emit("stop"))
        self.restart_button.clicked.connect(lambda: self.control_requested.emit("restart"))

        buttons.addWidget(self.start_button)
        buttons.addWidget(self.stop_button)
        buttons.addWidget(self.restart_button)
        buttons.addStretch()
        self.control_card.body_layout.addLayout(buttons)
        self.page_layout.addWidget(self.control_card)

        self.details_card = Card("SYSTEMD UNIT TELEMETRY")
        self.details_kv = KeyValueGrid()
        self.details_kv.add_row("unit", "Unit Name", "leoworld-26.4.service")
        self.details_kv.add_row("description", "Description")
        self.details_kv.add_row("load_state", "LoadState")
        self.details_kv.add_row("active_state", "ActiveState")
        self.details_kv.add_row("sub_state", "SubState")
        self.details_kv.add_row("unit_file", "UnitFileState")
        self.details_kv.add_row("pid", "MainPID")
        self.details_kv.add_row("started", "ActiveEnterTimestamp")
        self.details_kv.add_row("stopped", "InactiveEnterTimestamp")
        self.details_kv.add_row("exit", "Exit Status / Result")
        self.details_card.body_layout.addWidget(self.details_kv)
        self.page_layout.addWidget(self.details_card)

        self.safety_card = Card("MANAGED INFRASTRUCTURE & SAFETY")
        self.auth_banner = InfoBanner("", "warning")
        self.auth_banner.hide()
        self.safety_card.body_layout.addWidget(self.auth_banner)

        self.safety_kv = KeyValueGrid()
        self.safety_kv.add_row(
            "server_dir",
            "Server Directory",
            "/home/Leo/Minecraft-Servers/LeoWorld-26.4",
        )
        self.safety_kv.add_row(
            "versions",
            "Minecraft / Fabric",
            "Fabric 26.4 · Loader 0.20.1 · Fabric API 0.169.3+26.4 · OpenJDK 25",
        )
        self.safety_kv.add_row(
            "settings",
            "Configured Limits",
            "Bind 127.0.0.1:25565 · Max 5 players · View 8 · Simulation 6",
        )
        self.safety_kv.add_row(
            "auth_mode",
            "Player Authentication",
            "Checking server.properties...",
        )
        self.safety_kv.add_row(
            "guarantees",
            "Process Safety",
            "Managed exclusively via systemd --user; never kills Java directly or edits configs.",
        )
        self.safety_card.body_layout.addWidget(self.safety_kv)
        self.page_layout.addWidget(self.safety_card)
        self.page_layout.addStretch()

    def update_server(self, status: ServerStatus) -> None:
        self.state_heading.setText(
            f"{status.active_state.upper()}  ·  {status.sub_state}"
        )
        self.state_badge.set_state(
            f"{status.active_state} / {status.sub_state}",
            systemd_tone(status.active_state),
        )
        self.details_kv.set_value("unit", status.unit_name)
        self.details_kv.set_value("description", status.description or "—")
        self.details_kv.set_value("load_state", status.load_state)
        self.details_kv.set_value("active_state", status.active_state)
        self.details_kv.set_value("sub_state", status.sub_state)
        self.details_kv.set_value("unit_file", status.unit_file_state)
        self.details_kv.set_value("pid", status.display_pid)
        self.details_kv.set_value("started", status.display_started)
        self.details_kv.set_value("stopped", status.display_stopped)
        self.details_kv.set_value("exit", status.display_exit_status)

    def update_server_config(self, config: ServerConfigInfo) -> None:
        self.safety_kv.set_value("server_dir", config.server_dir)
        if not config.exists:
            self.safety_kv.set_value("auth_mode", "Unavailable (server.properties not found)")
            self.auth_banner.hide()
            return

        ip = config.server_ip or "0.0.0.0"
        limits = [f"Bind {ip}:{config.server_port}"]
        if config.max_players:
            limits.append(f"Max {config.max_players} players")
        if config.view_distance:
            limits.append(f"View {config.view_distance}")
        if config.simulation_distance:
            limits.append(f"Simulation {config.simulation_distance}")
        self.safety_kv.set_value("settings", " · ".join(limits))

        wl_text = (
            "whitelist enabled"
            if config.whitelist is True
            else ("whitelist disabled" if config.whitelist is False else "whitelist unknown")
        )
        if config.online_mode is False:
            self.safety_kv.set_value(
                "auth_mode",
                f"online-mode=false (Mojang/Microsoft auth disabled · {wl_text})",
            )
            self.auth_banner.set_message(OFFLINE_MODE_WARNING, "warning")
            self.auth_banner.show()
        elif config.online_mode is True:
            self.safety_kv.set_value(
                "auth_mode",
                f"online-mode=true (Mojang/Microsoft auth enabled · {wl_text})",
            )
            self.auth_banner.hide()
        else:
            self.safety_kv.set_value("auth_mode", f"Unknown ({wl_text})")
            self.auth_banner.hide()

    def set_controls_enabled(self, can_start: bool, can_stop: bool) -> None:
        self.start_button.setEnabled(can_start)
        self.stop_button.setEnabled(can_stop)
        self.restart_button.setEnabled(can_stop)

    def set_operation_feedback(self, message: str, tone: str = "info") -> None:
        self.operation_banner.set_message(
            message
            or "Idle. All lifecycle controls require confirmation and verify systemd state.",
            tone if message else "info",
        )
