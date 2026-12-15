import json

from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QToolButton,
    QVBoxLayout,
)

from core.help_content import MESSAGE_EDITOR_HELP
from core.paths import file_lock, write_json
from .controls import resize_to_screen
from .language import Language, MessageLabel


class AntiAfkMessagesEditorDialog(QDialog):
    messages_saved = pyqtSignal()

    WRONG_FORMAT_TEXT = "Enter a list like the example in Help."
    MAX_MESSAGE_LENGTH = 255
    MAX_LENGTH_ERROR_TEXT = "Use at most 255 characters per message."
    SAVE_ERROR_TEXT = "Failed to save the file."

    def __init__(self, messages_path, default_messages, parent=None, language=None):
        super().__init__(parent)
        self.language = language if language is not None else Language()
        self.messages_path = messages_path
        self.default_messages = list(default_messages)
        self._saved_text = ""
        self._skip_save_prompt = False

        self.setWindowFlag(Qt.WindowContextHelpButtonHint, False)

        self._build_ui()
        self.language.changed.connect(self._retranslate)
        self._retranslate()
        self._load_from_disk()
        resize_to_screen(self, 760, 560)

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(8)

        self.editor = QPlainTextEdit()
        self.editor.textChanged.connect(self._on_text_changed)
        root.addWidget(self.editor, 1)

        bottom_row = QHBoxLayout()
        bottom_row.setContentsMargins(0, 0, 0, 0)
        bottom_row.setSpacing(8)

        self.error_label = MessageLabel(self.language)
        self.error_label.setStyleSheet("color: #b71c1c;")
        self.error_label.setWordWrap(True)
        self.error_label.setVisible(False)
        root.addWidget(self.error_label)
        self.help_button = QToolButton()
        self.help_button.setText("?")
        self.help_button.setFixedSize(34, 28)
        self.help_button.clicked.connect(self._show_help)
        bottom_row.addWidget(self.help_button, alignment=Qt.AlignVCenter)
        bottom_row.addStretch(1)

        self.save_button = QPushButton()
        self.save_button.clicked.connect(self._on_save_clicked)
        bottom_row.addWidget(self.save_button)

        self.cancel_button = QPushButton()
        self.cancel_button.clicked.connect(self._on_cancel_clicked)
        bottom_row.addWidget(self.cancel_button)

        self.close_button = QPushButton()
        self.close_button.clicked.connect(self._on_close_clicked)
        bottom_row.addWidget(self.close_button)

        root.addLayout(bottom_row)

    def _retranslate(self):
        tr = self.language.text
        self.setWindowTitle(tr("Edit messages"))
        self.editor.setAccessibleName(tr("Messages"))
        self.help_button.setToolTip(tr("Help"))
        self.help_button.setAccessibleName(tr("Help"))
        self.save_button.setText(tr("Save"))
        self.cancel_button.setText(tr("Cancel"))
        self.close_button.setText(tr("Close"))

    def _show_help(self):
        tr = self.language.text
        box = QMessageBox(self)
        box.setWindowTitle(tr("About the message list"))
        box.setTextFormat(Qt.PlainText)
        box.setText(MESSAGE_EDITOR_HELP[self.language.code])
        box.setIcon(QMessageBox.NoIcon)
        box.addButton(tr("OK"), QMessageBox.AcceptRole)
        box.exec_()

    def _load_from_disk(self):
        try:
            with open(self.messages_path, "r", encoding="utf-8") as file:
                raw_content = file.read()
            self._disk_text = raw_content
        except (OSError, UnicodeError):
            self._disk_text = None
            raw_content = json.dumps(self.default_messages, ensure_ascii=False, indent=2)

        self.editor.blockSignals(True)
        self.editor.setPlainText(raw_content)
        self.editor.blockSignals(False)
        self._saved_text = raw_content
        self._hide_error()

    def _on_text_changed(self):
        self._hide_error()

    def _on_save_clicked(self):
        self._save_current_content()

    def _on_cancel_clicked(self):
        self._skip_save_prompt = True
        self.close()

    def _on_close_clicked(self):
        self.close()

    def _has_unsaved_changes(self):
        return self.editor.toPlainText() != self._saved_text

    def _show_error(self, text):
        self.error_label.set_message(text)
        self.error_label.setVisible(True)

    def _show_wrong_format(self):
        self._show_error(self.WRONG_FORMAT_TEXT)

    def _hide_error(self):
        self.error_label.setVisible(False)

    @staticmethod
    def _validate_payload(payload):
        return isinstance(payload, list) and all(isinstance(item, str) for item in payload)

    @classmethod
    def _has_too_long_message(cls, payload):
        return any(len(item) > cls.MAX_MESSAGE_LENGTH for item in payload)

    def _save_current_content(self):
        raw_content = self.editor.toPlainText()
        try:
            payload = json.loads(raw_content)
        except ValueError:
            self._show_wrong_format()
            return False

        if not self._validate_payload(payload):
            self._show_wrong_format()
            return False

        if self._has_too_long_message(payload):
            self._show_error(self.MAX_LENGTH_ERROR_TEXT)
            return False

        try:
            with file_lock(self.messages_path):
                try:
                    with open(self.messages_path, encoding="utf-8") as file:
                        current = file.read()
                except FileNotFoundError:
                    current = None
                if current != self._disk_text:
                    self._show_error("Messages changed in another window. Reopen the editor before saving.")
                    return False
                write_json(self.messages_path, payload)
                self._disk_text = json.dumps(payload, ensure_ascii=False, indent=2)
        except (OSError, UnicodeError):
            self._show_error(self.SAVE_ERROR_TEXT)
            return False

        self._saved_text = raw_content
        self._hide_error()
        self.messages_saved.emit()
        return True

    def _confirm_save_changes(self):
        prompt = QMessageBox(self)
        prompt.setIcon(QMessageBox.Question)
        tr = self.language.text
        prompt.setWindowTitle(tr("Edit messages"))
        prompt.setText(tr("Save changes?"))
        text_label = prompt.findChild(QLabel, "qt_msgbox_label")
        if text_label is not None:
            text_label.setAlignment(Qt.AlignVCenter | Qt.AlignLeft)
            icon_label = prompt.findChild(QLabel, "qt_msgboxex_icon_label")
            if icon_label is not None:
                text_label.setMinimumHeight(icon_label.sizeHint().height())
        save_button = prompt.addButton(tr("Save"), QMessageBox.AcceptRole)
        dont_save_button = prompt.addButton(tr("Don't save"), QMessageBox.DestructiveRole)
        prompt.setEscapeButton(prompt.addButton(tr("Cancel"), QMessageBox.RejectRole))
        prompt.exec_()

        clicked = prompt.clickedButton()
        if clicked is save_button:
            return "save"
        if clicked is dont_save_button:
            return "dont_save"
        return ""

    def closeEvent(self, event):
        if self._skip_save_prompt:
            self._skip_save_prompt = False
            event.accept()
            return

        if not self._has_unsaved_changes():
            event.accept()
            return

        decision = self._confirm_save_changes()
        if decision == "save":
            if self._save_current_content():
                event.accept()
                return
            event.ignore()
            return
        if decision == "dont_save":
            event.accept()
            return
        event.ignore()
