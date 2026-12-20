"""
Lino Dive - launcher.

The window you open from the desktop: start/stop the voice control, change settings
(keys, language, microphone, models, sounds ...) and see what happened.
Closing the window keeps Lino Dive running in the tray (next to the clock).

Start with "--tray" to start hidden (used by "Start with Windows").
"""

import crash_dialog  # noqa: F401  (first: shows a message box if anything below fails)
import math
import os
import shutil
import subprocess
import sys
import threading
import time

from PySide6.QtCore import QEasingCurve, QObject, QProcess, QPropertyAnimation, QRectF, Qt, QTimer, Signal, Property
from PySide6.QtGui import QAction, QColor, QFont, QIcon, QPainter, QPainterPath, QPen, QLinearGradient
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSlider,
    QStackedWidget,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

import config
from config import T

APP = config.APP_DIR
ICON = os.path.join(APP, "assets", "icon.ico")
ENGINE = os.path.join(APP, "engine.py")
INSTALLER = os.path.join(APP, "installer.py")
NAME = "Lino Dive"


# ======================================================================= helpers
def system_light():
    if sys.platform != "win32":
        return False
    try:
        import winreg

        k = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize")
        return winreg.QueryValueEx(k, "AppsUseLightTheme")[0] == 1
    except Exception:
        return False


def claude_path():
    return shutil.which("claude") or next(
        (p for p in (os.path.expanduser(r"~\.local\bin\claude.exe"),) if os.path.isfile(p)), None
    )


def python_no_console():
    """pythonw.exe next to the running python (no black console window)."""
    folder = os.path.dirname(sys.executable)
    w = os.path.join(folder, "pythonw.exe")
    return w if os.path.isfile(w) else sys.executable


def microphones():
    try:
        import sounddevice as sd

        names, seen = [], set()
        for d in sd.query_devices():
            n = d["name"].strip()
            if d["max_input_channels"] <= 0 or n in seen:
                continue
            if any(w in n.lower() for w in ("soundmapper", "primärer", "primary sound", "stereomix", "stereo mix")):
                continue
            seen.add(n)
            names.append(n)
        return names
    except Exception:
        return []


def set_autostart(on, launcher=None):
    if sys.platform != "win32":
        return
    import winreg

    k = winreg.OpenKey(
        winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run", 0, winreg.KEY_SET_VALUE
    )
    if on:
        winreg.SetValueEx(
            k, NAME, 0, winreg.REG_SZ, f'"{python_no_console()}" "{launcher or os.path.abspath(__file__)}" --tray'
        )
    else:
        try:
            winreg.DeleteValue(k, NAME)
        except FileNotFoundError:
            pass


# ======================================================================= theme
def colors(light):
    if light:
        return dict(
            bg="#F3F4F7",
            card="#FFFFFF",
            border="#E3E5EA",
            text="#16171B",
            muted="#6B6F7A",
            accent="#2563EB",
            accent_text="#FFFFFF",
            green="#0E9F6E",
            red="#DC2626",
            field="#F3F4F7",
            hover="#EBEDF1",
            segment="#E6E8EC",
        )
    return dict(
        bg="#101114",
        card="#191A1F",
        border="#26282F",
        text="#F2F3F5",
        muted="#8B8F99",
        accent="#60A5FA",
        accent_text="#0B1220",
        green="#34D399",
        red="#F87171",
        field="#22242A",
        hover="#24262D",
        segment="#1E2026",
    )


def stylesheet(f):
    return f"""
    * {{ font-family: "Segoe UI Variable Text", "Segoe UI", "Inter"; color: {f['text']}; }}
    QWidget#root {{ background: {f['bg']}; }}
    QLabel#title {{ font-size: 19px; font-weight: 600; }}
    QLabel#muted, QLabel.muted {{ color: {f['muted']}; font-size: 12px; }}
    QLabel#group {{ color: {f['muted']}; font-size: 11px; font-weight: 600; letter-spacing: 0.6px; }}
    QLabel#hint {{ color: {f['muted']}; font-size: 13px; }}
    QFrame#card {{ background: {f['card']}; border: 1px solid {f['border']}; border-radius: 14px; }}
    QFrame#banner {{ background: {f['card']}; border: 1px solid {f['red']}; border-radius: 12px; }}
    QFrame#segments {{ background: {f['segment']}; border-radius: 10px; }}
    QPushButton#segment {{ background: transparent; border: none; border-radius: 8px; padding: 6px 14px;
        color: {f['muted']}; font-weight: 600; }}
    QPushButton#segment:checked {{ background: {f['card']}; color: {f['text']}; }}
    QPushButton#primary {{ background: {f['accent']}; color: {f['accent_text']}; border: 1px solid {f['accent']};
        border-radius: 21px; min-height: 20px;
        font-size: 15px; font-weight: 600; padding: 11px 34px; }}
    QPushButton#primary[running="true"] {{ background: {f['field']}; color: {f['text']}; border: 1px solid {f['border']};
        border-radius: 21px; }}
    QPushButton#primary:hover {{ padding-top: 10px; padding-bottom: 12px; }}
    QPushButton#small {{ background: {f['field']}; border: 1px solid {f['border']}; border-radius: 8px;
        padding: 6px 12px; }}
    QPushButton#small:hover {{ background: {f['hover']}; }}
    QPushButton#keybtn {{ background: {f['field']}; border: 1px solid {f['border']}; border-radius: 8px;
        padding: 6px 12px; font-weight: 600; min-width: 150px; }}
    QPushButton#keybtn[waiting="true"] {{ border: 1px solid {f['accent']}; color: {f['accent']}; }}
    QComboBox {{ background: {f['field']}; border: 1px solid {f['border']}; border-radius: 8px; padding: 6px 10px;
        min-width: 150px; }}
    QComboBox::drop-down {{ border: none; width: 22px; }}
    QComboBox QFrame {{ background: {f['card']}; border: none; }}
    QComboBox QAbstractItemView {{ background: {f['card']}; color: {f['text']}; border: 1px solid {f['border']};
        selection-background-color: {f['hover']}; selection-color: {f['text']}; outline: none; padding: 4px; }}
    QComboBox QAbstractItemView::item {{ padding: 6px 8px; min-height: 22px; border-radius: 6px; }}
    QPlainTextEdit {{ background: {f['card']}; border: 1px solid {f['border']}; border-radius: 12px; padding: 8px;
        font-family: "Cascadia Mono", "Consolas", "DejaVu Sans Mono"; font-size: 12px; }}
    QScrollArea {{ background: transparent; border: none; }}
    QScrollBar:vertical {{ background: transparent; width: 8px; margin: 2px; }}
    QScrollBar::handle:vertical {{ background: {f['border']}; border-radius: 4px; min-height: 30px; }}
    QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; }}
    QSlider::groove:horizontal {{ height: 4px; background: {f['border']}; border-radius: 2px; }}
    QSlider::sub-page:horizontal {{ background: {f['accent']}; border-radius: 2px; }}
    QSlider::handle:horizontal {{ background: {f['card']}; border: 1px solid {f['border']}; width: 16px;
        height: 16px; margin: -7px 0; border-radius: 8px; }}
    """


def apply_theme(app, f):
    """Fusion style + matching palette: Windows' own style draws dropdown lists black in light mode."""
    from PySide6.QtGui import QPalette

    app.setStyle("Fusion")
    pal = QPalette()
    for role, key in (
        (QPalette.Window, "bg"),
        (QPalette.Base, "card"),
        (QPalette.AlternateBase, "field"),
        (QPalette.Button, "field"),
        (QPalette.ToolTipBase, "card"),
    ):
        pal.setColor(role, QColor(f[key]))
    for role in (
        QPalette.WindowText,
        QPalette.Text,
        QPalette.ButtonText,
        QPalette.ToolTipText,
        QPalette.HighlightedText,
    ):
        pal.setColor(role, QColor(f["text"]))
    pal.setColor(QPalette.Highlight, QColor(f["hover"]))
    pal.setColor(QPalette.PlaceholderText, QColor(f["muted"]))
    app.setPalette(pal)


# ======================================================================= small widgets
class Toggle(QWidget):
    """iOS-style toggle."""

    toggled = Signal(bool)

    def __init__(self, on=False, f=None):
        super().__init__()
        self._on = on
        self._pos = 1.0 if on else 0.0
        self.f = f
        self.setFixedSize(42, 24)
        self.setCursor(Qt.PointingHandCursor)
        self.anim = QPropertyAnimation(self, b"knob", self)
        self.anim.setDuration(160)
        self.anim.setEasingCurve(QEasingCurve.OutCubic)

    def _get(self):
        return self._pos

    def _set(self, v):
        self._pos = v
        self.update()

    knob = Property(float, _get, _set)

    def is_on(self):
        return self._on

    def mousePressEvent(self, _e):
        self._on = not self._on
        self.anim.stop()
        self.anim.setStartValue(self._pos)
        self.anim.setEndValue(1.0 if self._on else 0.0)
        self.anim.start()
        self.toggled.emit(self._on)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        off, on = QColor(self.f["border"]), QColor(self.f["accent"])
        c = QColor(
            int(off.red() + (on.red() - off.red()) * self._pos),
            int(off.green() + (on.green() - off.green()) * self._pos),
            int(off.blue() + (on.blue() - off.blue()) * self._pos),
        )
        p.setPen(Qt.NoPen)
        p.setBrush(c)
        p.drawRoundedRect(QRectF(0, 0, 42, 24), 12, 12)
        p.setBrush(QColor("#FFFFFF"))
        p.drawEllipse(QRectF(3 + self._pos * 18, 3, 18, 18))


class KeyButton(QPushButton):
    """Click it, then press a key (or a mouse side button)."""

    chosen = Signal(str)

    QT_NAMES = {
        Qt.Key_Insert: "insert",
        Qt.Key_Pause: "pause",
        Qt.Key_ScrollLock: "scroll_lock",
        Qt.Key_CapsLock: "caps_lock",
        Qt.Key_Home: "home",
        Qt.Key_End: "end",
        Qt.Key_PageUp: "page_up",
        Qt.Key_PageDown: "page_down",
        Qt.Key_Menu: "menu",
        Qt.Key_Print: "print_screen",
        Qt.Key_NumLock: "num_lock",
    }
    VK_NAMES = {0xA3: "ctrl_r", 0xA5: "alt_r", 0xA1: "shift_r"}

    def __init__(self, name):
        super().__init__(config.key_label(name))
        self.setObjectName("keybtn")
        self.name = name
        self.waiting = False
        self.setCursor(Qt.PointingHandCursor)
        self.clicked.connect(self._start)

    def set_key(self, name):
        self.name = name
        self.setText(config.key_label(name))

    def _status(self, waiting):
        self.waiting = waiting
        self.setProperty("waiting", "true" if waiting else "false")
        self.style().unpolish(self)
        self.style().polish(self)
        self.setText(T("Press a key or mouse button …") if waiting else config.key_label(self.name))

    def _start(self):
        if self.waiting:
            self._status(False)
            self.releaseKeyboard()
            return
        self._status(True)
        self.grabKeyboard()

    def keyPressEvent(self, e):
        if not self.waiting:
            return super().keyPressEvent(e)
        k = e.key()
        name = None
        vk = e.nativeVirtualKey()
        if k == Qt.Key_Escape:
            name = self.name
        elif Qt.Key_F1 <= k <= Qt.Key_F24:
            name = f"f{k - Qt.Key_F1 + 1}"
        elif vk in self.VK_NAMES:
            name = self.VK_NAMES[vk]
        elif k in self.QT_NAMES:
            name = self.QT_NAMES[k]
        elif e.text() and e.text().isprintable() and len(e.text()) == 1:
            name = e.text().lower()
        elif vk:
            name = f"vk{vk}"
        if name:
            self.releaseKeyboard()
            self._status(False)
            if name != self.name:
                self.chosen.emit(name)

    def mousePressEvent(self, e):
        if self.waiting and e.button() in (Qt.BackButton, Qt.ForwardButton, Qt.MiddleButton):
            name = {Qt.BackButton: "mouse_x1", Qt.ForwardButton: "mouse_x2", Qt.MiddleButton: "mouse_middle"}[
                e.button()
            ]
            self.releaseKeyboard()
            self._status(False)
            self.chosen.emit(name)
            return
        super().mousePressEvent(e)


class Capsule(QWidget):
    """The status pill on the home page - a small copy of the overlay."""

    def __init__(self, f):
        super().__init__()
        self.f = f
        self.state = "off"  # off | starting | ready | stopping
        self.text = ""
        self.setFixedHeight(76)
        self.setMinimumWidth(320)
        self.t0 = time.time()
        self.ticker = QTimer(self)
        self.ticker.timeout.connect(self.update)
        self.ticker.start(33)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        fpath = QPainterPath()
        fpath.addRoundedRect(r, r.height() / 2, r.height() / 2)
        accent_color = QColor(
            {"ready": self.f["green"], "starting": self.f["accent"], "stopping": self.f["muted"]}.get(
                self.state, self.f["muted"]
            )
        )
        p.fillPath(fpath, QColor(self.f["card"]))
        g = QLinearGradient(0, r.height() * 0.35, 0, r.height())
        c0 = QColor(accent_color)
        c0.setAlpha(0)
        c1 = QColor(accent_color)
        c1.setAlpha(60 if self.state != "off" else 25)
        g.setColorAt(0, c0)
        g.setColorAt(1, c1)
        p.fillPath(fpath, g)
        p.setPen(QPen(QColor(self.f["border"]), 1))
        p.drawPath(fpath)
        # 5 bars
        t = time.time() - self.t0
        cx, cy = 52, r.center().y()
        for i in range(5):
            if self.state == "ready":
                h = 8 + 7 * (0.5 + 0.5 * math.sin(t * 2.2 + i * 0.9))
            elif self.state in ("starting", "stopping"):
                h = 6 + 16 * max(0.0, math.sin(t * 6 - i * 0.7)) ** 2
            else:
                h = 6
            x = cx - 22 + i * 10
            p.setPen(Qt.NoPen)
            p.setBrush(accent_color)
            p.drawRoundedRect(QRectF(x - 2.5, cy - h / 2, 5, h), 2.5, 2.5)
        p.setPen(QColor(self.f["text"]))
        font = QFont()
        font.setFamilies(["Segoe UI Variable Display", "Segoe UI", "Inter"])
        font.setPointSize(13)
        font.setWeight(QFont.DemiBold)
        p.setFont(font)
        p.drawText(QRectF(92, 0, r.width() - 110, r.height()), Qt.AlignVCenter | Qt.AlignLeft, self.text)


def card(*lines):
    frame = QFrame()
    frame.setObjectName("card")
    lay = QVBoxLayout(frame)
    lay.setContentsMargins(16, 6, 16, 6)
    lay.setSpacing(0)
    for i, z in enumerate(lines):
        if i:
            divider = QFrame()
            divider.setFixedHeight(1)
            divider.setStyleSheet("background: rgba(128,128,128,0.18);")
            lay.addWidget(divider)
        lay.addWidget(z)
    return frame


def line(text, widget, explanation=""):
    w = QWidget()
    lay = QHBoxLayout(w)
    lay.setContentsMargins(0, 10, 0, 10)
    left_col = QVBoxLayout()
    left_col.setSpacing(2)
    l1 = QLabel(text)
    l1.setWordWrap(True)
    left_col.addWidget(l1)
    if explanation:
        l2 = QLabel(explanation)
        l2.setObjectName("muted")
        l2.setWordWrap(True)
        left_col.addWidget(l2)
    lay.addLayout(left_col, 1)
    lay.addWidget(widget, 0, Qt.AlignVCenter)
    return w


# ======================================================================= main window
class Messenger(QObject):
    check = Signal(str)


class Launcher(QWidget):
    def __init__(self, tray_start=False):
        super().__init__()
        self.cfg = config.load_settings()
        config.set_language(self.cfg["language"])
        self.light = system_light()
        self.f = colors(self.light)
        apply_theme(QApplication.instance(), self.f)
        self.proc = None
        self.state = "off"
        self.restart_wanted = False
        self.messenger = Messenger()
        self.messenger.check.connect(self._check_done)

        self.setWindowTitle(NAME)
        if os.path.isfile(ICON):
            self.setWindowIcon(QIcon(ICON))
        self.setObjectName("root")
        self.setStyleSheet(stylesheet(self.f))
        self.resize(460, 640)
        self.setMinimumSize(420, 560)
        self._build()
        self._make_tray()
        self._check_setup()
        if self.cfg["listen_on_launch"]:
            QTimer.singleShot(300, self.launch)

    # ------------------------------------------------------------ layout
    def _build(self):
        main_text = QVBoxLayout(self)
        main_text.setContentsMargins(22, 18, 22, 18)
        main_text.setSpacing(14)

        head = QHBoxLayout()
        logo = QLabel()
        if os.path.isfile(ICON):
            logo.setPixmap(QIcon(ICON).pixmap(30, 30))
        title = QLabel(NAME)
        title.setObjectName("title")
        head.addWidget(logo)
        head.addSpacing(6)
        head.addWidget(title)
        head.addStretch(1)
        self.segments = QFrame()
        self.segments.setObjectName("segments")
        seg = QHBoxLayout(self.segments)
        seg.setContentsMargins(3, 3, 3, 3)
        seg.setSpacing(2)
        self.page_buttons = QButtonGroup(self)
        for i, name in enumerate(("Home", "Settings", "Activity")):
            k = QPushButton(T(name))
            k.setObjectName("segment")
            k.setCheckable(True)
            k.setCursor(Qt.PointingHandCursor)
            self.page_buttons.addButton(k, i)
            seg.addWidget(k)
        self.page_buttons.button(0).setChecked(True)
        self.page_buttons.idClicked.connect(lambda i: self.pages.setCurrentIndex(i))
        head.addWidget(self.segments)
        main_text.addLayout(head)

        self.pages = QStackedWidget()
        self.pages.addWidget(self._page_home())
        self.pages.addWidget(self._page_settings())
        self.pages.addWidget(self._page_activity())
        main_text.addWidget(self.pages, 1)

    def _page_home(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 8, 0, 0)
        lay.setSpacing(14)

        self.banner = QFrame()
        self.banner.setObjectName("banner")
        bl = QHBoxLayout(self.banner)
        bl.setContentsMargins(14, 10, 10, 10)
        self.banner_text = QLabel("")
        self.banner_text.setWordWrap(True)
        self.banner_button = QPushButton(T("Run the installer again"))
        self.banner_button.setObjectName("small")
        self.banner_button.clicked.connect(self._banner_action)
        self.banner_kind = "installer"
        self.banner_ai = QPushButton(T("Copy error for AI"))
        self.banner_ai.setObjectName("small")
        self.banner_ai.clicked.connect(self._copy_for_ai)
        self.banner_ai.hide()
        buttons = QVBoxLayout()
        buttons.setSpacing(6)
        buttons.addWidget(self.banner_button)
        buttons.addWidget(self.banner_ai)
        bl.addWidget(self.banner_text, 1)
        bl.addLayout(buttons)
        self.banner.hide()
        lay.addWidget(self.banner)

        lay.addStretch(1)
        self.capsule = Capsule(self.f)
        lay.addWidget(self.capsule)
        self.btn = QPushButton(T("Start"))
        self.btn.setObjectName("primary")
        self.btn.setCursor(Qt.PointingHandCursor)
        self.btn.clicked.connect(self._main_button)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(self.btn)
        row.addStretch(1)
        lay.addSpacing(6)
        lay.addLayout(row)
        lay.addSpacing(10)
        self.hint1 = QLabel()
        self.hint2 = QLabel()
        for h in (self.hint1, self.hint2):
            h.setObjectName("hint")
            h.setAlignment(Qt.AlignCenter)
            h.setWordWrap(True)
            lay.addWidget(h)
        lay.addStretch(1)

        examples = QLabel(T("Try saying") + ":")
        examples.setObjectName("group")
        lay.addWidget(examples)
        sentences = (
            [
                ("Öffne Chrome und such auf YouTube nach Lofi-Musik"),
                ("Mach lauter"),
                ("Was ist 12 mal 7"),
                ("Welches Bild in meinen Downloads ist am schärfsten?"),
            ]
            if config.LANGUAGE == "de"
            else [
                ("Open Chrome and search YouTube for lofi music"),
                ("Turn it up"),
                ("What is 12 times 7"),
                ("Which picture in my downloads is the sharpest?"),
            ]
        )
        ks = []
        for s_ in sentences:
            l = QLabel("“" + s_ + "”")
            l.setWordWrap(True)
            l.setContentsMargins(0, 9, 0, 9)
            ks.append(l)
        lay.addWidget(card(*ks))
        footer = QLabel(T("Uses your own Claude plan through Claude Code."))
        footer.setObjectName("muted")
        footer.setAlignment(Qt.AlignCenter)
        lay.addWidget(footer)
        self._update_texts()
        return w

    def _page_settings(self):
        region = QScrollArea()
        region.setWidgetResizable(True)
        region.setFrameShape(QFrame.NoFrame)
        inside = QWidget()
        inside.setStyleSheet("background: transparent;")
        lay = QVBoxLayout(inside)
        lay.setContentsMargins(0, 8, 6, 8)
        lay.setSpacing(8)

        def add_group(text):
            l = QLabel(T(text).upper())
            l.setObjectName("group")
            lay.addSpacing(8)
            lay.addWidget(l)

        # language
        add_group("Language")
        self.language_box = QComboBox()
        self.language_box.addItem("English", "en")
        self.language_box.addItem("Deutsch", "de")
        self.language_box.setCurrentIndex(1 if self.cfg["language"] == "de" else 0)
        self.language_box.currentIndexChanged.connect(
            lambda _: self._change("language", self.language_box.currentData())
        )
        lay.addWidget(card(line(T("Language"), self.language_box)))

        # keys
        add_group("Keys")
        self.keys = {}
        lines = []
        for setting, text, expl in (
            ("talk_key", "Talk", "Hold {key} and say what you want."),
            ("dictate_key", "Dictate", "Hold {key} to type what you say."),
            ("cancel_key", "Cancel", ""),
        ):
            k = KeyButton(self.cfg[setting])
            k.chosen.connect(lambda name, s=setting: self._key_chosen(s, name))
            self.keys[setting] = k
            lines.append(line(T(text), k))
        lay.addWidget(card(*lines))
        self.keys_info = QLabel(T("Use a key you don't type with (F-keys, Insert, Pause, mouse side buttons)."))
        self.keys_info.setObjectName("muted")
        self.keys_info.setWordWrap(True)
        lay.addWidget(self.keys_info)

        # voice
        add_group("Voice")
        self.mic_box = QComboBox()
        self.mic_box.addItem(T("Windows default"), "")
        for n in microphones():
            self.mic_box.addItem(n, n)
        if self.cfg["microphone"] and self.mic_box.findData(self.cfg["microphone"]) < 0:
            self.mic_box.addItem(self.cfg["microphone"], self.cfg["microphone"])
        self.mic_box.setCurrentIndex(max(0, self.mic_box.findData(self.cfg["microphone"])))
        self.mic_box.setMaximumWidth(220)
        self.mic_box.currentIndexChanged.connect(lambda _: self._change("microphone", self.mic_box.currentData()))
        sounds_toggle = Toggle(self.cfg["sounds"], self.f)
        sounds_toggle.toggled.connect(lambda v: self._change("sounds", v))
        self.volume_slider = QSlider(Qt.Horizontal)
        self.volume_slider.setRange(5, 100)
        self.volume_slider.setValue(int(self.cfg["volume"] * 100))
        self.volume_slider.setFixedWidth(150)
        self.volume_slider.sliderReleased.connect(
            lambda: self._change("volume", round(self.volume_slider.value() / 100, 2))
        )
        lay.addWidget(
            card(
                line(T("Microphone"), self.mic_box),
                line(T("Sounds"), sounds_toggle),
                line(T("Volume"), self.volume_slider),
            )
        )

        # claude
        add_group("Claude")
        models = [
            ("haiku", T("Haiku · fastest")),
            ("sonnet", T("Sonnet · smarter")),
            ("opus", T("Opus · smartest, slow")),
        ]
        self.fast_box = QComboBox()
        for val, text in models:
            self.fast_box.addItem(text, val)
        self.fast_box.setCurrentIndex(max(0, self.fast_box.findData(self.cfg["fast_model"])))
        self.fast_box.currentIndexChanged.connect(lambda _: self._change("fast_model", self.fast_box.currentData()))
        self.big_box = QComboBox()
        for val, text in models:
            self.big_box.addItem(text, val)
        self.big_box.addItem(T("Same as short commands"), "")
        self.big_box.setCurrentIndex(max(0, self.big_box.findData(self.cfg["big_model"])))
        self.big_box.currentIndexChanged.connect(lambda _: self._change("big_model", self.big_box.currentData()))
        lay.addWidget(card(line(T("Short commands"), self.fast_box), line(T("Big tasks"), self.big_box)))

        # behaviour
        add_group("Behaviour")
        lines = []
        for setting, text in (
            ("overlay", "Glass overlay at the top"),
            ("live", "Act while I'm still talking"),
            ("instant_commands", "Instant commands without Claude (volume, scroll, open …)"),
            ("start_with_windows", "Start with Windows"),
            ("listen_on_launch", "Start listening when Lino Dive opens"),
            ("show_in_recordings", "Show the overlay in screen recordings"),
        ):
            s_ = Toggle(self.cfg[setting], self.f)
            s_.toggled.connect(lambda v, k=setting: self._change(k, v))
            expl = (
                T("For demo videos. Claude's screenshots then see it too.") if setting == "show_in_recordings" else ""
            )
            lines.append(line(T(text), s_, expl))
        lay.addWidget(card(*lines))

        # about + uninstall
        add_group("About")
        remove_button = QPushButton(T("Uninstall …"))
        remove_button.setObjectName("small")
        remove_button.setStyleSheet(f"color: {self.f['red']};")
        remove_button.clicked.connect(self._uninstall)
        version = QLabel(f"Lino Dive {config.VERSION}")
        lay.addWidget(card(line(version.text(), remove_button)))
        lay.addStretch(1)

        self.restart_bar = QFrame()
        self.restart_bar.setObjectName("card")
        nl = QHBoxLayout(self.restart_bar)
        nl.setContentsMargins(14, 10, 10, 10)
        self.restart_text = QLabel(T("Changes apply after a restart of the voice engine. Restart now?"))
        self.restart_text.setWordWrap(True)
        now = QPushButton(T("Restart now"))
        now.setObjectName("primary")
        now.setStyleSheet("padding: 7px 16px; font-size: 13px; border-radius: 15px;")
        now.clicked.connect(self.restart)
        nl.addWidget(self.restart_text, 1)
        nl.addWidget(now)
        self.restart_bar.hide()

        region.setWidget(inside)
        outside = QWidget()
        al = QVBoxLayout(outside)
        al.setContentsMargins(0, 0, 0, 0)
        al.addWidget(region, 1)
        al.addWidget(self.restart_bar)
        return outside

    def _page_activity(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 8, 0, 0)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(3000)
        self.log.setPlaceholderText(T("Nothing yet. Press Start and hold your talk key."))
        lay.addWidget(self.log, 1)
        row = QHBoxLayout()
        row.addStretch(1)
        for text, fn in (
            ("Copy error for AI", self._copy_for_ai),
            ("Copy", lambda: QApplication.clipboard().setText(self.log.toPlainText())),
            ("Clear", self.log.clear),
        ):
            k = QPushButton(T(text))
            k.setObjectName("small")
            k.clicked.connect(fn)
            row.addWidget(k)
        lay.addLayout(row)
        return w

    # ------------------------------------------------------------ tray
    def _make_tray(self):
        self.tray = QSystemTrayIcon(QIcon(ICON) if os.path.isfile(ICON) else self.windowIcon(), self)
        self.tray.setToolTip(NAME)
        menu = QMenu()
        self.tray_open = QAction(T("Open"), self)
        self.tray_open.triggered.connect(self.bring_up)
        self.tray_start = QAction(T("Start"), self)
        self.tray_start.triggered.connect(self._main_button)
        quit_app = QAction(T("Quit Lino Dive"), self)
        quit_app.triggered.connect(self.quit_app)
        for a in (self.tray_open, self.tray_start, quit_app):
            menu.addAction(a)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(lambda reason: self.bring_up() if reason == QSystemTrayIcon.Trigger else None)
        self.tray.show()
        self._tray_hint_shown = False

    def bring_up(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def closeEvent(self, e):
        if self.tray.isVisible():
            e.ignore()
            self.hide()
            if not self._tray_hint_shown:
                self.tray.showMessage(
                    NAME, T("Lino Dive keeps running in the tray."), QSystemTrayIcon.Information, 2500
                )
                self._tray_hint_shown = True
        else:
            e.accept()

    def quit_app(self):
        self.halt()
        self.tray.hide()
        QApplication.quit()

    # ------------------------------------------------------------ settings
    def _change(self, setting, val):
        self.cfg[setting] = val
        config.save_settings(self.cfg)
        if setting == "start_with_windows":
            try:
                set_autostart(bool(val))
            except Exception as error:
                self._log(f"Autostart: {error}")
            return
        if setting == "listen_on_launch":
            return
        if setting == "language":
            config.set_language(val)
            self._rebuild()
        if setting in ("talk_key", "dictate_key"):
            self._update_texts()
        if self.state in ("ready", "starting"):
            self.restart_bar.show()

    def _key_chosen(self, setting, name):
        others = [self.cfg[k] for k in ("talk_key", "dictate_key", "cancel_key") if k != setting]
        if name in others:
            self.keys_info.setText("⚠ " + T("That key is already used."))
            QTimer.singleShot(
                2500,
                lambda: self.keys_info.setText(
                    T("Use a key you don't type with (F-keys, Insert, Pause, mouse side buttons).")
                ),
            )
            return
        self.keys[setting].set_key(name)
        self._change(setting, name)

    def _rebuild(self):
        """Language changed: rebuild every text."""
        page = self.pages.currentIndex()
        old = self.layout()
        QWidget().setLayout(old)  # drop the old layout and its widgets
        self._build()
        self.pages.setCurrentIndex(page)
        self.page_buttons.button(page).setChecked(True)
        self.tray_open.setText(T("Open"))
        self._status(self.state)
        self._check_setup()

    def _update_texts(self):
        self.hint1.setText(T("Hold {key} and say what you want.", key=config.key_label(self.cfg["talk_key"])))
        self.hint2.setText(
            T("Hold {key} to type what you say.", key=config.key_label(self.cfg["dictate_key"]))
            if self.cfg["dictate_key"]
            else ""
        )
        self._status(self.state)

    # ------------------------------------------------------------ setup check
    def _check_setup(self):
        def go():
            fpath = claude_path()
            if not fpath:
                self.messenger.check.emit(T("Claude Code is not installed."))
                return
            try:
                r = subprocess.run(
                    [fpath, "auth", "status"],
                    capture_output=True,
                    timeout=20,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                self.messenger.check.emit("" if r.returncode == 0 else T("You are not signed in to Claude."))
            except Exception:
                self.messenger.check.emit("")

        threading.Thread(target=go, daemon=True).start()

    def _check_done(self, problem):
        if problem:
            self.banner_kind = "signin" if problem == T("You are not signed in to Claude.") else "installer"
            self.banner_button.setText(T("Sign in") if self.banner_kind == "signin" else T("Run the installer again"))
            self.banner_text.setText("<b>" + T("Setup is not finished") + "</b><br>" + problem)
            self.banner.show()
        else:
            self.banner.hide()

    def _copy_for_ai(self):
        lines = self.log.toPlainText().splitlines()[-40:]
        QApplication.clipboard().setText(config.ai_prompt(T("launcher"), "\n".join(lines)))
        self.tray.showMessage(
            NAME, T("Copied. Paste it into ChatGPT, Claude or Gemini."), QSystemTrayIcon.Information, 2500
        )

    def _uninstall(self):
        self.halt()
        subprocess.Popen([python_no_console(), os.path.join(APP, "uninstall.py")], cwd=APP)
        self.tray.hide()
        QApplication.quit()

    def _banner_action(self):
        if self.banner_kind == "signin" and claude_path():
            subprocess.Popen(
                [claude_path(), "auth", "login"], creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
            )
            QTimer.singleShot(15000, self._check_setup)
            QTimer.singleShot(45000, self._check_setup)
        else:
            self._run_installer()

    def _run_installer(self):
        subprocess.Popen([python_no_console(), INSTALLER], cwd=APP)

    # ------------------------------------------------------------ engine
    def _main_button(self):
        if self.state in ("ready", "starting"):
            self.halt()
        else:
            self.launch()

    def launch(self):
        if self.proc is not None:
            return
        self.restart_bar.hide()
        self.proc = QProcess(self)
        self.proc.setProgram(python_no_console())
        self.proc.setArguments(["-u", ENGINE])
        self.proc.setWorkingDirectory(APP)
        proc_env = self.proc.processEnvironment()
        if proc_env.isEmpty():
            from PySide6.QtCore import QProcessEnvironment

            proc_env = QProcessEnvironment.systemEnvironment()
        proc_env.insert("PYTHONUNBUFFERED", "1")
        proc_env.insert("PYTHONIOENCODING", "utf-8")
        self.proc.setProcessEnvironment(proc_env)
        self.proc.setProcessChannelMode(QProcess.MergedChannels)
        self.proc.readyReadStandardOutput.connect(self._read)
        self.proc.finished.connect(self._finished)
        self._status("starting")
        self.last_error = ""
        self._log("— " + time.strftime("%H:%M:%S") + " —")
        self.proc.start()

    def halt(self):
        if self.proc is None:
            return
        self._status("stopping")
        pid = self.proc.processId()
        if sys.platform == "win32" and pid:
            # whole tree: the engine also started Claude Code sessions
            subprocess.run(
                ["taskkill", "/PID", str(pid), "/T", "/F"],
                capture_output=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        else:
            self.proc.kill()

    def restart(self):
        self.restart_bar.hide()
        if self.proc is None:
            self.launch()
        else:
            self.restart_wanted = True
            self.halt()

    def _finished(self, *_):
        unexpected = self.state in ("starting", "ready")  # not stopped by us
        self.proc = None
        self._status("off")
        if unexpected and not self.restart_wanted:
            text = getattr(self, "last_error", "") or T(
                "Lino Dive stopped unexpectedly. The last lines are in " "Activity."
            )
            self.banner_kind = "installer"
            self.banner_button.setText(T("Run the installer again"))
            self.banner_ai.show()
            self.banner_text.setText("<b>" + T("Lino Dive stopped") + "</b><br>" + text)
            self.banner.show()
            self.bring_up()
        if self.restart_wanted:
            self.restart_wanted = False
            QTimer.singleShot(200, self.launch)

    def _read(self):
        if self.proc is None:
            return
        raw = bytes(self.proc.readAllStandardOutput()).decode("utf-8", "replace")
        for z in raw.splitlines():
            if z.strip() == "@@READY":
                self._status("ready")
                self.banner.hide()
                continue
            if z.startswith("@@ERROR "):
                self.last_error = z[8:]
                z = z[8:]
            self._log(z)

    def _log(self, text):
        if text.strip():
            self.log.appendPlainText(text.rstrip())

    def _status(self, state):
        self.state = state
        if not hasattr(self, "capsule"):
            return
        pressed_key = config.key_label(self.cfg["talk_key"])
        self.capsule.state = state
        self.capsule.text = {
            "off": T("Not running"),
            "starting": T("Starting …"),
            "ready": T("Listening for {key}", key=pressed_key),
            "stopping": T("Stopping …"),
        }[state]
        running = state in ("ready", "starting")
        self.btn.setText(T("Stop") if running else T("Start"))
        self.btn.setProperty("running", "true" if running else "false")
        self.btn.style().unpolish(self.btn)
        self.btn.style().polish(self.btn)
        if hasattr(self, "tray_start"):
            self.tray_start.setText(T("Stop") if running else T("Start"))
            self.tray.setToolTip(f"{NAME} · {self.capsule.text}")


# ======================================================================= start
def main():
    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("LinoDive.Launcher")
        except Exception:
            pass
    app = QApplication(sys.argv)
    app.setApplicationName(NAME)
    app.setQuitOnLastWindowClosed(False)

    # only one launcher at a time: a second start just shows the first one
    sock = QLocalSocket()
    sock.connectToServer("LinoDiveLauncher")
    if sock.waitForConnected(300):
        sock.write(b"show")
        sock.flush()
        sock.waitForBytesWritten(300)
        return
    server = QLocalServer()
    QLocalServer.removeServer("LinoDiveLauncher")
    server.listen("LinoDiveLauncher")

    window = Launcher(tray_start="--tray" in sys.argv)
    server.newConnection.connect(lambda: (server.nextPendingConnection(), window.bring_up()))
    if "--tray" not in sys.argv:
        window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
