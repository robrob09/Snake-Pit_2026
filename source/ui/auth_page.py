from PyQt5.QtCore import QEvent, Qt, pyqtSignal
from PyQt5.QtGui import QPainter, QPen
from PyQt5.QtWidgets import (
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QStyle,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .controls import scrollable_form
from .language import Language, MessageLabel


class HoverUnderlineCheckBox(QCheckBox):
    def __init__(self, text="", parent=None):
        super().__init__(text, parent)
        self._hovered = False

    def enterEvent(self, event):
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self._hovered or not self.text():
            return

        option = self.styleOption()
        text_rect = self.style().subElementRect(QStyle.SE_CheckBoxContents, option, self)
        fm = self.fontMetrics()
        text_width = fm.horizontalAdvance(self.text())
        if text_width <= 0:
            return

        x1 = text_rect.left()
        x2 = min(x1 + text_width, text_rect.right())
        underline_y = min(text_rect.bottom(), text_rect.top() + fm.ascent() + 5)

        painter = QPainter(self)
        pen = QPen(self.palette().color(self.foregroundRole()))
        pen.setStyle(Qt.DashLine)
        pen.setWidth(1)
        painter.setPen(pen)
        painter.drawLine(x1, underline_y, x2, underline_y)

    def styleOption(self):
        from PyQt5.QtWidgets import QStyleOptionButton

        option = QStyleOptionButton()
        self.initStyleOption(option)
        return option


class AuthPage(QWidget):
    login_requested = pyqtSignal(str, str, bool)

    def __init__(self, language=None):
        super().__init__()
        self.language = language if language is not None else Language()
        self.password_visible = False
        self._loading = False
        self._build_ui()
        self.language.changed.connect(self._retranslate)
        self._retranslate()

    def _build_ui(self):
        root = scrollable_form(self)
        root.setContentsMargins(24, 24, 24, 24)
        root.setSpacing(0)

        root.addStretch(1)

        card_wrap = QHBoxLayout()
        card_wrap.addStretch(1)
        card = QFrame()
        card.setObjectName("authCard")
        card.setMinimumWidth(380)
        card.setMaximumWidth(450)
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(20, 20, 20, 20)
        card_layout.setSpacing(10)

        self.title = QLabel()
        self.title.setObjectName("authTitle")
        card_layout.addWidget(self.title, alignment=Qt.AlignLeft)

        self.login_edit = QLineEdit()
        card_layout.addWidget(self.login_edit)

        self.password_edit = QLineEdit()
        self.password_edit.setEchoMode(QLineEdit.Password)
        self.password_toggle_button = QToolButton(self.password_edit)
        self.password_toggle_button.setCursor(Qt.ArrowCursor)
        self.password_toggle_button.setStyleSheet("border: none; background: transparent; color: #2c7be5; padding: 0 4px;")
        self.password_toggle_button.setVisible(False)
        self.password_toggle_button.clicked.connect(self.toggle_password)
        self.password_edit.installEventFilter(self)
        self._layout_password_button()
        self.password_edit.textChanged.connect(self._on_password_text_changed)
        card_layout.addWidget(self.password_edit)

        self.save_checkbox = HoverUnderlineCheckBox()
        card_layout.addWidget(self.save_checkbox, alignment=Qt.AlignLeft)

        login_row = QHBoxLayout()
        login_row.setSpacing(8)

        self.login_button = QPushButton()
        self.login_button.setMaximumWidth(140)
        self.login_button.clicked.connect(self.on_login_clicked)
        login_row.addWidget(self.login_button)

        login_row.addStretch(1)
        card_layout.addLayout(login_row)

        self.status_label = MessageLabel(self.language)
        self.status_label.setObjectName("statusLabel")
        self.status_label.setWordWrap(True)
        card_layout.addWidget(self.status_label)
        self.clear_status()

        card_wrap.addWidget(card, alignment=Qt.AlignHCenter)
        card_wrap.addStretch(1)
        root.addLayout(card_wrap)

        root.addStretch(1)

        self.password_edit.returnPressed.connect(self.on_login_clicked)
        self.login_edit.returnPressed.connect(self.on_login_clicked)

    def _retranslate(self):
        tr = self.language.text
        self.title.setText(tr("Sign in"))
        self.login_edit.setPlaceholderText(tr("Login"))
        self.login_edit.setAccessibleName(tr("Login"))
        self.password_edit.setPlaceholderText(tr("Password"))
        self.password_edit.setAccessibleName(tr("Password"))
        self.save_checkbox.setText(tr("Remember me"))
        self.save_checkbox.setToolTip(tr("Save your login and password on this computer."))
        self._show_loading_caption()
        self._show_password_caption()

    def set_loading(self, loading):
        self._loading = loading
        self.login_edit.setEnabled(not loading)
        self.password_edit.setEnabled(not loading)
        self.save_checkbox.setEnabled(not loading)
        self.login_button.setEnabled(not loading)
        self.password_toggle_button.setEnabled(not loading)
        self._show_loading_caption()

    def _show_loading_caption(self):
        self.login_button.setText(self.language.text("Signing in…" if self._loading else "Log in"))

    def _on_password_text_changed(self, text):
        has_text = bool(text)
        self.password_toggle_button.setVisible(has_text)
        if not has_text and self.password_visible:
            self.password_visible = False
            self.password_edit.setEchoMode(QLineEdit.Password)
            self._show_password_caption()

    def toggle_password(self):
        self.password_visible = not self.password_visible
        self.password_edit.setEchoMode(QLineEdit.Normal if self.password_visible else QLineEdit.Password)
        self._show_password_caption()

    def _show_password_caption(self):
        self.password_toggle_button.setText(self.language.text("Hide" if self.password_visible else "Show"))
        self.password_toggle_button.adjustSize()
        self._layout_password_button()

    def _layout_password_button(self):
        frame_width = self.password_edit.style().pixelMetric(QStyle.PM_DefaultFrameWidth)
        button_size = self.password_toggle_button.sizeHint()
        x = self.password_edit.rect().right() - button_size.width() - frame_width - 4
        y = (self.password_edit.rect().bottom() - button_size.height() + 1) // 2
        self.password_toggle_button.move(x, y)
        self.password_edit.setTextMargins(0, 0, button_size.width() + frame_width + 8, 0)

    def eventFilter(self, obj, event):
        if obj is self.password_edit and event.type() == QEvent.Resize:
            self._layout_password_button()
        return super().eventFilter(obj, event)

    def on_login_clicked(self):
        if self._loading:
            return
        login = self.login_edit.text().strip()
        password = self.password_edit.text()
        self.login_requested.emit(login, password, self.save_checkbox.isChecked())

    def set_saved_auth(self, auth_data):
        if not auth_data:
            return
        self.login_edit.setText(auth_data["login"])
        self.password_edit.setText(auth_data["password"])
        self.save_checkbox.setChecked(True)

    def set_status(self, text, is_error=False):
        text = text or ""
        color = "#b71c1c" if is_error else "#1b5e20"
        self.status_label.setStyleSheet(f"color: {color};")
        self.status_label.set_message(text)
        self.status_label.setVisible(bool(text))

    def clear_status(self):
        self.set_status("")
