"""
Lino Dive - glass overlay.

A frosted-glass pill at the top of the screen:
  - appears with a slide + fade when you hold the talk key
  - shows your words live while you speak (with a mic level meter)
  - shows what Claude is doing step by step, and its answer
  - fades away by itself

The body is "liquid glass": it does not just blur what is behind it, it bends it
like a real lens at the rounded edge (see glas.py). For that it copies the screen
area under itself ~30 times a second. Because the overlay is hidden from screen
captures, it only ever sees what is behind it.

It never takes keyboard focus, lets mouse clicks pass through, and is hidden
from screenshots, so it never gets in the way of the PC control.

All public methods are thread-safe: call them from any thread.
"""

import ctypes
import math
import sys
import time

from PySide6.QtCore import QEasingCurve, QObject, QPointF, QPropertyAnimation, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QCursor,
    QFont,
    QFontMetricsF,
    QGuiApplication,
    QLinearGradient,
    QPainter,
    QImage,
    QPainterPath,
    QPen,
)
from PySide6.QtWidgets import QWidget

try:
    from config import T
except Exception:

    def T(text, **values):
        return text.format(**values) if values else text


try:  # liquid glass needs numpy + mss (screen copy)
    import numpy as np
    from glass import LiquidGlass
except Exception:
    np = None
    LiquidGlass = None
try:
    import mss
except Exception:
    mss = None

WIDTH = 620
RADIUS = 38  # full capsule at the normal height of 76
TOP_MARGIN = 14


def _system_light() -> bool:
    """Windows light theme? (falls back to dark)"""
    if sys.platform != "win32":
        return False
    try:
        import winreg

        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize")
        return winreg.QueryValueEx(key, "AppsUseLightTheme")[0] == 1
    except Exception:
        return False


def _hide_from_capture(hwnd: int) -> bool:
    """WDA_EXCLUDEFROMCAPTURE: screenshots (Claude's and our own screen copy) never see the overlay."""
    if sys.platform != "win32":
        return False
    try:
        return bool(ctypes.windll.user32.SetWindowDisplayAffinity(hwnd, 0x11))
    except Exception:
        return False


def _enable_acrylic(hwnd: int, light: bool):
    """Fallback if liquid glass is not possible: Windows acrylic blur behind the window."""
    if sys.platform != "win32":
        return
    try:

        class ACCENT(ctypes.Structure):
            _fields_ = [
                ("AccentState", ctypes.c_int),
                ("AccentFlags", ctypes.c_int),
                ("GradientColor", ctypes.c_uint),
                ("AnimationId", ctypes.c_int),
            ]

        class DATA(ctypes.Structure):
            _fields_ = [("Attribute", ctypes.c_int), ("Data", ctypes.c_void_p), ("SizeOfData", ctypes.c_size_t)]

        # tint as AABBGGRR
        tint = 0x55F4F2F0 if light else 0x66201C1A
        accent = ACCENT(4, 2, tint, 0)  # 4 = ACCENT_ENABLE_ACRYLICBLURBEHIND
        data = DATA(19, ctypes.cast(ctypes.pointer(accent), ctypes.c_void_p), ctypes.sizeof(accent))
        ctypes.windll.user32.SetWindowCompositionAttribute(hwnd, ctypes.byref(data))
    except Exception:
        pass
    try:  # Windows 11: round corners for the blur
        val = ctypes.c_int(2)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(val), ctypes.sizeof(val))
    except Exception:
        pass


def _font(families, points):
    f = QFont()
    f.setFamilies(families)
    f.setPointSize(points)
    return f


class _Messenger(QObject):
    """Carries calls from worker threads into the Qt thread."""

    message = Signal(str, str, str)
    level = Signal(float)


class Overlay(QWidget):
    # states
    HIDDEN, LISTENING, WORKING, DONE, INSTANT, ERROR, HINT = range(7)

    def __init__(self, name="Lino Dive", recordable=False):
        super().__init__(None)
        self.setWindowTitle(name)
        self.setWindowFlags(
            Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.Tool
            | Qt.WindowDoesNotAcceptFocus
            | Qt.WindowTransparentForInput
        )
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.light = _system_light()
        self._glass_on = False
        # liquid glass
        self.background_source = None  # optional function(x, y, w, h) -> RGB array (physical pixels)
        # recordable: visible in screen recordings (demo videos). Then the overlay can't copy the screen
        # behind itself every frame (it would see itself), so the background is copied once before it appears.
        self.recordable = recordable
        self._frozen = None  # (x, y, RGB array) of the screen before the overlay appeared
        self._liquid = LiquidGlass is not None and (mss is not None or sys.platform != "win32")
        self._glass_calc = None
        self._glass_image = None
        self._glass_buffer = None
        self._sct = None
        self.capture_timer = QTimer(self)
        self.capture_timer.timeout.connect(self._update_glass)

        self.state = self.HIDDEN
        self.title = ""  # small label top-left ("Listening", "Haiku", ...)
        self.main_text = ""  # big line (your words / status)
        self.tentative = ""  # not yet confirmed words (dimmer)
        self.subline = ""  # second line (current step / answer)
        self.level_history = [0.0] * 28
        self.level_now = 0.0
        self.time0 = time.time()
        self.success_time = 0.0
        self.target_height = 76

        self.messenger = _Messenger()
        self.messenger.message.connect(self._message)
        self.messenger.level.connect(self._level)

        self.ticker = QTimer(self)
        self.ticker.timeout.connect(self.update)
        self.ticker.start(16)  # ~60 fps animation

        self.hide_timer = QTimer(self)
        self.hide_timer.setSingleShot(True)
        self.hide_timer.timeout.connect(self._hide_out)

        self.anim_opacity = QPropertyAnimation(self, b"windowOpacity", self)
        self.anim_geometry = QPropertyAnimation(self, b"geometry", self)
        for a in (self.anim_opacity, self.anim_geometry):
            a.setEasingCurve(QEasingCurve.OutCubic)
        self.anim_opacity.finished.connect(self._after_opacity)

        self.f_title = _font(["Segoe UI Variable Text", "Segoe UI", "Inter"], 9)
        self.f_title.setWeight(QFont.DemiBold)
        self.f_title.setLetterSpacing(QFont.PercentageSpacing, 104)
        self.f_main = _font(["Segoe UI Variable Display", "Segoe UI", "Inter Display", "Inter"], 15)
        self.f_main.setWeight(QFont.DemiBold)
        self.f_sub = _font(["Segoe UI Variable Text", "Segoe UI", "Inter"], 11)
        self.resize(WIDTH, self.target_height)

    # ------------------------------------------------------------------ public, thread-safe
    def listening(self, title="Listening"):
        self.messenger.message.emit("listen", title, "")

    def live_text(self, fixed, tentative=""):
        self.messenger.message.emit("text", fixed, tentative)

    def working(self, title="Working"):
        self.messenger.message.emit("working", title, "")

    def step(self, text):
        self.messenger.message.emit("step", text, "")

    def done(self, answer=""):
        self.messenger.message.emit("done", answer, "")

    def instant(self, text):
        self.messenger.message.emit("instant", text, "")

    def error(self, text):
        self.messenger.message.emit("error", text, "")

    def hint(self, text):
        self.messenger.message.emit("hint", text, "")

    def level(self, val):
        self.messenger.level.emit(float(val))

    # ------------------------------------------------------------------ Qt thread
    def _message(self, kind_, a, b):
        self.hide_timer.stop()
        if kind_ == "listen":
            self.state, self.title = self.LISTENING, a
            self.main_text, self.tentative, self.subline = "", "", ""
            self.level_history = [0.0] * len(self.level_history)
            self._show_in()
        elif kind_ == "text":
            self.main_text, self.tentative = a, b
        elif kind_ == "working":
            self.state, self.title, self.subline = self.WORKING, a, T("Thinking…")
            self._show_in()
        elif kind_ == "step":
            if self.state != self.WORKING:
                self.state = self.WORKING
                self._show_in()
            self.subline = a
        elif kind_ == "done":
            self.state, self.success_time = self.DONE, time.time()
            self.title = T("Done")
            self.subline = a
            self._show_in()
            self.hide_timer.start(int(1800 + min(len(a), 160) * 45))
        elif kind_ == "instant":
            self.state, self.success_time = self.INSTANT, time.time()
            self.title, self.subline = T("Instant"), a
            self._show_in()
            self.hide_timer.start(1600)
        elif kind_ == "error":
            self.state, self.success_time = self.ERROR, time.time()
            self.title, self.subline = T("Stopped"), a
            self._show_in()
            self.hide_timer.start(2600)
        elif kind_ == "hint":
            self.state, self.success_time = self.HINT, time.time()
            self.title, self.subline = T("Hint sent"), a
            self._show_in()
            self.hide_timer.start(1800)
        self._fit_size()
        self.update()

    def _level(self, val):
        # louder = higher; slight compression so quiet speech still moves the bars
        val = min(1.0, math.sqrt(max(0.0, val) * 9))
        self.level_now = self.level_now * 0.5 + val * 0.5
        self.level_history = self.level_history[1:] + [self.level_now]

    # ------------------------------------------------------------------ layout + animation
    def _target_screen(self):
        return (QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()).availableGeometry()

    @staticmethod
    def _elide_left(text, fm, width_px):
        """Keep the END of a long text visible, cut at a word boundary: '… and search for X'."""
        if fm.horizontalAdvance(text) <= width_px:
            return text
        word_list = text.split()
        while len(word_list) > 1 and fm.horizontalAdvance("… " + " ".join(word_list)) > width_px:
            word_list = word_list[1:]
        return fm.elidedText("… " + " ".join(word_list), Qt.ElideLeft, width_px)

    def _lines(self, text, font, width_px, max_lines):
        fm = QFontMetricsF(font)
        word_list, lines, current = text.split(), [], ""
        for w in word_list:
            sample = (current + " " + w).strip()
            if fm.horizontalAdvance(sample) <= width_px or not current:
                current = sample
            else:
                lines.append(current)
                current = w
        if current:
            lines.append(current)
        if len(lines) > max_lines:
            lines = lines[:max_lines]
            lines[-1] = fm.elidedText(lines[-1] + " …", Qt.ElideRight, width_px)
        return lines

    def _fit_size(self):
        text_width = WIDTH - 92 - 34
        sub_lines = len(self._lines(self.subline, self.f_sub, text_width, 4)) if self.subline else 0
        height_px = 76 if sub_lines <= 1 else 76 + (sub_lines - 1) * 18
        if height_px != self.target_height:
            self.target_height = height_px
            if self.isVisible():
                g = self.geometry()
                self.anim_geometry.stop()
                self.anim_geometry.setDuration(220)
                self.anim_geometry.setStartValue(g)
                self.anim_geometry.setEndValue(QRect(g.x(), g.y(), WIDTH, height_px))
                self.anim_geometry.start()

    def _show_in(self):
        if self.isVisible() and self.windowOpacity() > 0.95 and self.anim_opacity.endValue() != 0.0:
            return
        image = self._target_screen()
        x = image.x() + (image.width() - WIDTH) // 2
        dest = QRect(x, image.y() + TOP_MARGIN, WIDTH, self.target_height)
        start = QRect(x, image.y() - 8, WIDTH, self.target_height)
        if not self.isVisible():
            if self.recordable:
                self._freeze_background(dest)
            self.setWindowOpacity(0.0)
            self.setGeometry(start)
            self.show()
            if not self._glass_on:
                hidden = False if self.recordable else _hide_from_capture(int(self.winId()))
                if sys.platform == "win32" and not hidden and not self.recordable:
                    self._liquid = False  # it would see itself -> use plain acrylic
                if not self._liquid:
                    _enable_acrylic(int(self.winId()), self.light)
                self._glass_on = True
            if self._liquid:
                self._update_glass()
                self.capture_timer.start(33)
        self.anim_geometry.stop()
        self.anim_geometry.setDuration(380)
        self.anim_geometry.setEasingCurve(QEasingCurve.OutBack)
        self.anim_geometry.setStartValue(self.geometry())
        self.anim_geometry.setEndValue(dest)
        self.anim_geometry.start()
        self.anim_opacity.stop()
        self.anim_opacity.setDuration(220)
        self.anim_opacity.setStartValue(self.windowOpacity())
        self.anim_opacity.setEndValue(1.0)
        self.anim_opacity.start()

    def _hide_out(self):
        g = self.geometry()
        self.anim_geometry.stop()
        self.anim_geometry.setDuration(320)
        self.anim_geometry.setEasingCurve(QEasingCurve.InCubic)
        self.anim_geometry.setStartValue(g)
        self.anim_geometry.setEndValue(QRect(g.x(), g.y() - 10, g.width(), g.height()))
        self.anim_geometry.start()
        self.anim_opacity.stop()
        self.anim_opacity.setDuration(300)
        self.anim_opacity.setStartValue(self.windowOpacity())
        self.anim_opacity.setEndValue(0.0)
        self.anim_opacity.start()

    def _after_opacity(self):
        if self.anim_opacity.endValue() == 0.0:
            self.capture_timer.stop()
            self._glass_image = None
            self.hide()
            self.state = self.HIDDEN

    # ------------------------------------------------------------------ liquid glass
    def _freeze_background(self, dest):
        """Recordable mode: copy the screen area once, before the overlay is on it."""
        if mss is None or np is None:
            return
        try:
            dpr = self.devicePixelRatioF() or 1.0
            x, y = round(dest.x() * dpr), round((dest.y() - TOP_MARGIN) * dpr)
            w, h = round(WIDTH * dpr), round((TOP_MARGIN + 260) * dpr)
            if self._sct is None:
                self._sct = mss.mss()
            raw = self._sct.grab({"left": x, "top": y, "width": w, "height": h})
            self._frozen = (x, y, np.frombuffer(raw.bgra, np.uint8).reshape(h, w, 4)[..., 2::-1].copy())
        except Exception:
            self._frozen = None

    def _screen_region(self, x, y, w, h):
        if self.background_source is not None:
            return self.background_source(x, y, w, h)
        if self.recordable:
            if self._frozen is None:
                return None
            fx, fy, img = self._frozen
            dx, dy = x - fx, y - fy
            out = np.zeros((h, w, 3), np.uint8)
            sx0, sy0 = max(0, dx), max(0, dy)
            sx1, sy1 = min(img.shape[1], dx + w), min(img.shape[0], dy + h)
            if sx1 > sx0 and sy1 > sy0:
                out[sy0 - dy : sy1 - dy, sx0 - dx : sx1 - dx] = img[sy0:sy1, sx0:sx1]
                if sy0 - dy > 0:  # above the copied area (slide-in): repeat the first row
                    out[: sy0 - dy] = out[sy0 - dy]
            return out
        if mss is None:
            return None
        if self._sct is None:
            self._sct = mss.mss()
        raw = self._sct.grab({"left": x, "top": y, "width": w, "height": h})
        return np.frombuffer(raw.bgra, np.uint8).reshape(h, w, 4)[..., 2::-1]

    def _update_glass(self):
        if not self._liquid or not self.isVisible():
            return
        try:
            dpr = self.devicePixelRatioF()
            g = self.geometry()
            w, h = max(2, round(g.width() * dpr)), max(2, round(g.height() * dpr))
            behind = self._screen_region(round(g.x() * dpr), round(g.y() * dpr), w, h)
            if behind is None:
                return
            calc = self._glass_calc
            if calc is None or (calc.w, calc.h) != (w, h):
                radius = min(RADIUS, g.height() / 2) * dpr
                calc = self._glass_calc = LiquidGlass(
                    w, h, radius, bezel=34 * dpr, thickness=44 * dpr, blur=max(1, round(dpr))
                )
            if self._glass_image is None:  # first frame: pick light/dark straight away
                self.light = float(behind.mean()) / 255.0 > 0.55
            rgba, brightness = calc.apply(behind, light_tint=self.light)
            # text colour follows what is behind the glass (with a little hysteresis)
            if self.light and brightness < 0.48:
                self.light = False
            elif not self.light and brightness > 0.60:
                self.light = True
            self._glass_buffer = np.ascontiguousarray(rgba)
            image = QImage(self._glass_buffer.data, w, h, 4 * w, QImage.Format_RGBA8888)
            image.setDevicePixelRatio(dpr)
            self._glass_image = image
        except Exception as error:
            print("Liquid glass off:", error)
            self._liquid = False
            self._glass_image = None
            self.capture_timer.stop()
            if sys.platform == "win32":
                _enable_acrylic(int(self.winId()), self.light)

    # ------------------------------------------------------------------ drawing
    def _colors(self):
        if self.light:
            return dict(
                glass=QColor(250, 250, 252, 150),
                border=QColor(255, 255, 255, 200),
                text=QColor(24, 24, 28),
                muted=QColor(24, 24, 28, 140),
                title=QColor(24, 24, 28, 150),
            )
        return dict(
            glass=QColor(30, 30, 36, 150),
            border=QColor(255, 255, 255, 46),
            text=QColor(246, 246, 250),
            muted=QColor(246, 246, 250, 135),
            title=QColor(246, 246, 250, 150),
        )

    def _accent(self):
        color = self._accent_raw()
        return color.darker(135) if self.light else color  # on light glass the accents need more contrast

    def _accent_raw(self):
        return {
            self.LISTENING: QColor(96, 165, 250),
            self.WORKING: QColor(167, 139, 250),
            self.DONE: QColor(52, 211, 153),
            self.INSTANT: QColor(52, 211, 153),
            self.ERROR: QColor(248, 113, 113),
            self.HINT: QColor(251, 191, 36),
        }.get(self.state, QColor(160, 160, 170))

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.TextAntialiasing)
        f = self._colors()
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        shape = QPainterPath()
        rad = min(RADIUS, r.height() / 2)
        shape.addRoundedRect(r, rad, rad)
        t = time.time() - self.time0
        accent_color = self._accent()

        liquid = self._liquid and self._glass_image is not None
        if liquid:  # liquid glass: the bent background with rim light (glass.py)
            p.drawImage(QRectF(self.rect()), self._glass_image)
        else:  # fallback: tint over Windows acrylic
            p.fillPath(shape, f["glass"])
        # soft accent glow along the bottom edge
        glow = QLinearGradient(0, r.height() * 0.45, 0, r.height())
        g1 = QColor(accent_color)
        g1.setAlpha(0)
        g2 = QColor(accent_color)
        g2.setAlpha((70 if self.state in (self.LISTENING, self.WORKING) else 45) // (2 if liquid else 1))
        glow.setColorAt(0, g1)
        glow.setColorAt(1, g2)
        p.fillPath(shape, glow)
        if not liquid:  # the liquid glass brings its own rim light
            sheen = QLinearGradient(0, 0, 0, 26)
            sheen.setColorAt(0, QColor(255, 255, 255, 34 if not self.light else 120))
            sheen.setColorAt(1, QColor(255, 255, 255, 0))
            p.fillPath(shape, sheen)
            p.setPen(QPen(f["border"], 1))
            p.drawPath(shape)

        self._icon(
            p,
            QRectF(18, (r.height() - 48) / 2 if self.state != self.DONE or not self.subline else 14, 56, 48),
            accent_color,
            t,
        )

        # text
        x0, width_px = 92, r.width() - 92 - 34
        p.setFont(self.f_title)
        p.setPen(f["title"])
        p.drawText(QRectF(x0, 12, width_px, 16), Qt.AlignLeft | Qt.AlignVCenter, self.title.upper())

        p.setFont(self.f_main)
        fm = QFontMetricsF(self.f_main)
        if self.state == self.LISTENING:
            fixed, pending = self.main_text, self.tentative
            if not fixed and not pending:
                self._shimmer_text(p, T("Speak now…"), QRectF(x0, 28, width_px, 26), f["muted"], accent_color, t)
            else:
                # keep the newest words visible: cut from the left
                whole = fixed + (" " if fixed and pending else "") + pending
                visible = self._elide_left(whole, fm, width_px - 6)
                end_t = visible[2:] if visible.startswith("… ") else visible
                cut = len(whole) - len(end_t)  # where the visible part starts in `whole`
                fixed_part = fixed[cut:] if cut < len(fixed) else ""
                fixed_s = ("… " if visible.startswith("… ") else "") + fixed_part
                rest = visible[len(fixed_s) :]
                p.setPen(f["text"])
                p.drawText(QPointF(x0, 48), fixed_s)
                p.setPen(f["muted"])
                p.drawText(QPointF(x0 + fm.horizontalAdvance(fixed_s), 48), rest)
                # blinking caret
                if int(t * 2) % 2 == 0:
                    cx = x0 + min(width_px, fm.horizontalAdvance(visible)) + 3
                    p.fillRect(QRectF(cx, 33, 2, 19), accent_color)
        else:
            main_text = {
                self.WORKING: self.main_text or T("On it"),
                self.DONE: self.main_text or T("Done"),
                self.INSTANT: self.main_text or T("Done"),
                self.ERROR: self.main_text or T("Something went wrong"),
                self.HINT: self.main_text or T("Added to the task"),
            }.get(self.state, self.main_text)
            main_text = self._elide_left(main_text, fm, width_px)
            if self.state == self.WORKING:
                self._shimmer_text(p, main_text, QRectF(x0, 28, width_px, 26), f["text"], accent_color, t)
            else:
                p.setPen(f["text"])
                p.drawText(QRectF(x0, 28, width_px, 26), Qt.AlignLeft | Qt.AlignVCenter, main_text)

        if self.subline and self.state != self.LISTENING:
            p.setFont(self.f_sub)
            p.setPen(f["muted"] if self.state == self.WORKING else f["text"])
            for i, line in enumerate(self._lines(self.subline, self.f_sub, width_px, 4)):
                p.drawText(QRectF(x0, 52 + i * 18, width_px, 18), Qt.AlignLeft | Qt.AlignVCenter, line)
        p.end()

    def _shimmer_text(self, p, text, rect, color, accent_color, t):
        """Text with a light sweep moving across it (used while waiting)."""
        fm = QFontMetricsF(p.font())
        w = fm.horizontalAdvance(text)
        pos = (t * 0.8 % 1.6) - 0.3
        g = QLinearGradient(rect.x(), 0, rect.x() + max(w, 1), 0)
        light = QColor(accent_color).darker(130) if self.light else QColor(accent_color).lighter(150)
        for stop_pos, c in (
            (0.0, color),
            (max(0, pos - 0.15), color),
            (min(1, max(0, pos)), light),
            (min(1, pos + 0.15), color),
            (1.0, color),
        ):
            g.setColorAt(max(0.0, min(1.0, stop_pos)), c)
        p.setPen(QPen(g, 1))
        p.drawText(rect, Qt.AlignLeft | Qt.AlignVCenter, text)

    def _icon(self, p, box, accent_color, t):
        cx, cy = box.center().x(), box.center().y()
        if self.state == self.LISTENING:
            # live level meter: 5 soft bars that breathe with your voice
            n, width_px, gap = 5, 5.0, 4.5
            total = n * width_px + (n - 1) * gap
            shape = (0.55, 0.85, 1.0, 0.8, 0.6)  # middle bars react most
            for i in range(n):
                v = self.level_history[-1 - abs(i - 2) * 2]
                calm = 0.10 + 0.05 * math.sin(t * 3.1 + i * 1.3)
                h = 6 + max(calm, v * shape[i]) * 30
                x = cx - total / 2 + i * (width_px + gap)
                c = QColor(accent_color)
                c.setAlpha(170 + int(85 * min(1.0, v)))
                p.setPen(Qt.NoPen)
                p.setBrush(c)
                p.drawRoundedRect(QRectF(x, cy - h / 2, width_px, h), width_px / 2, width_px / 2)
        elif self.state == self.WORKING:
            # three orbs circling = thinking
            for i in range(3):
                w = t * 3.2 + i * 2 * math.pi / 3
                rad = 11
                x, y = cx + math.cos(w) * rad, cy + math.sin(w) * rad * 0.62
                depth = (math.sin(w) + 1) / 2
                c = QColor(accent_color)
                c.setAlpha(110 + int(145 * depth))
                p.setPen(Qt.NoPen)
                p.setBrush(c)
                s = 4.5 + 2.5 * depth
                p.drawEllipse(QRectF(x - s, y - s, 2 * s, 2 * s))
        else:
            # check / bolt / cross / plus with a small pop
            age = time.time() - self.success_time
            s = 1.0 + 0.18 * math.exp(-age * 7) * math.sin(age * 22)
            ring = QColor(accent_color)
            ring.setAlpha(55)
            p.setPen(Qt.NoPen)
            p.setBrush(ring)
            p.drawEllipse(QRectF(cx - 17 * s, cy - 17 * s, 34 * s, 34 * s))
            p.setPen(QPen(accent_color, 2.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            p.setBrush(Qt.NoBrush)
            progress = min(1.0, age / 0.28)
            fpath = QPainterPath()
            if self.state in (self.DONE,):
                points = [(-7, 0), (-2, 5), (8, -6)]
            elif self.state == self.INSTANT:
                points = [(2, -10), (-5, 1), (3, 1), (-2, 10)]
            elif self.state == self.ERROR:
                points = [(-6, -6), (6, 6)]
                fpath.moveTo(cx + 6 * s, cy - 6 * s)
                fpath.lineTo(cx - 6 * s, cy + 6 * s)
            else:
                points = [(0, -7), (0, 7)]
                fpath.moveTo(cx - 7 * s, cy)
                fpath.lineTo(cx + 7 * s, cy)
            # draw the main stroke progressively
            length = sum(math.dist(points[i], points[i + 1]) for i in range(len(points) - 1))
            rest = length * progress
            fpath.moveTo(cx + points[0][0] * s, cy + points[0][1] * s)
            for i in range(len(points) - 1):
                a, b = points[i], points[i + 1]
                d = math.dist(a, b)
                if rest <= 0:
                    break
                k = min(1.0, rest / d)
                fpath.lineTo(cx + (a[0] + (b[0] - a[0]) * k) * s, cy + (a[1] + (b[1] - a[1]) * k) * s)
                rest -= d
            p.drawPath(fpath)


if __name__ == "__main__":
    # Demo: python overlay.py  -> plays all states once
    from PySide6.QtWidgets import QApplication

    app = QApplication(sys.argv)
    ov = Overlay()
    steps = [
        (0, lambda: ov.listening("Listening")),
        (600, lambda: ov.live_text("Open Chrome", "and go")),
        (1200, lambda: ov.live_text("Open Chrome and go to YouTube", "and search")),
        (1900, lambda: ov.live_text("Open Chrome and go to YouTube and search for Gran Turismo 4", "")),
        (2600, lambda: ov.working("Haiku")),
        (3300, lambda: ov.step("Opening Chrome")),
        (4200, lambda: ov.step("Typing “Gran Turismo 4” in the search box")),
        (5200, lambda: ov.done("")),
        (7600, lambda: ov.instant("Volume up")),
        (9800, app.quit),
    ]
    for ms, f in steps:
        QTimer.singleShot(ms, f)
    pegel_t = QTimer()
    pegel_t.timeout.connect(lambda: ov.level(abs(math.sin(time.time() * 7)) * 0.05))
    pegel_t.start(30)
    app.exec()
