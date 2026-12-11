from PySide6.QtCore import Signal
from PySide6.QtWidgets import QGridLayout, QPushButton, QTableWidget, QTableWidgetItem

from leoworld_control_center.core.server_config import (
    OFFLINE_MODE_WARNING,
    ServerConfigInfo,
)
from leoworld_control_center.models.diagnostics import NetworkStatus
from leoworld_control_center.ui.components import (
    Card,
    InfoBanner,
    KeyValueGrid,
    StatusBadge,
)
from leoworld_control_center.ui.pages.base import BasePage
from leoworld_control_center.ui.pages.helpers import configure_readonly_table


class NetworkPage(BasePage):
    """Read-only Tailscale and local Minecraft listener diagnostics."""

    refresh_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(
            "Network",
            "Read-only Tailscale private network diagnostics and local server port check.",
            parent,
        )

        self.refresh_button = QPushButton("Refresh")
        self.refresh_button.clicked.connect(self.refresh_requested.emit)
        self.header.add_action(self.refresh_button)

        notice = InfoBanner(
            "Private-access posture: read-only inspection only. Tailscale ACLs, routes, firewall rules, "
            "Serve, Funnel, and authentication secrets are never modified or exposed.",
            "info",
        )
        self.page_layout.addWidget(notice)

        self.auth_banner = InfoBanner("", "warning")
        self.auth_banner.hide()
        self.page_layout.addWidget(self.auth_banner)

        top_grid = QGridLayout()
        top_grid.setSpacing(16)
        top_grid.setColumnStretch(0, 1)
        top_grid.setColumnStretch(1, 1)

        self.ts_badge = StatusBadge("Checking", "neutral")
        self.ts_card = Card("TAILSCALE STATUS", accessory=self.ts_badge)
        self.ts_kv = KeyValueGrid()
        self.ts_kv.add_row("installed", "Installed")
        self.ts_kv.add_row("version", "Version")
        self.ts_kv.add_row("state", "Backend State")
        self.ts_kv.add_row("online", "Control Plane Online")
        self.ts_kv.add_row("hostname", "Device Hostname")
        self.ts_kv.add_row("dns", "MagicDNS Name")
        self.ts_kv.add_row("ips", "Tailscale IPs")
        self.ts_kv.add_row("relay", "Home DERP Relay")
        self.ts_card.body_layout.addWidget(self.ts_kv)

        self.mc_badge = StatusBadge("Checking", "neutral")
        self.mc_card = Card("MINECRAFT LISTENER", accessory=self.mc_badge)
        self.mc_kv = KeyValueGrid()
        self.mc_kv.add_row("port", "Configured Port", "25565 (TCP)")
        self.mc_kv.add_row("listening", "Local Listener")
        self.mc_kv.add_row("bind", "Bind Addresses")
        self.mc_kv.add_row("remote", "Remote Tailscale Access")
        self.mc_kv.add_row("serve", "Tailscale Serve")
        self.mc_kv.add_row("firewall", "Firewalld Active Zones")
        self.mc_kv.add_row("exposure", "Public Exposure", "Disabled (no Funnel / no public listen)")
        self.mc_kv.add_row("note", "Diagnostic Notes")
        self.mc_card.body_layout.addWidget(self.mc_kv)
        self.mc_card.body_layout.addStretch()

        top_grid.addWidget(self.ts_card, 0, 0)
        top_grid.addWidget(self.mc_card, 0, 1)
        self.page_layout.addLayout(top_grid)

        self.peers_card = Card("TAILNET DEVICES (NON-SENSITIVE SUMMARY)")
        self.peers_table = QTableWidget()
        configure_readonly_table(
            self.peers_table,
            ["Hostname", "OS", "Tailscale IPs", "Status"],
        )
        self.peers_table.setMinimumHeight(200)
        self.peers_card.body_layout.addWidget(self.peers_table)
        self.page_layout.addWidget(self.peers_card, 1)

    def update_network(self, net: NetworkStatus) -> None:
        if not net.tailscale_installed:
            self.ts_badge.set_state("Not Installed", "warning")
        elif net.tailscale_running:
            self.ts_badge.set_state("Running", "success")
        else:
            self.ts_badge.set_state(net.backend_state or "Stopped", "warning")

        self.ts_kv.set_value("installed", "Yes" if net.tailscale_installed else "No")
        self.ts_kv.set_value("version", net.tailscale_version or "unavailable")
        self.ts_kv.set_value("state", net.backend_state or "unknown")
        if net.online is True:
            self.ts_kv.set_value("online", "Online")
        elif net.online is False:
            self.ts_kv.set_value("online", "Offline")
        else:
            self.ts_kv.set_value("online", "—")

        host_os = f" ({net.self_os})" if net.self_os else ""
        self.ts_kv.set_value(
            "hostname", f"{net.self_hostname}{host_os}" if net.self_hostname else "—"
        )
        self.ts_kv.set_value("dns", net.self_dns_name or "—")
        self.ts_kv.set_value(
            "ips", ", ".join(net.tailscale_ips) if net.tailscale_ips else "—"
        )
        self.ts_kv.set_value("relay", net.relay or "—")

        if net.server_listening is True:
            self.mc_badge.set_state("Listening", "success")
            self.mc_kv.set_value("listening", "Active on localhost")
            self.mc_kv.set_value(
                "bind",
                ", ".join(net.server_bind_addresses) or "127.0.0.1:25565",
            )
        elif net.server_listening is False:
            self.mc_badge.set_state("Not Listening", "neutral")
            self.mc_kv.set_value("listening", "No active socket on port 25565")
            self.mc_kv.set_value("bind", "—")
        else:
            self.mc_badge.set_state("Unavailable", "warning")
            self.mc_kv.set_value("listening", "Unable to inspect sockets")
            self.mc_kv.set_value("bind", "—")

        self.mc_kv.set_value(
            "remote",
            net.reachability_summary
            or (
                "Possibly reachable on tailnet"
                if net.remote_tailscale_reachable is True
                else (
                    "Not directly reachable remotely"
                    if net.remote_tailscale_reachable is False
                    else "Unavailable"
                )
            ),
        )
        self.mc_kv.set_value(
            "serve",
            net.tailscale_serve_summary or "Not configured",
        )
        fw_text = (
            net.firewall_zone_summary
            if net.firewall_zone_summary and net.firewall_zone_summary != "Unavailable"
            else net.firewall_state
        )
        self.mc_kv.set_value("firewall", fw_text or "Unavailable")
        self.mc_kv.set_value("note", net.error or "No issues reported")

        self.peers_table.setRowCount(len(net.peers))
        for row, peer in enumerate(net.peers):
            self.peers_table.setItem(row, 0, QTableWidgetItem(peer.hostname))
            self.peers_table.setItem(row, 1, QTableWidgetItem(peer.os_name))
            self.peers_table.setItem(
                row,
                2,
                QTableWidgetItem(", ".join(peer.tailscale_ips) or "—"),
            )
            self.peers_table.setItem(
                row,
                3,
                QTableWidgetItem("Online" if peer.online else "Offline"),
            )

    def update_server_config(self, config: ServerConfigInfo) -> None:
        if config.exists and config.online_mode is False:
            self.auth_banner.set_message(OFFLINE_MODE_WARNING, "warning")
            self.auth_banner.show()
        else:
            self.auth_banner.hide()
