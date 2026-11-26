from html import escape

from PyQt5.QtCore import QAbstractTableModel, QModelIndex, QTimer, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QFont
from PyQt5.QtWidgets import QAbstractItemView, QComboBox, QHeaderView, QLabel, QTableView, QVBoxLayout, QWidget

from core.calc import CalcView

from .controls import PopupComboBox
from .game_status import set_game_status


ROLE_LABELS = {
    "child": "Внебрачное дитя босса",
    "citizen": "Честный житель",
    "sergeant": "Сержант",
    "commissioner": "Комиссар",
    "mafia": "Мафия",
    "boss": "Босс",
    "doctor": "Врач",
    "maniac": "Маньяк",
}
ROLE_COLORS = {
    "child": "#2e7d32",
    "citizen": "#2e7d32",
    "sergeant": "#2e7d32",
    "commissioner": "#2e7d32",
    "mafia": "#8e3b46",
    "boss": "#8e3b46",
    "doctor": "#2e7d32",
    "maniac": "#6d4c9a",
}
STATUS_MARKS = {"jailed": "#", "dead": "⚰️", "timeout": "🕒", "left": "—"}
STATUS_LABELS = {
    "jailed": "В тюрьме",
    "dead": "Убит",
    "timeout": "Тайм-аут",
    "left": "Вышел из партии",
    "pending_jail": "Ожидает посадки",
}
MESSAGES = {
    "loading": "Загрузка партии…",
    "empty": "Нет активных партий Сумрака.",
    "incomplete": "Лог неполный. Дневные жизни пока неизвестны.",
    "unsupported": "Стартовый запас жизней для этого формата неизвестен.",
    "unavailable": "Лог временно недоступен.",
    "stale": "Последний снимок. Обновление лога задерживается.",
    "finished": "Партия завершена.",
    "stopped": "Партия остановлена.",
}


class _PlayerTableModel(QAbstractTableModel):
    def __init__(self, table):
        super().__init__(table)
        self.players = ()
        self.table = table

    def set_players(self, players):
        if self.players == players:
            return
        if tuple(player.name for player in self.players) != tuple(player.name for player in players):
            self.beginResetModel()
            self.players = players
            self.endResetModel()
        else:
            self.players = players
            self.dataChanged.emit(self.index(0, 0), self.index(len(players) - 1, 1))

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.players)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else 2

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and role == Qt.DisplayRole:
            return ("Игрок", "HP")[section]
        return None

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        player = self.players[index.row()]
        health_column = index.column() == 1
        if role == Qt.DisplayRole:
            if not health_column:
                return player.name
            return STATUS_MARKS.get(player.status, "—" if player.hp is None else str(player.hp))
        if role == Qt.TextAlignmentRole and health_column:
            return Qt.AlignCenter
        if role == Qt.BackgroundRole:
            if player.status == "pending_jail":
                return QColor("#e5e7eb")
            if color := ROLE_COLORS.get(player.role):
                shade = QColor(color)
                shade.setAlpha(42)
                return shade
        if role == Qt.FontRole and health_column:
            if player.status == "pending_jail":
                font = QFont(self.table.font())
                font.setBold(True)
                return font
            if player.status in ("dead", "timeout"):
                font = QFont(self.table.font())
                font.setFamily("Segoe UI Emoji")
                return font
        if role in (Qt.ToolTipRole, Qt.AccessibleTextRole):
            parts = [player.name]
            if player.role in ROLE_LABELS:
                parts.append(ROLE_LABELS[player.role])
            if player.status in STATUS_LABELS:
                parts.append(STATUS_LABELS[player.status])
            if player.hp is not None:
                parts.append(f"Дневные жизни: {player.hp}")
            if role == Qt.ToolTipRole:
                return "<qt>" + "<br>".join(escape(part) for part in parts) + "</qt>"
            return ", ".join(parts)
        return None


class CalcPage(QWidget):
    party_selected = pyqtSignal(str)

    def __init__(self):
        super().__init__()
        self._view = CalcView((), "", (), "empty")
        self._manual_id = ""
        self._picker_items = ()

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 12, 18, 12)
        root.setSpacing(8)
        self.party_picker = PopupComboBox()
        self.party_picker.setAccessibleName("Партия Сумрака")
        self.party_picker.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.party_picker.setMinimumContentsLength(18)
        self.party_picker.setMaxVisibleItems(10)
        self.party_picker.activated[int].connect(self._select_party)
        self.party_picker.popup_closed.connect(lambda: QTimer.singleShot(0, self._update_picker))
        root.addWidget(self.party_picker)

        self.in_game_label = QLabel()
        self.in_game_label.setToolTip("HTTP round-trip time to the game server")
        root.addWidget(self.in_game_label)
        self.status_label = QLabel()
        self.status_label.setTextFormat(Qt.PlainText)
        self.status_label.setWordWrap(True)
        root.addWidget(self.status_label)

        self.table = QTableView()
        self.table.setObjectName("calcPlayers")
        self.table.setAccessibleName("Дневные жизни игроков")
        self.table.setSelectionMode(QAbstractItemView.NoSelection)
        self.table.setFocusPolicy(Qt.StrongFocus)
        self.table.setTextElideMode(Qt.ElideRight)
        self.table.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.table.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.model = _PlayerTableModel(self.table)
        self.table.setModel(self.model)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        root.addWidget(self.table, 1)
        self.set_presence_state({})
        self.present(self._view, "")

    def _select_party(self, index):
        value = self.party_picker.itemData(index)
        if value is not None:
            self.party_selected.emit(value)

    def _update_picker(self):
        if self.party_picker.popup_open:
            return
        auto = "Авто"
        if not self._manual_id and self._view.game_id:
            auto += f" · №{self._view.game_id}"
        items = [(auto, "")]
        for party in self._view.parties:
            vip = " · VIP" if party.vip else ""
            items.append((f"№{party.game_id} · {party.started_at:%H:%M}{vip}", party.game_id))
        if self._manual_id and all(value != self._manual_id for _, value in items):
            items.append((f"№{self._manual_id}", self._manual_id))
        items = tuple(items)
        if items != self._picker_items:
            self.party_picker.clear()
            for text, value in items:
                self.party_picker.addItem(text, value)
            self._picker_items = items
        self.party_picker.setCurrentIndex(self.party_picker.findData(self._manual_id))

    def set_presence_state(self, state):
        set_game_status(self.in_game_label, state.get("in_game", False), state.get("ping_ms"))

    def set_status(self, text, is_error=False):
        self.status_label.setVisible(bool(text))
        self.status_label.setText(text)
        self.status_label.setStyleSheet("color: #9f2626;" if is_error else "")

    def begin_selection(self, manual_id):
        same_party = bool(manual_id) and manual_id == self._view.game_id
        self.present(
            CalcView(self._view.parties, manual_id, self._view.players if same_party else (), "loading"),
            manual_id,
        )

    def present(self, view, manual_id):
        if view.game_id != self._view.game_id:
            self.table.scrollToTop()
        self._view, self._manual_id = view, manual_id
        self._update_picker()
        self.model.set_players(view.players)
        message = MESSAGES.get(view.status, "")
        if view.catalogue_stale:
            message = " ".join(part for part in (message, "Список партий временно не обновляется.") if part)
        self.set_status(message, is_error=view.status == "unavailable")

    def reset(self):
        self.party_picker.hidePopup()
        self.set_presence_state({})
        self.present(CalcView((), "", (), "empty"), "")
