from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from core.help_content import DEFAULT_HELP_MODE_KEY, HELP_CONTENT

from .controls import resize_to_screen


class HelpDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("SnakePit Help")
        self.setModal(False)

        self._app_mode_keys = list(HELP_CONTENT.keys())

        self._build_ui()
        self._populate_app_modes()
        self.set_selected_mode(DEFAULT_HELP_MODE_KEY)
        resize_to_screen(self, 760, 660)

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 14, 14, 14)
        root.setSpacing(10)

        title = QLabel("SnakePit Help")
        title.setObjectName("helpTitle")
        root.addWidget(title, 0, Qt.AlignLeft | Qt.AlignVCenter)

        top_row = QHBoxLayout()
        top_row.setContentsMargins(0, 0, 0, 0)
        top_row.setSpacing(8)

        combo_label = QLabel("Mode:")
        combo_label.setObjectName("helpMetaLabel")
        top_row.addWidget(combo_label, 0, Qt.AlignVCenter)

        self.mode_combo = QComboBox()
        self.mode_combo.setMinimumWidth(260)
        self.mode_combo.currentIndexChanged.connect(self._on_mode_changed)
        top_row.addWidget(self.mode_combo, 0, Qt.AlignVCenter)
        top_row.addStretch(1)
        root.addLayout(top_row)

        self.content_frame = QFrame()
        self.content_frame.setObjectName("helpCard")
        frame_layout = QVBoxLayout(self.content_frame)
        frame_layout.setContentsMargins(10, 10, 10, 10)
        frame_layout.setSpacing(0)

        self.scroll_area = QScrollArea()
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(QFrame.NoFrame)

        self.scroll_widget = QWidget()
        self.scroll_layout = QVBoxLayout(self.scroll_widget)
        self.scroll_layout.setContentsMargins(0, 0, 2, 0)
        self.scroll_layout.setSpacing(10)
        self.scroll_area.setWidget(self.scroll_widget)

        frame_layout.addWidget(self.scroll_area)
        root.addWidget(self.content_frame, 1)

        bottom_row = QHBoxLayout()
        bottom_row.setContentsMargins(0, 0, 0, 0)
        bottom_row.addStretch(1)
        close_button = QPushButton("Close")
        close_button.clicked.connect(self.close)
        close_button.setMinimumWidth(96)
        bottom_row.addWidget(close_button)
        root.addLayout(bottom_row)

        self.setStyleSheet(
            """
            QDialog {
                background: #eef2f7;
            }
            QFrame#helpCard {
                background: #fbfcfe;
                border: 1px solid #d8e1ed;
                border-radius: 14px;
            }
            QLabel#helpTitle {
                font-size: 21px;
                font-weight: 700;
                color: #1f2937;
            }
            QLabel#helpModeTitle {
                font-size: 28px;
                font-weight: 600;
                color: #1f2937;
            }
            QLabel#helpSectionTitle {
                font-size: 20px;
                font-weight: 600;
                color: #1f2937;
                padding-top: 4px;
            }
            QLabel#helpSubModeTitle {
                font-size: 16px;
                font-weight: 600;
                color: #1f2937;
                padding-top: 2px;
            }
            QLabel#helpMetaLabel {
                font-size: 14px;
                font-weight: 600;
                color: #1f2937;
            }
            QLabel#helpText, QLabel#helpAnswer {
                font-size: 14px;
                font-weight: 400;
                color: #334155;
                line-height: 1.25;
            }
            QLabel#helpQuestion {
                font-size: 14px;
                font-weight: 600;
                color: #1f2937;
            }
            QLabel#helpAnswer {
                padding-left: 10px;
            }
            QScrollArea {
                background: transparent;
            }
            """
        )

    def _populate_app_modes(self):
        self.mode_combo.clear()
        for app_mode_key, app_mode_data in HELP_CONTENT.items():
            self.mode_combo.addItem(app_mode_data.get("title", app_mode_key), app_mode_key)

    def set_selected_mode(self, app_mode_key):
        if not self._app_mode_keys:
            return

        fallback_key = (
            DEFAULT_HELP_MODE_KEY if DEFAULT_HELP_MODE_KEY in HELP_CONTENT else self._app_mode_keys[0]
        )
        target_key = app_mode_key if app_mode_key in HELP_CONTENT else fallback_key

        index = self.mode_combo.findData(target_key)
        if index < 0:
            index = 0

        self.mode_combo.blockSignals(True)
        self.mode_combo.setCurrentIndex(index)
        self.mode_combo.blockSignals(False)

        selected_key = self.mode_combo.currentData()
        if selected_key in HELP_CONTENT:
            self._render_content(selected_key)

    def _on_mode_changed(self):
        selected_key = self.mode_combo.currentData()
        if selected_key in HELP_CONTENT:
            self._render_content(selected_key)

    def _render_content(self, app_mode_key):
        app_mode_data = HELP_CONTENT.get(app_mode_key, {})
        self._clear_layout(self.scroll_layout)

        self._add_mode_title(app_mode_data.get("title", app_mode_key))

        introduction = app_mode_data.get("introduction", "")
        if introduction:
            self._add_section_title("Introduction")
            self._add_text(introduction)

        description = app_mode_data.get("description", "")
        if description:
            self._add_section_title("Overview")
            self._add_text(description)

        how_to_steps = app_mode_data.get("how_to", [])
        if how_to_steps:
            self._add_section_title("How to use")
            self._add_text(self._to_numbered_text(how_to_steps))

        target_modes = app_mode_data.get("target_modes", [])
        if target_modes:
            self._add_section_title("Target modes")
            for target_mode in target_modes:
                self._add_sub_mode_title(target_mode.get("title", "Target mode"))

                target_mode_description = target_mode.get("description", "")
                if target_mode_description:
                    self._add_text(target_mode_description)

                target_mode_how_to = target_mode.get("how_to", [])
                if target_mode_how_to:
                    self._add_text("How to use:")
                    self._add_text(self._to_numbered_text(target_mode_how_to))

                target_mode_faq = target_mode.get("faq", [])
                if target_mode_faq:
                    self._add_text("FAQ:")
                    self._add_faq_items(target_mode_faq)

        faq_items = app_mode_data.get("faq", [])
        if faq_items:
            self._add_section_title("FAQ")
            self._add_faq_items(faq_items)

        common_faq_items = app_mode_data.get("common_faq", [])
        if common_faq_items:
            self._add_section_title("Common FAQ")
            self._add_faq_items(common_faq_items)

        self.scroll_layout.addStretch(1)
        self.scroll_area.verticalScrollBar().setValue(0)

    @staticmethod
    def _to_numbered_text(steps):
        return "\n".join(f"{idx + 1}. {step}" for idx, step in enumerate(steps))

    def _add_mode_title(self, text):
        label = QLabel(text)
        label.setObjectName("helpModeTitle")
        label.setWordWrap(True)
        label.setTextFormat(Qt.PlainText)
        self.scroll_layout.addWidget(label)

    def _add_sub_mode_title(self, text):
        label = QLabel(text)
        label.setObjectName("helpSubModeTitle")
        label.setWordWrap(True)
        label.setTextFormat(Qt.PlainText)
        self.scroll_layout.addWidget(label)

    def _add_section_title(self, text):
        label = QLabel(text)
        label.setObjectName("helpSectionTitle")
        label.setWordWrap(True)
        label.setTextFormat(Qt.PlainText)
        self.scroll_layout.addWidget(label)

    def _add_text(self, text):
        label = QLabel(text)
        label.setObjectName("helpText")
        label.setWordWrap(True)
        label.setTextFormat(Qt.PlainText)
        self.scroll_layout.addWidget(label)

    def _add_faq_items(self, faq_items):
        if not faq_items:
            self._add_text("No entries yet.")
            return

        for question, answer in faq_items:
            q_label = QLabel(f"Q: {question}")
            q_label.setObjectName("helpQuestion")
            q_label.setWordWrap(True)
            q_label.setTextFormat(Qt.PlainText)
            self.scroll_layout.addWidget(q_label)

            a_label = QLabel(f"A: {answer}")
            a_label.setObjectName("helpAnswer")
            a_label.setWordWrap(True)
            a_label.setTextFormat(Qt.PlainText)
            self.scroll_layout.addWidget(a_label)

    def _clear_layout(self, layout):
        while layout.count():
            item = layout.takeAt(0)
            child_layout = item.layout()
            widget = item.widget()
            if child_layout is not None:
                self._clear_layout(child_layout)
                continue
            if widget is not None:
                widget.deleteLater()
