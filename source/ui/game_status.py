from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtWidgets import QGridLayout, QHBoxLayout, QLabel, QSizePolicy, QSpinBox, QWidget

from core.refresh import DEFAULT_REFRESH_MS, MAX_REFRESH_MS, REFRESH_STEP_MS


def set_game_status(label, in_game, ping_ms=None):
    color = "#1b5e20" if in_game else "#8a6d00"
    stylesheet = f"color: {color}; font-weight: 600;"
    if label.styleSheet() != stylesheet:
        label.setStyleSheet(stylesheet)
    text = "In game" if in_game else "Not in game"
    if ping_ms is not None:
        text += f" · Ping {round(ping_ms)} ms"
    elif in_game:
        text += " · Ping —"
    label.setText(text)


class GameStatusGrid(QWidget):
    interval_changed = pyqtSignal(int)

    def __init__(self):
        super().__init__()
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setHorizontalSpacing(14)
        self.grid.setVerticalSpacing(8)

        self.in_game_label = QLabel()
        self.in_game_label.setToolTip("HTTP round-trip time to the game server")
        self.party_label = QLabel()
        self.role_label = QLabel()
        self.location_label = QLabel("-")
        for label in (self.in_game_label, self.party_label, self.role_label, self.location_label):
            label.setTextFormat(Qt.PlainText)
            label.setWordWrap(True)

        self.interval_block = QWidget()
        interval_layout = QHBoxLayout(self.interval_block)
        interval_layout.setContentsMargins(0, 0, 0, 0)
        interval_layout.setSpacing(8)
        interval_label = QLabel("Refresh interval")
        interval_label.setWordWrap(True)
        self.interval_spin = QSpinBox()
        self.interval_spin.setRange(REFRESH_STEP_MS, MAX_REFRESH_MS)
        self.interval_spin.setSingleStep(REFRESH_STEP_MS)
        self.interval_spin.setValue(DEFAULT_REFRESH_MS)
        self.interval_spin.setMaximumWidth(120)
        self.interval_spin.lineEdit().setReadOnly(True)
        self.interval_spin.lineEdit().setFocusPolicy(Qt.NoFocus)
        self.interval_spin.valueChanged.connect(self.interval_changed.emit)
        interval_label.setBuddy(self.interval_spin)
        interval_layout.addWidget(interval_label)
        interval_layout.addWidget(self.interval_spin)
        interval_layout.addWidget(QLabel("ms"))
        interval_layout.addStretch(1)

        self._compact = None
        self._arrange(True)

    def _arrange(self, compact):
        if compact == self._compact:
            return
        self._compact = compact
        for field in (self.in_game_label, self.party_label, self.role_label, self.location_label, self.interval_block):
            self.grid.removeWidget(field)
        self.grid.addWidget(self.in_game_label, 0, 0)
        self.grid.addWidget(self.party_label, 0, 1)
        if compact:
            self.grid.addWidget(self.role_label, 1, 0, 1, 2)
            self.grid.addWidget(self.location_label, 2, 0, 1, 2)
            self.grid.addWidget(self.interval_block, 3, 0, 1, 2)
        else:
            self.grid.addWidget(self.role_label, 0, 2)
            self.grid.addWidget(self.interval_block, 1, 2)
            self.grid.addWidget(self.location_label, 1, 0, 1, 2)
        for column in range(3):
            self.grid.setColumnStretch(column, int(column < 2 or not compact))
        self.updateGeometry()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._arrange(event.size().width() < 720)
