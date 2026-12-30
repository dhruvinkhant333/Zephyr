"""Modal read-only crash diagnosis dialog with Simple and Advanced detail levels."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from leoworld_control_center.models.crash import CrashAnalysis
from leoworld_control_center.ui.components.cards import (
    Card,
    InfoBanner,
    KeyValueGrid,
    StatusBadge,
)


class CrashExplainerDialog(QDialog):
    """Displays a plain-language crash diagnosis and optional redacted log details."""

    def __init__(
        self,
        analysis: CrashAnalysis,
        *,
        advanced_mode: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.analysis = analysis
        self._advanced_mode = bool(advanced_mode)

        self.setWindowTitle("Server Issue Diagnosis")
        self.setModal(True)
        self.setMinimumWidth(540)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(14)

        tone_map = {
            "error": ("Issue Found", "danger"),
            "warning": ("Attention Needed", "warning"),
            "info": ("No Crash Detected" if not analysis.found_issue else "Info", "info"),
        }
        badge_text, badge_tone = tone_map.get(analysis.severity, ("Info", "neutral"))

        header_row = QHBoxLayout()
        title = QLabel(analysis.title)
        title.setObjectName("pageTitle")
        title.setWordWrap(True)
        header_row.addWidget(title, 1)
        self.severity_badge = StatusBadge(badge_text, badge_tone)
        header_row.addWidget(self.severity_badge)
        layout.addLayout(header_row)

        banner_tone = badge_tone if badge_tone in {"danger", "warning", "info"} else "info"
        self.summary_banner = InfoBanner(analysis.plain_summary, banner_tone)
        layout.addWidget(self.summary_banner)

        actions_card = Card("RECOMMENDED FIXES")
        if analysis.recommended_actions:
            lines = [
                f"{idx}. {step}"
                for idx, step in enumerate(analysis.recommended_actions, start=1)
            ]
            steps_text = "\n".join(lines)
        else:
            steps_text = "No action needed right now."
        self.fixes_label = QLabel(steps_text)
        self.fixes_label.setWordWrap(True)
        self.fixes_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        actions_card.body_layout.addWidget(self.fixes_label)
        layout.addWidget(actions_card)

        self.details_toggle = QPushButton(
            "Hide Technical Details" if self._advanced_mode else "Show Technical Details"
        )
        self.details_toggle.setCheckable(True)
        self.details_toggle.setChecked(self._advanced_mode)
        self.details_toggle.setAccessibleName("Toggle technical crash details")
        self.details_toggle.setAccessibleDescription(
            "Show or hide the log source file path and redacted error excerpt."
        )
        self.details_toggle.toggled.connect(self._on_details_toggled)
        layout.addWidget(self.details_toggle, alignment=Qt.AlignmentFlag.AlignLeft)

        self.details_card = Card("TECHNICAL DETAILS (REDACTED)")
        self.details_kv = KeyValueGrid()
        self.details_kv.add_row(
            "source",
            "Source File",
            analysis.source_file or "No log file inspected",
        )
        self.details_kv.add_row("code", "Diagnosis Code", analysis.code)
        self.details_card.body_layout.addWidget(self.details_kv)

        self.excerpt_edit = QPlainTextEdit()
        self.excerpt_edit.setObjectName("consoleView")
        self.excerpt_edit.setReadOnly(True)
        self.excerpt_edit.setMinimumHeight(140)
        self.excerpt_edit.setAccessibleName("Redacted crash log excerpt")
        self.excerpt_edit.setAccessibleDescription(
            "Read-only excerpt from the inspected server log with sensitive tokens and commands redacted."
        )
        self.excerpt_edit.setPlainText(
            analysis.matched_excerpt or "No matching error excerpt captured."
        )
        self.details_card.body_layout.addWidget(self.excerpt_edit)
        self.details_card.setVisible(self._advanced_mode)
        layout.addWidget(self.details_card)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.close_button = QPushButton("Close")
        self.close_button.setProperty("variant", "primary")
        self.close_button.setAccessibleName("Close crash diagnosis dialog")
        self.close_button.clicked.connect(self.accept)
        buttons.addWidget(self.close_button)
        layout.addLayout(buttons)

    def _on_details_toggled(self, checked: bool) -> None:
        self.details_card.setVisible(bool(checked))
        self.details_toggle.setText(
            "Hide Technical Details" if checked else "Show Technical Details"
        )
