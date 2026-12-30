"""Confirmation dialog for non-destructive safe world restore."""

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from leoworld_control_center.core.process import format_bytes
from leoworld_control_center.models.restore import SafeRestorePlan
from leoworld_control_center.ui.components.cards import (
    Card,
    InfoBanner,
    KeyValueGrid,
    StatusBadge,
)


class SafeRestoreConfirmDialog(QDialog):
    """Calm modal confirmation dialog for non-destructive safe world restore."""

    def __init__(
        self,
        plan: SafeRestorePlan,
        *,
        snapshot_name: str = "",
        verification_summary: str = "",
        advanced_mode: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.plan = plan
        self._advanced_mode = bool(advanced_mode)

        display_name = snapshot_name.strip() or Path(plan.snapshot_path).name
        ver_text = (
            verification_summary.strip()
            or ("Verified structure" if plan.verified_structure else "Not verified")
        )

        self.setWindowTitle("Restore World Safely")
        self.setModal(True)
        self.setMinimumWidth(520)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(14)

        title = QLabel("Restore from Backup Snapshot")
        title.setObjectName("pageTitle")
        layout.addWidget(title)

        self.assurance_banner = InfoBanner(
            "Your current world will be saved as a safety copy first — nothing is permanently deleted.",
            "success",
        )
        layout.addWidget(self.assurance_banner)

        ver_badge = StatusBadge(
            "Verified Structure" if plan.verified_structure else "Unverified",
            "success" if plan.verified_structure else "warning",
        )
        summary_card = Card("SELECTED SNAPSHOT", accessory=ver_badge)
        self.summary_kv = KeyValueGrid()
        self.summary_kv.add_row("snapshot", "Snapshot", display_name)
        self.summary_kv.add_row("verification", "Verification", ver_text)
        if plan.estimated_bytes is not None:
            self.summary_kv.add_row(
                "size", "Estimated Size", format_bytes(plan.estimated_bytes)
            )
        summary_card.body_layout.addWidget(self.summary_kv)
        layout.addWidget(summary_card)

        if plan.warnings:
            self.warnings_banner = InfoBanner(
                "\n".join(f"• {w}" for w in plan.warnings),
                "warning",
            )
            layout.addWidget(self.warnings_banner)
        else:
            self.warnings_banner = None

        self.details_toggle = QPushButton(
            "Hide technical paths" if self._advanced_mode else "Show technical paths"
        )
        self.details_toggle.setCheckable(True)
        self.details_toggle.setChecked(self._advanced_mode)
        self.details_toggle.setAccessibleName("Toggle technical restore paths")
        self.details_toggle.setAccessibleDescription(
            "Show or hide the exact snapshot, target, and safety backup filesystem paths."
        )
        self.details_toggle.toggled.connect(self._on_details_toggled)
        layout.addWidget(self.details_toggle, alignment=Qt.AlignmentFlag.AlignLeft)

        self.details_card = Card("RESTORE PATH DETAILS")
        self.details_kv = KeyValueGrid()
        self.details_kv.add_row("snapshot_path", "Snapshot Path", plan.snapshot_path)
        self.details_kv.add_row("target_dir", "Target Directory", plan.target_dir)
        self.details_kv.add_row(
            "safety_backup_path", "Safety Copy Path", plan.safety_backup_path
        )
        self.details_card.body_layout.addWidget(self.details_kv)
        self.details_card.setVisible(self._advanced_mode)
        layout.addWidget(self.details_card)

        self.confirm_checkbox = QCheckBox(
            "I understand the server must stay stopped and want to restore this snapshot"
        )
        self.confirm_checkbox.setChecked(False)
        self.confirm_checkbox.setAccessibleName("Confirm safe world restore")
        self.confirm_checkbox.setAccessibleDescription(
            "Check this box to confirm you understand the server must stay stopped before restoring."
        )
        self.confirm_checkbox.toggled.connect(self._on_confirm_toggled)
        layout.addWidget(self.confirm_checkbox)

        buttons = QHBoxLayout()
        buttons.addStretch(1)

        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.setAccessibleName("Cancel restore")
        self.cancel_button.setAccessibleDescription("Close this dialog without restoring.")
        self.cancel_button.clicked.connect(self.reject)

        self.restore_button = QPushButton("Restore World")
        self.restore_button.setProperty("variant", "primary")
        self.restore_button.setEnabled(False)
        self.restore_button.setAccessibleName("Restore world from selected snapshot")
        self.restore_button.setAccessibleDescription(
            "Save the current world aside as a safety copy and restore the selected snapshot."
        )
        self.restore_button.clicked.connect(self.accept)

        buttons.addWidget(self.cancel_button)
        buttons.addWidget(self.restore_button)
        layout.addLayout(buttons)

    def _on_details_toggled(self, checked: bool) -> None:
        self.details_card.setVisible(bool(checked))
        self.details_toggle.setText(
            "Hide technical paths" if checked else "Show technical paths"
        )

    def _on_confirm_toggled(self, checked: bool) -> None:
        self.restore_button.setEnabled(bool(checked))
