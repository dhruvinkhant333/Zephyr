"""Accessible cross-platform Invite Friends dialog for Host+Play sessions."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from zephyr.models.session import CrossplayStatus
from zephyr.models.tunnel import TunnelState, TunnelStatus
from zephyr.ui.components.cards import Card, InfoBanner, StatusBadge


def _wrapping_label(text: str, object_name: str = "") -> QLabel:
    lbl = QLabel(text)
    if object_name:
        lbl.setObjectName(object_name)
    lbl.setWordWrap(True)
    lbl.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
    return lbl


class InviteFriendsDialog(QDialog):
    """Short, friendly guide for inviting Windows/Mac/Linux (and GeyserMC) friends."""

    address_copied = Signal(str)
    start_tunnel_requested = Signal()
    stop_tunnel_requested = Signal()

    def __init__(
        self,
        *,
        join_address: str,
        join_mode: str,
        online_mode: bool | None = None,
        whitelist_enabled: bool | None = None,
        crossplay: CrossplayStatus | None = None,
        tunnel_status: TunnelStatus | None = None,
        tunnel_allowed: bool = True,
        tunnel_block_reason: str = "",
        privacy_mode: bool = False,
        simple_mode: bool = True,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.setWindowTitle("Invite Friends — Zephyr Host+Play")
        self.setMinimumWidth(520)
        self.resize(580, 620)
        self._join_address = join_address
        self._tunnel_status = tunnel_status or TunnelStatus(state=TunnelState.NOT_INSTALLED)
        self._tunnel_allowed = tunnel_allowed
        self._tunnel_block_reason = tunnel_block_reason
        self._privacy_mode = bool(privacy_mode)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 16, 16, 14)
        outer.setSpacing(10)

        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)

        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(2, 2, 2, 2)
        layout.setSpacing(12)

        intro = _wrapping_label(
            "Share this address with trusted friends on Windows, macOS, or Linux:"
        )
        layout.addWidget(intro)

        is_tunnel = join_mode == "Public Tunnel (playit.gg)"
        is_private = join_mode in {"Private Tailnet", "Ready for Friends"}
        if is_tunnel:
            badge_text = "Public Tunnel (playit.gg)"
        elif simple_mode:
            badge_text = "Ready for Friends" if is_private else "This PC Only"
        else:
            badge_text = "Private Tailnet" if is_private else "Local-Only"

        addr_row = QHBoxLayout()
        addr_row.setSpacing(8)
        self.address_label = QLabel(join_address)
        self.address_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        tone = "success" if (is_private or is_tunnel) else "neutral"
        self.mode_badge = StatusBadge(badge_text, tone)
        self.copy_button = QPushButton("Copy Address")
        self.copy_button.setProperty("variant", "primary")
        self.copy_button.setAccessibleName("Copy friend join address")
        self.copy_button.setAccessibleDescription(
            "Copy the current join address to the clipboard."
        )
        self.copy_button.clicked.connect(self._copy_address)

        addr_row.addWidget(self.address_label, 1)
        addr_row.addWidget(self.mode_badge)
        addr_row.addWidget(self.copy_button)
        layout.addLayout(addr_row)

        note_text = (
            "Works only on this PC right now. Set up Tailscale or playit.gg below to let friends join."
            if simple_mode
            else "Works on this laptop only (127.0.0.1) until Tailscale Serve or playit.gg is set up."
        )
        self.local_only_note = _wrapping_label(note_text, "muted")
        self.local_only_note.setVisible(not (is_private or is_tunnel))
        layout.addWidget(self.local_only_note)

        self.privacy_mode_banner = InfoBanner(
            "Strict Privacy Mode is active — external sharing (Tailscale checks and playit.gg tunnels) "
            "is disabled until you turn Privacy Mode off in Settings.",
            "info",
        )
        self.privacy_mode_banner.setVisible(self._privacy_mode)
        layout.addWidget(self.privacy_mode_banner)

        # Plain safety warning when whitelist is off in offline mode
        warning_text = (
            "Friends-Only Lock is OFF — anyone with your link could join. "
            "Turn on Friends-Only Mode in Settings first."
            if simple_mode
            else (
                "WHITELIST SAFETY WARNING: white-list=false while online-mode=false! "
                "Anyone who discovers a public tunnel address could join using any username. "
                "Enable whitelist and add friends first before sharing externally."
            )
        )
        self.safety_warning_banner = InfoBanner(warning_text, "danger")
        self.safety_warning_banner.label.setSizePolicy(
            QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum
        )
        if online_mode is False and whitelist_enabled is False:
            self.safety_warning_banner.show()
        else:
            self.safety_warning_banner.hide()
        layout.addWidget(self.safety_warning_banner)

        # Option 1: Private Tailscale
        ts_title = (
            "OPTION 1: PRIVATE (BEST FOR REGULAR FRIENDS)"
            if simple_mode
            else "1. PRIVATE (RECOMMENDED) — TAILSCALE MACHINE SHARE"
        )
        ts_body = (
            "Friends install Tailscale (Windows/Mac/Linux), accept your PC share, "
            "and paste the address above in Minecraft Multiplayer."
            if simple_mode
            else (
                "• Install Tailscale on Windows, macOS, or Linux and accept your Machine Share invite.\n"
                "• Open Minecraft Java Edition → Multiplayer → Direct Connection / Add Server.\n"
                "• Paste the address above. No router port forwarding is required."
            )
        )
        self.ts_card = Card(ts_title)
        self.ts_card.setSizePolicy(
            QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum
        )
        self.ts_card.body_layout.addWidget(_wrapping_label(ts_body))
        layout.addWidget(self.ts_card)

        # Option 2: Zero-install alternative
        playit_title = (
            "OPTION 2: NO-INSTALL LINK (playit.gg)"
            if simple_mode
            else "2. ZERO-INSTALL ALTERNATIVE (playit.gg)"
        )
        playit_body = (
            "Run playit.gg on your PC so friends can join with a link without installing "
            "anything. Turn on Friends-Only Mode first."
            if simple_mode
            else (
                "If friends cannot install Tailscale, a host-side playit.gg TCP tunnel lets them "
                "join with no extra software. Keep Minecraft bound to 127.0.0.1 and ALWAYS enable "
                "white-list=true + enforce-whitelist=true before sharing a tunnel address."
            )
        )
        self.playit_card = Card(playit_title)
        self.playit_card.setSizePolicy(
            QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum
        )
        self.playit_card.body_layout.addWidget(_wrapping_label(playit_body))

        tunnel_status_row = QHBoxLayout()
        tunnel_status_row.setSpacing(8)
        self.tunnel_badge = StatusBadge("Not Installed", "neutral")
        self.tunnel_status_label = _wrapping_label("", "muted")
        tunnel_status_row.addWidget(self.tunnel_badge)
        tunnel_status_row.addWidget(self.tunnel_status_label, 1)
        self.playit_card.body_layout.addLayout(tunnel_status_row)

        self.tunnel_address_row = QHBoxLayout()
        self.tunnel_address_row.setSpacing(8)
        self.tunnel_link_label = _wrapping_label("")
        self.tunnel_link_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self.copy_tunnel_button = QPushButton("Copy Tunnel Address")
        self.copy_tunnel_button.setAccessibleName("Copy playit tunnel or claim address")
        self.copy_tunnel_button.setAccessibleDescription(
            "Copy the active playit.gg public tunnel address or browser claim link."
        )
        self.copy_tunnel_button.clicked.connect(self._copy_tunnel_link)
        self.tunnel_address_row.addWidget(self.tunnel_link_label, 1)
        self.tunnel_address_row.addWidget(self.copy_tunnel_button)
        self.playit_card.body_layout.addLayout(self.tunnel_address_row)

        tunnel_btn_row = QHBoxLayout()
        tunnel_btn_row.setSpacing(8)
        self.start_tunnel_button = QPushButton("Start Tunnel")
        self.start_tunnel_button.setProperty("variant", "primary")
        self.start_tunnel_button.setAccessibleName("Start built-in playit tunnel")
        self.start_tunnel_button.setAccessibleDescription(
            "Start the local playitd --ipc stdio tunnel if safety checks pass."
        )
        self.start_tunnel_button.clicked.connect(self.start_tunnel_requested.emit)

        self.stop_tunnel_button = QPushButton("Stop Tunnel")
        self.stop_tunnel_button.setAccessibleName("Stop built-in playit tunnel")
        self.stop_tunnel_button.setAccessibleDescription(
            "Gracefully stop the running playitd tunnel process."
        )
        self.stop_tunnel_button.clicked.connect(self.stop_tunnel_requested.emit)

        tunnel_btn_row.addWidget(self.start_tunnel_button)
        tunnel_btn_row.addWidget(self.stop_tunnel_button)
        tunnel_btn_row.addStretch()
        self.playit_card.body_layout.addLayout(tunnel_btn_row)

        self.tunnel_gate_label = _wrapping_label("", "muted")
        self.playit_card.body_layout.addWidget(self.tunnel_gate_label)
        self.update_tunnel_status(
            self._tunnel_status,
            allowed=self._tunnel_allowed and not self._privacy_mode,
            block_reason=(
                "Disabled while Strict Privacy Mode is active."
                if self._privacy_mode
                else self._tunnel_block_reason
            ),
        )
        layout.addWidget(self.playit_card)

        # Optional GeyserMC Crossplay section
        self.crossplay_card = Card("CROSSPLAY DETECTED (GEYSERMC)")
        self.crossplay_card.setSizePolicy(
            QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum
        )
        if crossplay and crossplay.geyser_detected:
            cp_text = (
                f"Java: port {crossplay.java_port} · Mobile Bedrock: UDP {crossplay.bedrock_udp_port}. "
                "Note: Tailscale Serve only forwards Java (TCP); mobile Bedrock needs direct Tailscale IP or a UDP tunnel."
                if simple_mode
                else (
                    f"Java players connect via TCP {crossplay.java_port}. "
                    f"Mobile Bedrock players connect via UDP {crossplay.bedrock_udp_port}.\n\n"
                    "Note: tailscale serve --tcp forwards TCP only. Mobile Bedrock requires "
                    "direct Tailscale IP access or a UDP-capable tunnel."
                )
            )
            self.crossplay_card.body_layout.addWidget(_wrapping_label(cp_text))
            self.crossplay_card.show()
        else:
            self.crossplay_card.hide()
        layout.addWidget(self.crossplay_card)

        # Compact bottom tip
        tip_text = (
            "Older laptop tip: Use the Laptop (5–8 Players) preset here; "
            "friends get smoother FPS with Fabric + Sodium."
            if simple_mode
            else (
                "Keep view-distance=8 and simulation-distance=6 on the host laptop for smooth "
                "5–8 player sessions. Friends on integrated-GPU laptops get much smoother FPS "
                "with Fabric + Sodium + Lithium."
            )
        )
        self.tip_label = _wrapping_label(tip_text, "muted")
        layout.addWidget(self.tip_label)
        layout.addStretch(1)

        scroll.setWidget(content)
        outer.addWidget(scroll, 1)

        footer = QHBoxLayout()
        footer.addStretch()
        self.close_button = QPushButton("Close")
        self.close_button.setAccessibleName("Close invite friends dialog")
        self.close_button.setAccessibleDescription("Close the Invite Friends dialog.")
        self.close_button.clicked.connect(self.accept)
        footer.addWidget(self.close_button)
        outer.addLayout(footer)

    def update_tunnel_status(
        self,
        status: TunnelStatus,
        *,
        allowed: bool | None = None,
        block_reason: str | None = None,
    ) -> None:
        self._tunnel_status = status
        if allowed is not None:
            self._tunnel_allowed = allowed
        if block_reason is not None:
            self._tunnel_block_reason = block_reason

        label_tone = {
            TunnelState.NOT_INSTALLED: ("Not Installed", "neutral"),
            TunnelState.STOPPED: ("Stopped", "neutral"),
            TunnelState.STARTING: ("Starting...", "warning"),
            TunnelState.CLAIM_REQUIRED: ("Claim Required", "warning"),
            TunnelState.CONNECTED: ("Connected", "success"),
            TunnelState.STOPPING: ("Stopping...", "warning"),
            TunnelState.ERROR: ("Error", "danger"),
        }.get(status.state, ("Unknown", "neutral"))
        self.tunnel_badge.set_state(*label_tone)
        self.tunnel_status_label.setText(
            status.status_message or status.error or label_tone[0]
        )

        if status.state == TunnelState.CONNECTED and status.public_address:
            self.tunnel_link_label.setText(status.public_address)
            self.copy_tunnel_button.setText("Copy Tunnel Address")
            self.tunnel_link_label.show()
            self.copy_tunnel_button.show()
        elif status.state == TunnelState.CLAIM_REQUIRED and status.claim_url:
            self.tunnel_link_label.setText(status.claim_url)
            self.copy_tunnel_button.setText("Copy Claim URL")
            self.tunnel_link_label.show()
            self.copy_tunnel_button.show()
        else:
            self.tunnel_link_label.hide()
            self.copy_tunnel_button.hide()

        installed = status.state != TunnelState.NOT_INSTALLED
        running = status.is_running
        self.start_tunnel_button.setEnabled(installed and not running and self._tunnel_allowed)
        self.stop_tunnel_button.setEnabled(running and status.state != TunnelState.STOPPING)

        if not installed:
            self.tunnel_gate_label.setText(
                "Install playit.gg (playit / playitd) on this PC to enable built-in tunnels."
            )
            self.tunnel_gate_label.show()
        elif not self._tunnel_allowed and self._tunnel_block_reason:
            self.tunnel_gate_label.setText(self._tunnel_block_reason)
            self.tunnel_gate_label.show()
        else:
            self.tunnel_gate_label.hide()

    def _copy_tunnel_link(self) -> None:
        target = (
            self._tunnel_status.public_address
            if self._tunnel_status.state == TunnelState.CONNECTED
            else self._tunnel_status.claim_url
        )
        if not target:
            return
        clipboard = QApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(target)
        self.address_copied.emit(target)

    def _copy_address(self) -> None:
        clipboard = QApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(self._join_address)
        self.address_copied.emit(self._join_address)
