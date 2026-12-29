"""Accessible cross-platform Invite Friends dialog for Host+Play sessions."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from leoworld_control_center.models.session import CrossplayStatus
from leoworld_control_center.ui.components.cards import Card, InfoBanner, StatusBadge


class InviteFriendsDialog(QDialog):
    """Non-technical guide for inviting Windows/Mac/Linux (and GeyserMC) friends."""

    address_copied = Signal(str)

    def __init__(
        self,
        *,
        join_address: str,
        join_mode: str,
        online_mode: bool | None = None,
        whitelist_enabled: bool | None = None,
        crossplay: CrossplayStatus | None = None,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.setWindowTitle("Invite Friends — LeoWorld Host+Play")
        self.setMinimumWidth(520)
        self._join_address = join_address

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(12)

        intro = QLabel(
            "Share this address with trusted friends on Windows, macOS, or Linux:"
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)

        addr_row = QHBoxLayout()
        self.address_label = QLabel(join_address)
        self.address_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        tone = "success" if join_mode == "Private Tailnet" else "neutral"
        self.mode_badge = StatusBadge(join_mode, tone)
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

        self.local_only_note = QLabel(
            "Works on this laptop only until Tailscale Serve or playit.gg is set up."
        )
        self.local_only_note.setObjectName("muted")
        self.local_only_note.setWordWrap(True)
        self.local_only_note.setVisible(join_mode == "Local-Only")
        layout.addWidget(self.local_only_note)

        # Prominent red safety warning if whitelist is off in offline mode
        self.safety_warning_banner = InfoBanner(
            "WHITELIST SAFETY WARNING: white-list=false while online-mode=false! "
            "Anyone who discovers a public tunnel address could join using any username. "
            "Enable whitelist and add friends first before sharing externally.",
            "danger",
        )
        if online_mode is False and whitelist_enabled is False:
            self.safety_warning_banner.show()
        else:
            self.safety_warning_banner.hide()
        layout.addWidget(self.safety_warning_banner)

        # Option 1: Private Tailscale
        ts_card = Card("1. PRIVATE (RECOMMENDED) — TAILSCALE MACHINE SHARE")
        ts_text = QLabel(
            "• Install Tailscale on Windows, macOS, or Linux and accept your Machine Share invite.\n"
            "• Open Minecraft Java Edition → Multiplayer → Direct Connection / Add Server.\n"
            "• Paste the address above. No router port forwarding is required."
        )
        ts_text.setWordWrap(True)
        ts_card.body_layout.addWidget(ts_text)
        layout.addWidget(ts_card)

        # Option 2: Zero-install alternative
        playit_card = Card("2. ZERO-INSTALL ALTERNATIVE (playit.gg)")
        playit_text = QLabel(
            "If friends cannot install Tailscale, a host-side playit.gg TCP tunnel lets them "
            "join with no extra software. Keep Minecraft bound to 127.0.0.1 and ALWAYS enable "
            "white-list=true + enforce-whitelist=true before sharing a tunnel address."
        )
        playit_text.setWordWrap(True)
        playit_card.body_layout.addWidget(playit_text)
        layout.addWidget(playit_card)

        # Optional GeyserMC Crossplay section
        self.crossplay_card = Card("CROSSPLAY DETECTED (GEYSERMC)")
        if crossplay and crossplay.geyser_detected:
            cp_text = QLabel(
                f"Java players connect via TCP {crossplay.java_port}. "
                f"Mobile Bedrock players connect via UDP {crossplay.bedrock_udp_port}.\n\n"
                "Note: tailscale serve --tcp forwards TCP only. Mobile Bedrock requires "
                "direct Tailscale IP access or a UDP-capable tunnel."
            )
            cp_text.setWordWrap(True)
            self.crossplay_card.body_layout.addWidget(cp_text)
            self.crossplay_card.show()
        else:
            self.crossplay_card.hide()
        layout.addWidget(self.crossplay_card)

        # Integrated GPU tip
        tip_card = Card("INTEGRATED GPU FRIEND TIP")
        tip_text = QLabel(
            "Keep view-distance=8 and simulation-distance=6 on the host laptop for smooth "
            "5–8 player sessions. Friends on integrated-GPU laptops get much smoother FPS "
            "with Fabric + Sodium + Lithium."
        )
        tip_text.setWordWrap(True)
        tip_card.body_layout.addWidget(tip_text)
        layout.addWidget(tip_card)

        footer = QHBoxLayout()
        footer.addStretch()
        self.close_button = QPushButton("Close")
        self.close_button.setAccessibleName("Close invite friends dialog")
        self.close_button.setAccessibleDescription("Close the Invite Friends dialog.")
        self.close_button.clicked.connect(self.accept)
        footer.addWidget(self.close_button)
        layout.addLayout(footer)

    def _copy_address(self) -> None:
        clipboard = QApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(self._join_address)
        self.address_copied.emit(self._join_address)
