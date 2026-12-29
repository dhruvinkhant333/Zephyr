"""Curated Modrinth 1-click essentials dialog (Boosters & Add-ons / Modrinth Essentials)."""

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from leoworld_control_center.core.modrinth_addons import (
    ModrinthAddonService,
    remove_addon_jar_safe,
)
from leoworld_control_center.models.provisioning import InstalledAddonStatus
from leoworld_control_center.ui.components.cards import Card, InfoBanner, StatusBadge

_CATEGORY_LABELS: dict[str, str] = {
    "performance": "PERFORMANCE BOOSTERS",
    "crossplay": "MOBILE CROSSPLAY",
    "offline_safety": "OFFLINE SAFETY & SKINS",
}


class AddonsDialog(QDialog):
    """Curated allowlisted Modrinth add-on manager for the active server profile."""

    addons_changed = Signal()

    def __init__(
        self,
        service: ModrinthAddonService,
        server_dir: Path,
        *,
        mc_version: str = "",
        advanced_mode: bool = False,
        auto_query: bool = True,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self._service = service
        self._server_dir = Path(server_dir)
        self._mc_version = mc_version
        self._advanced_mode = advanced_mode
        self._loader = "unknown"
        self._items: list[InstalledAddonStatus] = []

        title = "Modrinth Essentials — Zephyr" if advanced_mode else "Boosters & Add-ons — Zephyr"
        self.setWindowTitle(title)
        self.resize(640, 560)
        self.setMinimumSize(520, 400)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 14)
        root.setSpacing(10)

        self.notice_banner = InfoBanner(
            "Curated essentials verified with SHA-512 from Modrinth. "
            "Restart your server after installing or removing add-ons.",
            "info",
        )
        root.addWidget(self.notice_banner)

        self.loader_label = QLabel("Checking server loader...")
        self.loader_label.setObjectName("muted")
        root.addWidget(self.loader_label)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.hide()
        root.addWidget(self.progress_bar)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self._list_host = QWidget()
        self._list_layout = QVBoxLayout(self._list_host)
        self._list_layout.setContentsMargins(0, 0, 0, 0)
        self._list_layout.setSpacing(10)
        scroll.setWidget(self._list_host)
        root.addWidget(scroll, 1)

        footer = QHBoxLayout()
        self.refresh_button = QPushButton("Refresh")
        self.refresh_button.setAccessibleName("Refresh curated add-ons")
        self.refresh_button.setAccessibleDescription("Re-check installed JARs and Modrinth compatibility.")
        self.refresh_button.clicked.connect(self.refresh)
        footer.addWidget(self.refresh_button)
        footer.addStretch()

        self.close_button = QPushButton("Close")
        self.close_button.setAccessibleName("Close add-ons dialog")
        self.close_button.setAccessibleDescription("Close the curated add-ons dialog.")
        self.close_button.clicked.connect(self.accept)
        footer.addWidget(self.close_button)
        root.addLayout(footer)

        self._service.addons_loaded.connect(self._on_addons_loaded)
        self._service.addons_failed.connect(self._on_addons_failed)
        self._service.install_progress.connect(self._on_install_progress)
        self._service.install_succeeded.connect(self._on_install_succeeded)
        self._service.install_failed.connect(self._on_install_failed)

        if auto_query:
            self.refresh()

    def refresh(self) -> None:
        self.loader_label.setText("Checking server loader and Modrinth compatibility...")
        self._service.query_async(self._server_dir, mc_version=self._mc_version)

    def set_addon_items(self, loader: str, items: list[InstalledAddonStatus]) -> None:
        self._loader = loader
        self._items = list(items)
        self.loader_label.setText(
            f"Detected loader: {loader.title()}"
            + (f" · MC {self._mc_version}" if self._mc_version else "")
        )

        while self._list_layout.count():
            child = self._list_layout.takeAt(0)
            w = child.widget()
            if w is not None:
                w.deleteLater()

        for category in ("performance", "crossplay", "offline_safety"):
            group_items = [item for item in items if item.spec.category == category]
            if not group_items:
                continue
            card = Card(_CATEGORY_LABELS[category])
            for item in group_items:
                row = QHBoxLayout()
                row.setSpacing(10)

                text_col = QVBoxLayout()
                text_col.setSpacing(2)
                name_lbl = QLabel(item.spec.display_name)
                name_lbl.setStyleSheet("font-weight: 600;")
                desc_lbl = QLabel(item.spec.description)
                desc_lbl.setWordWrap(True)
                desc_lbl.setObjectName("muted")
                note_lbl = QLabel(item.installed_filename or item.note)
                note_lbl.setWordWrap(True)
                note_lbl.setObjectName("muted")
                text_col.addWidget(name_lbl)
                text_col.addWidget(desc_lbl)
                text_col.addWidget(note_lbl)
                row.addLayout(text_col, 1)

                if item.is_installed:
                    badge = StatusBadge("Installed", "success")
                    action_btn = QPushButton("Remove")
                    action_btn.setAccessibleName(f"Remove {item.spec.display_name}")
                    action_btn.setAccessibleDescription(
                        f"Remove {item.installed_filename} from the server."
                    )
                    action_btn.clicked.connect(
                        lambda _c=False, it=item: self._on_remove_clicked(it)
                    )
                elif item.compatible and item.artifact is not None:
                    badge = StatusBadge("Available", "info")
                    action_btn = QPushButton("Install")
                    action_btn.setProperty("variant", "primary")
                    action_btn.setAccessibleName(f"Install {item.spec.display_name}")
                    action_btn.setAccessibleDescription(
                        f"Download and SHA-512 verify {item.spec.display_name} from Modrinth."
                    )
                    action_btn.clicked.connect(
                        lambda _c=False, it=item: self._on_install_clicked(it)
                    )
                else:
                    badge = StatusBadge("Incompatible", "warning")
                    action_btn = QPushButton("Unavailable")
                    action_btn.setEnabled(False)
                    action_btn.setAccessibleName(f"{item.spec.display_name} unavailable")
                    action_btn.setAccessibleDescription(item.note or "Not compatible with this server.")

                row.addWidget(badge, 0, Qt.AlignmentFlag.AlignTop)
                row.addWidget(action_btn, 0, Qt.AlignmentFlag.AlignTop)
                card.body_layout.addLayout(row)
            self._list_layout.addWidget(card)

        self._list_layout.addStretch(1)

    def _on_addons_loaded(self, loader: str, items: list[InstalledAddonStatus]) -> None:
        self.set_addon_items(loader, items)

    def _on_addons_failed(self, err: str) -> None:
        self.notice_banner.set_message(f"Unable to check Modrinth add-ons: {err}", "warning")

    def _on_install_clicked(self, item: InstalledAddonStatus) -> None:
        self.progress_bar.setValue(0)
        self.progress_bar.show()
        self.notice_banner.set_message(
            f"Downloading {item.spec.display_name} with SHA-512 verification...", "info"
        )
        self._service.install_async(self._server_dir, item, self._loader)

    def _on_install_progress(self, _slug: str, msg: str, pct: int) -> None:
        self.notice_banner.set_message(msg, "info")
        self.progress_bar.setValue(pct)

    def _on_install_succeeded(self, slug: str, _dest: str) -> None:
        self.progress_bar.hide()
        self.notice_banner.set_message(
            f"Installed {slug}! Restart your server for changes to take effect.", "success"
        )
        self.addons_changed.emit()
        self.refresh()

    def _on_install_failed(self, _slug: str, err: str) -> None:
        self.progress_bar.hide()
        self.notice_banner.set_message(f"Install failed: {err}", "danger")

    def _on_remove_clicked(self, item: InstalledAddonStatus) -> None:
        answer = QMessageBox.question(
            self,
            f"Remove {item.spec.display_name}?",
            f"Remove {item.installed_filename}?\n\nRestart your server after removing.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            remove_addon_jar_safe(
                self._server_dir, item.spec, self._loader, item.installed_filename
            )
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Zephyr", str(exc))
            return
        self.notice_banner.set_message(
            f"Removed {item.spec.display_name}. Restart your server for changes to take effect.",
            "info",
        )
        self.addons_changed.emit()
        self.refresh()
