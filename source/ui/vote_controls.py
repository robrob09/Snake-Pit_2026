"""Compact party-level controls for the voting page."""

from PyQt5.QtCore import QSignalBlocker, Qt, pyqtSignal
from PyQt5.QtWidgets import (
    QCheckBox, QComboBox, QFrame, QHBoxLayout, QListWidget, QListView,
    QToolButton, QSizePolicy, QStyle, QVBoxLayout, QWidget,
)

ACTION_CAPTIONS = {
    "": "Any turn", "day": "Day", "boss": "Boss", "mafia": "Mafia", "commissioner": "Commissioner",
    "doctor": "Doctor", "maniac": "Maniac", "yakuza": "Yakuza", "sheriff": "Sheriff", "guard": "Guard",
    "lawyer": "Lawyer", "hooligan": "Hooligan",
}


class StopList(QFrame):
    changed = pyqtSignal()

    def __init__(self, language):
        super().__init__()
        self.language = language
        self.safety = None
        self._shown = None
        self._party = ""
        self.setObjectName("sessionBlock")
        root = QVBoxLayout(self)
        root.setContentsMargins(8, 4, 8, 4)
        root.setSpacing(3)
        row = QHBoxLayout()
        row.setSpacing(5)
        root.addLayout(row)
        self.title = QToolButton()
        self.title.setCheckable(True)
        self.title.toggled.connect(self._expand)
        self.title.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.title.setStyleSheet("QToolButton { padding: 3px; }")
        row.addWidget(self.title, 5)
        self.add = QComboBox()
        self.add.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.add.setMinimumContentsLength(2)
        self.add.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.add.activated.connect(self._add)
        row.addWidget(self.add, 4)
        self.clear = QToolButton()
        self.clear.setFixedWidth(self.clear.fontMetrics().height() + 8)
        self.clear.clicked.connect(lambda: self._change("clear"))
        row.addWidget(self.clear)
        self.undo = QToolButton()
        self.undo.setText("↶")
        self.undo.setFixedWidth(self.clear.width())
        self.undo.clicked.connect(lambda: self._change("undo"))
        row.addWidget(self.undo)

        self.names = QListWidget()
        self.names.setFlow(QListView.LeftToRight)
        self.names.setWrapping(False)
        self.names.setHorizontalScrollMode(QListWidget.ScrollPerPixel)
        self.names.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.names.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        scroll_height = self.style().pixelMetric(QStyle.PM_ScrollBarExtent)
        self.names.setFixedHeight(self.names.fontMetrics().height() + scroll_height + 6)
        self.names.itemClicked.connect(lambda item: self._change("remove", item.data(Qt.UserRole)))
        self.names.hide()
        root.addWidget(self.names)

        self.settings = QWidget()
        switches = QVBoxLayout(self.settings)
        switches.setContentsMargins(0, 0, 0, 0)
        switches.setSpacing(3)
        self.checks = QCheckBox()
        self.team = QCheckBox()
        for box, action in ((self.team, "auto_team"), (self.checks, "auto_checks")):
            box.setChecked(True)
            switches.addWidget(box)
            box.clicked.connect(lambda value, action=action: self._change(action, value))
        self.settings.hide()
        root.addWidget(self.settings)
        language.changed.connect(self.retranslate)
        self.retranslate()

    def _expand(self, checked):
        self.settings.setVisible(checked)
        self._label()

    def _label(self):
        arrow = "▾" if self.title.isChecked() else "▸"
        self.title.setText(f"{arrow} {self.language.text('Stop list')} · {self.names.count()}")

    def _add(self, index):
        if index > 0:
            self._change("add", self.add.itemText(index))
        self.add.setCurrentIndex(0)

    def _change(self, action, value=None):
        if self.safety:
            self.safety.edit(self._party, action, value)
            self.refresh(self.safety, self._party)
            self.changed.emit()

    def retranslate(self):
        tr = self.language.text
        self.title.setToolTip(tr("Automatic protection settings"))
        self.team.setText(tr("Allies"))
        self.team.setToolTip(tr("Add visible teammates"))
        self.checks.setText(tr("Checks & roles"))
        self.checks.setToolTip(tr("Add citizen checks and role claims"))
        self.clear.setText("×")
        self.clear.setToolTip(tr("Clear"))
        self.clear.setAccessibleName(self.clear.toolTip())
        self.undo.setToolTip(tr("Undo clearing the stop list"))
        self.undo.setAccessibleName(self.undo.toolTip())
        self.names.setToolTip(tr("Click a name to remove it"))
        self.add.setAccessibleName(tr("Add to stop list"))
        self._label()
        self._shown = None
        if self.safety:
            self.refresh(self.safety, self._party)

    def refresh(self, safety, party):
        self.safety = safety
        data = safety.display()
        if self._shown == (party, data):
            return
        self._party = party
        self._shown = party, data
        players, blocked, team, checks, undo = data
        for box, checked in ((self.team, team), (self.checks, checks)):
            box.setChecked(checked)
        with QSignalBlocker(self.add):
            self.add.clear()
            self.add.addItem(self.language.text("+ Player"))
            self.add.addItems([player for player in players if player not in blocked])
        self.names.clear()
        for index, name in enumerate(blocked):
            self.names.addItem(name + "  ×  ")
            item = self.names.item(index)
            item.setData(Qt.UserRole, name)
            item.setToolTip(self.language.text("Click a name to remove it"))
        self.names.setVisible(bool(blocked))
        self.clear.setEnabled(bool(blocked))
        self.undo.setEnabled(undo)
        self._label()
