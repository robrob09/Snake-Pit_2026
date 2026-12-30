from html import escape
import re

from PyQt5.QtCore import QEasingCurve, QParallelAnimationGroup, QPropertyAnimation, QSize, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QFont, QIcon, QKeySequence, QPainter, QPen, QPixmap, QTextBlockFormat, QTextCharFormat, QTextOption
from PyQt5.QtWidgets import (
    QActionGroup, QCheckBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QLayout, QMenu, QScrollArea, QShortcut,
    QSizePolicy, QSplitter, QSplitterHandle, QTextEdit, QToolButton, QVBoxLayout, QWidget,
)

from core.live_log import ACTIVE_STATUSES, LiveLogView
from core.log_parser import STREETS, clean
from core.parties import TWILIGHT
from core.paths import get_resource_path
from core.player_marks import MARK_LABELS, MARK_SHORT, ROLE_FACTIONS, PlayerMarks
from .controls import PartySelector, scrollable_form
from .game_status import LOCATIONS, ROLE_NAMES
from .language import MessageLabel


_CHAT = {"chat", "private_chat"}
_MOVES = {
    "vote", "day_hit", "freeze", "freeze_failed", "thaw", "night_hit", "attack", "check", "heal",
    "guard", "lawyer", "hooligan", "whisper", "death", "jail", "automatic_jail", "timeout", "exit",
}
_RECIPIENT = re.compile(r"\b(?:to|private|phone|whisper)\s*\[([^\]\n]+)\]", re.I)
_AMOUNT = re.compile(r"\s([−–+-]?\d+)\.?$")
_STREETS = {STREETS[name.casefold()]: name for name in LOCATIONS if name.casefold() in STREETS}
_PLAYER_STATUSES = {
    "alive": "In game",
    "pending_jail": "Awaiting jail",
    "jailed": "In jail",
    "dead": "Died",
    "timeout": "Timed out",
    "left": "Left the game",
}
_ROLE_SHORT = {
    "citizen": ("Civ", "Мир"), "child": ("Kid", "Дит"), "mafia": ("Maf", "Маф"),
    "boss": ("Boss", "Босс"), "commissioner": ("Com", "Ком"), "sergeant": ("Sgt", "Серж"),
    "doctor": ("Doc", "Врач"), "maniac": ("Man", "Ман"), "hooligan": ("Hool", "Хул"),
    "lawyer": ("Law", "Адв"), "sheriff": ("Sher", "Шер"), "guard": ("Guard", "Охр"),
    "ninja": ("Nin", "Нин"), "samurai": ("Sam", "Сам"), "yakuza": ("Yak", "Як"),
}
_CARD_COLORS = {
    "": ("#ffffff", "#d5dfe6", "#e1e6eb", "#b2becb"),
    "citizen": ("#deebfd", "#92b8e4", "#c2d4eb", "#91a8c6"),
    "mafia": ("#fae1e3", "#dda1a6", "#e2bec4", "#c08991"),
    "maniac": ("#efe2fa", "#c3a7e0", "#d6c6e8", "#ad97cb"),
    "yakuza": ("#fff0c8", "#dcc17b", "#e5d5ad", "#b9a375"),
}
_MARK_COLORS = {
    "citizen": "#4c93ed", "mafia": "#e16a78", "maniac": "#a879dc", "yakuza": "#d9b346", "": "#a4afbd",
}
_PARTY_STATES = {"active": "In game", "finished": "Finished", "stopped": "Stopped"}
_MESSAGES = {
    "loading": "Opening party log…",
    "stale": "Showing the last received messages.",
    "unavailable": "Could not reach the log. Retrying…",
    "not_found": "Party log not found.",
    "finalizing": "Loading the final log…",
    "empty": "No current parties. You can open a log by number.",
}


def _highlights(message):
    if message.kind in _CHAT:
        return [match.span(1) for match in _RECIPIENT.finditer(message.text)]
    if message.kind not in _MOVES:
        return []
    ranges = []
    cursor = 0
    for name in (message.actor, message.target):
        if name and (match := re.compile(re.escape(name), re.I).search(message.text, cursor)):
            ranges.append(match.span())
            cursor = match.end()
    if message.kind in {"day_hit", "night_hit", "heal"} and (amount := _AMOUNT.search(message.text)):
        if amount.start(1) >= cursor:
            ranges.append(amount.span(1))
    return ranges


class _Transcript(QTextEdit):
    unread_changed = pyqtSignal(int)

    def __init__(self):
        super().__init__()
        self.setObjectName("liveTranscript")
        self.setReadOnly(True)
        self.setAcceptRichText(False)
        self.setFrameShape(QFrame.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setWordWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
        self.setMinimumHeight(44)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.document().setDocumentMargin(4)
        self._messages = ()
        self._unread = 0
        self._updating = False
        self.verticalScrollBar().valueChanged.connect(self._sync_end)

    def _near_end(self):
        bar = self.verticalScrollBar()
        return bar.maximum() - bar.value() < 28

    def _sync_end(self):
        if not self._updating and self._near_end():
            self._set_unread(0)

    def _set_unread(self, count):
        if self._unread != count:
            self._unread = count
            self.unread_changed.emit(count)

    def jump_to_end(self):
        self.verticalScrollBar().setValue(self.verticalScrollBar().maximum())
        self._set_unread(0)

    def resizeEvent(self, event):
        follow = bool(self._messages) and self._near_end()
        super().resizeEvent(event)
        if follow:
            self.jump_to_end()

    def set_messages(self, messages):
        if messages == self._messages:
            return
        bar = self.verticalScrollBar()
        previous_count = len(self._messages)
        previous_position = bar.value()
        follow = not previous_count or self._near_end()
        prefix = len(messages) >= previous_count and messages[:previous_count] == self._messages
        self._messages = messages
        self._updating = True
        if not prefix:
            self.clear()
        first = previous_count if prefix else 0
        cursor = self.textCursor()
        cursor.movePosition(cursor.End)
        cursor.beginEditBlock()
        for index in range(first, len(messages)):
            self._insert_message(cursor, messages[index], index > 0)
        cursor.endEditBlock()
        if follow:
            self.jump_to_end()
        else:
            bar.setValue(previous_position)
            # A correction can remove a previously highlighted unread row.
            unread = max(0, self._unread + len(messages) - previous_count)
            self._set_unread(0 if self._near_end() else unread)
        self._updating = False

    def _insert_message(self, cursor, message, new_block):
        block = QTextBlockFormat()
        block.setTopMargin(2)
        block.setBottomMargin(2)
        if message.clock:
            gutter = self.fontMetrics().horizontalAdvance("00:00") + 12
            tab = QTextOption.Tab()
            tab.position = gutter
            block.setTabPositions([tab])
            block.setLeftMargin(gutter)
            block.setTextIndent(-gutter)
        if message.kind == "turn":
            block.setBackground(QColor("#eef3f9"))
        if message.important:
            block.setBackground(QColor("#fff0ed"))
        if new_block:
            cursor.insertBlock(block)
        else:
            cursor.setBlockFormat(block)
        if message.clock:
            clock = QTextCharFormat()
            clock.setForeground(QColor("#526882"))
            cursor.insertText(message.clock + "\t", clock)
        body = QTextCharFormat()
        body.setForeground(QColor("#a32428" if message.important else "#243447"))
        bold = QTextCharFormat(body)
        bold.setFontWeight(QFont.DemiBold)
        if message.kind == "turn":
            cursor.insertText(message.text, bold)
            return
        if message.kind in _CHAT and message.actor:
            cursor.insertText(message.actor + " ", bold)
        offset = 0
        for start, end in _highlights(message):
            cursor.insertText(message.text[offset:start], body)
            cursor.insertText(message.text[start:end], bold)
            offset = end
        cursor.insertText(message.text[offset:], body)


class _ElidedLabel(QLabel):
    def __init__(self):
        super().__init__()
        self.full_text = ""
        self.setTextFormat(Qt.PlainText)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.setMinimumWidth(0)

    def set_full_text(self, text):
        self.full_text = text
        self.setToolTip(text)
        self.setAccessibleName(text)
        self._elide()

    def _elide(self):
        self.setText(self.fontMetrics().elidedText(self.full_text, Qt.ElideRight, max(0, self.contentsRect().width())))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._elide()


class _PlayerCard(QFrame):
    def __init__(self, language, on_mark):
        super().__init__()
        self.language = language
        self.on_mark = on_mark
        self.setObjectName("livePlayer")
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(1, 1, 4, 1)
        layout.setSpacing(4)
        self.role_button = QToolButton()
        self.role_button.setObjectName("livePlayerRole")
        self.role_button.setFixedWidth(47)
        self.role_button.setMinimumHeight(30)
        self.role_button.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Expanding)
        self.role_button.setIcon(QIcon(str(get_resource_path("resources/icons/down.svg"))))
        self.role_button.setIconSize(QSize(8, 8))
        self.role_button.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.role_button.setLayoutDirection(Qt.RightToLeft)
        self.role_button.setPopupMode(QToolButton.InstantPopup)
        self.menu = QMenu(self.role_button)
        self.menu.setObjectName("liveMarkMenu")
        self.menu.setMinimumWidth(174)
        self.role_button.setMenu(self.menu)
        self.mark_group = QActionGroup(self.menu)
        self.mark_group.setExclusive(True)
        self.menu.aboutToShow.connect(lambda: self.menu.setActiveAction(self.mark_group.checkedAction()))
        self.actions = {}
        for key in (*MARK_LABELS, ""):
            if not key:
                self.menu.addSeparator()
            action = self.menu.addAction("")
            dot = QPixmap(12, 12)
            dot.fill(Qt.transparent)
            painter = QPainter(dot)
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(_MARK_COLORS[key]))
            painter.drawEllipse(1, 1, 10, 10)
            painter.end()
            action.setIcon(QIcon(dot))
            action.setCheckable(True)
            self.mark_group.addAction(action)
            action.triggered.connect(lambda checked=False, value=key: self.on_mark(value))
            self.actions[key] = action
        self.name_label = _ElidedLabel()
        self.name_label.setObjectName("livePlayerName")
        self.meta_label = _ElidedLabel()
        self.meta_label.setObjectName("livePlayerMeta")
        self.extra_label = _ElidedLabel()
        self.extra_label.setObjectName("livePlayerMeta")
        self.freeze_badge = QFrame()
        self.freeze_badge.setObjectName("liveFreezeBadge")
        badge_layout = QHBoxLayout(self.freeze_badge)
        badge_layout.setContentsMargins(5, 1, 5, 1)
        badge_layout.setSpacing(3)
        flake = QPixmap(26, 26)
        flake.setDevicePixelRatio(2)
        flake.fill(Qt.transparent)
        painter = QPainter(flake)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(QColor("#22527c"), 1, Qt.SolidLine, Qt.RoundCap))
        painter.translate(6.5, 6.5)
        for _ in range(6):
            painter.drawLine(0, 0, 0, -5)
            painter.drawLine(0, -3, -2, -4)
            painter.drawLine(0, -3, 2, -4)
            painter.rotate(60)
        painter.end()
        frost_icon = QLabel()
        frost_icon.setPixmap(flake)
        badge_layout.addWidget(frost_icon)
        self.freeze_label = QLabel()
        self.freeze_label.setObjectName("liveFreezeText")
        self.freeze_label.setWordWrap(True)
        self.freeze_label.setTextFormat(Qt.PlainText)
        badge_layout.addWidget(self.freeze_label)
        details = QVBoxLayout()
        details.setContentsMargins(0, 2, 0, 2)
        details.setSpacing(1)
        details.addWidget(self.name_label)
        details.addWidget(self.meta_label)
        details.addWidget(self.extra_label)
        details.addWidget(self.freeze_badge, alignment=Qt.AlignLeft)
        details.addStretch()
        layout.addWidget(self.role_button)
        layout.addLayout(details, 1)

    def update_player(self, player, log, mark, lives_visible, freeze_visible, unique_freeze):
        if mark not in log.mark_options:
            mark = ""
        tr = self.language.text
        index = 1 if self.language.code == "ru" else 0
        short = lambda role: _ROLE_SHORT.get(role, ("?", "?"))[index]
        revealed = tr(ROLE_NAMES[player.role]) if player.role in ROLE_NAMES else ""
        role_text = short(player.role) if revealed else MARK_SHORT[mark][index] if mark else "?"
        self.role_button.setText(role_text)
        self.role_button.setAccessibleName(tr("Mark player {name}", name=player.name))
        self.role_button.setToolTip(" · ".join(filter(None, (
            tr("Role: {role}", role=revealed) if revealed else tr("Role unknown"),
            tr("Your mark: {mark}", mark=tr(MARK_LABELS[mark])) if mark else tr("No personal mark"),
            tr("Choose or remove a mark"),
        ))))
        self.actions[""].setText(tr("Remove mark"))
        for key, label in MARK_LABELS.items():
            self.actions[key].setText(tr(label))
        for key, action in self.actions.items():
            action.setVisible(not key or key in log.mark_options)
            action.setChecked(key == mark)
        self.name_label.set_full_text(player.name)
        status = tr(_PLAYER_STATUSES.get(player.status, "Status unknown"))
        if lives_visible and player.status in ACTIVE_STATUSES:
            status = f"♥ {player.hp if player.hp is not None else '—'} · {status}"
        self.meta_label.set_full_text(status)
        extra = [revealed] if revealed else []
        if mark:
            extra.append(tr("Mark: {mark}", mark=MARK_SHORT[mark][index]))
        self.extra_label.set_full_text(" · ".join(extra))
        self.extra_label.setVisible(bool(extra))
        frost = ""
        if freeze_visible and player.freeze == "confirmed":
            frost = tr("Frozen" if player.status in ACTIVE_STATUSES and not log.is_over else "Was frozen")
        elif freeze_visible and player.freeze == "possible":
            frost = tr("May be frozen" if player.status in ACTIVE_STATUSES else "May have been frozen")
        self.freeze_label.setText(frost)
        self.freeze_badge.setVisible(bool(frost))
        frost_background = "#c2e0fa" if unique_freeze else "#d1e8fc" if player.freeze == "confirmed" else "#e6f3ff"
        frost_border = "#27669e" if unique_freeze else "#3a78ac" if player.freeze == "confirmed" else "#6c9bc8"
        frost_line = "dashed" if player.freeze == "possible" else "solid"
        faction = ROLE_FACTIONS.get(player.role, mark)
        departed = player.status not in ACTIVE_STATUSES
        background, border, dim_background, dim_border = _CARD_COLORS[faction]
        if departed:
            background, border = dim_background, dim_border
        self.setProperty("faction", faction)
        self.setProperty("departed", departed)
        style = f"""
            QFrame#livePlayer {{ background: {background}; border: 1px solid {border}; border-radius: 8px; }}
            QToolButton#livePlayerRole {{ border-color: {border}; }}
            QFrame#liveFreezeBadge {{
                background: {frost_background}; border: 1px {frost_line} {frost_border}; border-radius: 5px;
            }}
            QLabel#liveFreezeText {{ color: #22527c; font-size: 11px; font-weight: 600; }}
        """
        if self.styleSheet() != style:
            self.setStyleSheet(style)


class _PlayerGrid(QWidget):
    MOVE_DURATION_MS = 180

    def __init__(self):
        super().__init__()
        self.setObjectName("livePlayers")
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setSpacing(3)
        self.cards = []
        self.columns = 0
        self._visible_cards = ()
        self._movement = QParallelAnimationGroup(self)
        self._movement.finished.connect(self._finish_movement)
        self._move_timer = QTimer(self, singleShot=True)
        self._move_timer.timeout.connect(self._start_movement)
        self._previous_positions = {}

    def set_cards(self, cards):
        self.cards = cards
        self.reflow()

    def _finish_movement(self):
        self.grid.invalidate()
        self.grid.activate()

    def reflow(self, previous_positions=None):
        columns = max(1, min(6, (self.width() + 5) // 165))
        visible = tuple(card for card in self.cards if not card.isHidden())
        if columns == self.columns and visible == self._visible_cards:
            return
        previous = previous_positions if self.isVisible() and columns == self.columns else None
        self._move_timer.stop()
        self._movement.stop()
        self._movement.clear()
        while self.grid.count():
            self.grid.takeAt(0)
        for column in range(6):
            self.grid.setColumnStretch(column, int(column < columns))
        for index, card in enumerate(visible):
            self.grid.addWidget(card, index // columns, index % columns)
        self.columns = columns
        self._visible_cards = visible
        self.grid.activate()
        self.updateGeometry()
        self._previous_positions = previous or {}
        if previous:
            # The next layout pass also adjusts row heights after a role is revealed.
            self._move_timer.start(0)

    def _start_movement(self):
        self.grid.activate()
        for card in self._visible_cards:
            start = self._previous_positions.get(card)
            end = card.pos()
            if start is None or start == end:
                continue
            animation = QPropertyAnimation(card, b"pos")
            animation.setDuration(self.MOVE_DURATION_MS)
            animation.setEasingCurve(QEasingCurve.OutCubic)
            animation.setStartValue(start)
            animation.setEndValue(end)
            self._movement.addAnimation(animation)
            if card.property("departed"):
                card.raise_()
            card.move(start)
        self._previous_positions = {}
        if self._movement.animationCount():
            self._movement.start()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.reflow()


class _LiveSplitterHandle(QSplitterHandle):
    def __init__(self, orientation, parent):
        super().__init__(orientation, parent)
        self.setCursor(Qt.SplitVCursor)
        self.setAccessibleName("Resize players and log")
        self.setAttribute(Qt.WA_Hover)

    def enterEvent(self, event):
        super().enterEvent(event)
        self.update()

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor("#7891ac" if self.underMouse() else "#b0c0d2"))
        painter.drawRoundedRect(self.width() // 2 - 22, self.height() // 2 - 2, 44, 4, 2, 2)


class _LiveSplitter(QSplitter):
    def createHandle(self):
        return _LiveSplitterHandle(self.orientation(), self)

    def minimumSizeHint(self):
        return QSize(0, 130)

    def sizeHint(self):
        return QSize(400, 420)


class LiveLogPage(QWidget):
    party_selected = pyqtSignal(str)
    retry_requested = pyqtSignal()

    def __init__(self, language, player_marks=None):
        super().__init__()
        self.language = language
        self.player_marks = player_marks if player_marks is not None else PlayerMarks()
        self.player_marks.changed.connect(self._marks_changed)
        self._manual_id = ""
        self._view = LiveLogView(())
        self._unread = 0
        self._player_rows = {}
        self._roster_touched = False
        self._split_initialized = False
        self._roster_size = None
        self._build_ui()
        self.language.changed.connect(self._retranslate)
        self._retranslate()
        self.present(self._view)

    @property
    def party_id(self):
        return self._view.game_id

    def _build_ui(self):
        root = scrollable_form(self)
        self.page_scroll = self.findChild(QScrollArea)
        self.page_scroll.setObjectName("livePageScroll")
        self.page_scroll.viewport().setObjectName("livePageViewport")
        self.page_scroll.widget().setObjectName("livePageBody")
        root.setContentsMargins(12, 7, 12, 9)
        root.setSpacing(4)
        self.party_controls = PartySelector(
            self.language, "Current parties", auto_choice=True, paste_link=True, party_label=self._party_label,
        )
        self.party_controls.row.setStretch(0, 1)
        self.party_controls.party_selected.connect(self.party_selected)
        self.party_controls.invalid_entry.connect(self._invalid_entry)
        self.party_controls.field.textChanged.connect(self._clear_input_error)
        root.addWidget(self.party_controls)
        self.input_status = MessageLabel(self.language)
        self.input_status.setObjectName("liveInputError")
        self.input_status.setWordWrap(True)
        self.input_status.hide()
        root.addWidget(self.input_status)

        self.context = QWidget()
        context = QHBoxLayout(self.context)
        context.setContentsMargins(3, 0, 3, 0)
        self.party_link = QLabel()
        self.party_link.setTextFormat(Qt.RichText)
        self.party_link.setTextInteractionFlags(Qt.TextBrowserInteraction)
        self.party_link.setOpenExternalLinks(True)
        context.addWidget(self.party_link)
        self.street = QLabel()
        self.street.setTextFormat(Qt.PlainText)
        self.street.setWordWrap(True)
        self.street.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        context.addWidget(self.street, 1)
        self.party_state = MessageLabel(self.language)
        self.party_state.setObjectName("livePartyState")
        context.addWidget(self.party_state)
        root.addWidget(self.context)

        status = QHBoxLayout()
        self.status_label = MessageLabel(self.language)
        self.status_label.setObjectName("liveStatus")
        self.status_label.setWordWrap(True)
        status.addWidget(self.status_label, 1)
        self.retry = QToolButton()
        self.retry.setObjectName("liveTextButton")
        self.retry.clicked.connect(self.retry_requested)
        status.addWidget(self.retry)
        root.addLayout(status)

        panes = _LiveSplitter(Qt.Vertical)
        self.splitter = panes
        panes.setObjectName("liveSplitter")
        panes.setHandleWidth(10)
        panes.setChildrenCollapsible(False)
        panes.splitterMoved.connect(self._splitter_moved)
        panes.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
        self._build_roster()
        panes.addWidget(self.roster)
        feed = QFrame()
        feed.setObjectName("livePanel")
        layout = QVBoxLayout(feed)
        layout.setContentsMargins(6, 3, 6, 5)
        layout.setSpacing(2)
        header = QHBoxLayout()
        self.feed_title = QLabel()
        self.feed_title.setObjectName("liveHeading")
        header.addWidget(self.feed_title, 1)
        self.important_only = QCheckBox()
        self.important_only.toggled.connect(self._filter_changed)
        header.addWidget(self.important_only)
        self.jump = QToolButton()
        self.jump.setObjectName("liveTextButton")
        self.jump.clicked.connect(self._jump_to_end)
        header.addWidget(self.jump)
        layout.addLayout(header)
        self.transcript = _Transcript()
        self.transcript.unread_changed.connect(self._show_unread)
        layout.addWidget(self.transcript, 1)
        feed.setMinimumHeight(72)
        panes.addWidget(feed)
        panes.setStretchFactor(0, 1)
        panes.setStretchFactor(1, 1)
        self.feed = feed
        root.addWidget(panes, 1)
        self.setStyleSheet("""
            QScrollArea#livePageScroll, QWidget#livePageViewport, QWidget#livePageBody { background: #eef2f7; }
            QFrame#livePanel { background: #ffffff; border: 1px solid #d8e1ed; border-radius: 10px; }
            QLabel#liveHeading, QLabel#livePartyState { color: #233b57; font-weight: 600; }
            QLabel#liveHeading { min-height: 28px; padding-left: 4px; }
            QLabel#livePartyState { background: #e5eef8; border-radius: 8px; padding: 3px 8px; }
            QLabel#liveStatus, QLabel#liveRosterNote { color: #526882; }
            QLabel#liveInputError { color: #963638; }
            QToolButton#liveRosterToggle, QToolButton#liveTextButton {
                background: transparent; color: #234f80; font-weight: 600;
                border: 1px solid transparent; border-radius: 6px; min-height: 24px; padding: 1px 5px;
            }
            QToolButton#liveRosterToggle:hover, QToolButton#liveTextButton:hover { background: #eef4fa; }
            QToolButton#liveRosterToggle:focus, QToolButton#liveTextButton:focus { border-color: #467fbd; }
            QWidget#liveRosterBody, QWidget#livePlayers { background: #ffffff; }
            QLabel#livePlayerName { color: #202f40; font-weight: 700; font-size: 13px; }
            QLabel#livePlayerMeta { color: #48596c; font-size: 12px; }
            QToolButton#livePlayerRole {
                background: #ffffff; color: #243447; border: 1px solid #b5cdd7;
                border-radius: 6px; font-size: 13px; font-weight: 650; padding: 2px;
            }
            QToolButton#livePlayerRole:hover, QToolButton#livePlayerRole:focus { background: #edf4fc; border-color: #467fbd; }
            QToolButton#livePlayerRole::menu-indicator { image: none; }
            QMenu#liveMarkMenu {
                background: #ffffff; border: 1px solid #bcc9d8; border-radius: 7px; padding: 5px;
            }
            QMenu#liveMarkMenu::item { background: transparent; color: #243447; padding: 7px 12px 7px 26px; border-radius: 5px; }
            QMenu#liveMarkMenu::item:selected { background: #e4edf9; color: #1d3d63; }
            QMenu#liveMarkMenu::separator { height: 1px; background: #dce5ef; margin: 3px 6px; }
            QTextEdit#liveTranscript { background: #ffffff; border: 1px solid transparent; border-radius: 5px; }
            QTextEdit#liveTranscript:focus { border-color: #a7bfdc; }
        """)

    def _build_roster(self):
        self.roster = QFrame()
        self.roster.setObjectName("livePanel")
        panel = QVBoxLayout(self.roster)
        panel.setContentsMargins(6, 3, 6, 5)
        panel.setSpacing(4)
        self.roster_toggle = QToolButton()
        self.roster_toggle.setObjectName("liveRosterToggle")
        self.roster_toggle.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.roster_toggle.setCheckable(True)
        self.roster_toggle.setChecked(True)
        self.roster_toggle.toggled.connect(self._expand_roster)
        self.roster_toggle.clicked.connect(self._mark_roster_touched)
        header = QHBoxLayout()
        header.setSpacing(6)
        header.addWidget(self.roster_toggle)
        self.show_lives = QCheckBox()
        self.show_freeze = QCheckBox()
        for control in (self.show_lives, self.show_freeze):
            control.setChecked(True)
            control.toggled.connect(self._render_players)
            header.addWidget(control)
        header.addStretch()
        panel.addLayout(header)
        self.roster_body = QWidget()
        self.roster_body.setObjectName("liveRosterBody")
        self.roster_body.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.roster_body.setMinimumWidth(0)
        body = QVBoxLayout(self.roster_body)
        body.setSizeConstraint(QLayout.SetNoConstraint)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(4)
        self.players_widget = _PlayerGrid()
        body.addWidget(self.players_widget)
        self.roster_notice = MessageLabel(self.language)
        self.roster_notice.setObjectName("liveRosterNote")
        self.roster_notice.setWordWrap(True)
        body.addWidget(self.roster_notice)
        self.roster_scroll = QScrollArea()
        self.roster_scroll.setObjectName("liveRosterScroll")
        self.roster_scroll.setFrameShape(QFrame.NoFrame)
        self.roster_scroll.setWidgetResizable(True)
        self.roster_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.roster_scroll.setMinimumSize(0, 0)
        self.roster_scroll.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        self.roster_scroll.setWidget(self.roster_body)
        panel.addWidget(self.roster_scroll, 1)
        escape_key = QShortcut(QKeySequence(Qt.Key_Escape), self.roster_body)
        escape_key.setContext(Qt.WidgetWithChildrenShortcut)
        escape_key.activated.connect(self._close_roster)
        self._expand_roster(True)

    def _party_label(self, party):
        street = self._street_name(party.street_code)
        return f"№{party.game_id} · {street} · {party.started_at:%H:%M}"

    def _street_name(self, code, fallback=""):
        street = _STREETS.get(code, fallback)
        return LOCATIONS.get(street, street) if self.language.code == "en" else street

    def _expand_roster(self, expanded):
        self.roster_toggle.setArrowType(Qt.DownArrow if expanded else Qt.RightArrow)
        self.show_lives.setVisible(expanded and self.show_lives.property("available") is True)
        self.show_freeze.setVisible(expanded and self.show_freeze.property("available") is True)
        if not expanded and hasattr(self, "splitter"):
            self._roster_size = self.splitter.sizes()[0]
        self.roster_scroll.setVisible(expanded)
        if expanded:
            self.roster.setMaximumHeight(16777215)
            if hasattr(self, "splitter") and self._split_initialized and self._roster_size:
                self._set_roster_size(self._roster_size)
        else:
            self.roster.setMaximumHeight(self.roster.sizeHint().height())
            if hasattr(self, "splitter"):
                self._set_roster_size(self.roster.sizeHint().height())

    def _set_roster_size(self, height):
        total = sum(self.splitter.sizes())
        if total:
            height = max(0, min(height, total))
            self.splitter.setSizes([height, total - height])

    def _splitter_moved(self, position, index):
        if self.roster_toggle.isChecked():
            self._roster_size = self.splitter.sizes()[0]

    def _initialize_split(self):
        if self._split_initialized or not self.roster.isVisible() or not self.feed.isVisible():
            return
        total = sum(self.splitter.sizes())
        if not total:
            return
        self._split_initialized = True
        wanted = self.roster_body.sizeHint().height() + self.roster_toggle.sizeHint().height() + 22
        self._set_roster_size(min(wanted, int(total * 0.60)))

    def _close_roster(self):
        self._mark_roster_touched()
        self.roster_toggle.setChecked(False)
        self.roster_toggle.setFocus()

    def _mark_roster_touched(self):
        self._roster_touched = True

    def resizeEvent(self, event):
        super().resizeEvent(event)

    def showEvent(self, event):
        super().showEvent(event)
        if self._view.log and self._view.log.players and self._view.log.messages:
            QTimer.singleShot(0, self._initialize_split)

    def _retranslate(self):
        tr = self.language.text
        self.feed_title.setText(tr("Log messages"))
        self.important_only.setText(tr("Only important"))
        self.transcript.setPlaceholderText(tr("No important messages yet.") if self.important_only.isChecked() else "")
        self.transcript.setAccessibleName(tr("Log messages"))
        self.players_widget.setAccessibleName(tr("Players"))
        self.show_lives.setText(tr("Lives"))
        self.show_freeze.setText(tr("Freeze"))
        self.show_freeze.setToolTip(tr("Show freeze"))
        self.retry.setText(tr("Retry"))
        self._render_context()
        self._render_players()
        self._show_unread(self._unread)

    def _invalid_entry(self):
        self.input_status.set_message("Enter a party number or a Mafia Online log link.")
        self.input_status.show()

    def _clear_input_error(self):
        self.input_status.hide()

    def _jump_to_end(self):
        self.transcript.setFocus()
        self.transcript.jump_to_end()

    def _show_unread(self, count):
        self._unread = count
        self.jump.setText(self.language.text("New messages ({count})", count=count))
        self.jump.setVisible(bool(count))

    def _marks_changed(self, party_id):
        if party_id == self.party_id:
            self._render_players()

    def _render_players(self, *, animate_departures=False, reset_order=False):
        log = self._view.log
        players = log.players if log else ()
        previous_positions = {card: card.pos() for card in self.players_widget.cards if card.isVisible()} if animate_departures else None
        self.roster.setVisible(bool(players))
        self.roster_toggle.setText(self.language.text("Players ({count})", count=len(players)))
        twilight = bool(log and log.street_code == TWILIGHT)
        for control, available in ((self.show_lives, twilight), (self.show_freeze, bool(log and log.show_freeze_option))):
            control.setProperty("available", available)
            control.setVisible(available and self.roster_toggle.isChecked())
        previously_departed = [card for card in self.players_widget.cards if card.property("departed")]
        if reset_order or tuple(self._player_rows) != tuple(player.name for player in players):
            self.players_widget.set_cards([])
            for card in self._player_rows.values():
                card.hide()
                card.deleteLater()
            self._player_rows = {}
            for player in players:
                card = _PlayerCard(self.language, lambda mark, name=player.name: self.player_marks.set(self.party_id, name, mark))
                card.setParent(self.players_widget)
                card.show()
                self._player_rows[player.name] = card
            previously_departed = []
            previous_positions = None
        marks = self.player_marks.for_party(self.party_id)
        for player in players:
            self._player_rows[player.name].update_player(
                player, log, marks.get(clean(player.name).casefold(), ""),
                twilight and self.show_lives.isChecked(), log.show_freeze_option and self.show_freeze.isChecked(),
                clean(player.name).casefold() == clean(log.unique_freeze).casefold() and bool(log.unique_freeze)
                and player.freeze == "confirmed" and not log.is_over and player.status in ACTIVE_STATUSES,
            )
        cards = list(self._player_rows.values())
        active = [card for card in cards if not card.property("departed")]
        departed = [card for card in previously_departed if card.property("departed")]
        departed.extend(card for card in cards if card.property("departed") and card not in previously_departed)
        self.players_widget.cards = active + departed
        self._refresh_roster(previous_positions=previous_positions)

    def _refresh_roster(self, *, previous_positions=None):
        for label in self._player_rows.values():
            label.show()
        self.players_widget.reflow(previous_positions)
        show_warning = bool(self._view.log and self._view.log.unmatched_damage and self.show_lives.isChecked())
        self.roster_notice.set_message("Some hits in the log could not be matched to the roster.")
        self.roster_notice.setVisible(show_warning)

    def _render_context(self):
        view = self._view
        self.context.setVisible(bool(view.game_id))
        game_id = escape(view.game_id)
        link = f'<a style="color:#245da5" href="https://www.mafiaonline.ru/log/{game_id}">№ {game_id}</a>' if game_id else ""
        if link != self.party_link.text():
            self.party_link.setText(link)
        listed = next((party for party in view.parties if party.game_id == view.game_id), None)
        street = self._street_name(view.log.street_code, view.log.street) if view.log else ""
        if not street and listed:
            street = self._street_name(listed.street_code)
        self.street.setText(street)
        state = view.log.state if view.log else "active" if listed else ""
        caption = _PARTY_STATES.get(state, "")
        self.party_state.set_message(caption)
        self.party_state.setVisible(bool(caption))

    def set_status(self, text, is_error=False):
        self.status_label.set_message(text)
        self.status_label.setVisible(bool(text))

    def begin_selection(self, game_id):
        self._manual_id = game_id
        if self.party_controls.field.text() != game_id:
            self.party_controls.field.setText(game_id)
        self._clear_input_error()
        if game_id and game_id != self.party_id:
            self.present(LiveLogView(self._view.parties, game_id, status="loading", catalogue_stale=self._view.catalogue_stale))
        else:
            self.party_controls.present(self._view.parties, game_id)

    def _filter_changed(self):
        self.transcript.setPlaceholderText(self.language.text("No important messages yet.") if self.important_only.isChecked() else "")
        self.transcript.set_messages(())
        self._show_messages()

    def _show_messages(self):
        messages = self._view.log.messages if self._view.log else ()
        if self.important_only.isChecked():
            messages = tuple(message for message in messages if message.important)
        self.transcript.set_messages(messages)

    def present(self, view):
        previous = self._view
        changed_party = previous.game_id != view.game_id
        self._view = view
        if changed_party:
            self.page_scroll.verticalScrollBar().setValue(0)
            self.transcript.set_messages(())
        self.party_controls.present(view.parties, self._manual_id)
        if view.log is not previous.log or changed_party or view.parties != previous.parties:
            self._render_context()
        roster = view.log.roster_key if view.log else None
        previous_roster = previous.log.roster_key if previous.log else None
        if roster != previous_roster or changed_party:
            self._render_players(animate_departures=not changed_party, reset_order=changed_party)
        messages = view.log.messages if view.log else ()
        self.feed.setVisible(bool(messages))
        if view.log and view.log.players and messages:
            QTimer.singleShot(0, self._initialize_split)
        self._show_messages()
        status = _MESSAGES.get(view.status, "")
        if view.catalogue_stale and (not status or view.status == "empty"):
            status = "The party list is out of date."
        elif not status and not messages:
            status = "The log has no messages yet."
        self.set_status(status)
        self.retry.setVisible(view.catalogue_stale or view.status in {"not_found", "unavailable", "stale"})

    def reset(self):
        self._manual_id = ""
        self.party_controls.reset()
        self._clear_input_error()
        self._roster_touched = False
        self._split_initialized = False
        self._roster_size = None
        self.roster_toggle.setChecked(True)
        self.show_lives.setChecked(True)
        self.show_freeze.setChecked(True)
        self.important_only.setChecked(False)
        self.present(LiveLogView(()))
