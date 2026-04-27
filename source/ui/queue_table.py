from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtGui import QColor, QFont, QIcon
from PyQt5.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QHeaderView,
    QHBoxLayout,
    QStyle,
    QTableWidget,
    QTableWidgetItem,
    QToolButton,
    QWidget,
)


class TargetQueueTable(QTableWidget):
    remove_requested = pyqtSignal(int)
    interaction_blocked = pyqtSignal()

    def __init__(self, trash_icon_path=""):
        super().__init__(0, 2)
        self._targets = []
        self._current_index = -1
        self._completed_count = 0
        self._removable = True
        self._interaction_blocked = False
        self._blocked_tooltip = ""
        self._max_visible_rows = 8
        self._trash_icon = QIcon(trash_icon_path) if trash_icon_path else QIcon()

        self.setHorizontalHeaderLabels(["Targets queue", ""])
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
        self._update_height()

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
        self._render(self._targets, self._current_index, self._completed_count)

    def set_queue_config(self, targets):
        self._render(targets, current_index=-1, completed_count=0)

    def set_queue_state(self, queue_state):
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
        button.setToolTip(self._blocked_tooltip if self._interaction_blocked else "Remove target")
        button.clicked.connect(lambda _, r=row: self._on_remove_clicked(r))
        return button

    def _on_remove_clicked(self, row):
        if self._interaction_blocked:
            self.interaction_blocked.emit()
            return
        self.remove_requested.emit(row)

    def _update_height(self):
        row_count = self.rowCount()
        visible_rows = min(row_count, self._max_visible_rows)
        header_height = self.horizontalHeader().height()
        default_height = self.verticalHeader().defaultSectionSize()

        rows_height = 0
        for idx in range(visible_rows):
            rows_height += self.rowHeight(idx) or default_height

        frame_height = self.frameWidth() * 2
        self.setFixedHeight(frame_height + header_height + rows_height)

    def _render(self, targets, current_index, completed_count):
        self._targets = list(targets)
        self._current_index = current_index
        self._completed_count = completed_count
        self.setRowCount(len(self._targets))

        for row, target in enumerate(self._targets):
            item = QTableWidgetItem(target)
            item.setFlags(Qt.ItemIsEnabled)
            item.setToolTip(target)
            font = QFont(self.font())
            if row < completed_count:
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

        self._update_height()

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

    def wheelEvent(self, event):
        if self._interaction_blocked:
            self.interaction_blocked.emit()
            event.accept()
            return
        super().wheelEvent(event)


class AntiAfkMessageTable(QTableWidget):
    checked_changed = pyqtSignal()
    interaction_blocked = pyqtSignal()

    def __init__(self):
        super().__init__(0, 2)
        self._messages = []
        self._checked = []
        self._interaction_blocked = False
        self._blocked_tooltip = ""
        self._max_visible_rows = 8
        self._max_table_height = 280

        self.setHorizontalHeaderLabels(["", "Messages"])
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
        self.setWordWrap(True)
        self.setTextElideMode(Qt.ElideNone)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._update_height()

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
        self._render()

    def _on_checkbox_changed(self, row, state):
        if row < 0 or row >= len(self._checked):
            return
        self._checked[row] = state == Qt.Checked
        self.checked_changed.emit()

    def _update_height(self):
        row_count = self.rowCount()
        visible_rows = min(row_count, self._max_visible_rows)
        header_height = self.horizontalHeader().height()
        default_height = self.verticalHeader().defaultSectionSize()

        rows_height = 0
        for idx in range(visible_rows):
            rows_height += self.rowHeight(idx) or default_height

        frame_height = self.frameWidth() * 2
        calculated_height = frame_height + header_height + rows_height
        self.setFixedHeight(min(calculated_height, self._max_table_height))

    def _render(self):
        self.setRowCount(len(self._messages))

        for row, message in enumerate(self._messages):
            checkbox = QCheckBox()
            checkbox.setChecked(self._checked[row])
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

        self.resizeRowsToContents()
        self._update_height()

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
