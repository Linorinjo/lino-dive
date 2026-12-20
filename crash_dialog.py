"""Shows any crash of the launcher or installer as a message box (instead of nothing happening)."""

import os
import sys

from config import T


def show_error(kind_, val, tb):
    import traceback

    text = "".join(traceback.format_exception(kind_, val, tb))
    file_path = os.path.join(os.environ.get("TEMP", "."), "lino_dive_fehler.txt")
    try:
        with open(file_path, "w", encoding="utf-8") as f:
            f.write(text)
    except Exception:
        pass
    message = (
        T("Something went wrong. Please send this text to the developer:") + "\n\n" + text[-1500:] + "\n\n" + file_path
    )
    try:
        from PySide6.QtWidgets import QApplication, QMessageBox

        if QApplication.instance() is None:
            QApplication(sys.argv)
        QMessageBox.critical(None, "Lino Dive", message)
    except Exception:
        try:  # Qt itself is broken -> plain Windows message box
            import ctypes

            ctypes.windll.user32.MessageBoxW(None, message, "Lino Dive", 0x10)
        except Exception:
            pass


sys.excepthook = show_error
