from PyQt5.QtCore import QObject, Qt, pyqtSignal
from PyQt5.QtWidgets import QLabel

from core.messages import Message
from .russian import RUSSIAN


LANGUAGES = {"ru": "Russian", "en": "English (US)"}
MODE_NAMES = {
    "prefire": "Prefire",
    "finishoff": "FinishOff",
    "antiafk": "AntiAFK",
    "antifreeze": "AntiFreeze",
    "findfreeze": "FindFreeze",
    "calc": "Calc",
    "livelog": "Live log",
}


class Language(QObject):
    changed = pyqtSignal()

    def __init__(self, code="en"):
        super().__init__()
        self.code = code if isinstance(code, str) and code in LANGUAGES else "en"

    def select(self, code):
        if code in LANGUAGES and code != self.code:
            self.code = code
            self.changed.emit()

    def text(self, source, **values):
        if isinstance(source, Message):
            return self.text(source.text, **source.values)
        translated = RUSSIAN.get(source, source) if self.code == "ru" else source
        if values:
            translated = translated.format(**{
                key: self.text(value) if isinstance(value, Message) else value
                for key, value in values.items()
            })
        return translated


class MessageLabel(QLabel):
    def __init__(self, language):
        super().__init__()
        self._language = language
        self._message = ""
        self.setTextFormat(Qt.PlainText)
        language.changed.connect(self._show_message)

    def set_message(self, message):
        self._message = message
        self._show_message()

    def _show_message(self):
        text = self._language.text(self._message)
        if self.text() != text:
            self.setText(text)
