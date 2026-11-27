import sys

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QApplication

from ui.main_window import MainWindow


def configure_app_font(app):
    base_font = app.font()
    if sys.platform == "win32":
        base_font.setFamily("Segoe UI")
    size = base_font.pointSizeF()
    if size <= 0:
        size = 10.0
    base_font.setPointSizeF(round(size * 1.21, 1))
    app.setFont(base_font)


def main():
    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps)
    QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv)
    configure_app_font(app)

    window = MainWindow()
    window.show()
    return app.exec_()


if __name__ == "__main__":
    raise SystemExit(main())
