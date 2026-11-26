import json
import os

from PyQt5.QtCore import QEvent, Qt, pyqtSignal
from PyQt5.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWhatsThis,
)

from .controls import resize_to_screen


class AntiAfkMessagesEditorDialog(QDialog):
    messages_saved = pyqtSignal()

    WRONG_FORMAT_TEXT = "Wrong format"
    MAX_MESSAGE_LENGTH = 255
    MAX_LENGTH_ERROR_TEXT = "Maximum string length (255 characters) exceeded"
    SAVE_ERROR_TEXT = "Failed to save file."
    HELP_TITLE = "Anti-AFK messages help"
    HELP_TEXT = """This window lets you edit the portable AppData/anti_afk_messages.json file.

The file must contain a JSON array of strings.
Each string is one possible Anti-AFK message.

Example:
[
  "Hello",
  "Still here",
  "Checking the chat"
]

Rules:
- Keep the outer square brackets.
- Put each message inside double quotes.
- Separate messages with commas.
- Do not leave a comma after the last message.
- The file must remain valid JSON before saving.
- Each message must be 255 characters or shorter.

Use Save to write changes and continue editing.
Use Cancel to discard unsaved changes and close the editor.
Use Close or the window close button to return. If there are unsaved changes, you will be asked whether to save them."""

    def __init__(self, messages_path, default_messages, parent=None):
        super().__init__(parent)
        self.messages_path = messages_path
        self.default_messages = list(default_messages)
        self._saved_text = ""
        self._skip_save_prompt = False

        self.setWindowTitle("Edit AntiAFK messages")
        self.setWindowFlags(self.windowFlags() | Qt.WindowContextHelpButtonHint)

        self._build_ui()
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

        self.error_label = QLabel(self.WRONG_FORMAT_TEXT)
        self.error_label.setStyleSheet("color: #b71c1c;")
        self.error_label.setWordWrap(True)
        self.error_label.setVisible(False)
        root.addWidget(self.error_label)
        bottom_row.addStretch(1)

        self.save_button = QPushButton("Save")
        self.save_button.clicked.connect(self._on_save_clicked)
        bottom_row.addWidget(self.save_button)

        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.clicked.connect(self._on_cancel_clicked)
        bottom_row.addWidget(self.cancel_button)

        self.close_button = QPushButton("Close")
        self.close_button.clicked.connect(self._on_close_clicked)
        bottom_row.addWidget(self.close_button)

        root.addLayout(bottom_row)

    def _show_help(self):
        box = QMessageBox(self)
        box.setWindowTitle(self.HELP_TITLE)
        box.setText(self.HELP_TEXT)
        box.setIcon(QMessageBox.NoIcon)
        box.setStandardButtons(QMessageBox.Ok)
        box.exec_()

    def event(self, event):
        if event.type() == QEvent.EnterWhatsThisMode:
            QWhatsThis.leaveWhatsThisMode()
            self._show_help()
            return True
        return super().event(event)

    def _load_from_disk(self):
        try:
            with open(self.messages_path, "r", encoding="utf-8") as file:
                raw_content = file.read()
        except (OSError, UnicodeError):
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
        self.error_label.setText(text)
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
            parent_dir = os.path.dirname(self.messages_path)
            if parent_dir:
                os.makedirs(parent_dir, exist_ok=True)
            with open(self.messages_path, "w", encoding="utf-8") as file:
                json.dump(payload, file, ensure_ascii=False, indent=2)
        except OSError:
            self._show_error(self.SAVE_ERROR_TEXT)
            return False

        self._saved_text = raw_content
        self._hide_error()
        self.messages_saved.emit()
        return True

    def _confirm_save_changes(self):
        prompt = QMessageBox(self)
        prompt.setIcon(QMessageBox.Question)
        prompt.setWindowTitle("Save changes")
        prompt.setText("Save changes?")
        text_label = prompt.findChild(QLabel, "qt_msgbox_label")
        if text_label is not None:
            text_label.setAlignment(Qt.AlignVCenter | Qt.AlignLeft)
            icon_label = prompt.findChild(QLabel, "qt_msgboxex_icon_label")
            if icon_label is not None:
                text_label.setMinimumHeight(icon_label.sizeHint().height())
        save_button = prompt.addButton("Save", QMessageBox.AcceptRole)
        dont_save_button = prompt.addButton("Don't save", QMessageBox.DestructiveRole)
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
