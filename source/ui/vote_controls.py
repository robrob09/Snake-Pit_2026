"""Stable, compact player selection and stop-list controls."""

from PyQt5.QtCore import QSignalBlocker, Qt, pyqtSignal
from PyQt5.QtWidgets import (
    QCheckBox, QDialog, QDialogButtonBox, QFrame, QHBoxLayout, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QPushButton, QVBoxLayout,
)

from core.vote_safety import key
from .controls import ResponsiveRow

ACTION_CAPTIONS = {
    "": "Any turn", "day": "Day", "boss": "Boss", "mafia": "Mafia", "commissioner": "Commissioner",
    "doctor": "Doctor", "maniac": "Maniac", "yakuza": "Yakuza", "sheriff": "Sheriff", "guard": "Guard",
    "lawyer": "Lawyer", "hooligan": "Hooligan",
}


class PlayerChecks(QListWidget):
    def populate(self, players, selected):
        selected = {key(name) for name in selected}
        with QSignalBlocker(self):
            self.clear()
            for name in players:
                item = QListWidgetItem(name, self)
                item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
                item.setData(Qt.UserRole, name)
                item.setCheckState(Qt.Checked if key(name) in selected else Qt.Unchecked)

    def filter_names(self, query):
        for i in range(self.count()):
            item = self.item(i)
            item.setHidden(key(query) not in key(item.text()))

    def selected_names(self):
        return tuple(self.item(i).data(Qt.UserRole) for i in range(self.count())
                     if self.item(i).checkState() == Qt.Checked)


class PlayerDialog(QDialog):
    def __init__(self, language, parent=None):
        super().__init__(parent)
        self.setWindowTitle(language.text("Select players"))
        self.resize(360, 420)
        self.root = QVBoxLayout(self)
        self.search = QLineEdit()
        self.search.setPlaceholderText(language.text("Search players"))
        self.root.addWidget(self.search)
        self.list = PlayerChecks()
        self.root.addWidget(self.list, 1)
        self.search.textChanged.connect(self.list.filter_names)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Close)
        self.buttons.rejected.connect(self.reject)


class ModeProtection(QCheckBox):
    changed = pyqtSignal()

    def __init__(self, mode, language):
        super().__init__()
        self.mode, self.language = mode, language
        self.safety, self.party = None, ""
        self.clicked.connect(self._clicked)
        language.changed.connect(self.retranslate)
        self.retranslate()
        self.refresh(None, "")

    def retranslate(self):
        self.setText(self.language.text("Protection"))
        self.setToolTip(self.language.text("Protect stop list"))
        self.setAccessibleName(self.language.text("Protect stop list"))

    def refresh(self, safety, party):
        self.safety, self.party = safety, party
        with QSignalBlocker(self):
            self.setChecked(bool(safety and safety.mode_enabled(self.mode)))
        self.setEnabled(bool(safety and party))

    def _clicked(self, checked):
        if self.safety and self.party:
            self.safety.edit(self.party, "mode_enabled", (self.mode, checked))
            self.changed.emit()


class StopList(QFrame):
    changed = pyqtSignal()

    def __init__(self, language):
        super().__init__()
        self.language = language
        self.safety = None
        self._party = ""
        self._shown = None
        self._chips = ()
        self._dialog = None
        self.setObjectName("sessionBlock")
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 8, 12, 8)
        root.setSpacing(6)
        header_widget = ResponsiveRow(spacing=8)
        header = header_widget.row
        self.title = QLabel()
        self.title.setObjectName("sectionTitle")
        header.addWidget(self.title)
        header.addStretch(1)
        self.edit_button = QPushButton()
        self.edit_button.setObjectName("secondaryButton")
        self.edit_button.clicked.connect(self._edit)
        header.addWidget(self.edit_button)
        root.addWidget(header_widget)
        self.chip_row = QHBoxLayout()
        self.chip_row.setSpacing(5)
        root.addLayout(self.chip_row)
        self.chip_row.addStretch(1)
        self.child_note = QLabel()
        self.child_note.setTextFormat(Qt.PlainText)
        self.child_note.setWordWrap(True)
        root.addWidget(self.child_note)
        self.child_note.hide()
        language.changed.connect(self.retranslate)
        self.retranslate()

    def retranslate(self):
        tr = self.language.text
        self.edit_button.setText(tr("Edit"))
        self._shown = None
        self._chips = ()
        if self.safety:
            self.refresh(self.safety, self._party)
        else:
            self.title.setText(tr("Stop list"))
            self.edit_button.setEnabled(False)
            self._render_chips(())
            self.child_note.hide()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.safety and self._shown:
            self._render_chips(self._shown[1][1])

    def _render_chips(self, names):
        available = max(0, self.contentsRect().width() - 24)
        metrics = self.fontMetrics()
        widths = [min(150, metrics.horizontalAdvance(n) + 32) for n in names]
        count, used = 0, 0
        for width in widths:
            reserve = 56 if count + 1 < len(names) else 0
            if used + width + 5 + reserve > available:
                break
            used += width + 5
            count += 1
        signature = tuple(names[:count]), len(names) - count, tuple(widths[:count])
        if signature == self._chips:
            return
        self._chips = signature
        while self.chip_row.count():
            item = self.chip_row.takeAt(0)
            if item.widget():
                item.widget().hide()
                item.widget().deleteLater()
        for name, width in zip(names[:count], widths):
            button = QPushButton(metrics.elidedText(name, Qt.ElideRight, width - 27) + " ×")
            button.setObjectName("playerChip")
            button.setFixedWidth(width)
            button.setToolTip(name)
            button.setAccessibleName(self.language.text("Remove target") + " " + name)
            button.clicked.connect(lambda _checked=False, n=name: self._change("remove", n))
            self.chip_row.addWidget(button)
        if count < len(names):
            more = QPushButton(f"+{len(names) - count}")
            more.setObjectName("playerChip")
            more.clicked.connect(self._edit)
            self.chip_row.addWidget(more)
        self.chip_row.addStretch(1)
        # A layout has no visibility of its own.
        for i in range(self.chip_row.count()):
            widget = self.chip_row.itemAt(i).widget()
            if widget:
                widget.show()

    def _edit(self):
        if not self.safety:
            return
        dialog = self._dialog = PlayerDialog(self.language, self)
        dialog.setWindowTitle(self.language.text("Stop list"))
        tr = self.language.text
        players, blocked, team, checks, undo = self.safety.display()
        dialog.list.populate(players, blocked)
        settings = QHBoxLayout()
        allies = QCheckBox(tr("Allies"))
        allies.setChecked(team)
        claims = QCheckBox(tr("Checks & roles"))
        claims.setChecked(checks)
        allies.clicked.connect(lambda value: self._change("auto_team", value))
        claims.clicked.connect(lambda value: self._change("auto_checks", value))
        settings.addWidget(allies)
        settings.addWidget(claims)
        settings.addStretch(1)
        dialog.root.insertLayout(0, settings)
        actions = QHBoxLayout()
        clear = QPushButton(tr("Clear"))
        clear.setEnabled(bool(blocked))
        clear.clicked.connect(lambda: self._change("clear"))
        restore = QPushButton(tr("Undo clearing the stop list"))
        restore.setEnabled(undo)
        restore.clicked.connect(lambda: self._change("undo"))
        reset = QPushButton(tr("Reset to defaults"))
        reset.clicked.connect(lambda: self._change("reset"))
        actions.addWidget(clear)
        actions.addWidget(restore)
        actions.addWidget(reset)
        dialog.root.addLayout(actions)
        dialog.root.addWidget(dialog.buttons)
        dialog.list.itemChanged.connect(self._item_changed)
        self._dialog_actions = (allies, claims, clear, restore)
        dialog.exec_()
        self._dialog = None
        self._dialog_actions = None
        dialog.deleteLater()

    def _item_changed(self, item):
        self._change("add" if item.checkState() == Qt.Checked else "remove", item.data(Qt.UserRole))

    def _change(self, action, value=None):
        if self.safety:
            self.safety.edit(self._party, action, value)
            self.refresh(self.safety, self._party)
            self.changed.emit()

    def refresh(self, safety, party):
        self.safety = safety
        data = safety.display()
        children = safety.display_children()
        shown = party, data, children
        if shown == self._shown:
            return
        self._party, self._shown = party, shown
        players, blocked, team, checks, undo = data
        tr = self.language.text
        self.title.setText(f"{tr('Stop list')} · {len(blocked)}")
        self.edit_button.setEnabled(bool(party))
        self._render_chips(blocked)
        self.child_note.setText("\n".join(
            f"{name} · {tr('Chat check · Boss’s child') if reported else tr('Boss’s child · City team')}"
            for name, reported in children
        ))
        self.child_note.setToolTip(tr("Stop-list protection depends on your role and the selected action."))
        self.child_note.setVisible(bool(children))
        if self._dialog:
            roster = self._dialog.list
            current = tuple(roster.item(i).data(Qt.UserRole) for i in range(roster.count()))
            if current != players:
                roster.populate(players, blocked)
                roster.filter_names(self._dialog.search.text())
            else:
                with QSignalBlocker(roster):
                    for i in range(roster.count()):
                        item = roster.item(i)
                        item.setCheckState(Qt.Checked if item.data(Qt.UserRole) in blocked else Qt.Unchecked)
            allies, claims, clear, restore = self._dialog_actions
            with QSignalBlocker(allies), QSignalBlocker(claims):
                allies.setChecked(team)
                claims.setChecked(checks)
            clear.setEnabled(bool(blocked))
            restore.setEnabled(undo)
