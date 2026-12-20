"""
Lino Dive - installer.

Started by "Install Lino Dive.bat" (which makes sure Python is there first).
Installs everything step by step, signs you in to Claude, creates shortcuts.
Running it again is safe: finished steps are skipped or quickly checked.
"""

import crash_dialog  # noqa: F401  (first: shows a message box if anything below fails)
import os
import shutil
import subprocess
import sys
import threading
import time

from PySide6.QtCore import QObject, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPen
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

import config
from config import T
from launcher import apply_theme, Toggle, claude_path, colors, card, stylesheet, system_light, line, set_autostart

SOURCE = os.path.dirname(os.path.abspath(__file__))
TARGET = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "Programs", "Lino Dive")
OLD_FOLDER = os.path.join(os.path.expanduser("~"), "pc-steuerung")  # very first hand-made setup
OLD_FILES = ["sprach_taste.py", "pc_steuerung.py", "glas.py", "sprache.py", "installer_fehler.py"]  # before v0.1
FILES = [
    "engine.py",
    "pc_control.py",
    "overlay.py",
    "glass.py",
    "config.py",
    "launcher.py",
    "installer.py",
    "crash_dialog.py",
    "uninstall.py",
    os.path.join("assets", "icon.ico"),
    os.path.join("assets", "icon.png"),
]
PACKAGES = [
    "mcp<2",
    "uiautomation",
    "pyautogui",
    "pillow",
    "pynput",
    "sounddevice",
    "numpy",
    "onnx-asr[cpu,hub]",
    "PySide6",
    "mss",
]
SPEECH_MODEL = "nemo-parakeet-tdt-0.6b-v3"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
# older PowerShell: force TLS 1.2 and hide the (very slow) progress bar
PS_PREFIX = (
    "$ProgressPreference='SilentlyContinue'; "
    "try { [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12 } catch {}; "
)

STEPS = [
    ("windows", "Windows components"),
    ("packages", "Python packages"),
    ("files", "Lino Dive files"),
    ("claude", "Claude Code"),
    ("mcp", "PC control for Claude"),
    ("model", "Speech recognition"),
    ("shortcuts", "Shortcuts"),
]


def python_exe(window=True):
    folder = os.path.dirname(sys.executable)
    name = "python.exe" if window else "pythonw.exe"
    p = os.path.join(folder, name)
    return p if os.path.isfile(p) else sys.executable


# ======================================================================= worker
class Worker(QObject):
    status = Signal(str, str)  # step, waiting|working|done|there|failed
    line = Signal(str)
    done = Signal(bool)

    def go(self):
        threading.Thread(target=self._run_all, daemon=True).start()

    def _run(self, command, **kw):
        self.line.emit("> " + " ".join(command))
        p = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=NO_WINDOW,
            **kw,
        )
        for z in p.stdout:
            z = z.rstrip()
            if z:
                self.line.emit(z[-300:])
        return p.wait()

    def _run_all(self):
        ok = True
        for step, _ in STEPS:
            self.status.emit(step, "working")
            try:
                result = getattr(self, "_" + step)()
                self.status.emit(step, result or "done")
            except Exception as error:
                self.line.emit(f"!! {error}")
                self.status.emit(step, "failed")
                ok = False
                if step in ("packages", "files", "claude", "mcp"):
                    break  # later steps need these
        self.done.emit(ok)

    # --- steps
    def _windows(self):
        """Microsoft Visual C++ runtime: the speech recognition needs it, fresh PCs often don't have it."""
        sys32 = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32")
        if all(
            os.path.isfile(os.path.join(sys32, d)) for d in ("msvcp140.dll", "vcruntime140.dll", "vcruntime140_1.dll")
        ):
            return "there"
        self.line.emit("Installing Microsoft Visual C++ Runtime (Windows may ask for permission) ...")
        if shutil.which("winget"):
            self._run(
                [
                    "winget",
                    "install",
                    "-e",
                    "--id",
                    "Microsoft.VCRedist.2015+.x64",
                    "--accept-package-agreements",
                    "--accept-source-agreements",
                    "--silent",
                ]
            )
        if not os.path.isfile(os.path.join(sys32, "msvcp140.dll")):  # no winget, or it failed: direct
            dest = os.path.join(os.environ.get("TEMP", "."), "vc_redist.x64.exe")
            self._run(
                [
                    "powershell",
                    "-NoProfile",
                    "-Command",
                    PS_PREFIX + f"Invoke-WebRequest https://aka.ms/vs/17/release/vc_redist.x64.exe "
                    f"-OutFile '{dest}' -UseBasicParsing",
                ]
            )
            # needs admin rights -> Windows shows its "Allow changes?" question
            self._run(
                [
                    "powershell",
                    "-NoProfile",
                    "-Command",
                    f"Start-Process '{dest}' -ArgumentList '/install','/quiet','/norestart' -Verb RunAs -Wait",
                ]
            )
        if not os.path.isfile(os.path.join(sys32, "msvcp140.dll")):
            self.line.emit(T("If Windows asked for permission, click Try again and choose Yes."))
            raise RuntimeError("Visual C++ Runtime could not be installed")

    def _packages(self):
        if (
            self._run([python_exe(), "-m", "pip", "install", "--upgrade", "--disable-pip-version-check", *PACKAGES])
            != 0
        ):
            raise RuntimeError("pip install failed")
        test = "import PySide6.QtWidgets, numpy, sounddevice, pynput, uiautomation, pyautogui, mss, mcp, onnx_asr"
        if self._run([python_exe(), "-c", test]) != 0:
            raise RuntimeError("a package was installed but cannot be loaded")

    def _files(self):
        if os.path.normcase(SOURCE) == os.path.normcase(TARGET):
            return "there"
        os.makedirs(os.path.join(TARGET, "assets"), exist_ok=True)
        for d in FILES:
            shutil.copy2(os.path.join(SOURCE, d), os.path.join(TARGET, d))
        # files of older versions (German names) are not needed any more
        for d in OLD_FILES:
            try:
                os.remove(os.path.join(TARGET, d))
            except OSError:
                pass
        # keep what Claude already learned in an earlier setup (older versions called it erfahrungen.txt)
        fresh = os.path.join(TARGET, "lessons.txt")
        for old in (os.path.join(TARGET, "erfahrungen.txt"), os.path.join(OLD_FOLDER, "erfahrungen.txt")):
            if os.path.isfile(old) and not os.path.isfile(fresh):
                shutil.copy2(old, fresh)
                self.line.emit(f"Kept the learned lessons from {old}")
        cfg_ = config.load_settings()
        config.SETTINGS_FILE = os.path.join(TARGET, "settings.json")
        if os.path.isfile(config.SETTINGS_FILE):
            existing = config.load_settings()
            existing["language"] = cfg_["language"]
            cfg_ = existing
        config.save_settings(cfg_)

    def _claude(self):
        if claude_path():
            self._run([claude_path(), "--version"])
            return "there"
        self._run(
            [
                "powershell",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-Command",
                PS_PREFIX + "irm https://claude.ai/install.ps1 | iex",
            ]
        )
        if not claude_path():
            raise RuntimeError("Claude Code was not found after the install")

    def _mcp(self):
        c = claude_path()
        for old_name in ("lino-dive", "pc-steuerung"):  # pc-steuerung = name before v0.1
            self._run([c, "mcp", "remove", old_name, "--scope", "user"])
        if (
            self._run(
                [
                    c,
                    "mcp",
                    "add",
                    "lino-dive",
                    "--scope",
                    "user",
                    "--",
                    python_exe(window=False),
                    os.path.join(TARGET, "pc_control.py"),
                ]
            )
            != 0
        ):
            raise RuntimeError("claude mcp add failed")

    def _model(self):
        code = "import onnx_asr; onnx_asr.load_model(%r, quantization='int8'); print('model ready')" % SPEECH_MODEL
        if (
            self._run(
                [python_exe(), "-c", code],
                env={**os.environ, "HF_HUB_DISABLE_SYMLINKS_WARNING": "1", "PYTHONIOENCODING": "utf-8"},
            )
            != 0
        ):
            raise RuntimeError("speech model download failed")

    def _shortcuts(self):
        ps = r"""
$s = New-Object -ComObject WScript.Shell
foreach ($ordner in @([Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Programs'))) {
  $l = $s.CreateShortcut((Join-Path $ordner 'Lino Dive.lnk'))
  $l.TargetPath = '%s'
  $l.Arguments = '"%s"'
  $l.WorkingDirectory = '%s'
  $l.IconLocation = '%s'
  $l.Description = 'Lino Dive - control your PC with your voice'
  $l.Save()
}
""" % (
            python_exe(window=False),
            os.path.join(TARGET, "launcher.py"),
            TARGET,
            os.path.join(TARGET, "assets", "icon.ico"),
        )
        if self._run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps]) != 0:
            raise RuntimeError("could not create shortcuts")
        self._apps_entry()

    def _apps_entry(self):
        """Entry in Windows Settings > Apps, so Lino Dive can be uninstalled like any other program."""
        if sys.platform != "win32":
            return
        import winreg

        k = winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Uninstall\LinoDive")
        size_px = sum(os.path.getsize(os.path.join(w, f)) for w, _, fs in os.walk(TARGET) for f in fs) // 1024
        for name, val in (
            ("DisplayName", "Lino Dive"),
            ("DisplayVersion", config.VERSION),
            ("Publisher", "Lino Dive (open source)"),
            ("DisplayIcon", os.path.join(TARGET, "assets", "icon.ico")),
            ("InstallLocation", TARGET),
            ("UninstallString", f'"{python_exe(window=False)}" "{os.path.join(TARGET, "uninstall.py")}"'),
            ("URLInfoAbout", config.REPO_URL),
        ):
            winreg.SetValueEx(k, name, 0, winreg.REG_SZ, val)
        for name, val in (("NoModify", 1), ("NoRepair", 1), ("EstimatedSize", size_px)):
            winreg.SetValueEx(k, name, 0, winreg.REG_DWORD, val)
        winreg.CloseKey(k)


# ======================================================================= UI
class StatusDot(QWidget):
    """Status dot: waiting (ring), working (spinner), done (check), failed (cross)."""

    def __init__(self, f):
        super().__init__()
        self.f = f
        self.state = "waiting"
        self.setFixedSize(22, 22)
        self.t = QTimer(self)
        self.t.timeout.connect(self.update)
        self.t.start(30)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(2, 2, 18, 18)
        if self.state == "working":
            pen = QPen(QColor(self.f["accent"]), 2.4)
            pen.setCapStyle(Qt.RoundCap)
            p.setPen(pen)
            p.drawArc(r, int(-time.time() * 360 * 16) % (360 * 16), 100 * 16)
        elif self.state in ("done", "there"):
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(self.f["green"]))
            p.drawEllipse(r)
            pen = QPen(QColor("#FFFFFF"), 2.2)
            pen.setCapStyle(Qt.RoundCap)
            p.setPen(pen)
            p.drawPolyline([QPointF(7, 11.5), QPointF(10, 14.5), QPointF(15, 8.5)])
        elif self.state == "failed":
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(self.f["red"]))
            p.drawEllipse(r)
            pen = QPen(QColor("#FFFFFF"), 2.2)
            pen.setCapStyle(Qt.RoundCap)
            p.setPen(pen)
            p.drawLine(8, 8, 14, 14)
            p.drawLine(14, 8, 8, 14)
        else:
            p.setPen(QPen(QColor(self.f["border"]), 2))
            p.drawEllipse(r)


class Installer(QWidget):
    signin = Signal(bool)

    def __init__(self):
        super().__init__()
        self.f = colors(system_light())
        apply_theme(QApplication.instance(), self.f)
        self.setObjectName("root")
        self.setStyleSheet(stylesheet(self.f) + "QLabel#big { font-size: 24px; font-weight: 650; }")
        self.setWindowTitle(T("Install Lino Dive"))
        ico = os.path.join(SOURCE, "assets", "icon.ico")
        if os.path.isfile(ico):
            self.setWindowIcon(QIcon(ico))
        self.resize(560, 600)
        self.worker = Worker()
        self.worker.status.connect(self._step_state)
        self.worker.line.connect(lambda z: self.details.appendPlainText(z))
        self.worker.done.connect(self._installed)
        self.signin.connect(self._signin_result)
        self._build()

    def _build(self):
        main_text = QVBoxLayout(self)
        main_text.setContentsMargins(30, 26, 30, 24)
        self.pages = QStackedWidget()
        main_text.addWidget(self.pages)
        for fn in (self._page_welcome, self._page_install, self._page_signin, self._page_done):
            self.pages.addWidget(fn())

    def _header(self, lay, title, text):
        head = QHBoxLayout()
        logo = QLabel()
        ico = os.path.join(SOURCE, "assets", "icon.png")
        if os.path.isfile(ico):
            logo.setPixmap(QIcon(ico).pixmap(52, 52))
        head.addWidget(logo, 0, Qt.AlignTop)
        head.addSpacing(10)
        column = QVBoxLayout()
        column.setSpacing(4)
        t = QLabel(title)
        t.setObjectName("big")
        column.addWidget(t)
        if text:
            u = QLabel(text)
            u.setObjectName("hint")
            u.setWordWrap(True)
            column.addWidget(u)
        head.addLayout(column, 1)
        lay.addLayout(head)
        lay.addSpacing(14)

    def _button_row(self, lay, *buttons):
        row = QHBoxLayout()
        row.addStretch(1)
        for k in buttons:
            row.addWidget(k)
        lay.addLayout(row)

    def _main_btn(self, text):
        k = QPushButton(text)
        k.setObjectName("primary")
        k.setCursor(Qt.PointingHandCursor)
        return k

    # --- page 1
    def _page_welcome(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        top_row = QHBoxLayout()
        top_row.addStretch(1)
        self.language_box = QComboBox()
        self.language_box.addItem("English", "en")
        self.language_box.addItem("Deutsch", "de")
        self.language_box.setCurrentIndex(1 if config.LANGUAGE == "de" else 0)
        self.language_box.setMinimumWidth(120)
        self.language_box.currentIndexChanged.connect(self._language_changed)
        top_row.addWidget(self.language_box)
        lay.addLayout(top_row)
        self._header(lay, "Lino Dive", T("Control your PC with your voice."))
        text = QLabel(
            T("Hold a key, say what you want, and Claude does it: open apps, click, type, search, " "fill in forms.")
        )
        text.setWordWrap(True)
        lay.addWidget(text)
        lay.addSpacing(10)
        g = QLabel(T("What will be installed").upper())
        g.setObjectName("group")
        lay.addWidget(g)
        points = []
        for t_ in (
            "Python packages for speech, the overlay and PC control",
            "Claude Code (if you don't have it yet)",
            "Speech recognition model, about 650 MB, runs on your PC",
            "Lino Dive with shortcuts on the desktop and in the Start menu",
        ):
            l = QLabel("•  " + T(t_))
            l.setWordWrap(True)
            l.setContentsMargins(0, 8, 0, 8)
            points.append(l)
        lay.addWidget(card(*points))
        lay.addSpacing(8)
        plan_note = QLabel(
            T(
                "You need a Claude Pro or Max plan. Lino Dive uses it through Claude Code, the official app "
                "from Anthropic."
            )
        )
        plan_note.setObjectName("muted")
        plan_note.setWordWrap(True)
        lay.addWidget(plan_note)
        lay.addStretch(1)
        k = self._main_btn(T("Install"))
        k.clicked.connect(self._install)
        self._button_row(lay, k)
        return w

    # --- page 2
    def _page_install(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        self._header(lay, T("Installing"), T("This takes a few minutes. You can keep using your PC."))
        self.points, self.dot_texts = {}, {}
        lines = []
        for step, text in STEPS:
            z = QWidget()
            zl = QHBoxLayout(z)
            zl.setContentsMargins(0, 9, 0, 9)
            pk = StatusDot(self.f)
            name = QLabel(T(text))
            st = QLabel(T("waiting"))
            st.setObjectName("muted")
            zl.addWidget(pk)
            zl.addSpacing(8)
            zl.addWidget(name, 1)
            zl.addWidget(st)
            self.points[step], self.dot_texts[step] = pk, st
            lines.append(z)
        lay.addWidget(card(*lines))
        self.details = QPlainTextEdit()
        self.details.setReadOnly(True)
        self.details.setMaximumBlockCount(2000)
        self.details.hide()
        lay.addWidget(self.details, 1)
        self.error_label = QLabel(T("Something went wrong. Check the details and try again."))
        self.error_label.setStyleSheet(f"color: {self.f['red']};")
        self.error_label.setWordWrap(True)
        self.error_label.hide()
        lay.addWidget(self.error_label)
        lay.addStretch(1)
        self.details_button = QPushButton(T("Show details"))
        self.details_button.setObjectName("small")
        self.details_button.clicked.connect(self._toggle_details)
        self.retry = self._main_btn(T("Try again"))
        self.retry.clicked.connect(self._install)
        self.retry.hide()
        self.ai_button = QPushButton(T("Copy error for AI"))
        self.ai_button.setObjectName("small")
        self.ai_button.clicked.connect(self._copy_for_ai)
        self.ai_button.hide()
        row = QHBoxLayout()
        row.addWidget(self.details_button)
        row.addWidget(self.ai_button)
        row.addStretch(1)
        row.addWidget(self.retry)
        lay.addLayout(row)
        return w

    # --- page 3
    def _page_signin(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        self._header(
            lay,
            T("Sign in to Claude"),
            T(
                "Lino Dive uses your own Claude account. A window opens, then "
                "your browser: sign in there and come back."
            ),
        )
        lay.addStretch(1)
        self.signin_status = QLabel(T("Not signed in yet"))
        self.signin_status.setAlignment(Qt.AlignCenter)
        self.signin_status.setObjectName("hint")
        lay.addWidget(self.signin_status)
        lay.addSpacing(10)
        self.signin_button = self._main_btn(T("Sign in"))
        self.signin_button.clicked.connect(self._sign_in)
        r = QHBoxLayout()
        r.addStretch(1)
        r.addWidget(self.signin_button)
        r.addStretch(1)
        lay.addLayout(r)
        lay.addStretch(2)
        later = QPushButton(T("Skip for now"))
        later.setObjectName("small")
        later.clicked.connect(lambda: self.pages.setCurrentIndex(3))
        self._button_row(lay, later)
        return w

    # --- page 4
    def _page_done(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        pressed_key = config.key_label(config.load_settings()["talk_key"])
        self.done_head_text = T(
            "Hold {key} anywhere and speak. Lino Dive shows what you say at the top of the " "screen.", key=pressed_key
        )
        self._header(lay, T("You're all set"), self.done_head_text)
        g = QLabel(T("Try saying").upper())
        g.setObjectName("group")
        lay.addWidget(g)
        sentences = (
            ["Öffne Chrome und such auf YouTube nach Lofi-Musik", "Mach lauter", "Was ist 12 mal 7"]
            if config.LANGUAGE == "de"
            else ["Open Chrome and search YouTube for lofi music", "Turn it up", "What is 12 times 7"]
        )
        ls = []
        for s_ in sentences:
            l = QLabel("“" + s_ + "”")
            l.setContentsMargins(0, 9, 0, 9)
            ls.append(l)
        lay.addWidget(card(*ls))
        lay.addSpacing(10)
        if not self._has_microphone():
            warning = QLabel("⚠ " + T("No microphone found. Plug one in, then start Lino Dive."))
            warning.setWordWrap(True)
            warning.setStyleSheet(f"color: {self.f['red']};")
            lay.addWidget(warning)
            lay.addSpacing(6)
        self.autostart_toggle = Toggle(False, self.f)
        lay.addWidget(card(line(T("Start with Windows"), self.autostart_toggle)))
        lay.addStretch(1)
        k = self._main_btn(T("Open Lino Dive"))
        k.clicked.connect(self._open_app)
        self._button_row(lay, k)
        return w

    @staticmethod
    def _has_microphone():
        try:
            import sounddevice as sd

            return any(d["max_input_channels"] > 0 for d in sd.query_devices())
        except Exception:
            return True  # can't tell -> don't scare anyone

    # ------------------------------------------------------------ actions
    def _language_changed(self):
        code = self.language_box.currentData()
        config.set_language(code)
        e = config.load_settings()
        e["language"] = code
        try:
            config.save_settings(e)
        except Exception:
            pass
        old = self.layout()
        QWidget().setLayout(old)
        self._build()
        self.setWindowTitle(T("Install Lino Dive"))

    def _install(self):
        self.pages.setCurrentIndex(1)
        self.retry.hide()
        self.ai_button.hide()
        self.error_label.hide()
        for s in self.points:
            self._step_state(s, "waiting")
        self.worker.go()

    def _toggle_details(self):
        visible = not self.details.isVisible()
        self.details.setVisible(visible)
        self.details_button.setText(T("Hide details") if visible else T("Show details"))

    def _step_state(self, step, state):
        self.points[step].state = state
        self.dot_texts[step].setText(
            T(
                {
                    "waiting": "waiting",
                    "working": "working …",
                    "done": "done",
                    "there": "already there",
                    "failed": "failed",
                }[state]
            )
        )

    def _copy_for_ai(self):
        QApplication.clipboard().setText(config.ai_prompt(T("installer"), self.details.toPlainText()))
        self.error_label.setText(T("Copied. Paste it into ChatGPT, Claude or Gemini."))

    def _installed(self, ok):
        if not ok:
            self.retry.show()
            self.ai_button.show()
            self.error_label.setText(T("Something went wrong. Check the details and try again."))
            self.error_label.show()
            if not self.details.isVisible():
                self._toggle_details()
            return
        old = self.pages.widget(3)
        self.pages.removeWidget(old)
        old.deleteLater()
        self.pages.addWidget(self._page_done())
        self.pages.setCurrentIndex(2)
        self._check_signin(once=True)

    def _sign_in(self):
        c = claude_path()
        if not c:
            return
        subprocess.Popen([c, "auth", "login"], creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))
        self.signin_status.setText(T("Waiting for you to sign in …"))
        self.signin_button.setEnabled(False)
        self._check_signin()

    def _check_signin(self, once=False):
        def go():
            for _ in range(1 if once else 300):
                try:
                    r = subprocess.run(
                        [claude_path(), "auth", "status"], capture_output=True, timeout=20, creationflags=NO_WINDOW
                    )
                    if r.returncode == 0:
                        self.signin.emit(True)
                        return
                except Exception:
                    pass
                time.sleep(2)
            self.signin.emit(False)

        threading.Thread(target=go, daemon=True).start()

    def _signin_result(self, ok):
        if ok:
            self.signin_status.setText("✓ " + T("Signed in"))
            QTimer.singleShot(700, lambda: self.pages.setCurrentIndex(3))
        else:
            self.signin_button.setEnabled(True)
            self.signin_status.setText(T("Not signed in yet"))

    def _open_app(self):
        if self.autostart_toggle.is_on():
            e = config.load_settings()
            e["start_with_windows"] = True
            config.save_settings(e)
            try:
                set_autostart(True, os.path.join(TARGET, "launcher.py"))
            except Exception:
                pass
        subprocess.Popen([python_exe(window=False), os.path.join(TARGET, "launcher.py")], cwd=TARGET)
        QApplication.quit()


def main():
    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("LinoDive.Installer")
        except Exception:
            pass
    app = QApplication(sys.argv)
    window = Installer()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
