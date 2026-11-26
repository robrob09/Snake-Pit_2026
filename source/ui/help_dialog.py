from PyQt5.QtCore import QSignalBlocker, Qt
from PyQt5.QtWidgets import QComboBox, QDialog, QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QVBoxLayout

from core.help_content import DEFAULT_HELP_MODE_KEY, HELP_CONTENT
from .controls import resize_to_screen
from .language import MODE_NAMES, Language


class HelpDialog(QDialog):
    def __init__(self, parent=None, language=None):
        super().__init__(parent)
        self.language = language if language is not None else Language()
        self.setWindowFlag(Qt.WindowContextHelpButtonHint, False)

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 14, 14, 14)
        root.setSpacing(10)

        mode_row = QHBoxLayout()
        self.mode_label = QLabel()
        mode_row.addWidget(self.mode_label)
        self.mode_combo = QComboBox()
        self.mode_label.setBuddy(self.mode_combo)
        for key, name in MODE_NAMES.items():
            self.mode_combo.addItem(name, key)
        self.mode_combo.currentIndexChanged.connect(self._on_mode_changed)
        mode_row.addWidget(self.mode_combo)
        mode_row.addStretch(1)
        root.addLayout(mode_row)

        self.scroll_area = QScrollArea()
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(QFrame.NoFrame)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.content = QLabel()
        self.content.setObjectName("helpText")
        self.content.setMargin(16)
        self.content.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        self.content.setTextFormat(Qt.PlainText)
        self.content.setWordWrap(True)
        self.content.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
        self.scroll_area.setWidget(self.content)
        root.addWidget(self.scroll_area, 1)

        self.close_button = QPushButton()
        self.close_button.clicked.connect(self.close)
        self.close_button.setMinimumWidth(96)
        root.addWidget(self.close_button, alignment=Qt.AlignRight)

        self.setStyleSheet("""
            QDialog { background: #eef2f7; }
            QLabel#helpText {
                background: #fbfcfe;
                border: 1px solid #d8e1ed;
                border-radius: 12px;
                color: #334155;
            }
        """)
        self.language.changed.connect(self._retranslate)
        self._retranslate()
        resize_to_screen(self, 690, 440)

    def _retranslate(self):
        tr = self.language.text
        self.setWindowTitle(tr("User guide"))
        self.mode_label.setText(tr("Mode"))
        self.close_button.setText(tr("Close"))
        with QSignalBlocker(self.mode_combo):
            for row, name in enumerate(MODE_NAMES.values()):
                self.mode_combo.setItemText(row, tr(name))
        self._show_content()

    def set_selected_mode(self, mode):
        index = self.mode_combo.findData(mode if mode in MODE_NAMES else DEFAULT_HELP_MODE_KEY)
        self.mode_combo.setCurrentIndex(index)

    def _on_mode_changed(self):
        self._show_content()
        self.scroll_area.verticalScrollBar().setValue(0)

    def _show_content(self):
        self.content.setText(HELP_CONTENT[self.language.code][self.mode_combo.currentData()])
