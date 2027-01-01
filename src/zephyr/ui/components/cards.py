from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)


def polish_widget(widget: QWidget) -> None:
    """Re-polish a widget so dynamic Qt stylesheet properties take effect."""
    style = widget.style()
    style.unpolish(widget)
    style.polish(widget)
    widget.update()


class StatusBadge(QLabel):
    """Semantic pill badge for systemd, network, and infrastructure states."""

    def __init__(
        self,
        text: str = "Unknown",
        tone: str = "neutral",
        parent: QWidget | None = None,
    ):
        super().__init__(text, parent)
        self.setObjectName("statusBadge")
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setSizePolicy(
            QSizePolicy.Policy.Maximum,
            QSizePolicy.Policy.Fixed,
        )
        self.set_state(text, tone)

    def set_state(self, text: str, tone: str = "neutral") -> None:
        self.setText("" if text is None else str(text))
        self.setProperty("tone", tone)
        polish_widget(self)


class Card(QFrame):
    """Consistent elevated surface card with optional uppercase heading."""

    def __init__(
        self,
        heading: str = "",
        accessory: QWidget | None = None,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.setObjectName("card")
        self.body_layout = QVBoxLayout(self)
        self.body_layout.setContentsMargins(20, 18, 20, 18)
        self.body_layout.setSpacing(12)

        self.heading_label: QLabel | None = None
        if heading or accessory is not None:
            header_row = QHBoxLayout()
            header_row.setContentsMargins(0, 0, 0, 0)
            header_row.setSpacing(10)

            if heading:
                heading_label = QLabel(heading)
                heading_label.setObjectName("cardHeading")
                self.heading_label = heading_label
                header_row.addWidget(heading_label)

            header_row.addStretch()

            if accessory is not None:
                header_row.addWidget(accessory)

            self.body_layout.addLayout(header_row)

    def set_heading(self, text: str) -> None:
        if self.heading_label is not None:
            self.heading_label.setText(text)


class MetricTile(QFrame):
    """Compact metric display tile for summary grids."""

    def __init__(
        self,
        title: str,
        value: str = "—",
        subtitle: str = "",
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.setObjectName("metricTile")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(4)

        self.title_label = QLabel(title, self)
        self.title_label.setObjectName("cardHeading")

        self.value_label = QLabel(value, self)
        self.value_label.setObjectName("metricSmall")
        self.value_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )

        self.subtitle_label = QLabel(subtitle, self)
        self.subtitle_label.setObjectName("muted")
        self.subtitle_label.setWordWrap(True)

        layout.addWidget(self.title_label)
        layout.addWidget(self.value_label)
        layout.addWidget(self.subtitle_label)
        self.subtitle_label.setVisible(bool(subtitle))

    def set_value(self, value: str, subtitle: str | None = None) -> None:
        self.value_label.setText("" if value is None else str(value))
        if subtitle is not None:
            sub = str(subtitle)
            self.subtitle_label.setText(sub)
            self.subtitle_label.setVisible(bool(sub))


class InfoBanner(QFrame):
    """Subtle semantic notice banner for read-only warnings and operation status."""

    def __init__(
        self,
        text: str = "",
        tone: str = "info",
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.setObjectName("infoBanner")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 10, 14, 10)
        layout.setSpacing(10)

        self.label = QLabel(text)
        self.label.setWordWrap(True)
        self.label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        layout.addWidget(self.label)

        self.set_message(text, tone)

    def set_message(self, text: str, tone: str = "info") -> None:
        self.label.setText(text)
        self.setProperty("tone", tone)
        polish_widget(self)


class KeyValueGrid(QWidget):
    """Aligned two-column key/value grid with selectable, wrapping values."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._layout = QGridLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setHorizontalSpacing(18)
        self._layout.setVerticalSpacing(8)
        self._layout.setColumnStretch(1, 1)
        self._values: dict[str, QLabel] = {}
        self._key_labels: dict[str, QLabel] = {}
        self._row_count = 0

    def add_row(self, key: str, label_text: str, initial: str = "—") -> QLabel:
        key_label = QLabel(label_text)
        key_label.setObjectName("kvKey")
        key_label.setAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop
        )

        val_label = QLabel(initial)
        val_label.setObjectName("kvValue")
        val_label.setWordWrap(True)
        val_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )

        self._layout.addWidget(key_label, self._row_count, 0)
        self._layout.addWidget(val_label, self._row_count, 1)
        self._key_labels[key] = key_label
        self._values[key] = val_label
        self._row_count += 1
        return val_label

    def set_value(self, key: str, value: str) -> None:
        if key in self._values:
            text = "" if value is None else str(value)
            self._values[key].setText(text or "—")

    def set_label(self, key: str, label_text: str) -> None:
        if key in self._key_labels:
            self._key_labels[key].setText(label_text)

    def set_row_visible(self, key: str, visible: bool) -> None:
        if key in self._key_labels:
            self._key_labels[key].setVisible(visible)
        if key in self._values:
            self._values[key].setVisible(visible)


class PageHeader(QWidget):
    """Standardized page title, description, and right-aligned action strip."""

    def __init__(
        self,
        title: str,
        subtitle: str,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(16)

        text_col = QVBoxLayout()
        text_col.setContentsMargins(0, 0, 0, 0)
        text_col.setSpacing(4)

        self.title_label = QLabel(title)
        self.title_label.setObjectName("pageTitle")

        self.subtitle_label = QLabel(subtitle)
        self.subtitle_label.setObjectName("pageSubtitle")
        self.subtitle_label.setWordWrap(True)

        text_col.addWidget(self.title_label)
        text_col.addWidget(self.subtitle_label)

        self.actions_layout = QHBoxLayout()
        self.actions_layout.setContentsMargins(0, 0, 0, 0)
        self.actions_layout.setSpacing(8)

        row.addLayout(text_col, 1)
        row.addLayout(self.actions_layout)

    def add_action(self, widget: QWidget) -> None:
        self.actions_layout.addWidget(widget)


class CollapsibleSection(QFrame):
    """Dark-themed expandable section preserving all child widgets when collapsed."""

    toggled = Signal(bool)

    def __init__(
        self,
        title: str,
        badge_text: str = "",
        expanded: bool = False,
        *,
        badge_tone: str = "neutral",
        accessory: QWidget | None = None,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.setObjectName("card")
        self._title = title
        self._expanded = bool(expanded)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(20, 14, 20, 14)
        outer.setSpacing(0)

        header_row = QHBoxLayout()
        header_row.setContentsMargins(0, 0, 0, 0)
        header_row.setSpacing(10)

        self.toggle_button = QPushButton(self._header_text())
        self.toggle_button.setFlat(True)
        self.toggle_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.toggle_button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.toggle_button.setAccessibleName(title)
        self.toggle_button.setAccessibleDescription(
            f"Expand or collapse {title} details."
        )
        self.toggle_button.setStyleSheet(
            "QPushButton { background: transparent; border: none; padding: 2px 0px; "
            "text-align: left; font-size: 11px; font-weight: 700; letter-spacing: 0.9px; }"
            "QPushButton:hover { background: transparent; }"
        )
        self.toggle_button.clicked.connect(self._on_toggle_clicked)
        header_row.addWidget(self.toggle_button, 1)

        self.badge = StatusBadge(badge_text, badge_tone)
        self.badge.setVisible(bool(badge_text))
        header_row.addWidget(self.badge)

        if accessory is not None:
            header_row.addWidget(accessory)

        outer.addLayout(header_row)

        self.content = QWidget(self)
        self.body_layout = QVBoxLayout(self.content)
        self.body_layout.setContentsMargins(0, 12, 0, 2)
        self.body_layout.setSpacing(10)
        outer.addWidget(self.content)

        self.content.setVisible(self._expanded)

    def _header_text(self) -> str:
        arrow = "▾" if self._expanded else "▸"
        escaped_title = self._title.replace("&", "&&")
        return f"{arrow}  {escaped_title}"

    @property
    def is_expanded(self) -> bool:
        return self._expanded

    def _on_toggle_clicked(self) -> None:
        self.set_expanded(not self._expanded)

    def set_expanded(self, expanded: bool) -> None:
        new_state = bool(expanded)
        self._expanded = new_state
        self.toggle_button.setText(self._header_text())
        self.content.setVisible(new_state)
        self.toggled.emit(new_state)

    def set_title(self, title: str) -> None:
        self._title = title
        self.toggle_button.setText(self._header_text())
        self.toggle_button.setAccessibleName(title)

    def set_badge(self, text: str, tone: str = "neutral") -> None:
        if text:
            self.badge.set_state(text, tone)
            self.badge.setVisible(True)
        else:
            self.badge.setVisible(False)
