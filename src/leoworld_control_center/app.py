import sys

from PySide6.QtWidgets import QApplication
from leoworld_control_center.ui.main_window import MainWindow


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("LeoWorld Control Center")
    app.setOrganizationName("LeoWorld")

    window = MainWindow()
    window.show()

    return app.exec()
