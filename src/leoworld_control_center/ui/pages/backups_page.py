from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QGridLayout,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
)

from leoworld_control_center.core.process import format_bytes
from leoworld_control_center.models.backup_status import (
    BackupInventory,
    BackupServiceStatus,
    BackupTimerStatus,
)
from leoworld_control_center.ui.components import (
    Card,
    InfoBanner,
    KeyValueGrid,
    MetricTile,
    StatusBadge,
)
from leoworld_control_center.ui.pages.base import BasePage
from leoworld_control_center.ui.pages.helpers import (
    configure_readonly_table,
    systemd_tone,
)


class BackupsPage(BasePage):
    """Read-only status and inventory for the existing LeoWorld backup system."""

    refresh_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(
            "Backups",
            "Read-only status and snapshot inventory for existing systemd backup units.",
            parent,
        )

        self.refresh_button = QPushButton("Refresh")
        self.refresh_button.clicked.connect(self.refresh_requested.emit)
        self.header.add_action(self.refresh_button)

        notice = InfoBanner(
            "Read-only inspection: uses existing `leoworld-backup.timer` and `leoworld-backup.service`. "
            "Retention (7 daily, 4 weekly) is never modified and no backups are triggered or deleted.",
            "info",
        )
        self.page_layout.addWidget(notice)

        top_grid = QGridLayout()
        top_grid.setSpacing(16)
        top_grid.setColumnStretch(0, 1)
        top_grid.setColumnStretch(1, 1)

        self.timer_badge = StatusBadge("Checking", "neutral")
        self.timer_card = Card("BACKUP TIMER", accessory=self.timer_badge)
        self.timer_kv = KeyValueGrid()
        self.timer_kv.add_row("unit", "Unit", "leoworld-backup.timer")
        self.timer_kv.add_row("state", "Active / SubState")
        self.timer_kv.add_row("next", "Next Execution")
        self.timer_kv.add_row("last_trigger", "Last Trigger")
        self.timer_kv.add_row("schedule", "Configured Schedule", "Daily around 04:00 (retention: 7 daily, 4 weekly)")
        self.timer_card.body_layout.addWidget(self.timer_kv)

        self.service_badge = StatusBadge("Checking", "neutral")
        self.service_card = Card("BACKUP SERVICE", accessory=self.service_badge)
        self.service_kv = KeyValueGrid()
        self.service_kv.add_row("unit", "Unit", "leoworld-backup.service")
        self.service_kv.add_row("state", "Active / SubState")
        self.service_kv.add_row("last_run", "Last Execution")
        self.service_kv.add_row("result", "Last Result / Exit")
        self.service_kv.add_row("script", "Backup Script")
        self.service_card.body_layout.addWidget(self.service_kv)

        top_grid.addWidget(self.timer_card, 0, 0)
        top_grid.addWidget(self.service_card, 0, 1)
        self.page_layout.addLayout(top_grid)

        metrics_row = QGridLayout()
        metrics_row.setSpacing(12)
        self.count_tile = MetricTile("BACKUPS FOUND", "—", "Daily, weekly, and manual")
        self.used_tile = MetricTile("BACKUP FOOTPRINT", "—", "Total size in backup directory")
        self.avail_tile = MetricTile("DISK AVAILABLE", "—", "Free space on backup filesystem")
        self.trend_tile = MetricTile("STORAGE TREND", "—", "Average & latest delta")
        metrics_row.addWidget(self.count_tile, 0, 0)
        metrics_row.addWidget(self.used_tile, 0, 1)
        metrics_row.addWidget(self.avail_tile, 0, 2)
        metrics_row.addWidget(self.trend_tile, 0, 3)
        self.page_layout.addLayout(metrics_row)

        self.health_badge = StatusBadge("Checking", "neutral")
        self.health_card = Card("BACKUP HEALTH & RETENTION", accessory=self.health_badge)
        self.health_banner = InfoBanner("Inspecting backup health and trends...", "info")
        self.health_card.body_layout.addWidget(self.health_banner)
        self.health_kv = KeyValueGrid()
        self.health_kv.add_row("counts", "Retention Breakdown", "—")
        self.health_kv.add_row("range", "Snapshot Span (Oldest → Newest)", "—")
        self.health_kv.add_row("sizes", "Latest / Average Snapshot Size", "—")
        self.health_card.body_layout.addWidget(self.health_kv)
        self.page_layout.addWidget(self.health_card)

        self.inventory_card = Card("BACKUP INVENTORY")
        self.root_label = QLabel("Backup directory: —")
        self.root_label.setObjectName("muted")
        self.root_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self.inventory_card.body_layout.addWidget(self.root_label)

        self.table = QTableWidget()
        configure_readonly_table(
            self.table,
            ["Backup Name", "Category", "Timestamp", "Size", "World Data"],
        )
        self.table.setMinimumHeight(220)
        self.inventory_card.body_layout.addWidget(self.table)

        self.page_layout.addWidget(self.inventory_card)

        self.runs_card = Card("BACKUP SERVICE HISTORY (READ-ONLY JOURNAL)")
        self.runs_table = QTableWidget()
        configure_readonly_table(
            self.runs_table,
            ["Timestamp", "Status", "Reported Size", "Summary"],
        )
        self.runs_table.setMinimumHeight(170)
        self.runs_card.body_layout.addWidget(self.runs_table)
        self.page_layout.addWidget(self.runs_card)

    def update_timer(self, timer: BackupTimerStatus) -> None:
        self.timer_badge.set_state(
            timer.active_state.upper(),
            systemd_tone(timer.active_state),
        )
        self.timer_kv.set_value("unit", timer.unit_name)
        self.timer_kv.set_value(
            "state", f"{timer.active_state} / {timer.sub_state}"
        )
        self.timer_kv.set_value("next", timer.next_elapse or "—")
        self.timer_kv.set_value("last_trigger", timer.last_trigger or "—")

    def update_service(self, service: BackupServiceStatus) -> None:
        self.service_badge.set_state(
            f"{service.active_state} / {service.sub_state}",
            systemd_tone(service.active_state),
        )
        self.service_kv.set_value("unit", service.unit_name)
        self.service_kv.set_value(
            "state", f"{service.active_state} / {service.sub_state}"
        )
        self.service_kv.set_value("last_run", service.last_execution)
        if service.exec_main_status or service.result:
            res_text = f"exit {service.exec_main_status or '—'} ({service.result or 'unknown'})"
        else:
            res_text = "—"
        self.service_kv.set_value("result", res_text)

    def update_inventory(self, inventory: BackupInventory) -> None:
        script_state = "Present" if inventory.script_exists else "Missing"
        self.service_kv.set_value(
            "script", f"{inventory.script_path} ({script_state})"
        )
        self.root_label.setText(f"Backup directory: {inventory.backup_root}")

        self.count_tile.set_value(
            str(len(inventory.entries)) if inventory.root_exists else "Unavailable"
        )
        self.used_tile.set_value(format_bytes(inventory.total_size_bytes))
        self.avail_tile.set_value(format_bytes(inventory.available_bytes))

        self.table.setRowCount(len(inventory.entries))
        for row, entry in enumerate(inventory.entries):
            self.table.setItem(row, 0, QTableWidgetItem(entry.name))
            self.table.setItem(row, 1, QTableWidgetItem(entry.category))
            self.table.setItem(row, 2, QTableWidgetItem(entry.timestamp_display))
            self.table.setItem(row, 3, QTableWidgetItem(format_bytes(entry.size_bytes)))
            world_text = "level.dat present" if entry.has_world_level else "Directory"
            self.table.setItem(row, 4, QTableWidgetItem(world_text))

        if inventory.health is not None:
            h = inventory.health
            tone_map = {
                "Healthy": "success",
                "Warning": "warning",
                "Attention Needed": "danger",
            }
            tone = tone_map.get(h.health_state, "neutral")
            self.health_badge.set_state(h.health_state, tone)
            self.health_banner.set_message(h.summary_text, tone if tone != "neutral" else "info")
            self.health_kv.set_value(
                "counts",
                f"{h.daily_count} daily (max 7) · {h.weekly_count} weekly (max 4) · {h.manual_count} manual",
            )
            self.health_kv.set_value(
                "range",
                f"{h.oldest_timestamp}  →  {h.newest_timestamp}",
            )
            self.health_kv.set_value(
                "sizes",
                f"Latest {format_bytes(h.latest_size_bytes)} · Avg {format_bytes(h.average_size_bytes)}",
            )
            self.trend_tile.set_value(
                format_bytes(h.average_size_bytes),
                h.size_trend_text,
            )

        self.runs_table.setRowCount(len(inventory.recent_runs))
        for row, run in enumerate(inventory.recent_runs):
            self.runs_table.setItem(row, 0, QTableWidgetItem(run.timestamp))
            self.runs_table.setItem(row, 1, QTableWidgetItem(run.status))
            self.runs_table.setItem(row, 2, QTableWidgetItem(run.reported_size or "—"))
            self.runs_table.setItem(row, 3, QTableWidgetItem(run.summary))
