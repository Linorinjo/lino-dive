"""
Lino Dive - uninstaller.

Opened from Windows Settings > Apps, or from the launcher (Settings > Uninstall).
Removes Lino Dive cleanly: stops it, removes it from Claude Code, removes shortcuts, autostart,
the Apps entry, the speech model (optional) and the program folder.
Python and Claude Code stay (other programs may use them), unless you tick the box.
"""

import crash_dialog  # noqa: F401  (first: crash -> message box)
import glob
import os
import shutil
import subprocess
import sys
import threading

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QCheckBox, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from config import T
from launcher import apply_theme, set_autostart, claude_path, colors, card, stylesheet, system_light

FOLDER = os.path.dirname(os.path.abspath(__file__))
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
UNINSTALL_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\LinoDive"


def quiet(command):
    try:
        return subprocess.run(command, capture_output=True, timeout=60, creationflags=NO_WINDOW).returncode
    except Exception:
        return 1


def stop_other_processes():
    """Stop the launcher and the voice engine (every python started from the Lino Dive folder, except us)."""
    ps = (
        "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*%s*' -and $_.ProcessId -ne %d } "
        "| ForEach-Object { taskkill /PID $_.ProcessId /T /F }" % (FOLDER.replace("'", "''"), os.getpid())
    )
    quiet(["powershell", "-NoProfile", "-Command", ps])


def speech_model_folders():
    cache = os.environ.get("HF_HUB_CACHE") or os.path.join(os.path.expanduser("~"), ".cache", "huggingface", "hub")
    return [p for p in glob.glob(os.path.join(cache, "models--*parakeet*")) if os.path.isdir(p)]


class Worker(QObject):
    done = Signal()

    def __init__(self, model, claude):
        super().__init__()
        self.model, self.claude = model, claude

    def go(self):
        threading.Thread(target=self._run_all, daemon=True).start()

    def _run_all(self):
        stop_other_processes()
        c = claude_path()
        if c:
            for name in ("lino-dive", "pc-steuerung"):
                quiet([c, "mcp", "remove", name, "--scope", "user"])
        try:
            set_autostart(False)
        except Exception:
            pass
        # shortcuts
        for folder in (
            os.path.join(os.path.expanduser("~"), "Desktop"),
            os.path.join(os.path.expanduser("~"), "OneDrive", "Desktop"),
            os.path.join(os.environ.get("APPDATA", ""), "Microsoft", "Windows", "Start Menu", "Programs"),
        ):
            try:
                os.remove(os.path.join(folder, "Lino Dive.lnk"))
            except OSError:
                pass
        # Windows "Apps" entry
        if sys.platform == "win32":
            try:
                import winreg

                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY)
            except OSError:
                pass
        if self.model:
            for p in speech_model_folders():
                shutil.rmtree(p, ignore_errors=True)
        if self.claude:
            quiet(
                [
                    "powershell",
                    "-NoProfile",
                    "-Command",
                    "Remove-Item \"$env:USERPROFILE\\.local\\bin\\claude.exe\" -Force -ErrorAction SilentlyContinue; "
                    "Remove-Item \"$env:USERPROFILE\\.local\\share\\claude\" -Recurse -Force -ErrorAction SilentlyContinue",
                ]
            )
            quiet(["winget", "uninstall", "Anthropic.ClaudeCode", "--silent"])
        # the program folder last (we run from here, Python itself lives elsewhere)
        os.chdir(os.environ.get("TEMP", os.path.expanduser("~")))
        shutil.rmtree(FOLDER, ignore_errors=True)
        self.done.emit()


class Window(QWidget):
    def __init__(self):
        super().__init__()
        self.f = colors(system_light())
        apply_theme(QApplication.instance(), self.f)
        self.setObjectName("root")
        self.setStyleSheet(
            stylesheet(self.f) + "QLabel#big { font-size: 22px; font-weight: 650; } QCheckBox { padding: 9px 0; }"
        )
        self.setWindowTitle(T("Uninstall Lino Dive"))
        ico = os.path.join(FOLDER, "assets", "icon.ico")
        if os.path.isfile(ico):
            self.setWindowIcon(QIcon(ico))
        self.resize(480, 420)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(28, 24, 28, 22)
        title = QLabel(T("Uninstall Lino Dive"))
        title.setObjectName("big")
        lay.addWidget(title)
        self.text = QLabel(T("This removes Lino Dive, its shortcuts, autostart and its connection to Claude Code."))
        self.text.setObjectName("hint")
        self.text.setWordWrap(True)
        lay.addWidget(self.text)
        lay.addSpacing(12)
        mb = sum(
            os.path.getsize(os.path.join(w, f)) for p in speech_model_folders() for w, _, fs in os.walk(p) for f in fs
        ) // (1024 * 1024)
        self.model = QCheckBox(T("Also delete the speech recognition model ({mb} MB)", mb=mb or 650))
        self.model.setChecked(True)
        self.claude = QCheckBox(T("Also uninstall Claude Code (only if you don't use it for anything else)"))
        for c in (self.model, self.claude):
            c.setContentsMargins(0, 8, 0, 8)
        self.options = card(self.model, self.claude)
        lay.addWidget(self.options)
        stays = QLabel(T("Python stays installed, other programs may need it."))
        stays.setObjectName("muted")
        stays.setWordWrap(True)
        lay.addWidget(stays)
        lay.addStretch(1)
        row = QHBoxLayout()
        row.addStretch(1)
        self.cancel_btn = QPushButton(T("Cancel"))
        self.cancel_btn.setObjectName("small")
        self.cancel_btn.clicked.connect(self.close)
        self.go_button = QPushButton(T("Uninstall"))
        self.go_button.setObjectName("primary")
        self.go_button.setStyleSheet(f"background: {self.f['red']}; border: 1px solid {self.f['red']}; color: white;")
        self.go_button.setCursor(Qt.PointingHandCursor)
        self.go_button.clicked.connect(self._go)
        row.addWidget(self.cancel_btn)
        row.addSpacing(8)
        row.addWidget(self.go_button)
        lay.addLayout(row)

    def _go(self):
        self.go_button.setEnabled(False)
        self.cancel_btn.setEnabled(False)
        self.options.setEnabled(False)
        self.text.setText(T("Removing Lino Dive …"))
        self.worker = Worker(self.model.isChecked(), self.claude.isChecked())
        self.worker.done.connect(self._done)
        self.worker.go()

    def _done(self):
        self.text.setText(T("Lino Dive was removed. Thanks for trying it!"))
        self.go_button.hide()
        self.cancel_btn.setText(T("Close"))
        self.cancel_btn.setEnabled(True)


def main():
    app = QApplication(sys.argv)
    w = Window()
    w.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
