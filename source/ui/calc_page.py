from html import escape

from PyQt5.QtCore import (
    QAbstractTableModel, QElapsedTimer, QEvent, QModelIndex, QPersistentModelIndex,
    QTimer, Qt, pyqtSignal,
)
from PyQt5.QtGui import QBrush, QColor, QFont, QFontMetrics, QPalette
from PyQt5.QtWidgets import (
    QAbstractItemView, QHBoxLayout, QHeaderView, QMenu, QSizePolicy, QStyle,
    QStyledItemDelegate, QStyleOptionViewItem, QTableView, QToolTip, QVBoxLayout, QWidget,
)

from core.calc import CalcView
from core.messages import Message
from core.log_parser import clean
from core.player_marks import MARK_LABELS, MARK_SHORT, ROLE_FACTIONS, PlayerMarks

from .controls import PartySelector
from .game_status import ROLE_NAMES, set_game_status
from .language import Language, MessageLabel


COLUMNS = ("Player", "Lives")
PLAYER_ROLE = Qt.UserRole + 1
MAX_NICKNAME_EXPANSION = 96  # Logical pixels beyond the usual two-thirds table width.
SHORT_RUSSIAN_ROLES = {"citizen": "Честный", "child": "ВДБ"}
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
    "citizen": QColor(46, 112, 222, 48),
    "mafia": QColor(220, 56, 69, 48),
    "maniac": QColor(130, 83, 191, 48),
    "yakuza": QColor(211, 170, 53, 48),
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
        self.marks = {}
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

    def set_marks(self, marks):
        self.marks = marks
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
        mark = self.marks.get(clean(player.name).casefold(), "")
        if role == Qt.DisplayRole:
            if column == 0:
                return player.name
            return STATUS_MARKS.get(player.status, "—" if player.hp is None else str(player.hp))
        if role == PLAYER_ROLE and column == 0:
            if self.language.code == "ru" and player.role in SHORT_RUSSIAN_ROLES:
                result = SHORT_RUSSIAN_ROLES[player.role]
            elif revealed_role:
                result = tr(revealed_role)
            else:
                result = tr("Unrevealed") if player.status in STATUS_MARKS else ""
            if mark in MARK_SHORT:
                index = 1 if self.language.code == "ru" else 0
                personal = tr("Mark: {mark}", mark=MARK_SHORT[mark][index])
                result = f"{result} · {personal}" if result else personal
            return result
        if role == Qt.TextAlignmentRole and column == 1:
            return Qt.AlignCenter
        if role == Qt.BackgroundRole and player.status in STATUS_MARKS:
            tint = ROLE_TINTS.get(ROLE_FACTIONS.get(player.role))
            if tint is not None:
                return QBrush(tint)
        if role == Qt.BackgroundRole and mark in ROLE_TINTS:
            return QBrush(ROLE_TINTS[mark])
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
            if mark in MARK_LABELS:
                parts.append(tr("Your mark: {mark}", mark=tr(MARK_LABELS[mark])))
            if player.status in STATUS_LABELS:
                parts.append(tr(STATUS_LABELS[player.status]))
            if player.hp is not None:
                parts.append(tr("Daytime lives: {hp}", hp=player.hp))
            if role == Qt.ToolTipRole:
                return "<qt>" + "<br>".join(escape(part) for part in parts) + "</qt>"
            return ", ".join(parts)
        return None


class _PlayerDelegate(QStyledItemDelegate):
    GAP = 9
    PADDING = 7
    SCROLL_PAUSE_MS = 550
    SCROLL_SPEED = 48  # Logical pixels per second.

    def __init__(self, table):
        super().__init__(table)
        self.table = table
        self.viewport = table.viewport()
        self.role_width = 0
        self._hover_pos = None
        self._hover_index = QPersistentModelIndex()
        self._hover_time = QElapsedTimer()
        self._timer = QTimer(self, interval=25)
        self._timer.timeout.connect(self._update_hover_cell)
        self.viewport.setMouseTracking(True)
        self.viewport.installEventFilter(self)
        table.verticalScrollBar().valueChanged.connect(self.update_hover)
        table.horizontalHeader().sectionResized.connect(self.update_hover)

    def _metrics(self, index):
        return QFontMetrics(index.data(Qt.FontRole) or self.table.font(), self.table)

    @staticmethod
    def _text_width(metrics, text):
        return metrics.size(Qt.TextSingleLine, text).width()

    def measure_roles(self):
        model = self.table.model()
        widths = []
        for row in range(model.rowCount()):
            index = model.index(row, 0)
            if role := index.data(PLAYER_ROLE):
                widths.append(self._text_width(self._metrics(index), role))
        self.role_width = max(widths, default=0)

    def sizeHint(self, option, index):
        size = super().sizeHint(option, index)
        width = self._text_width(self._metrics(index), index.data()) + 2 * self.PADDING
        if index.data(PLAYER_ROLE):
            width += self.GAP + self.role_width
        size.setWidth(width)
        return size

    def _label_rects(self, cell, has_role):
        rect = cell.adjusted(self.PADDING, 0, -self.PADDING, 0)
        if not has_role:
            return rect, None
        role_width = min(self.role_width, max(0, rect.width() * 2 // 3 - self.GAP))
        name_rect = rect.adjusted(0, 0, -role_width - self.GAP, 0)
        role_rect = rect.adjusted(rect.width() - role_width, 0, 0, 0)
        return name_rect, role_rect

    def eventFilter(self, watched, event):
        if watched is self.viewport:
            if event.type() == QEvent.MouseMove:
                self._hover_pos = event.pos()
                self.update_hover()
            elif event.type() in (QEvent.Leave, QEvent.Hide):
                self._hover_pos = None
                self.update_hover()
        return super().eventFilter(watched, event)

    def update_hover(self):
        index = QModelIndex()
        if self._hover_pos is not None:
            candidate = self.table.indexAt(self._hover_pos)
            if candidate.column() == 0:
                name_rect, _ = self._label_rects(self.table.visualRect(candidate), bool(candidate.data(PLAYER_ROLE)))
                if name_rect.contains(self._hover_pos) and (
                    self._text_width(self._metrics(candidate), candidate.data()) > name_rect.width()
                ):
                    index = candidate
        previous = QModelIndex(self._hover_index)
        if previous == index and self._timer.isActive() == index.isValid():
            return
        self._hover_index = QPersistentModelIndex(index)
        self._timer.stop()
        if previous.isValid():
            self.table.update(previous)
        if index.isValid():
            QToolTip.hideText()
            self._hover_time.start()
            self._timer.start()
            self.table.update(index)

    def _update_hover_cell(self):
        self.table.update(QModelIndex(self._hover_index))

    def helpEvent(self, event, view, option, index):
        if index == self._hover_index:
            return True
        return super().helpEvent(event, view, option, index)

    def _scroll_offset(self, overflow):
        travel_ms = overflow * 1000 / self.SCROLL_SPEED
        elapsed = self._hover_time.elapsed() % (travel_ms + 2 * self.SCROLL_PAUSE_MS)
        distance = max(0, elapsed - self.SCROLL_PAUSE_MS) * self.SCROLL_SPEED / 1000
        return min(overflow, round(distance))

    def paint(self, painter, option, index):
        item = QStyleOptionViewItem(option)
        self.initStyleOption(item, index)
        nickname, item.text = item.text, ""
        style = item.widget.style()
        style.drawControl(QStyle.CE_ItemViewItem, item, painter, item.widget)

        metrics = item.fontMetrics
        role = index.data(PLAYER_ROLE)
        name_rect, role_rect = self._label_rects(item.rect, bool(role))
        painter.save()
        painter.setFont(item.font)
        if role_rect is not None:
            self._draw_label(painter, item, role_rect, role)
        if name_rect.width() > 0:
            width = self._text_width(metrics, nickname)
            if index == self._hover_index and width > name_rect.width():
                offset = self._scroll_offset(width - name_rect.width())
                painter.setClipRect(name_rect, Qt.IntersectClip)
                text_rect = name_rect.translated(-offset, 0)
                text_rect.setWidth(width)
                self._draw_label(painter, item, text_rect, nickname, elide=False)
            else:
                self._draw_label(painter, item, name_rect, nickname)
        painter.restore()

    @staticmethod
    def _draw_label(painter, item, rect, text, *, elide=True):
        if rect.width() > 0:
            if elide:
                text = item.fontMetrics.elidedText(text, Qt.ElideRight, rect.width())
            flags = Qt.AlignLeft | Qt.AlignAbsolute | Qt.AlignVCenter | Qt.TextSingleLine
            item.widget.style().drawItemText(painter, rect, flags, item.palette, True, text, QPalette.Text)


class _MarkTable(QTableView):
    mark_requested = pyqtSignal(QModelIndex)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space, Qt.Key_Menu) and self.currentIndex().isValid():
            self.mark_requested.emit(self.currentIndex())
            event.accept()
        else:
            super().keyPressEvent(event)


class CalcPage(QWidget):
    party_selected = pyqtSignal(str)

    @property
    def party_id(self):
        return self._view.game_id

    def __init__(self, language=None, player_marks=None):
        super().__init__()
        self.language = language if language is not None else Language()
        self.player_marks = player_marks if player_marks is not None else PlayerMarks()
        self.player_marks.changed.connect(self._marks_changed)
        self._view = CalcView((), "", (), "empty")
        self._table_content_width = 0

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 5, 18, 5)
        root.setSpacing(3)
        header = self.party_controls = PartySelector(self.language, "Twilight Alley party")
        self.party_picker, self.party_input, self.party_submit = header.picker, header.field, header.submit
        header.party_selected.connect(self.party_selected)
        header.row.addStretch(1)
        self.in_game_label = MessageLabel(self.language)
        self.in_game_label.setWordWrap(True)
        header.row.addWidget(self.in_game_label)
        root.addWidget(header)
        self.mark_hint = MessageLabel(self.language)
        self.mark_hint.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.mark_hint.set_message("Click a player to change their mark.")
        root.addWidget(self.mark_hint)
        self.table = _MarkTable()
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
        self.table.clicked.connect(self._open_mark_menu)
        self.table.mark_requested.connect(self._open_mark_menu)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(lambda point: self._open_mark_menu(self.table.indexAt(point)))
        self.mark_menu = QMenu(self.table)
        self._player_delegate = _PlayerDelegate(self.table)
        self.table.setItemDelegateForColumn(0, self._player_delegate)
        rows = self.table.verticalHeader()
        rows.hide()
        rows.setSectionResizeMode(QHeaderView.Fixed)
        emoji_font = QFont(self.table.font())
        emoji_font.setFamily(EMOJI_FONT)
        # Leave room for 22 players at 720p even with Qt's larger Linux fonts.
        text_height = max(self.table.fontMetrics().height(), QFontMetrics(emoji_font).height())
        row_height = max(text_height + 1, min(text_height + 6, 25))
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
        self._player_delegate.measure_roles()
        header = self.table.horizontalHeader()
        self._table_content_width = sum(
            max(header.sectionSizeHint(column), self.table.sizeHintForColumn(column))
            for column in range(len(COLUMNS))
        ) + 2 * self.table.frameWidth() + self.table.verticalScrollBar().sizeHint().width()
        rows = self.table.verticalHeader()
        height = header.sizeHint().height() + max(rows.length(), rows.defaultSectionSize()) + 2 * self.table.frameWidth()
        self.table.setMaximumHeight(height)
        self._fit_table_width()
        self._player_delegate.update_hover()

    def _fit_table_width(self):
        margins = self.layout().contentsMargins()
        available = max(0, self.width() - margins.left() - margins.right())
        usual_width = round(available * 2 / 3)
        needed_width = max(usual_width, self._table_content_width)
        self.table.setMaximumWidth(min(available, usual_width + MAX_NICKNAME_EXPANSION, needed_width))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_table_width()

    def _retranslate(self):
        tr = self.language.text
        self.in_game_label.setToolTip(tr("Round-trip time to the game server"))
        self.table.setAccessibleName(tr("Daytime lives of players"))

    def _marks_changed(self, party_id):
        if party_id == self.party_id:
            self.model.set_marks({name: mark for name, mark in self.player_marks.for_party(party_id).items()
                                  if mark in self._view.mark_options})

    def _open_mark_menu(self, index):
        if not index.isValid() or index.row() >= len(self.model.players) or not self.party_id:
            return
        player = self.model.players[index.row()]
        party_id = self.party_id
        current = self.player_marks.for_party(party_id).get(clean(player.name).casefold(), "")
        self.mark_menu.clear()
        self.mark_menu.addSection(player.name)
        for key, label in (("", "Remove mark"), *MARK_LABELS.items()):
            if key and key not in self._view.mark_options:
                continue
            action = self.mark_menu.addAction(self.language.text(label))
            action.setCheckable(True)
            action.setChecked(key == current)
            action.triggered.connect(lambda checked=False, value=key: self.player_marks.set(party_id, player.name, value))
        self.mark_menu.popup(self.table.viewport().mapToGlobal(self.table.visualRect(index).bottomLeft()))

    def set_presence_state(self, state):
        set_game_status(
            self.in_game_label, state.get("in_game", False), state.get("ping_ms"),
            show_missing_ping=False,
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
            self.mark_menu.hide()
        self._view = view
        self.party_controls.present(view.parties, view.game_id)
        self._marks_changed(view.game_id)
        self.model.set_players(view.players)
        self.table.setVisible(bool(view.players))
        self.mark_hint.setVisible(bool(view.players))
        status = view.status.removesuffix("_incomplete")
        messages = (
            MESSAGES.get(status),
            MESSAGES["incomplete"] if status != view.status else None,
            "Some hits in the log could not be matched to the roster." if view.unmatched_damage else None,
            "The party list is out of date." if view.catalogue_stale else None,
        )
        message = ""
        for text in filter(None, messages):
            message = Message("{first} {second}", first=message, second=Message(text)) if message else Message(text)
        self.set_status(message, is_error=view.status in {"not_found", "wrong_street", "unavailable"})

    def reset(self):
        self.party_controls.reset()
        self.set_presence_state({})
        self.present(CalcView((), "", (), "empty"))
