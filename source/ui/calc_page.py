from html import escape

from PyQt5.QtCore import QAbstractTableModel, QModelIndex, QRegularExpression, QSignalBlocker, QTimer, Qt, pyqtSignal
from PyQt5.QtGui import QBrush, QColor, QFont, QFontMetrics, QPalette, QRegularExpressionValidator
from PyQt5.QtWidgets import (
    QAbstractItemView, QComboBox, QHBoxLayout, QHeaderView, QLineEdit, QPushButton, QStyle,
    QStyledItemDelegate, QStyleOptionViewItem, QTableView, QVBoxLayout, QWidget,
)

from core.calc import CalcView
from core.messages import Message

from .controls import PopupComboBox
from .game_status import ROLE_NAMES, set_game_status
from .language import Language, MessageLabel


COLUMNS = ("Player", "Lives")
PLAYER_ROLE = Qt.UserRole + 1
EMOJI_FONT = "Segoe UI Emoji"
STATUS_MARKS = {"jailed": "#", "dead": "⚰️", "timeout": "🕒", "left": "—"}
STATUS_LABELS = {
    "jailed": "Jailed",
    "dead": "Dead",
    "timeout": "Timed out",
    "left": "Left the party",
    "pending_jail": "Awaiting jail",
}
ROLE_TINTS = {
    **dict.fromkeys(("mafia", "boss", "hooligan", "lawyer"), QColor(220, 56, 69, 48)),
    **dict.fromkeys(("citizen", "commissioner", "sergeant", "sheriff", "guard", "child", "doctor"), QColor(46, 112, 222, 48)),
    **dict.fromkeys(("yakuza", "ninja", "samurai"), QColor(130, 83, 191, 48)),
    "maniac": QColor(161, 66, 191, 48),
}
MESSAGES = {
    "loading": "Loading party…",
    "incomplete": "The log is incomplete. Daytime lives are unknown.",
    "unsupported": "Starting lives are unknown for this game format.",
    "unavailable": "The log is temporarily unavailable.",
    "not_found": "Party log not found.",
    "wrong_street": "Calc supports Twilight Alley parties.",
    "stale": "The log is out of date.",
    "finished": "Party finished.",
    "stopped": "Party stopped.",
}


class _PlayerTableModel(QAbstractTableModel):
    def __init__(self, table, language):
        super().__init__(table)
        self.players = ()
        self.table = table
        self.language = language
        language.changed.connect(self._retranslate)

    def _retranslate(self):
        self.headerDataChanged.emit(Qt.Horizontal, 0, len(COLUMNS) - 1)
        self._refresh_cells()

    def _refresh_cells(self):
        if self.players:
            self.dataChanged.emit(self.index(0, 0), self.index(len(self.players) - 1, len(COLUMNS) - 1))

    def set_players(self, players):
        if self.players == players:
            return
        if tuple(player.name for player in self.players) != tuple(player.name for player in players):
            self.beginResetModel()
            self.players = players
            self.endResetModel()
        else:
            self.players = players
            self._refresh_cells()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.players)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(COLUMNS)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and 0 <= section < len(COLUMNS):
            if role == Qt.DisplayRole:
                return self.language.text(COLUMNS[section])
            if role == Qt.TextAlignmentRole:
                return Qt.AlignCenter if section == 1 else Qt.AlignLeft | Qt.AlignVCenter
        return None

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        player = self.players[index.row()]
        column = index.column()
        revealed_role = ROLE_NAMES.get(player.role)
        tr = self.language.text
        if role == Qt.DisplayRole:
            if column == 0:
                return player.name
            return STATUS_MARKS.get(player.status, "—" if player.hp is None else str(player.hp))
        if role == PLAYER_ROLE and column == 0:
            if revealed_role:
                return tr(revealed_role)
            return tr("Unrevealed") if player.status in STATUS_MARKS else ""
        if role == Qt.TextAlignmentRole and column == 1:
            return Qt.AlignCenter
        if role == Qt.BackgroundRole and player.status in STATUS_MARKS:
            tint = ROLE_TINTS.get(player.role)
            return QBrush(tint) if tint is not None else None
        if role == Qt.FontRole and (player.hp == 0 or player.status in STATUS_MARKS):
            font = QFont(self.table.font())
            if font.pointSizeF() > 0:
                font.setPointSizeF(font.pointSizeF() * 0.95)
            else:
                font.setPixelSize(max(1, round(font.pixelSize() * 0.95)))
            font.setItalic(True)
            font.setBold(True)
            if column == 1 and player.status in ("dead", "timeout"):
                font.setFamily(EMOJI_FONT)
            return font
        if role in (Qt.ToolTipRole, Qt.AccessibleTextRole):
            parts = [player.name]
            if revealed_role:
                parts.append(tr(revealed_role))
            if player.status in STATUS_LABELS:
                parts.append(tr(STATUS_LABELS[player.status]))
            if player.hp is not None:
                parts.append(tr("Daytime lives: {hp}", hp=player.hp))
            if role == Qt.ToolTipRole:
                return "<qt>" + "<br>".join(escape(part) for part in parts) + "</qt>"
            return ", ".join(parts)
        return None


class _PlayerDelegate(QStyledItemDelegate):
    GAP = 12
    PADDING = 7

    def sizeHint(self, option, index):
        size = super().sizeHint(option, index)
        font = index.data(Qt.FontRole) or option.font
        metrics = QFontMetrics(font)
        width = metrics.horizontalAdvance(index.data()) + 2 * self.PADDING
        if role := index.data(PLAYER_ROLE):
            width += self.GAP + metrics.horizontalAdvance(role)
        size.setWidth(width)
        return size

    def paint(self, painter, option, index):
        item = QStyleOptionViewItem(option)
        self.initStyleOption(item, index)
        nickname, item.text = item.text, ""
        style = item.widget.style()
        style.drawControl(QStyle.CE_ItemViewItem, item, painter, item.widget)

        rect = item.rect.adjusted(self.PADDING, 0, -self.PADDING, 0)
        metrics = item.fontMetrics
        labels = ((rect, nickname),)
        if role := index.data(PLAYER_ROLE):
            middle = rect.width() // 2
            role_start = min(
                max(middle, metrics.horizontalAdvance(nickname) + self.GAP),
                max(rect.width() // 3, rect.width() - metrics.horizontalAdvance(role)),
            )
            role_rect = rect.adjusted(role_start, 0, 0, 0)
            name_rect = rect.adjusted(0, 0, role_start - rect.width() - self.GAP, 0)
            labels = ((name_rect, nickname), (role_rect, role))
        painter.save()
        painter.setFont(item.font)
        for area, text in labels:
            if area.width() > 0:
                label = metrics.elidedText(text, Qt.ElideRight, area.width())
                style.drawItemText(painter, area, Qt.AlignLeft | Qt.AlignVCenter, item.palette, True, label, QPalette.Text)
        painter.restore()


class CalcPage(QWidget):
    party_selected = pyqtSignal(str)

    def __init__(self, language=None):
        super().__init__()
        self.language = language if language is not None else Language()
        self._view = CalcView((), "", (), "empty")
        self._picker_items = ()
        self._table_content_width = 0

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 12, 18, 12)
        root.setSpacing(4)
        self.party_picker = PopupComboBox()
        self.party_picker.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.party_picker.setMinimumContentsLength(10)
        self.party_picker.setMaxVisibleItems(10)
        self.party_picker.activated[int].connect(self._select_party)
        self.party_picker.popup_closed.connect(lambda: QTimer.singleShot(0, self._update_picker))
        header = QHBoxLayout()
        header.addWidget(self.party_picker)
        self.party_input = QLineEdit()
        self.party_input.setMaximumWidth(164)
        self.party_input.setValidator(QRegularExpressionValidator(QRegularExpression("[0-9]{1,20}"), self.party_input))
        header.addWidget(self.party_input)
        self.party_submit = QPushButton("✓")
        self.party_submit.setObjectName("calcOpenLog")
        self.party_submit.setFixedWidth(42)
        self.party_submit.setEnabled(False)
        self.party_input.textChanged.connect(self._update_submit_button)
        self.party_input.returnPressed.connect(self._submit_party)
        self.party_submit.clicked.connect(self._submit_party)
        header.addWidget(self.party_submit)
        header.addStretch(1)
        self.in_game_label = MessageLabel(self.language)
        self.in_game_label.setWordWrap(True)
        header.addWidget(self.in_game_label)
        root.addLayout(header)
        self.table = QTableView()
        self.table.setObjectName("calcPlayers")
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionMode(QAbstractItemView.NoSelection)
        self.table.setFocusPolicy(Qt.StrongFocus)
        self.table.setWordWrap(False)
        self.table.setTextElideMode(Qt.ElideRight)
        self.table.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.table.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.model = _PlayerTableModel(self.table, self.language)
        self.table.setModel(self.model)
        self.table.setItemDelegateForColumn(0, _PlayerDelegate(self.table))
        rows = self.table.verticalHeader()
        rows.hide()
        rows.setSectionResizeMode(QHeaderView.Fixed)
        emoji_font = QFont(self.table.font())
        emoji_font.setFamily(EMOJI_FONT)
        row_height = max(self.table.fontMetrics().height(), QFontMetrics(emoji_font).height()) + 6
        rows.setMinimumSectionSize(row_height)
        rows.setDefaultSectionSize(row_height)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        table_row = QHBoxLayout()
        table_row.setSpacing(0)
        table_row.addWidget(self.table, 1)
        table_row.addStretch()
        root.addLayout(table_row, 1)
        self.status_label = MessageLabel(self.language)
        self.status_label.setWordWrap(True)
        root.addWidget(self.status_label)
        root.addStretch()
        self.model.modelReset.connect(self._measure_table)
        self.model.dataChanged.connect(self._measure_table)
        self.model.headerDataChanged.connect(self._measure_table)
        self.set_presence_state({})
        self.present(self._view)
        self.language.changed.connect(self._retranslate)
        self._retranslate()
        self._measure_table()

    def _measure_table(self):
        header = self.table.horizontalHeader()
        self._table_content_width = sum(
            max(header.sectionSizeHint(column), self.table.sizeHintForColumn(column))
            for column in range(len(COLUMNS))
        ) + 2 * self.table.frameWidth() + self.table.verticalScrollBar().sizeHint().width()
        rows = self.table.verticalHeader()
        height = header.sizeHint().height() + max(rows.length(), rows.defaultSectionSize()) + 2 * self.table.frameWidth()
        self.table.setMaximumHeight(height)
        self._fit_table_width()

    def _fit_table_width(self):
        margins = self.layout().contentsMargins()
        available = max(0, self.width() - margins.left() - margins.right())
        self.table.setMaximumWidth(min(available, max(round(available * 2 / 3), self._table_content_width)))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_table_width()

    def _retranslate(self):
        tr = self.language.text
        self.party_picker.setAccessibleName(tr("Twilight Alley party"))
        self.party_input.setPlaceholderText(tr("Party number"))
        self.party_input.setAccessibleName(tr("Party number"))
        self.party_submit.setAccessibleName(tr("Open log"))
        self.party_submit.setToolTip(tr("Open log"))
        self.in_game_label.setToolTip(tr("Round-trip time to the game server"))
        self.table.setAccessibleName(tr("Daytime lives of players"))
        self._update_picker()

    def _select_party(self, index):
        value = self.party_picker.itemData(index)
        if value:
            self.party_selected.emit(value)

    def _entered_party_id(self):
        return self.party_input.text().lstrip("0") if self.party_input.hasAcceptableInput() else ""

    def _update_submit_button(self):
        self.party_submit.setEnabled(bool(self._entered_party_id()))

    def _submit_party(self):
        if party_id := self._entered_party_id():
            self.party_input.clear()
            self.party_selected.emit(party_id)

    def _update_picker(self):
        if self.party_picker.popup_open:
            return
        tr = self.language.text
        items = []
        for party in self._view.parties:
            vip = f" {tr('VIP')}" if party.vip else ""
            items.append((f"№{party.game_id}{vip}", party.game_id))
        selected = self._view.game_id
        if selected and all(value != selected for _, value in items):
            items.append((f"№{selected}", selected))
        items = tuple(items)
        with QSignalBlocker(self.party_picker):
            if items != self._picker_items:
                self.party_picker.clear()
                for text, value in items:
                    self.party_picker.addItem(text, value)
                self._picker_items = items
            self.party_picker.setCurrentIndex(self.party_picker.findData(selected))
            self.party_picker.setEnabled(bool(items))

    def set_presence_state(self, state):
        set_game_status(
            self.in_game_label, state.get("in_game", False), state.get("ping_ms"),
            separator="  ", show_missing_ping=False,
        )

    def set_status(self, text, is_error=False):
        self.status_label.setVisible(bool(text))
        self.status_label.set_message(text)
        style = "color: #9f2626;" if is_error else ""
        if self.status_label.styleSheet() != style:
            self.status_label.setStyleSheet(style)

    def begin_selection(self, game_id):
        if not game_id or game_id != self._view.game_id or self._view.status in {"not_found", "wrong_street", "unavailable"}:
            self.present(CalcView(self._view.parties, game_id, (), "loading"))

    def present(self, view):
        if view.game_id != self._view.game_id:
            self.table.scrollToTop()
        self._view = view
        self._update_picker()
        self.model.set_players(view.players)
        self.table.setVisible(bool(view.players))
        messages = (
            MESSAGES.get(view.status),
            "Some hits in the log could not be matched to the roster." if view.unmatched_damage else None,
            "The party list is out of date." if view.catalogue_stale else None,
        )
        message = ""
        for text in filter(None, messages):
            message = Message("{first} {second}", first=message, second=Message(text)) if message else Message(text)
        self.set_status(message, is_error=view.status in {"not_found", "wrong_street", "unavailable"})

    def reset(self):
        self.party_picker.hidePopup()
        self.party_input.clear()
        self.set_presence_state({})
        self.present(CalcView((), "", (), "empty"))
