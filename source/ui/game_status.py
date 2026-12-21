from PyQt5.QtCore import QRect, QSize, Qt, pyqtSignal
from PyQt5.QtWidgets import QGridLayout, QHBoxLayout, QLabel, QSizePolicy, QSpinBox, QWidget

from core.log_parser import role_key
from core.messages import Message
from core.refresh import DEFAULT_REFRESH_MS, MAX_REFRESH_MS, REFRESH_STEP_MS
from .controls import ResponsiveRow
from .language import MessageLabel


ROLE_NAMES = {
    "child": "Boss’s child",
    "citizen": "Citizen",
    "sergeant": "Sergeant",
    "commissioner": "Commissioner",
    "mafia": "Mafia",
    "boss": "Boss",
    "doctor": "Doctor",
    "maniac": "Maniac",
    "hooligan": "Hooligan",
    "lawyer": "Lawyer",
    "sheriff": "Sheriff",
    "guard": "Bodyguard",
    "ninja": "Ninja",
    "samurai": "Samurai",
    "yakuza": "Yakuza",
}

LOCATIONS = {
    "Игровая площадь": "Game square",
    "Улица Крещения": "Baptism Street",
    "Улица Ожидания": "Waiting Street",
    "Сумеречный переулок": "Twilight Alley",
    "Улица Правосудия": "Justice Street",
    "Улица Восходящего Солнца": "Rising Sun Street",
}


class GameStatusLabel(MessageLabel):
    """Keep the presence indicator's layout independent of changing ping digits."""

    def __init__(self, language):
        super().__init__(language)
        self.setWordWrap(True)

    def _sample(self):
        return self._language.text("{status} · Ping {ping} ms", status=self._message.values["status"], ping=9999)

    def sizeHint(self):
        if not isinstance(self._message, Message):
            return super().sizeHint()
        metrics = self.fontMetrics()
        return QSize(metrics.horizontalAdvance(self._sample()) + 2, metrics.height())

    def minimumSizeHint(self):
        if not isinstance(self._message, Message):
            return super().minimumSizeHint()
        metrics = self.fontMetrics()
        # Reserve enough width for the number and its unit on a single line.
        unit = self._language.text("ms")
        return QSize(metrics.horizontalAdvance(f"9999 {unit}") + 2, metrics.height())

    def heightForWidth(self, width):
        if not isinstance(self._message, Message):
            return super().heightForWidth(width)
        metrics = self.fontMetrics()
        return metrics.boundingRect(QRect(0, 0, max(1, width), 0), Qt.TextWordWrap, self._sample()).height()


def set_game_status(label, in_game, ping_ms=None, *, show_missing_ping=True):
    color = "#1b5e20" if in_game else "#8a6d00"
    stylesheet = f"color: {color}; font-weight: 600;"
    if label.styleSheet() != stylesheet:
        label.setStyleSheet(stylesheet)
    status = "In game" if in_game else "Not in game"
    message = status
    if ping_ms is not None:
        message = Message("{status} · Ping {ping} ms", status=Message(status), ping=round(ping_ms))
    elif in_game and show_missing_ping:
        message = Message("{status} · Ping —", status=Message(status))
    label.set_message(message)


class GameStatusGrid(QWidget):
    interval_changed = pyqtSignal(int)

    def __init__(self, language):
        super().__init__()
        self.language = language
        self._location = ""
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setHorizontalSpacing(14)
        self.grid.setVerticalSpacing(8)

        self.in_game_label = GameStatusLabel(language)
        self.party_label = MessageLabel(language)
        self.role_label = MessageLabel(language)
        self.location_label = QLabel()
        for label in (self.in_game_label, self.party_label, self.role_label, self.location_label):
            label.setTextFormat(Qt.PlainText)
            label.setWordWrap(True)

        self.interval_block = ResponsiveRow()
        interval_value = QHBoxLayout()
        interval_value.setSpacing(8)
        self.interval_label = QLabel()
        self.interval_label.setWordWrap(True)
        self.interval_spin = QSpinBox()
        self.interval_spin.setRange(REFRESH_STEP_MS, MAX_REFRESH_MS)
        self.interval_spin.setSingleStep(REFRESH_STEP_MS)
        self.interval_spin.setValue(DEFAULT_REFRESH_MS)
        self.interval_spin.setMaximumWidth(120)
        self.interval_spin.lineEdit().setReadOnly(True)
        self.interval_spin.lineEdit().setFocusPolicy(Qt.NoFocus)
        self.interval_spin.valueChanged.connect(self.interval_changed.emit)
        self.interval_label.setBuddy(self.interval_spin)
        self.interval_block.row.addWidget(self.interval_label)
        self.interval_block.row.addLayout(interval_value)
        interval_value.addWidget(self.interval_spin)
        self.interval_unit = QLabel()
        interval_value.addWidget(self.interval_unit)
        self.interval_block.row.addStretch(1)

        self._compact = None
        self._arrange(True)
        language.changed.connect(self._retranslate)
        self._retranslate()

    def _retranslate(self):
        tr = self.language.text
        self.in_game_label.setToolTip(tr("Round-trip time to the game server"))
        self.interval_label.setText(tr("Refresh interval"))
        self.interval_unit.setText(tr("ms"))
        self._show_location()

    def set_party_details(self, in_party, party_id, role, location, role_color):
        self.party_label.set_message(Message("Party №{party}", party=party_id or "—") if in_party else "Not in party")
        if in_party:
            role = role or "—"
            known_role = ROLE_NAMES.get("child" if role.casefold() == "всб" else role_key(role))
            role_name = Message(known_role) if known_role else role
            self.role_label.set_message(Message("Role: {role}", role=role_name))
            role_style = f"color: {role_color}; font-weight: 600;"
        else:
            self.role_label.set_message("")
            role_style = ""
        if self.role_label.styleSheet() != role_style:
            self.role_label.setStyleSheet(role_style)
        self._location = location
        self._show_location()

    def _show_location(self):
        location = self._location or "—"
        if self.language.code == "en":
            place, separator, origin = location.partition(" (")
            location = LOCATIONS.get(place, place)
            if separator:
                origin = origin.removesuffix(")")
                location += f" ({LOCATIONS.get(origin, origin)})"
        self.location_label.setText(location)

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
