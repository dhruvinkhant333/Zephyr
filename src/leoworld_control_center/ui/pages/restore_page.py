from PySide6.QtCore import Signal
from PySide6.QtWidgets import QPushButton, QTableWidget, QTableWidgetItem

from leoworld_control_center import __version__
from leoworld_control_center.core.process import format_bytes
from leoworld_control_center.models.backup_status import BackupEntry, BackupInventory
from leoworld_control_center.ui.components import Card, InfoBanner, KeyValueGrid, StatusBadge
from leoworld_control_center.ui.pages.base import BasePage
from leoworld_control_center.ui.pages.helpers import configure_readonly_table


class RestorePage(BasePage):
    """Read-only backup metadata preview; restore execution is disabled in this release."""

    refresh_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(
            "Restore",
            "Read-only preview of existing backups available for future recovery.",
            parent,
        )

        self.refresh_button = QPushButton("Refresh")
        self.refresh_button.clicked.connect(self.refresh_requested.emit)
        self.header.add_action(self.refresh_button)

        self.warning_banner = InfoBanner(
            f"Restore functionality is not yet available in LeoWorld Control Center v{__version__}. "
            "This page is strictly read-only: no files can be restored, overwritten, or deleted.",
            "warning",
        )
        self.page_layout.addWidget(self.warning_banner)

        self._entries: tuple[BackupEntry, ...] = ()

        list_card = Card(
            "AVAILABLE BACKUPS (READ-ONLY)",
            accessory=StatusBadge("Preview Only", "warning"),
        )
        self.table = QTableWidget()
        configure_readonly_table(
            self.table,
            ["Backup Name", "Category", "Timestamp", "Size", "World Check"],
        )
        self.table.setMinimumHeight(220)
        self.table.itemSelectionChanged.connect(self._on_selection_changed)
        list_card.body_layout.addWidget(self.table)
        self.page_layout.addWidget(list_card)

        self.detail_card = Card("SELECTED BACKUP METADATA")
        self.detail_kv = KeyValueGrid()
        self.detail_kv.add_row("name", "Backup Name", "Select a backup above")
        self.detail_kv.add_row("category", "Category")
        self.detail_kv.add_row("timestamp", "Timestamp")
        self.detail_kv.add_row("size", "Estimated Size")
        self.detail_kv.add_row("path", "Location")
        self.detail_kv.add_row("world", "World Verification")
        self.detail_kv.add_row(
            "action",
            "Restore Action",
            f"Disabled in v{__version__} — world data and server files remain untouched.",
        )
        self.detail_card.body_layout.addWidget(self.detail_kv)
        self.page_layout.addWidget(self.detail_card)
        self.page_layout.addStretch()

    def update_inventory(self, inventory: BackupInventory) -> None:
        self._entries = inventory.entries
        self.table.setRowCount(len(self._entries))
        for row, entry in enumerate(self._entries):
            self.table.setItem(row, 0, QTableWidgetItem(entry.name))
            self.table.setItem(row, 1, QTableWidgetItem(entry.category))
            self.table.setItem(row, 2, QTableWidgetItem(entry.timestamp_display))
            self.table.setItem(row, 3, QTableWidgetItem(format_bytes(entry.size_bytes)))
            self.table.setItem(
                row,
                4,
                QTableWidgetItem("Verified" if entry.has_world_level else "Directory"),
            )

        if self._entries:
            self.table.selectRow(0)
        else:
            self._show_entry(None)

    def _on_selection_changed(self) -> None:
        row = self.table.currentRow()
        if 0 <= row < len(self._entries):
            self._show_entry(self._entries[row])
        else:
            self._show_entry(None)

    def _show_entry(self, entry: BackupEntry | None) -> None:
        if entry is None:
            self.detail_kv.set_value("name", "No backup selected")
            self.detail_kv.set_value("category", "—")
            self.detail_kv.set_value("timestamp", "—")
            self.detail_kv.set_value("size", "—")
            self.detail_kv.set_value("path", "—")
            self.detail_kv.set_value("world", "—")
            return

        self.detail_kv.set_value("name", entry.name)
        self.detail_kv.set_value("category", entry.category)
        self.detail_kv.set_value("timestamp", entry.timestamp_display)
        self.detail_kv.set_value("size", format_bytes(entry.size_bytes))
        self.detail_kv.set_value("path", entry.path)
        self.detail_kv.set_value(
            "world",
            "world/level.dat present" if entry.has_world_level else "No level.dat detected at top level",
        )
