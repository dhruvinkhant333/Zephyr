from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QGridLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
)

from zephyr.core.process import format_bytes
from zephyr.models.backup_status import (
    BackupEntry,
    BackupInventory,
    BackupServiceStatus,
    BackupTimerStatus,
    BackupVerificationResult,
    BackupVerificationState,
)
from zephyr.models.settings import (
    AppSettings,
    DEFAULT_BACKUP_COMPRESSION,
    DEFAULT_BACKUP_EXCLUDE_PATTERNS,
    DEFAULT_BACKUP_MAX_STORAGE_GIB,
    DEFAULT_BACKUP_SCOPE,
    DEFAULT_STANDALONE_BACKUP_RETENTION,
    MAX_BACKUP_MAX_STORAGE_GIB,
    MAX_STANDALONE_BACKUP_RETENTION,
    MIN_BACKUP_MAX_STORAGE_GIB,
    MIN_STANDALONE_BACKUP_RETENTION,
)
from zephyr.ui.components import (
    Card,
    CollapsibleSection,
    InfoBanner,
    KeyValueGrid,
    MetricTile,
    StatusBadge,
)
from zephyr.ui.pages.base import BasePage
from zephyr.ui.pages.helpers import (
    configure_readonly_table,
    systemd_tone,
)


def verification_label_and_tone(
    state: BackupVerificationState,
) -> tuple[str, str]:
    return {
        BackupVerificationState.VERIFIED_STRUCTURE: ("Verified Structure", "success"),
        BackupVerificationState.INCOMPLETE: ("Incomplete", "warning"),
        BackupVerificationState.UNREADABLE: ("Unreadable", "danger"),
        BackupVerificationState.UNKNOWN: ("Unknown", "neutral"),
    }.get(state, ("Unknown", "neutral"))


def compact_verification_note(ver: BackupVerificationResult) -> str:
    """Return a concise table-friendly summary while full detail stays in the tooltip."""
    if ver.state == BackupVerificationState.VERIFIED_STRUCTURE:
        if "dimensions/" in ver.summary or "dimensions/" in ver.region_status:
            return "Verified (26.x layout)"
        if ver.layout_type == "world_only":
            return "Verified (world-only)"
        return "Verified (classic)"
    if ver.state == BackupVerificationState.INCOMPLETE:
        return "Incomplete — see details"
    if ver.state == BackupVerificationState.UNREADABLE:
        return "Unreadable — see details"
    return "Pending verification"


class BackupsPage(BasePage):
    """Read-only status, inventory, and structural verification for Minecraft backups."""

    refresh_requested = Signal()
    verify_requested = Signal()
    backup_now_requested = Signal()
    restore_requested = Signal(str)
    delete_requested = Signal(str)
    backup_policy_saved = Signal(dict)

    def __init__(self, parent=None):
        super().__init__(
            "Backups",
            "Read-only status, snapshot inventory, and structural integrity checks for existing backup units.",
            parent,
        )

        self._entries: tuple[BackupEntry, ...] = ()
        self._verifications: dict[str, BackupVerificationResult] = {}
        self._standalone_mode = False
        self._advanced_mode = False
        self._retention_count: int | None = None
        self._backup_compression: str = DEFAULT_BACKUP_COMPRESSION
        self._restore_allowed = False
        self._restore_block_reason = (
            "Stop the server and free the port before restoring a snapshot."
        )
        self._delete_allowed = False
        self._delete_block_reason = "Select a backup snapshot to delete."

        self.backup_now_button = QPushButton("Back Up Now")
        self.backup_now_button.setProperty("variant", "primary")
        self.backup_now_button.setEnabled(False)
        self.backup_now_button.setAccessibleName("Back up server now")
        self.backup_now_button.setAccessibleDescription(
            "Create a non-destructive backup snapshot when the server is stopped and port is free."
        )
        self.backup_now_button.clicked.connect(self.backup_now_requested.emit)
        self.header.add_action(self.backup_now_button)

        self.restore_button = QPushButton("Restore Selected...")
        self.restore_button.setEnabled(False)
        self.restore_button.setAccessibleName("Restore selected snapshot")
        self.restore_button.setAccessibleDescription(
            "Safely restore the selected backup snapshot after saving your current world aside."
        )
        self.restore_button.clicked.connect(self._on_restore_clicked)
        self.header.add_action(self.restore_button)

        self.delete_button = QPushButton("Delete Selected...")
        self.delete_button.setProperty("variant", "danger")
        self.delete_button.setEnabled(False)
        self.delete_button.setAccessibleName("Delete selected backup snapshot")
        self.delete_button.setAccessibleDescription(
            "Prompt for confirmation and permanently delete the selected snapshot inside the configured backup folder."
        )
        self.delete_button.clicked.connect(self._on_delete_clicked)
        self.header.add_action(self.delete_button)

        self.verify_button = QPushButton("Verify Snapshots")
        self.verify_button.setAccessibleName("Verify backup snapshots")
        self.verify_button.setAccessibleDescription(
            "Run read-only structural checks on discovered backup snapshots."
        )
        self.verify_button.clicked.connect(self.verify_requested.emit)
        self.header.add_action(self.verify_button)

        self.refresh_button = QPushButton("Refresh")
        self.refresh_button.setAccessibleName("Refresh backup status and inventory")
        self.refresh_button.setAccessibleDescription(
            "Reload backup timer, backup service, and snapshot directory inventory."
        )
        self.refresh_button.clicked.connect(self.refresh_requested.emit)
        self.header.add_action(self.refresh_button)

        self.notice_banner = InfoBanner(
            "Read-only inspection: uses existing `minecraft-backup.timer` and `minecraft-backup.service`. "
            "Retention (7 daily, 4 weekly) is never modified, no backups are triggered or deleted, and "
            "verified structure does not guarantee live world bootability.",
            "info",
        )
        self.page_layout.addWidget(self.notice_banner)

        top_grid = QGridLayout()
        top_grid.setSpacing(16)
        top_grid.setColumnStretch(0, 1)
        top_grid.setColumnStretch(1, 1)

        self.timer_badge = StatusBadge("Checking", "neutral")
        self.timer_card = Card("BACKUP TIMER", accessory=self.timer_badge)
        self.timer_kv = KeyValueGrid()
        self.timer_kv.add_row("unit", "Unit", "minecraft-backup.timer")
        self.timer_kv.add_row("state", "Active / SubState")
        self.timer_kv.add_row("next", "Next Execution")
        self.timer_kv.add_row("last_trigger", "Last Trigger")
        self.timer_kv.add_row("schedule", "Configured Schedule", "Daily around 04:00 (retention: 7 daily, 4 weekly)")
        self.timer_card.body_layout.addWidget(self.timer_kv)

        self.service_badge = StatusBadge("Checking", "neutral")
        self.service_card = Card("BACKUP SERVICE", accessory=self.service_badge)
        self.service_kv = KeyValueGrid()
        self.service_kv.add_row("unit", "Unit", "minecraft-backup.service")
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
        self.used_tile = MetricTile(
            "BACKUP FOOTPRINT",
            "—",
            "Logical/apparent size (actual disk use on Btrfs reflinks/compression may be much smaller)",
        )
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
        self.health_kv.add_row("policy", "Backup Policy", "—")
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
            [
                "Backup Name",
                "Category",
                "Timestamp",
                "Size",
                "Structure Verification",
                "Notes",
            ],
        )
        self.table.setAccessibleName("Backup inventory table")
        self.table.setAccessibleDescription(
            "Read-only list of discovered backup snapshots; select a row to view structural checks."
        )
        inv_hdr = self.table.horizontalHeader()
        inv_hdr.setMinimumSectionSize(84)
        inv_hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        inv_hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        inv_hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        inv_hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        inv_hdr.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        inv_hdr.setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
        self.table.setMinimumHeight(210)
        self.table.itemSelectionChanged.connect(self._on_selection_changed)
        self.inventory_card.body_layout.addWidget(self.table)
        self.page_layout.addWidget(self.inventory_card)

        self.policy_section = CollapsibleSection(
            "BACKUP SETTINGS & POLICY",
            badge_text="Full Server · Reflink · Keep 7 · Unlimited",
            expanded=False,
        )
        policy_form = QFormLayout()
        policy_form.setContentsMargins(0, 0, 0, 0)
        policy_form.setSpacing(10)
        policy_form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)

        self.backup_scope_combo = QComboBox()
        self.backup_scope_combo.setAccessibleName("Backup scope")
        self.backup_scope_combo.setAccessibleDescription(
            "Choose whether standalone backups save only worlds and core configs or the full server folder."
        )
        self.backup_scope_combo.addItem("Full Server (all files except excludes)", "full_server")
        self.backup_scope_combo.addItem("World Only (world + core configs)", "world_only")

        self.backup_compression_combo = QComboBox()
        self.backup_compression_combo.setAccessibleName("Backup format")
        self.backup_compression_combo.setAccessibleDescription(
            "Choose fast reflink directory copies or compressed .tar.gz archives to save disk space."
        )
        self.backup_compression_combo.addItem("Fast Copy (Reflink)", "reflink")
        self.backup_compression_combo.addItem("Compressed (.tar.gz)", "tar_gz")

        self.standalone_retention_spin = QSpinBox()
        self.standalone_retention_spin.setRange(
            MIN_STANDALONE_BACKUP_RETENTION,
            MAX_STANDALONE_BACKUP_RETENTION,
        )
        self.standalone_retention_spin.setValue(DEFAULT_STANDALONE_BACKUP_RETENTION)
        self.standalone_retention_spin.setSpecialValueText("Keep all (disabled)")
        self.standalone_retention_spin.setSuffix(" snapshots")
        self.standalone_retention_spin.setAccessibleName("Keep snapshots count")
        self.standalone_retention_spin.setAccessibleDescription(
            "Maximum number of timestamped standalone backup snapshots to keep (0 keeps all)."
        )

        self.backup_max_storage_spin = QSpinBox()
        self.backup_max_storage_spin.setRange(
            MIN_BACKUP_MAX_STORAGE_GIB,
            MAX_BACKUP_MAX_STORAGE_GIB,
        )
        self.backup_max_storage_spin.setValue(DEFAULT_BACKUP_MAX_STORAGE_GIB)
        self.backup_max_storage_spin.setSpecialValueText("Unlimited")
        self.backup_max_storage_spin.setSuffix(" GiB")
        self.backup_max_storage_spin.setAccessibleName("Maximum backup storage cap")
        self.backup_max_storage_spin.setAccessibleDescription(
            "Optional total storage cap in GiB for standalone snapshots (0 = unlimited)."
        )

        self.backup_exclude_edit = QLineEdit()
        self.backup_exclude_edit.setPlaceholderText(DEFAULT_BACKUP_EXCLUDE_PATTERNS)
        self.backup_exclude_edit.setAccessibleName("Backup exclude patterns")
        self.backup_exclude_edit.setAccessibleDescription(
            "Comma-separated folder or file names to skip during standalone backups."
        )

        self.backup_on_stop_check = QCheckBox(
            "Automatically back up world after stopping the server"
        )
        self.backup_on_stop_check.setAccessibleName("Backup on stop")
        self.backup_on_stop_check.setAccessibleDescription(
            "Trigger a backup automatically once after the server stops and its port is free."
        )

        policy_form.addRow("Backup Scope", self.backup_scope_combo)
        policy_form.addRow("Backup Format", self.backup_compression_combo)
        policy_form.addRow("Keep Snapshots", self.standalone_retention_spin)
        policy_form.addRow("Max Storage (GiB)", self.backup_max_storage_spin)
        policy_form.addRow("Exclude Folders/Files", self.backup_exclude_edit)
        policy_form.addRow("Backup on Stop", self.backup_on_stop_check)
        self.policy_section.body_layout.addLayout(policy_form)

        self.save_policy_button = QPushButton("Save Backup Policy")
        self.save_policy_button.setProperty("variant", "primary")
        self.save_policy_button.setAccessibleName("Save backup policy")
        self.save_policy_button.setAccessibleDescription(
            "Save backup scope, format, retention, storage cap, excludes, and backup-on-stop settings."
        )
        self.save_policy_button.clicked.connect(self._emit_backup_policy)
        self.policy_section.body_layout.addWidget(
            self.save_policy_button, 0, Qt.AlignmentFlag.AlignLeft
        )
        self.page_layout.addWidget(self.policy_section)

        self.verify_section = CollapsibleSection(
            "SNAPSHOT STRUCTURAL VERIFICATION (READ-ONLY)",
            badge_text="Select Snapshot",
            expanded=False,
        )
        self.verify_badge = self.verify_section.badge
        self.verify_card = self.verify_section
        self.verify_kv = KeyValueGrid()
        self.verify_kv.add_row("snapshot", "Selected Snapshot", "Select a snapshot above")
        self.verify_kv.add_row("layout", "Detected Layout", "—")
        self.verify_kv.add_row("level", "world/level.dat", "—")
        self.verify_kv.add_row("region", "world/region/", "—")
        self.verify_kv.add_row("props", "server.properties", "—")
        self.verify_kv.add_row("lists", "whitelist.json / ops.json", "—")
        self.verify_kv.add_row("auth", "offline-utils-auth.json (metadata-only)", "—")
        self.verify_kv.add_row("scope", "Verification Scope", "Structural inspection only; does not guarantee full restorability.")
        self.verify_section.body_layout.addWidget(self.verify_kv)
        self.page_layout.addWidget(self.verify_section)

        self.runs_card = Card("BACKUP SERVICE HISTORY (READ-ONLY JOURNAL)")
        self.runs_table = QTableWidget()
        configure_readonly_table(
            self.runs_table,
            ["Timestamp", "Status", "Reported Size", "Summary"],
        )
        self.runs_table.setAccessibleName("Backup service history table")
        self.runs_table.setAccessibleDescription(
            "Read-only history of recent automated backup service executions from systemd journal."
        )
        self.runs_table.setMinimumHeight(170)
        self.runs_card.body_layout.addWidget(self.runs_table)
        self.page_layout.addWidget(self.runs_card)

        self.set_advanced_mode(False)

    def set_advanced_mode(self, enabled: bool) -> None:
        adv = bool(enabled)
        self._advanced_mode = adv
        self.notice_banner.setVisible(adv)
        self.timer_card.setVisible(adv)
        self.service_card.setVisible(adv)
        self._refresh_runs_card_visibility()

    def _refresh_runs_card_visibility(self) -> None:
        self.runs_card.setVisible(self._advanced_mode or not self._standalone_mode)

    def _refresh_standalone_copy(self) -> None:
        if not self._standalone_mode:
            return
        retention_text = (
            f"Keep latest {self._retention_count} snapshot(s)"
            if self._retention_count and self._retention_count > 0
            else "Keep all snapshots"
        )
        if self._backup_compression == "tar_gz":
            self.notice_banner.set_message(
                "Built-in standalone backup mode: saves compressed `.tar.gz` archives "
                f"({retention_text}). No external backup script or systemd unit is required.",
                "info",
            )
            self.service_kv.set_value("unit", "Built-in standalone archive")
            self.service_kv.set_value("state", "Ready (compressed .tar.gz archive)")
        else:
            self.notice_banner.set_message(
                "Built-in standalone backup mode: uses non-destructive reflink copies "
                f"(`cp -a --reflink=auto -T`; {retention_text}). No external backup script or systemd unit is required.",
                "info",
            )
            self.service_kv.set_value("unit", "Built-in standalone copy")
            self.service_kv.set_value("state", "Ready (cp -a --reflink=auto)")
        self.timer_kv.set_value("schedule", retention_text)

    def set_backup_mode(
        self,
        *,
        standalone: bool,
        retention_count: int | None = None,
        compression: str | None = None,
    ) -> None:
        """Update labels cleanly between built-in standalone and systemd backup modes."""
        self._standalone_mode = bool(standalone)
        if retention_count is not None:
            self._retention_count = retention_count
        if compression is not None:
            self._backup_compression = compression
        if self._standalone_mode:
            self.timer_badge.set_state("Standalone", "info")
            self.timer_kv.set_value("unit", "Built-in (manual / on-stop)")
            self.timer_kv.set_value("state", "No systemd timer required")
            self.timer_kv.set_value("next", "—")
            self.timer_kv.set_value("last_trigger", "—")
            self.service_badge.set_state("Built-in", "info")
            self.service_kv.set_value("last_run", "—")
            self.service_kv.set_value("result", "—")
            self.service_kv.set_value(
                "script", "Not required (built-in standalone backup)"
            )
            self._refresh_standalone_copy()
        else:
            self.notice_banner.set_message(
                "Read-only inspection: uses existing `minecraft-backup.timer` and `minecraft-backup.service`. "
                "Retention (7 daily, 4 weekly) is never modified, no backups are triggered or deleted, and "
                "verified structure does not guarantee live world bootability.",
                "info",
            )
            self.timer_kv.set_value("schedule", "Daily around 04:00 (retention: 7 daily, 4 weekly)")
        self._refresh_runs_card_visibility()

    def update_timer(self, timer: BackupTimerStatus) -> None:
        if self._standalone_mode and timer.active_state == "unknown":
            return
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
        if self._standalone_mode and service.active_state == "unknown":
            return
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
        self._entries = inventory.entries
        valid_paths = {e.path for e in inventory.entries}
        self._verifications = {
            k: v for k, v in self._verifications.items() if k in valid_paths
        }
        if self._standalone_mode or not inventory.script_path:
            self.service_kv.set_value(
                "script", "Not required (built-in standalone backup)"
            )
        else:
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

        self._render_entries_table()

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
                (
                    f"{h.manual_count} standalone snapshot(s) · {h.daily_count} daily · {h.weekly_count} weekly"
                    if self._standalone_mode
                    else f"{h.daily_count} daily (max 7) · {h.weekly_count} weekly (max 4) · {h.manual_count} manual"
                ),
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
        else:
            self.health_badge.set_state("Unavailable", "neutral")
            self.health_banner.set_message(
                inventory.error or "Backup inventory is unavailable.",
                "warning",
            )
            self.health_kv.set_value("counts", "—")
            self.health_kv.set_value("range", "—")
            self.health_kv.set_value("sizes", "—")
            self.trend_tile.set_value("—", "Unavailable")

        self.runs_table.setRowCount(len(inventory.recent_runs))
        for row, run in enumerate(inventory.recent_runs):
            self.runs_table.setItem(row, 0, QTableWidgetItem(run.timestamp))
            self.runs_table.setItem(row, 1, QTableWidgetItem(run.status))
            self.runs_table.setItem(row, 2, QTableWidgetItem(run.reported_size or "—"))
            self.runs_table.setItem(row, 3, QTableWidgetItem(run.summary))

    def update_verifications(
        self, verifications: dict[str, BackupVerificationResult]
    ) -> None:
        self._verifications = dict(verifications)
        self._render_entries_table()

    def _render_entries_table(self) -> None:
        current_row = self.table.currentRow()
        self.table.setRowCount(len(self._entries))
        for row, entry in enumerate(self._entries):
            self.table.setItem(row, 0, QTableWidgetItem(entry.name))
            self.table.setItem(row, 1, QTableWidgetItem(entry.category))
            self.table.setItem(row, 2, QTableWidgetItem(entry.timestamp_display))
            self.table.setItem(row, 3, QTableWidgetItem(format_bytes(entry.size_bytes)))

            ver = self._verifications.get(entry.path)
            if ver is not None:
                v_label, _tone = verification_label_and_tone(ver.state)
                notes = compact_verification_note(ver)
                tooltip = ver.summary
            else:
                v_label = "level.dat present" if entry.has_world_level else "Not verified"
                notes = "Pending verification"
                tooltip = "Click Verify Snapshots to inspect full structure"
            self.table.setItem(row, 4, QTableWidgetItem(v_label))
            notes_item = QTableWidgetItem(notes)
            notes_item.setToolTip(tooltip)
            self.table.setItem(row, 5, notes_item)

        if self._entries:
            target_row = current_row if 0 <= current_row < len(self._entries) else 0
            self.table.selectRow(target_row)
            self._show_verification(self._entries[target_row])
        else:
            self._show_verification(None)

    def selected_entry(self) -> BackupEntry | None:
        row = self.table.currentRow()
        if 0 <= row < len(self._entries):
            return self._entries[row]
        return None

    def _on_restore_clicked(self) -> None:
        entry = self.selected_entry()
        if entry is not None:
            self.restore_requested.emit(entry.path)

    def _on_delete_clicked(self) -> None:
        entry = self.selected_entry()
        if entry is not None:
            self.delete_requested.emit(entry.path)

    def _update_restore_button(self) -> None:
        entry = self.selected_entry()
        enabled = self._restore_allowed and entry is not None
        self.restore_button.setEnabled(enabled)
        if not self._restore_allowed:
            tip = (
                self._restore_block_reason
                or "Stop the server and free the port before restoring a snapshot."
            )
        elif entry is None:
            tip = "Select a backup snapshot to restore."
        else:
            tip = (
                "Save the current world as a safety copy and restore the selected snapshot."
            )
        self.restore_button.setToolTip(tip)

        del_enabled = self._delete_allowed and entry is not None
        self.delete_button.setEnabled(del_enabled)
        if not self._delete_allowed:
            del_tip = self._delete_block_reason or "Cannot delete while a backup or restore is running."
        elif entry is None:
            del_tip = "Select a backup snapshot to delete."
        else:
            del_tip = "Permanently delete the selected snapshot to free disk space."
        self.delete_button.setToolTip(del_tip)

    def _on_selection_changed(self) -> None:
        row = self.table.currentRow()
        if 0 <= row < len(self._entries):
            self._show_verification(self._entries[row])
        else:
            self._show_verification(None)
        self._update_restore_button()

    def _show_verification(self, entry: BackupEntry | None) -> None:
        if entry is None:
            self.verify_badge.set_state("None", "neutral")
            self.verify_kv.set_value("snapshot", "No snapshot selected")
            for k in ("layout", "level", "region", "props", "lists", "auth"):
                self.verify_kv.set_value(k, "—")
            self._update_restore_button()
            return

        ver = self._verifications.get(entry.path)
        if ver is None:
            self.verify_badge.set_state("Not Verified", "neutral")
            self.verify_kv.set_value("snapshot", entry.name)
            self.verify_kv.set_value("layout", "Pending structural inspection")
            self.verify_kv.set_value(
                "level",
                "level.dat detected" if entry.has_world_level else "Not yet checked",
            )
            for k in ("region", "props", "lists", "auth"):
                self.verify_kv.set_value(k, "Pending")
            self._update_restore_button()
            return

        v_label, v_tone = verification_label_and_tone(ver.state)
        self.verify_badge.set_state(v_label, v_tone)
        self.verify_kv.set_value("snapshot", f"{entry.name} ({format_bytes(entry.size_bytes)})")
        self.verify_kv.set_value("layout", ver.layout_type)
        self.verify_kv.set_value("level", ver.level_dat_status)
        self.verify_kv.set_value("region", ver.region_status)
        self.verify_kv.set_value("props", ver.server_properties_status)
        self.verify_kv.set_value(
            "lists",
            f"whitelist: {ver.whitelist_status} · ops: {ver.ops_status}",
        )
        self.verify_kv.set_value("auth", ver.auth_metadata_status)
        self._update_restore_button()

    def set_backup_now_enabled(self, enabled: bool, reason: str = "") -> None:
        self.backup_now_button.setEnabled(bool(enabled))
        self.backup_now_button.setToolTip(
            reason or ("Create a non-destructive backup snapshot now." if enabled else "Stop the server and free the port before backing up.")
        )

    def set_restore_allowed(self, allowed: bool, reason: str = "") -> None:
        self._restore_allowed = bool(allowed)
        self._restore_block_reason = reason
        self._update_restore_button()

    def set_delete_allowed(self, allowed: bool, reason: str = "") -> None:
        self._delete_allowed = bool(allowed)
        self._delete_block_reason = reason
        self._update_restore_button()

    def load_backup_policy(self, settings: AppSettings) -> None:
        for combo, val in (
            (self.backup_scope_combo, settings.backup_scope),
            (self.backup_compression_combo, settings.backup_compression),
        ):
            idx = combo.findData(val)
            if idx >= 0:
                combo.setCurrentIndex(idx)
        self.standalone_retention_spin.setValue(settings.standalone_backup_retention)
        self.backup_max_storage_spin.setValue(settings.backup_max_storage_gib)
        self.backup_exclude_edit.setText(settings.backup_exclude_patterns)
        self.backup_on_stop_check.setChecked(settings.backup_on_stop_enabled)
        self.set_backup_policy_summary(
            scope=settings.backup_scope,
            compression=settings.backup_compression,
            retention_count=settings.standalone_backup_retention,
            max_storage_gib=settings.backup_max_storage_gib,
        )

    def _emit_backup_policy(self) -> None:
        payload = {
            "backup_scope": str(
                self.backup_scope_combo.currentData() or DEFAULT_BACKUP_SCOPE
            ),
            "backup_compression": str(
                self.backup_compression_combo.currentData() or DEFAULT_BACKUP_COMPRESSION
            ),
            "standalone_backup_retention": self.standalone_retention_spin.value(),
            "backup_max_storage_gib": self.backup_max_storage_spin.value(),
            "backup_exclude_patterns": self.backup_exclude_edit.text(),
            "backup_on_stop_enabled": self.backup_on_stop_check.isChecked(),
        }
        self.backup_policy_saved.emit(payload)

    def set_backup_policy_summary(
        self,
        *,
        scope: str,
        compression: str,
        retention_count: int,
        max_storage_gib: int,
    ) -> None:
        self._backup_compression = compression
        self._retention_count = retention_count
        scope_short = "World Only" if scope == "world_only" else "Full Server"
        comp_short = "tar.gz" if compression == "tar_gz" else "Reflink"
        ret_short = f"Keep {retention_count}" if retention_count > 0 else "Keep all"
        cap_short = f"{max_storage_gib} GiB cap" if max_storage_gib > 0 else "No cap"
        summary = f"{scope_short} · {comp_short} · {ret_short} · {cap_short}"
        self.policy_section.set_badge(summary, "info")
        self.health_kv.set_value("policy", summary)
        self._refresh_standalone_copy()
