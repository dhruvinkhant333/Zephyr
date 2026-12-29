from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QFrame,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from leoworld_control_center import __version__

NAV_ITEMS: tuple[tuple[str, str, str], ...] = (
    ("overview", "Overview", "Dashboard summary of server and host health"),
    ("server", "Server", "Systemd service details and guarded server controls"),
    ("performance", "Performance", "Resource telemetry, history trends, and overload alerts"),
    ("console", "Live Console", "Read-only systemd journal viewer"),
    ("players", "Players", "Player visibility, safe whitelist edits, operators, and UUID checks"),
    ("backups", "Backups", "Automated backup schedule and snapshot inventory"),
    ("restore", "Restore", "Read-only backup inspection and restore preview"),
    ("storage", "Storage", "Read-only filesystem, Btrfs, and backup usage"),
    ("network", "Network", "Read-only Tailscale and local port diagnostics"),
    ("settings", "Settings", "Application preferences, Host+Play presets, and diagnostics"),
)

SIMPLE_NAV_KEYS: frozenset[str] = frozenset({
    "overview",
    "players",
    "backups",
    "settings",
})


class SidebarNav(QFrame):
    """Accessible keyboard-navigable sidebar for switching application pages."""

    page_selected = Signal(str)
    advanced_mode_toggled = Signal(bool)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("sidebar")
        self.setFixedWidth(216)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 24, 16, 18)
        layout.setSpacing(4)

        brand = QLabel("LEOWORLD")
        brand.setObjectName("brand")
        layout.addWidget(brand)

        subtitle = QLabel("CONTROL CENTER")
        subtitle.setObjectName("brandSubtitle")
        layout.addWidget(subtitle)
        layout.addSpacing(24)

        self._button_group = QButtonGroup(self)
        self._button_group.setExclusive(True)
        self._buttons: dict[str, QPushButton] = {}
        self._advanced_mode = False

        for index, (key, label, description) in enumerate(NAV_ITEMS, start=1):
            btn = QPushButton(label)
            btn.setObjectName("navButton")
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            btn.setAccessibleName(label)
            btn.setAccessibleDescription(description)
            shortcut_hint = (
                f"Alt+{index}" if index <= 9 else ("Alt+0" if index == 10 else "")
            )
            btn.setToolTip(
                f"{description} ({shortcut_hint})" if shortcut_hint else description
            )
            btn.clicked.connect(lambda _checked=False, k=key: self._on_clicked(k))

            self._button_group.addButton(btn)
            self._buttons[key] = btn
            layout.addWidget(btn)

        layout.addStretch()

        self.advanced_mode_toggle = QCheckBox("Advanced Mode")
        self.advanced_mode_toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        self.advanced_mode_toggle.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.advanced_mode_toggle.setAccessibleName("Advanced Mode")
        self.advanced_mode_toggle.setAccessibleDescription(
            "Show diagnostic and power-user tabs (Server, Performance, Live Console, Restore, Storage, Network)."
        )
        self.advanced_mode_toggle.setToolTip(
            "Toggle diagnostic and power-user navigation tabs."
        )
        self.advanced_mode_toggle.toggled.connect(self.advanced_mode_toggled.emit)
        layout.addWidget(self.advanced_mode_toggle)
        layout.addSpacing(8)

        version_label = QLabel(f"LeoWorld CC  ·  v{__version__}")
        version_label.setObjectName("muted")
        layout.addWidget(version_label)

        self.mode_label = QLabel("Simple Mode · local-first")
        self.mode_label.setObjectName("brandSubtitle")
        layout.addWidget(self.mode_label)

        self.set_advanced_mode(False)
        self.set_current_page("overview")

    def _on_clicked(self, key: str) -> None:
        self.page_selected.emit(key)

    @property
    def is_advanced_mode(self) -> bool:
        return self._advanced_mode

    def set_advanced_mode(self, enabled: bool) -> None:
        self._advanced_mode = bool(enabled)
        self.advanced_mode_toggle.blockSignals(True)
        try:
            self.advanced_mode_toggle.setChecked(self._advanced_mode)
        finally:
            self.advanced_mode_toggle.blockSignals(False)

        for key, btn in self._buttons.items():
            btn.setVisible(self._advanced_mode or key in SIMPLE_NAV_KEYS)

        self.mode_label.setText(
            "Advanced Mode · local-first"
            if self._advanced_mode
            else "Simple Mode · local-first"
        )

    def set_current_page(self, key: str) -> None:
        button = self._buttons.get(key)
        if button is not None:
            button.setChecked(True)

    def button_for(self, key: str) -> QPushButton | None:
        return self._buttons.get(key)
