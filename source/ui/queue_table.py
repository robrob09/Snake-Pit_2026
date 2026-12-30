from PyQt5.QtCore import QSize, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QFont, QIcon
from PyQt5.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QHeaderView,
    QHBoxLayout,
    QSizePolicy,
    QStyle,
    QTableWidget,
    QTableWidgetItem,
    QToolButton,
    QWidget,
)


class FormTable(QTableWidget):
    def __init__(self):
        super().__init__(0, 2)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        header = self.verticalHeader()
        row_height = max(24, self.fontMetrics().height() + 8)
        header.setMinimumSectionSize(row_height)
        header.setDefaultSectionSize(row_height)
        header.sectionResized.connect(self.updateGeometry)
        self.horizontalHeader().geometriesChanged.connect(self.updateGeometry)

    def _height_with_rows(self, height):
        return 2 * self.frameWidth() + self.horizontalHeader().sizeHint().height() + height

    def sizeHint(self):
        return QSize(super().sizeHint().width(), self._height_with_rows(self.verticalHeader().length()))

    def minimumSizeHint(self):
        header = self.verticalHeader()
        visible_rows = min(header.length(), 2 * header.defaultSectionSize())
        return QSize(super().minimumSizeHint().width(), self._height_with_rows(visible_rows))


class TargetQueueTable(FormTable):
    remove_requested = pyqtSignal(int)
    interaction_blocked = pyqtSignal()

    def __init__(self, language, trash_icon_path=""):
        super().__init__()
        self.language = language
        self._targets = []
        self._current_index = -1
        self._completed_count = 0
        self._completed = None
        self._removable = True
        self._interaction_blocked = False
        self._blocked_tooltip = ""
        self._trash_icon = QIcon(trash_icon_path) if trash_icon_path else QIcon()

        self.verticalHeader().setVisible(False)
        self.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.horizontalHeader().setSectionResizeMode(1, QHeaderView.Fixed)
        self.setColumnWidth(1, 40)

        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setSelectionMode(QAbstractItemView.NoSelection)
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.setFocusPolicy(Qt.NoFocus)
        self.viewport().setFocusPolicy(Qt.NoFocus)
        self.setAlternatingRowColors(True)
        self.setWordWrap(False)
        self.setTextElideMode(Qt.ElideRight)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        language.changed.connect(self._retranslate)
        self._retranslate()

    def _retranslate(self):
        tr = self.language.text
        self.setHorizontalHeaderLabels([tr(getattr(self, "header_caption", "Targets queue")), ""])
        tooltip = self._blocked_tooltip if self._interaction_blocked else tr("Remove target")
        for row in range(self.rowCount()):
            if button := self.cellWidget(row, 1):
                button.setToolTip(tooltip)
                button.setAccessibleName(tr("Remove target"))
        self.updateGeometry()

    def set_removable(self, removable):
        if self._removable == removable:
            return
        self._removable = removable
        self._render(self._targets, self._current_index, self._completed_count)

    def set_interaction_blocked(self, blocked, tooltip_text=""):
        if self._interaction_blocked == blocked and self._blocked_tooltip == tooltip_text:
            return
        self._interaction_blocked = blocked
        self._blocked_tooltip = tooltip_text
        self.setToolTip(tooltip_text if blocked else "")
        self._retranslate()

    def set_queue_config(self, targets):
        self._completed = None
        self._render(targets, current_index=-1, completed_count=0)

    def set_queue_state(self, queue_state):
        self._completed = queue_state.get("completed")
        self._render(
            queue_state.get("queue", []),
            current_index=queue_state.get("current_index", -1),
            completed_count=queue_state.get("completed_count", 0),
        )

    def _build_remove_button(self, row):
        button = QToolButton(self)
        if not self._trash_icon.isNull():
            button.setIcon(self._trash_icon)
        else:
            button.setIcon(self.style().standardIcon(QStyle.SP_TrashIcon))
        button.setAutoRaise(True)
        button.setCursor(Qt.ArrowCursor)
        caption = self.language.text("Remove target")
        button.setAccessibleName(caption)
        button.setToolTip(self._blocked_tooltip if self._interaction_blocked else caption)
        button.clicked.connect(lambda _, r=row: self._on_remove_clicked(r))
        return button

    def _on_remove_clicked(self, row):
        if self._interaction_blocked:
            self.interaction_blocked.emit()
            return
        self.remove_requested.emit(row)

    def _render(self, targets, current_index, completed_count):
        signature = (tuple(targets), current_index, completed_count,
                     frozenset(self._completed) if self._completed is not None else None, self._removable)
        if signature == getattr(self, "_render_signature", None):
            return
        self._render_signature = signature
        self._targets = list(targets)
        self._current_index = current_index
        self._completed_count = completed_count
        self.setUpdatesEnabled(False)
        for row in range(self.rowCount()):
            if widget := self.cellWidget(row, 1):
                widget.hide()
                self.removeCellWidget(row, 1)
        self.setRowCount(len(self._targets))

        for row, target in enumerate(self._targets):
            item = QTableWidgetItem(target)
            item.setFlags(Qt.ItemIsEnabled)
            item.setToolTip(target)
            font = QFont(self.font())
            completed = row in self._completed if self._completed is not None else row < completed_count
            if completed:
                font.setItalic(True)
                item.setForeground(QColor("#8a8a8a"))
                item.setBackground(QColor("#f7f7f7"))
            elif row == current_index:
                font.setBold(True)
                font.setWeight(QFont.Bold)
                item.setForeground(QColor("#202124"))
                item.setBackground(QColor("#e4eefc"))
            else:
                item.setForeground(QColor("#2f2f2f"))
            item.setFont(font)
            self.setItem(row, 0, item)

            if self._removable:
                self.setCellWidget(row, 1, self._build_remove_button(row))
            else:
                self.setCellWidget(row, 1, None)
                filler = QTableWidgetItem("")
                filler.setFlags(Qt.ItemIsEnabled)
                filler.setBackground(item.background())
                filler.setForeground(item.foreground())
                self.setItem(row, 1, filler)

        self.setUpdatesEnabled(True)
        self.updateGeometry()

    def mousePressEvent(self, event):
        if self._interaction_blocked:
            self.interaction_blocked.emit()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event):
        if self._interaction_blocked:
            self.interaction_blocked.emit()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)


class AntiAfkMessageTable(FormTable):
    checked_changed = pyqtSignal()
    interaction_blocked = pyqtSignal()

    def __init__(self, language):
        super().__init__()
        self.language = language
        self._messages = []
        self._checked = []
        self._interaction_blocked = False
        self._blocked_tooltip = ""

        self.verticalHeader().setVisible(False)
        self.horizontalHeader().setSectionResizeMode(0, QHeaderView.Fixed)
        self.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.setColumnWidth(0, 42)

        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setSelectionMode(QAbstractItemView.NoSelection)
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.setFocusPolicy(Qt.NoFocus)
        self.viewport().setFocusPolicy(Qt.NoFocus)
        self.setAlternatingRowColors(True)
        self.setWordWrap(False)
        self.setTextElideMode(Qt.ElideRight)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        language.changed.connect(self._retranslate)
        self._retranslate()

    def _retranslate(self):
        self.setHorizontalHeaderLabels(["", self.language.text("Messages")])
        self.updateGeometry()

    def set_messages(self, messages, checked_state=None):
        self._messages = [str(message) for message in messages if str(message).strip()]
        if checked_state is None or len(checked_state) != len(self._messages):
            self._checked = [True] * len(self._messages)
        else:
            self._checked = [bool(value) for value in checked_state]
        self._render()

    def reset_checked(self):
        self._checked = [True] * len(self._messages)
        self._render()
        self.checked_changed.emit()

    def checked_state(self):
        return list(self._checked)

    def checked_messages(self):
        return [
            message
            for message, checked in zip(self._messages, self._checked)
            if checked
        ]

    def has_checked_messages(self):
        return any(self._checked)

    def set_interaction_blocked(self, blocked, tooltip_text=""):
        if self._interaction_blocked == blocked and self._blocked_tooltip == tooltip_text:
            return
        self._interaction_blocked = blocked
        self._blocked_tooltip = tooltip_text
        self.setToolTip(tooltip_text if blocked else "")
        for row in range(self.rowCount()):
            cell = self.cellWidget(row, 0)
            checkbox = cell.findChild(QCheckBox)
            checkbox.setEnabled(not blocked)
            checkbox.setToolTip(tooltip_text)
            cell.setToolTip(tooltip_text)

    def _on_checkbox_changed(self, row, state):
        if row < 0 or row >= len(self._checked):
            return
        self._checked[row] = state == Qt.Checked
        self.checked_changed.emit()

    def _render(self):
        self.setRowCount(len(self._messages))

        for row, message in enumerate(self._messages):
            checkbox = QCheckBox()
            checkbox.setChecked(self._checked[row])
            checkbox.setAccessibleName(message)
            checkbox.setEnabled(not self._interaction_blocked)
            checkbox.setToolTip(self._blocked_tooltip if self._interaction_blocked else "")
            checkbox.stateChanged.connect(lambda state, r=row: self._on_checkbox_changed(r, state))

            checkbox_cell = QWidget()
            checkbox_layout = QHBoxLayout(checkbox_cell)
            checkbox_layout.setContentsMargins(0, 0, 0, 0)
            checkbox_layout.setSpacing(0)
            checkbox_layout.addWidget(checkbox, alignment=Qt.AlignCenter)
            checkbox_cell.setToolTip(self._blocked_tooltip if self._interaction_blocked else "")
            self.setCellWidget(row, 0, checkbox_cell)

            text_item = QTableWidgetItem(message)
            text_item.setFlags(Qt.ItemIsEnabled)
            text_item.setToolTip(message)
            text_item.setTextAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            self.setItem(row, 1, text_item)

        self.updateGeometry()

    def mousePressEvent(self, event):
        if self._interaction_blocked:
            self.interaction_blocked.emit()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event):
        if self._interaction_blocked:
            self.interaction_blocked.emit()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)
