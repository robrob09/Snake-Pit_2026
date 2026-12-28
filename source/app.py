import sys

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QApplication, QMessageBox

from core.paths import APP_NAME, migrate_legacy_data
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
    app.setApplicationName(APP_NAME)
    configure_app_font(app)

    if sys.platform == "win32" and "--layout-smoke-test" in sys.argv:
        from ui.smoke import run_windows_layout_smoke_test
        return run_windows_layout_smoke_test(app, sys.argv[sys.argv.index("--layout-smoke-test") + 1])

    if sys.platform == "linux" and "--smoke-test" in sys.argv:
        from ui.smoke import run_smoke_test
        return run_smoke_test(app)

    try:
        migrate_legacy_data()
        window = MainWindow()
    except OSError:
        QMessageBox.critical(None, APP_NAME, "Could not prepare user data. Check folder permissions and try again.")
        return 1
    window.show()
    return app.exec_()


if __name__ == "__main__":
    raise SystemExit(main())
