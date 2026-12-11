import platform
import sys

from PySide6.QtCore import Qt, Signal, qVersion
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QPushButton,
)

from leoworld_control_center import __version__
from leoworld_control_center.models.settings import (
    VALID_LOG_LIMITS,
    VALID_REFRESH_INTERVALS,
    VALID_THEMES,
    AppSettings,
)
from leoworld_control_center.ui.components import Card, InfoBanner, KeyValueGrid
from leoworld_control_center.ui.pages.base import BasePage
from leoworld_control_center.ui.styles.theme import THEMES


class SettingsPage(BasePage):
    """Local application preferences and runtime diagnostics."""

    settings_submitted = Signal(object)
    reset_requested = Signal()

    def __init__(self, config_path: str = "", parent=None):
        super().__init__(
            "Settings",
            "Configure interface preferences and inspect local application diagnostics.",
            parent,
        )

        self._updating_widgets = False

        self.status_banner = InfoBanner("", "success")
        self.status_banner.hide()
        self.page_layout.addWidget(self.status_banner)

        pref_card = Card("APPLICATION PREFERENCES")
        form = QFormLayout()
        form.setContentsMargins(0, 0, 0, 0)
        form.setSpacing(12)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)

        self.theme_combo = QComboBox()
        for key in VALID_THEMES:
            self.theme_combo.addItem(THEMES[key].label, key)
        self.theme_combo.currentIndexChanged.connect(self._emit_settings)

        self.refresh_combo = QComboBox()
        for seconds in VALID_REFRESH_INTERVALS:
            self.refresh_combo.addItem(f"Every {seconds} seconds", seconds)
        self.refresh_combo.currentIndexChanged.connect(self._emit_settings)

        self.log_limit_combo = QComboBox()
        for limit in VALID_LOG_LIMITS:
            self.log_limit_combo.addItem(f"{limit} lines", limit)
        self.log_limit_combo.currentIndexChanged.connect(self._emit_settings)

        self.auto_follow_check = QCheckBox(
            "Automatically start live follow when opening Live Console"
        )
        self.auto_follow_check.toggled.connect(self._emit_settings)

        self.wrap_lines_check = QCheckBox(
            "Wrap long log lines in Live Console"
        )
        self.wrap_lines_check.toggled.connect(self._emit_settings)

        form.addRow("Theme", self.theme_combo)
        form.addRow("Status Refresh Interval", self.refresh_combo)
        form.addRow("Log Buffer Limit", self.log_limit_combo)
        form.addRow("Live Console Behavior", self.auto_follow_check)
        form.addRow("", self.wrap_lines_check)
        pref_card.body_layout.addLayout(form)

        actions = QHBoxLayout()
        self.reset_button = QPushButton("Reset to Defaults")
        self.reset_button.clicked.connect(self.reset_requested.emit)
        actions.addWidget(self.reset_button)
        actions.addStretch()
        pref_card.body_layout.addLayout(actions)
        self.page_layout.addWidget(pref_card)

        diag_card = Card("APPLICATION & DIAGNOSTICS")
        self.diag_kv = KeyValueGrid()
        self.diag_kv.add_row("app", "Application", f"LeoWorld Control Center v{__version__}")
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
            "leoworld-26.4.service · leoworld-backup.timer · leoworld-backup.service",
        )
        self.diag_kv.add_row(
            "secrets",
            "Authentication Policy",
            "Never reads, stores, or logs server authentication secrets.",
        )
        diag_card.body_layout.addWidget(self.diag_kv)
        self.page_layout.addWidget(diag_card)
        self.page_layout.addStretch()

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
        finally:
            self._updating_widgets = False

    def show_saved_feedback(self, message: str, tone: str = "success") -> None:
        if not message:
            self.status_banner.hide()
            return
        self.status_banner.set_message(message, tone)
        self.status_banner.show()

    def _emit_settings(self) -> None:
        if self._updating_widgets:
            return
        settings = AppSettings(
            theme=str(self.theme_combo.currentData() or "obsidian"),
            refresh_interval_seconds=int(self.refresh_combo.currentData() or 5),
            log_history_lines=int(self.log_limit_combo.currentData() or 500),
            log_auto_follow=self.auto_follow_check.isChecked(),
            log_wrap_lines=self.wrap_lines_check.isChecked(),
        )
        self.settings_submitted.emit(settings)
