from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from zephyr import __version__
from zephyr.models.profile import ServerProfile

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
    ("guide", "User Guide", "Plain-language tips for starting, sharing, backing up, and troubleshooting"),
)

SIMPLE_NAV_KEYS: frozenset[str] = frozenset({
    "overview",
    "players",
    "backups",
    "settings",
    "guide",
})


class SidebarNav(QFrame):
    """Accessible keyboard-navigable sidebar for switching application pages."""

    page_selected = Signal(str)
    advanced_mode_toggled = Signal(bool)
    profile_selected = Signal(str)
    import_profile_requested = Signal()
    create_profile_requested = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("sidebar")
        self.setFixedWidth(216)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 24, 16, 18)
        layout.setSpacing(4)

        brand = QLabel("ZEPHYR")
        brand.setObjectName("brand")
        layout.addWidget(brand)

        subtitle = QLabel("HOST+PLAY HUB")
        subtitle.setObjectName("brandSubtitle")
        layout.addWidget(subtitle)
        layout.addSpacing(12)

        profile_row = QHBoxLayout()
        profile_row.setContentsMargins(0, 0, 0, 0)
        profile_row.setSpacing(6)
        self.profile_combo = QComboBox()
        self.profile_combo.setAccessibleName("Active server profile")
        self.profile_combo.setAccessibleDescription(
            "Switch the active Minecraft server profile monitored by Zephyr."
        )
        self.profile_combo.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.profile_combo.currentIndexChanged.connect(self._on_profile_changed)

        self.import_profile_button = QPushButton("+")
        self.import_profile_button.setFixedSize(34, 32)
        self.import_profile_button.setStyleSheet(
            "QPushButton { padding: 0px; font-weight: 700; font-size: 16px; }"
        )
        self.import_profile_button.setToolTip("Create a new server or import an existing folder")
        self.import_profile_button.setAccessibleName("Add or import server profile")
        self.import_profile_button.setAccessibleDescription(
            "Open a menu to create a new managed server or import an existing local server folder."
        )
        self.import_profile_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.import_profile_button.clicked.connect(self._show_profile_add_menu)

        profile_row.addWidget(self.profile_combo, 1)
        profile_row.addWidget(self.import_profile_button)
        layout.addLayout(profile_row)
        layout.addSpacing(14)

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

        version_label = QLabel(f"Zephyr  ·  v{__version__}")
        version_label.setObjectName("muted")
        layout.addWidget(version_label)

        self.mode_label = QLabel("Simple Mode · local-first")
        self.mode_label.setObjectName("brandSubtitle")
        layout.addWidget(self.mode_label)

        self.set_advanced_mode(False)
        self.set_current_page("overview")

    def _show_profile_add_menu(self) -> None:
        menu = QMenu(self)
        try:
            create_act = menu.addAction("Create New Server...")
            create_act.triggered.connect(self.create_profile_requested.emit)
            import_act = menu.addAction("Import Existing Server...")
            import_act.triggered.connect(self.import_profile_requested.emit)
            menu.exec(self.import_profile_button.mapToGlobal(self.import_profile_button.rect().bottomLeft()))
        finally:
            menu.deleteLater()

    def _on_clicked(self, key: str) -> None:
        self.page_selected.emit(key)

    def _on_profile_changed(self) -> None:
        pid = self.profile_combo.currentData()
        if isinstance(pid, str) and pid:
            self.profile_selected.emit(pid)

    def set_profiles(
        self,
        profiles: tuple[ServerProfile, ...],
        active_profile_id: str,
    ) -> None:
        self.profile_combo.blockSignals(True)
        try:
            self.profile_combo.clear()
            selected_idx = 0
            for idx, profile in enumerate(profiles):
                self.profile_combo.addItem(profile.name, profile.profile_id)
                if profile.profile_id == active_profile_id:
                    selected_idx = idx
            if self.profile_combo.count() > 0:
                self.profile_combo.setCurrentIndex(selected_idx)
        finally:
            self.profile_combo.blockSignals(False)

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

    def set_console_mode(self, managed: bool) -> None:
        """Update Live Console navigation tooltip/description for the active runner mode."""
        btn = self._buttons.get("console")
        if btn is None:
            return
        desc = (
            "Managed process output viewer"
            if managed
            else "Read-only systemd journal viewer"
        )
        btn.setAccessibleDescription(desc)
        btn.setToolTip(f"{desc} (Alt+4)")

    def button_for(self, key: str) -> QPushButton | None:
        return self._buttons.get(key)
