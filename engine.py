"""
Lino Dive - voice engine. Hold the talk key, speak, release -> your PC is controlled.

- Simple commands (open, close, switch, scroll, calculate, volume, music, tabs, save, copy ...)
  are handled INSTANTLY by a local router, without Claude.
- Everything else goes to Claude Code sessions that stay open in the background:
  Haiku for short commands, Sonnet for big tasks.
- While you speak, the front window is already read and sent along with the command.
- Browsers are controlled through the accessibility tree too (no browser extension needed).
- Learned lessons (lessons.txt) are sent along for the apps that are open.
- Commands go into a queue: you can keep talking.

Keys (changeable in the launcher):
  hold F9 = command | hold F8 = dictate (types what you say, no Claude) | F10 = cancel

Say "new conversation" and Claude forgets the conversation so far.

While Claude works, whatever you say with the talk key is a HINT for the running task
("just dig down"). "After that ..." = new command for the queue. "Stop" = cancel.
"""

import ast
import sys as _sys

if _sys.stdout is None:  # started without console and without launcher: drop output instead of crashing
    import io as _io

    _sys.stdout = _sys.stderr = _io.StringIO()
import json
import operator
import os
import queue
import re
import shutil
import subprocess
import tempfile
import sys
import threading
import time
import winsound
from collections import deque

import numpy as np
import sounddevice as sd
from pynput import keyboard

# pc_control.py lives in the same folder. The router uses the same functions
# (including terminal protection and window checks) as Claude.
import pc_control as pcs

# glass overlay at the top of the screen (overlay.py in the same folder, needs PySide6)
os.environ.setdefault("QT_LOGGING_RULES", "qt.qpa.window=false")  # hide a harmless DPI warning
try:
    from overlay import Overlay
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication

    OVERLAY_AVAILABLE = True
except Exception:
    OVERLAY_AVAILABLE = False
OVERLAY = None


def ui(method, *values):
    """Show something in the overlay (if it runs). Overlay errors never disturb the control."""
    if OVERLAY is not None:
        try:
            getattr(OVERLAY, method)(*values)
        except Exception:
            pass


import pyautogui
import uiautomation as auto

# ------------------------- settings -------------------------
# The main settings come from settings.json (changed in the launcher under "Settings").
import config
from config import T

CFG = config.load_settings()
config.set_language(CFG["language"])


def _key_from_name(name):
    """'f9' -> Key.f9 | 'mouse_x1' -> mouse side button | 'a' -> key a."""
    name = (name or "").strip().lower()
    if name.startswith("mouse_"):
        from pynput import mouse

        return {"mouse_x1": mouse.Button.x1, "mouse_x2": mouse.Button.x2, "mouse_middle": mouse.Button.middle}.get(name)
    if hasattr(keyboard.Key, name):
        return getattr(keyboard.Key, name)
    if name.startswith("vk") and name[2:].isdigit():
        return keyboard.KeyCode.from_vk(int(name[2:]))
    if len(name) == 1:
        return keyboard.KeyCode.from_char(name)
    return None


TALK_KEY = _key_from_name(CFG["talk_key"]) or keyboard.Key.f9
DICTATE_KEY = _key_from_name(CFG["dictate_key"])
CANCEL_KEY = _key_from_name(CFG["cancel_key"]) or keyboard.Key.f10
RECOGNIZER = "parakeet"  # "parakeet" = very fast, made for live | "whisper" = the old way (needs faster-whisper)
PARAKEET_MODEL = "nemo-parakeet-tdt-0.6b-v3"  # 25 European languages incl. English and German
WHISPER_MODEL = "large-v3-turbo"  # only for RECOGNIZER = "whisper"
MODEL = None  # loaded at start
MODEL_TIMED = None
MICROPHONE = CFG["microphone"]  # empty = Windows default, else part of the device name
PROMPT_WORDS = (  # Whisper only: words that help it with typical commands
    "Öffne den Rechner. Öffne Chrome. Schau in meine Downloads. Klicke auf Speichern. "
    "Schließe das Fenster. Scrolle runter. Rechne 12 mal 7. Bild, Ordner, Desktop."
)
LANGUAGE = CFG["language"]  # Whisper only; Parakeet detects the language itself
FAST_MODEL = CFG["fast_model"] or "haiku"  # for short, simple commands
EFFORT = "low"  # low = fastest answers. "medium" if Claude makes too many mistakes
# Big tasks (long commands, "create/design/edit ...") go to a stronger model.
# It needs a bit longer per round but tries around much less -> usually faster overall.
BIG_MODEL = CFG["big_model"]  # "" = everything to the fast model
BIG_EFFORT = "low"
BIG_FROM_WORDS = 18
# Word starts that mark big/creative tasks (only count at the start of a word)
BIG_WORDS = (
    "erstell",
    "gestalt",
    "bearbeit",
    "design",
    "canva",
    "präsentation",
    "praesentation",
    "schreib mir",
    "fass zusammen",
    "zusammenfass",
    "vergleich",
    "recherch",
    "plane ",
    "organisier",
    # English
    "create",
    "make me a",
    "edit",
    "presentation",
    "write me",
    "write a",
    "summar",
    "compare",
    "research",
    "plan ",
    "organiz",
    "organis",
)
BIG_STAYS_SECONDS = 180  # short follow-ups like "go on" stay with the stronger model
BIG_STAYS_MAX_WORDS = 6  # ... but only if they are this short; a new command is judged again
LIVE = bool(CFG["live"])  # live: transcribe AND execute while you are still speaking
LIVE_PAUSE = 0.45  # pause this long (seconds) = part of a sentence done -> handle it now
LEARN_AFTER_ROUNDS = 12  # after this many rounds Claude writes down what worked
FRESH_AFTER_ROUNDS = 30  # after this many rounds a fresh session (old screenshots slow every round)
LEARN_PROMPT = (
    "Learning round: look back at the last task. Call `remember` for 1 to 3 of the most important "
    "lessons (app = short name like 'canva', 'chrome', 'paint'; lesson = one concrete sentence: what "
    "works, what does NOT work, which values/positions/keys). Only things that save time next time. "
    "Then answer only OK."
)
ROUTER_ON = bool(CFG["instant_commands"])  # False = everything goes to Claude (slower)
OVERLAY_ON = bool(CFG["overlay"])  # glass overlay at the top of the screen
BROWSER_EXTENSION = False  # True = also use the Claude in Chrome extension (must be connected)
RESTART_AFTER = 30  # after this many commands a fresh session (long histories make Claude slow)
WORK_DIR = os.path.dirname(os.path.abspath(__file__))

_HOME = os.path.expanduser("~")
_CANDIDATES = [
    os.path.join(_HOME, "Downloads"),
    os.path.join(_HOME, "Pictures"),
    os.path.join(_HOME, "Desktop"),
    os.path.join(_HOME, "OneDrive", "Bilder"),
    os.path.join(_HOME, "OneDrive", "Pictures"),
    os.path.join(_HOME, "OneDrive", "Desktop"),
]
READ_FOLDERS = [o for o in _CANDIDATES if os.path.isdir(o)]
# ------------------------------------------------------------------

# Rules for Claude: sent once as system prompt at start, not with every command (saves tokens).
RULES = (
    "You get voice commands. Every message starts with the CURRENT state [Front | Open] and usually a "
    "numbered element list - use those numbers directly with `act`, without calling `elements` first. "
    "Rely on this state, not on earlier messages. "
    "BROWSER: like any app, through `act` and the element list. Open websites and searches fastest through the "
    "address bar, in ONE act call, e.g. Chrome open: 'key ctrl+l' + "
    "'type youtube.com/results?search_query=assetto+corsa' + 'key enter'; Chrome closed: first 'start Chrome'. "
    "[Lessons] in the message are ways that worked before (or did not) - follow them. "
    "Files: Glob/Read only in " + (", ".join(READ_FOLDERS) or "no folders") + ". "
    "The user cannot approve anything and does not want to do anything himself: never ask for approvals or "
    "manual steps. "
    "ANSWER: only 'OK'. Only for errors or a real question of the user one short sentence in "
    + ("German (Deutsch)." if CFG["language"] == "de" else "English.")
)

SAMPLERATE = 16000
_recording = []
_is_recording = False
_mode = "command"  # "command" (talk key) or "dictation" (dictate key)


# ---------- sounds: soft chimes instead of beeps (made once at start as small WAV files) ----------
SOUNDS_ON = bool(CFG["sounds"])
VOLUME = float(CFG["volume"])  # 0.0 - 1.0
# sound -> list of (start s, frequency Hz, loudness)
SOUNDS = {
    "start": [(0.00, 784.0, 0.8), (0.07, 1046.5, 0.9)],  # G5 -> C6, short and up
    "stop": [(0.00, 1046.5, 0.6), (0.06, 784.0, 0.7)],  # C6 -> G5, back down
    "done": [(0.00, 1046.5, 0.7), (0.08, 1318.5, 0.6), (0.16, 1568.0, 0.55)],  # C major chord upwards
    "error": [(0.00, 440.0, 0.8), (0.12, 349.2, 0.8)],  # low, two steps down
    "hint": [(0.00, 1318.5, 0.6)],  # one bright drop
}
_SOUND_FILES = {}


def _make_sounds():
    import wave

    rate = 44100
    for name, notes in SOUNDS.items():
        length = max(t for t, _, _ in notes) + 0.6
        n = int(rate * length)
        waveform = np.zeros(n, np.float32)
        for start, freq, loud in notes:
            i0 = int(start * rate)
            t = np.arange(n - i0, dtype=np.float32) / rate
            envelope = (1 - np.exp(-t / 0.004)) * np.exp(-t / (0.16 if name == "done" else 0.09))
            tone = np.sin(2 * np.pi * freq * t) + 0.18 * np.sin(2 * np.pi * freq * 2 * t) * np.exp(-t / 0.03)
            waveform[i0:] += (tone * envelope * loud).astype(np.float32)
        if name == "error":  # duller: no overtones
            waveform = np.convolve(waveform, np.ones(8, np.float32) / 8, mode="same")
        waveform *= VOLUME * 0.5 / max(1.0, float(np.abs(waveform).max()))
        fpath = os.path.join(tempfile.gettempdir(), f"lino_dive_{name}.wav")
        with wave.open(fpath, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(rate)
            w.writeframes((waveform * 32767).astype(np.int16).tobytes())
        _SOUND_FILES[name] = fpath


def sound(name):
    if not SOUNDS_ON:
        return
    try:
        if not _SOUND_FILES:
            _make_sounds()
        winsound.PlaySound(_SOUND_FILES[name], winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
    except Exception:
        pass


def beep(high=True):
    sound("done" if high else "error")


_max_level = 0.0  # loudest value of this recording (0 = mic blocked/muted)
_cancel_time = 0.0


def audio_callback(indata, frames, time_info, status):
    global _max_level
    if _is_recording:
        _recording.append(indata.copy())
        _max_level = max(_max_level, float(np.abs(indata).max()))
        ui("level", float(np.sqrt(np.mean(indata[:, 0] ** 2))))


# =================== persistent Claude session ===================


class ClaudeSession:
    """A Claude Code session that stays open in the background (stream-json).
    Saves restarting Claude Code and the MCP server for every command."""

    def __init__(self, model, effort, name):
        self.model, self.effort, self.name = model, effort, name
        self.with_chrome = BROWSER_EXTENSION
        self.proc = None
        self.answers = queue.Queue()
        self.error_lines = deque(maxlen=20)
        self.num = 0
        self.fpath = shutil.which("claude") or next(
            (p for p in (os.path.expanduser(r"~\.local\bin\claude.exe"),) if os.path.isfile(p)), None
        )

    def alive(self):
        return self.proc is not None and self.proc.poll() is None

    def launch(self):
        command = [
            self.fpath,
            "-p",
            "--input-format",
            "stream-json",
            "--output-format",
            "stream-json",
            "--verbose",
            "--model",
            self.model,
            "--effort",
            self.effort,
            # lino-dive + files: only READ (Read) and find (Glob). Never change or delete.
            "--allowedTools",
            "mcp__lino-dive,Read,Glob" + (",mcp__claude-in-chrome" if self.with_chrome else ""),
            "--append-system-prompt",
            RULES,
        ]
        if self.with_chrome:
            command.append("--chrome")
        if READ_FOLDERS:
            command += ["--add-dir", *READ_FOLDERS]
        self.answers = queue.Queue()
        self.num = 0
        self.proc = subprocess.Popen(
            command,
            cwd=WORK_DIR,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            shell=self.fpath.lower().endswith((".cmd", ".bat")),
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        threading.Thread(target=self._read_output, args=(self.proc,), daemon=True).start()
        threading.Thread(target=self._read_errors, args=(self.proc,), daemon=True).start()
        # fallback: if the session with Chrome dies right away, restart without Chrome
        if self.with_chrome:
            for _ in range(40):
                time.sleep(0.1)
                if self.proc.poll() is not None:
                    print(
                        f"  ({self.name}: browser extension not available -> running without it. "
                        f"{' '.join(list(self.error_lines)[-2:])[:200]})"
                    )
                    self.with_chrome = False
                    return self.launch()

    def _read_output(self, proc):
        for line in proc.stdout:
            try:
                data_ = json.loads(line)
            except Exception:
                continue
            if data_.get("type") == "result":
                self.answers.put(data_)
            elif data_.get("type") == "assistant":
                for block in (data_.get("message") or {}).get("content") or []:
                    if isinstance(block, dict) and block.get("type") == "tool_use":
                        ui("step", describe_step(block.get("name", ""), block.get("input") or {}))

    def _read_errors(self, proc):
        for line in proc.stderr:
            self.error_lines.append(line.strip())

    def halt(self):
        if self.alive():
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(self.proc.pid)],
                capture_output=True,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
        self.proc = None

    def warm_up(self):
        """Start the session in the background so the next command has no cold start."""
        if not self.alive():
            self.launch()

    def ask(self, text):
        if not self.alive() or self.num >= RESTART_AFTER:
            self.halt()
            self.launch()
        message = {"type": "user", "message": {"role": "user", "content": [{"type": "text", "text": text}]}}
        self.proc.stdin.write(json.dumps(message, ensure_ascii=False) + "\n")
        self.proc.stdin.flush()
        self.num += 1
        while True:
            try:
                return self.answers.get(timeout=0.3)
            except queue.Empty:
                if not self.alive():
                    return None  # cancelled (F10) or crashed


_VERBS = {
    "click": "Click",
    "double_click": "Double-click",
    "right_click": "Right-click",
    "type": "Type",
    "write": "Type",
    "key": "Press",
    "scroll": "Scroll",
    "start": "Opening",
    "open": "Opening",
    "window": "Switching to",
    "wait": "Wait",
    "list": "Reading the window",
    "click_xy": "Click",
    "right_click_xy": "Right-click",
    "double_click_xy": "Double-click",
    "click_xy_real": "Click",
    "drag": "Drag",
    "drag_real": "Drag",
    "move": "Move mouse",
    "move_real": "Move mouse",
    "hold": "Hold",
    "press": "Press",
    "hold_mouse": "Hold mouse",
    "mouse_click": "Click",
    "turn": "Turn",
}


def describe_step(name, tool_input):
    """Short description of a Claude tool call for the overlay."""
    short = name.split("__")[-1]
    if short == "act":
        elements = {}
        try:
            with open(pcs.LIST_FILE, encoding="utf-8") as f:
                elements = json.load(f).get("elements", {})
        except Exception:
            pass
        parts = []
        for line in str(tool_input.get("steps", "")).splitlines():
            command, _, rest = line.strip().partition(" ")
            if not command:
                continue
            command = pcs.command_name(command)
            verb = _VERBS.get(command, command)
            if command in ("click", "double_click", "right_click") and rest.strip() in elements:
                rest = elements[rest.strip()][2]  # e.g. Button 'Save'
            elif command in ("type", "write"):
                rest = f"“{rest[:40]}”"
            elif command not in ("key", "scroll", "start", "open", "window", "hold", "press"):
                rest = ""
            parts.append(f"{T(verb)} {rest}".strip())
        return " · ".join(parts[:4]) + (" …" if len(parts) > 4 else "") or T("Working")
    return {
        "elements": T("Reading the window"),
        "screenshot": T("Looking at the screen"),
        "window_list": T("Checking open windows"),
        "make_image": T("Making an image"),
        "remember": T("Remembering what worked"),
        "Read": T("Opening") + " " + os.path.basename(str(tool_input.get("file_path", ""))),
        "Glob": T("Looking for files"),
    }.get(short, T("Using Chrome") if "chrome" in name.lower() else short)


FAST = ClaudeSession(FAST_MODEL, EFFORT, FAST_MODEL.capitalize())
BIG = ClaudeSession(BIG_MODEL, BIG_EFFORT, BIG_MODEL.capitalize()) if BIG_MODEL else None
SESSION = FAST  # the last used session (for cancel)
_big_last_used = 0.0


def choose_session(text):
    """Short commands -> fast model. Long/creative tasks -> stronger model. Follow-ups stay there."""
    global _big_last_used
    if not BIG:
        return FAST
    t = " " + re.sub(r"[^\wäöüß ]", " ", text.lower()) + " "
    n_words = len(t.split())
    reason = ""
    if n_words >= BIG_FROM_WORDS:
        reason = f"{n_words} words"
    else:
        hits = [w for w in BIG_WORDS if " " + w in t]
        if hits:
            reason = f"word \"{hits[0].strip()}\""
        elif n_words <= BIG_STAYS_MAX_WORDS and time.time() - _big_last_used < BIG_STAYS_SECONDS:
            reason = "short follow-up to the last big task"
    if reason:
        _big_last_used = time.time()
        print("  " + T("({name}, because: {why})", name=BIG_MODEL.capitalize(), why=reason))
        return BIG
    return FAST


def all_sessions():
    return [x for x in (FAST, BIG) if x]


def context():
    """Current window state, put in front of every message (saves Claude a round)."""
    try:
        with auto.UIAutomationInitializerInThread():
            front = auto.GetForegroundControl()
            names = [
                w.Name for w in auto.GetRootControl().GetChildren() if w.ControlTypeName == "WindowControl" and w.Name
            ]
        return f"[Vorne: {(front.Name if front else '')!r} | Offen: {'; '.join(names[:15])}]"
    except Exception:
        return "[State unknown - check with window_list]"


# =================== local command router ===================
# Only recognizes clear, simple commands (German and English). Everything else -> Claude. It never guesses.

_ARTICLE = r"(?:(?:meinen|meinem|meine|mein|den|die|das|der|dem|the|my)\s+)?"
_NOT_ROUTED = (
    "datei",
    "bild",
    "foto",
    "letzte",
    "neueste",
    "neue",
    "seite",
    "tab",
    "link",
    "mail",
    "nachricht",
    "video",
    "ordner von",
    "einstellung",
    "file",
    "picture",
    "photo",
    "image",
    "last",
    "latest",
    "new",
    "page",
    "message",
    "settings",
)
_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}


def _calculate(expression):
    """Safe basic arithmetic (no eval)."""

    def val(node):
        if isinstance(node, ast.Expression):
            return val(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return node.value
        if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
            return _OPS[type(node.op)](val(node.left), val(node.right))
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
            return -val(node.operand)
        raise ValueError

    return val(ast.parse(expression, mode="eval"))


def _expression(text):
    t = (" " + text + " ").replace(",", ".")
    for token_word, symbol in (
        (" geteilt durch ", "/"),
        (" durch ", "/"),
        (" mal ", "*"),
        (" x ", "*"),
        (" plus ", "+"),
        (" minus ", "-"),
        (" divided by ", "/"),
        (" times ", "*"),
        (" over ", "/"),
        ("×", "*"),
        ("÷", "/"),
    ):
        t = t.replace(token_word, f" {symbol} ")
    t = re.sub(r"\s+", "", t)
    return t if re.fullmatch(r"[\d\.\+\-\*/\(\)]+", t) and re.search(r"\d", t) else None


# (pattern, keys, safe_in_terminal_too, message)
_V = "(?:bitte |please )?"
INSTANT_KEYS = [
    (_V + r"(?:lauter|mach lauter|volume up|louder|turn it up)", (("volumeup",),) * 5, True, "Volume up"),
    (_V + r"(?:leiser|mach leiser|volume down|quieter|turn it down)", (("volumedown",),) * 5, True, "Volume down"),
    (_V + r"(?:ton aus|stumm|ton an|stummschalten|mute|unmute)", ("volumemute",), True, "Sound on/off"),
    (
        _V + r"(?:pause|play|abspielen|musik (?:an|aus|pause)|weiterspielen|resume|pause (?:the )?music)",
        ("playpause",),
        True,
        "Play/Pause",
    ),
    (
        _V + r"(?:nächstes lied|nächster song|nächster titel|skip|next song|next track)",
        ("nexttrack",),
        True,
        "Next song",
    ),
    (
        _V + r"(?:vorheriges lied|letztes lied|vorheriger song|previous song|previous track)",
        ("prevtrack",),
        True,
        "Previous song",
    ),
    (_V + r"(?:maximieren|maximiere|vollbild|groß machen|maximize|full ?screen)", ("win", "up"), True, "Maximized"),
    (_V + r"(?:minimieren|minimiere|klein machen|minimize)", ("win", "down"), True, "Minimized"),
    (
        _V + r"(?:desktop zeigen|zeig den desktop|alles minimieren|show (?:the )?desktop)",
        ("win", "d"),
        True,
        "Showing desktop",
    ),
    (
        _V + r"(?:take a )?(?:screenshot|bildschirmfoto)(?: machen| speichern)?",
        ("win", "printscreen"),
        True,
        "Screenshot saved to Pictures",
    ),
    (_V + r"(?:neuer tab|neuen tab|new tab|open a new tab)", ("ctrl", "t"), False, "New tab"),
    (_V + r"(?:tab schließen|tab zu|schließe den tab|close (?:the |this )?tab)", ("ctrl", "w"), False, "Tab closed"),
    (_V + r"(?:nächster tab|tab weiter|next tab)", ("ctrl", "tab"), False, "Next tab"),
    (_V + r"(?:zurück|geh zurück|seite zurück|go back|back)", ("alt", "left"), False, "Back"),
    (_V + r"(?:neu laden|aktualisieren|seite neu laden|reload|refresh)", ("f5",), False, "Reloaded"),
    (_V + r"(?:speichern|speicher das|save|save it|save this)", ("ctrl", "s"), False, "Saved"),
    (_V + r"(?:rückgängig|mach das rückgängig|undo|undo that)", ("ctrl", "z"), False, "Undone"),
    (_V + r"(?:wiederherstellen|redo)", ("ctrl", "y"), False, "Redone"),
    (_V + r"(?:kopieren|kopier das|copy|copy that|copy this)", ("ctrl", "c"), False, "Copied"),
    (_V + r"(?:einfügen|füg das ein|paste|paste it)", ("ctrl", "v"), False, "Pasted"),
    (_V + r"(?:alles markieren|alles auswählen|select all)", ("ctrl", "a"), False, "Selected all"),
]


def router(text):
    """Returns a message if the command was done locally, else None (-> Claude)."""
    t = text.lower().strip().rstrip(".!?").strip()
    t = re.sub(r"\s+please$", "", t)
    if not t or " und " in t or " and " in t or "," in t or ";" in t or len(t.split()) > 7:
        return None

    # new conversation
    if re.fullmatch(r"(?:neue unterhaltung|vergiss alles|neustart|new conversation|forget everything)", t):
        global _big_last_used
        _big_last_used = 0.0
        for x in all_sessions():
            x.halt()
            threading.Thread(target=x.warm_up, daemon=True).start()
        return T("Started a new conversation")

    # shortcut commands (exact, short sentences)
    for pattern, keys, safe, msg in INSTANT_KEYS:
        if re.fullmatch(pattern, t):
            if not safe:
                pcs._no_terminal()  # e.g. never paste into a terminal
            if isinstance(keys, tuple) and isinstance(keys[0], tuple):
                for combo in keys:
                    pyautogui.hotkey(*combo)
            else:
                pyautogui.hotkey(*keys)
            return T(msg)

    # calculate 12 times 7
    m = re.fullmatch(r"(?:rechne|was ist|was sind|calculate|what is|what's)\s+(.+)", t)
    if m:
        expression = _expression(m.group(1))
        if not expression:
            return None
        result = _calculate(expression)
        try:
            pcs._ensure_window("Rechner")
        except RuntimeError:
            pcs.start_program("Rechner", then_elements=False)
            pcs._ensure_window("Rechner")
        pcs._no_terminal()
        pyautogui.press("esc")  # clear the calculator
        pyautogui.write(expression + "=", interval=0.005)
        result = int(result) if float(result).is_integer() else round(result, 6)
        return f"{expression} = {result}"

    # scroll down / up
    m = re.fullmatch(r"scroll(?:e|en)?\s+(runter|nach unten|hoch|nach oben|rauf|down|up)(?:\s+(\d+))?", t)
    if m:
        steps = int(m.group(2) or 5)
        down = m.group(1) in ("runter", "nach unten", "down")
        pyautogui.scroll(-120 * steps if down else 120 * steps)
        return T("Scrolled down" if down else "Scrolled up")

    # switch to Chrome
    m = re.fullmatch(
        r"(?:wechsle|wechsel|geh|gehe)\s+(?:zu|zum|zur|in|ins|nach)\s+" + _ARTICLE + r"(.+)", t
    ) or re.fullmatch(r"(?:switch|go)\s+(?:to|back to)\s+" + _ARTICLE + r"(.+)", t)
    if m:
        name = m.group(1).strip()
        try:
            pcs._ensure_window(name)
            return T("Switched to {name}", name=name)
        except RuntimeError:
            return None  # not open -> Claude decides

    # open / start Chrome
    m = re.fullmatch(
        r"(?:öffne|oeffne|öffnen|starte|starten|open|start|launch|run)\s+" + _ARTICLE + r"(.+)", t
    ) or re.fullmatch(r"mach\s+" + _ARTICLE + r"(.+?)\s+auf", t)
    if m:
        name = m.group(1).strip()
        if len(name.split()) > 2 or any(w in name for w in _NOT_ROUTED):
            return None
        try:
            pcs._ensure_window(name)  # already open -> just bring it to the front
            return T("{name} is in front", name=name)
        except RuntimeError:
            pass
        shortcut = pcs.find_on_desktop(name)  # first desktop / Start menu (also plain .exe)
        if shortcut:
            pcs.open_file(shortcut)
            return T("Opened {name}", name=os.path.splitext(os.path.basename(shortcut))[0])
        pcs.start_program(name, then_elements=False)
        return T("Opened {name}", name=name)

    # close Chrome / close the window
    m = re.fullmatch(
        r"(?:schließe|schliesse|schließ|schliess|close|quit|exit)\s+" + _ARTICLE + r"(.+)", t
    ) or re.fullmatch(r"mach\s+" + _ARTICLE + r"(.+?)\s+zu", t)
    if m:
        name = m.group(1).strip()
        if len(name.split()) > 2 or any(w in name for w in _NOT_ROUTED):
            return None
        if name not in ("fenster", "das fenster", "window", "this window"):
            try:
                pcs._ensure_window(name)
            except RuntimeError:
                return T("{name} is already closed", name=name)
        window, cls_name = pcs._active_window()
        if pcs._is_terminal(window, cls_name):
            return None  # the router never closes terminals
        pyautogui.hotkey("alt", "f4")
        return T("Closed {name}", name=window)

    return None


# =================== prefetch + queue ===================
# While you speak (talk key held), the window is already read. Claude gets the element list
# with the command and usually saves a whole thinking round.
# Commands go into a queue: you can keep talking.

_recognition_lock = threading.Lock()  # one recognition at a time
_jobs = queue.Queue()
_busy = False
_claude_working = False  # True while Claude works on a task (then speech = hints)
_last_done = 0.0  # when the last command finished
_prefetch = None  # {"time", "thread", "result"}


# Other names an app shows up as (window title, launcher, words in the command)
APP_NICKNAMES = {}  # e.g. {"minecraft": ("horizon",)}


def lessons_for(text):
    """Only the lessons for apps that are open or named in the command (saves tokens)."""
    try:
        all_items = pcs.read_lessons()
    except Exception:
        return ""
    if not all_items:
        return ""
    try:
        with auto.UIAutomationInitializerInThread():
            open_windows = " ".join((w.Name or "") for w in auto.GetRootControl().GetChildren()).lower()
    except Exception:
        open_windows = ""
    query = open_windows + " " + text.lower()

    def matches(app_key):
        return app_key in query or any(a in query for a in APP_NICKNAMES.get(app_key, ()))

    lines = [f"- {app_key}: {l}" for app_key, item_list in all_items.items() if matches(app_key) for l in item_list]
    return ("\n[Lessons]\n" + "\n".join(lines[:20])) if lines else ""


def _read_state():
    """Window list + element list. The element list is shared with the MCP server (same numbers)."""
    head = context()
    try:
        item_list = pcs.snapshot(max_count=120)
    except Exception as error:
        item_list = f"(Elements could not be read: {error} - use `elements`)"
    return f"{head}\n[Elements in the front window - use the numbers directly with act click N]\n{item_list}"


def _start_prefetch():
    """On talk key down: read the state in the background - but only if nothing runs right now
    (otherwise the shared list could mix up the numbers of a running command)."""
    global _prefetch
    if _busy or not _jobs.empty():
        _prefetch = None
        return
    entry = {"time": time.time(), "result": None}

    def read_fn():
        try:
            entry["result"] = _read_state()
        except Exception:
            entry["result"] = None

    entry["thread"] = threading.Thread(target=read_fn, daemon=True)
    entry["thread"].start()
    _prefetch = entry


def recognize_audio(audio, hint=True, before=""):
    if RECOGNIZER == "parakeet":
        with _recognition_lock:
            return (MODEL.recognize(audio, sample_rate=SAMPLERATE) or "").strip()
    prompt = ((PROMPT_WORDS + " " if hint else "") + before[-120:]).strip() or None
    with _recognition_lock:
        segments, _info = MODEL.transcribe(
            audio,
            language=LANGUAGE,
            beam_size=1,
            vad_filter=True,
            vad_parameters={"min_silence_duration_ms": 300, "speech_pad_ms": 300},
            initial_prompt=prompt,
            condition_on_previous_text=False,
            without_timestamps=True,
        )
        return " ".join(s.text.strip() for s in segments).strip()


# =================== LIVE: transcribe + execute while you speak ===================

_live_id = 0  # number of the current utterance
_claude_for_id = -1  # which utterance Claude is working on


def _live_part(nr, text, cmd_mode, prefetch, t0, end_t, already):
    """A finished part of a sentence. Dictation: type it now. Command: router now, else start Claude
    or add it to the running Claude task."""
    # Claude already works on THIS command -> send the rest as a hint
    if _claude_working and _claude_for_id == nr:
        try:
            with open(pcs.HINT_FILE, "a", encoding="utf-8") as f:
                f.write(f"(The user keeps talking{' - END of the command' if end_t else ''}:) {text} ")
            print(f"  + more for Claude: {text}")
        except Exception as error:
            print(f"  could not send to Claude: {error}")
        return
    # else: into the queue as a (partial) command - the router does simple things instantly
    if already:
        text = f"{CONTINUATION}{text}"
    if not end_t:
        text = (
            f"{text}\n(The user is STILL talking. Only do the steps that are already clear, "
            f"don't guess anything incomplete. More parts arrive as USER HINT.)"
        )
    _jobs.put(("command", text, prefetch, t0, time.time(), nr))


CONTINUATION = "Continuation of the previous command: "
_HALLUCINATIONS = (  # typical Whisper inventions on silence
    "untertitel",
    "amara.org",
    "vielen dank fürs zuschauen",
    "copyright",
    "swr ",
    "zdf",
)


def _norm(token_word):
    return re.sub(r"[^\wäöüß]", "", token_word.lower())


def _drop_overlap(fixed, fresh):
    """Removes words at the start of `fresh` that are already at the end of `fixed` (up to 4 words)."""
    for k in range(min(4, len(fixed), len(fresh)), 0, -1):
        if [_norm(w) for w in fixed[-k:]] == [_norm(w) for w in fresh[:k]]:
            return fresh[k:]
    return fresh


def recognize_words(audio, before=""):
    """Like recognize_audio(), but with a timestamp per word: [(word, start_s, end_s), ...]."""
    if RECOGNIZER == "parakeet":
        with _recognition_lock:
            r = MODEL_TIMED.recognize(audio, sample_rate=SAMPLERATE)
        word_list = []  # tokens to words: a leading " " starts a new word
        for token, start in zip(r.tokens or [], r.timestamps or []):
            digit_after_letter = token[:1].isdigit() and word_list and word_list[-1][0][-1:].isalpha()
            if token.startswith(" ") or not word_list or digit_after_letter:
                if token.strip():
                    word_list.append([token.strip(), start])
            elif word_list:
                word_list[-1][0] += token
        dur = len(audio) / SAMPLERATE
        return [(w, s0, word_list[i + 1][1] if i + 1 < len(word_list) else dur) for i, (w, s0) in enumerate(word_list)]
    prompt = (PROMPT_WORDS + " " + before[-120:]).strip()
    with _recognition_lock:
        segments, _info = MODEL.transcribe(
            audio,
            language=LANGUAGE,
            beam_size=1,
            word_timestamps=True,
            vad_filter=False,
            initial_prompt=prompt,
            condition_on_previous_text=False,
        )
        word_list = [(w.word.strip(), w.start, w.end) for seg in segments for w in (seg.words or [])]
    word_list = [w for w in word_list if w[0]]
    text = " ".join(w[0] for w in word_list).lower()
    if any(h in text for h in _HALLUCINATIONS):  # typical Whisper inventions on silence
        return []
    return word_list


def live_recording(nr, cmd_mode, prefetch, buffer):
    """Runs while the talk/dictate key is held.
    - Every ~0.3 s the current part is recognized again; words that two passes agree on are FIXED
      (shown at once, typed at once when dictating).
    - On a short pause a part of the sentence is done and EXECUTED right away.
    - On release only the small last piece still needs recognizing."""
    t0 = time.time()
    frame = int(SAMPLERATE * 0.02)  # 20 ms
    part_start = 0  # start of the current part (samples)
    fixed = []  # fixed words of the current part
    previous = []  # last pass (words not fixed yet)
    texts = []  # finished parts of the sentence
    last_run = 0.0
    typed = [False]  # dictation: typed anything yet?

    def audio_now():
        chunks = list(_recording)
        return np.concatenate(chunks)[:, 0].astype(np.float32) if chunks else np.zeros(0, np.float32)

    def level_of(chunk):
        n = len(chunk) // frame
        return np.sqrt(np.mean(chunk[: n * frame].reshape(n, frame) ** 2, axis=1)) if n else np.zeros(0)

    def threshold(audio):
        p = level_of(audio)
        return max(0.006, (np.percentile(p, 15) if len(p) else 0) * 3)

    def type_out(word_list):
        if cmd_mode == "dictation" and word_list and not buffer:
            _run_dictation((" " if typed[0] else "") + " ".join(word_list), time.time(), silent=True)
            typed[0] = True

    def part_done(cut, audio, end_t):
        """Part done: recognize the whole piece once more cleanly and handle it."""
        nonlocal fixed, previous, part_start
        chunk = audio[part_start:cut]
        word_list = []
        if len(chunk) >= SAMPLERATE * 0.25 and (level_of(chunk) > threshold(audio)).any():
            word_list = [w for w, _s, _e in recognize_words(chunk, " ".join(texts))]
        # what was not shown/typed yet
        if [_norm(w) for w in word_list[: len(fixed)]] == [_norm(w) for w in fixed]:
            rest = word_list[len(fixed) :]
        else:
            rest = _drop_overlap(fixed, word_list)
        if rest:
            print("  ▸ " + " ".join(rest))
            type_out(rest)
        sentence = " ".join(word_list).strip()
        fixed, previous = [], []
        part_start = cut
        if not sentence:
            return
        ui("live_text", " ".join(texts + [sentence]), "")
        if not buffer and cmd_mode == "command":
            _live_part(nr, sentence, cmd_mode, prefetch, t0, end_t, already=bool(texts))
        texts.append(sentence)

    while True:
        running = _is_recording and _live_id == nr
        audio = audio_now()
        if not running:
            part_done(len(audio), audio, end_t=True)
            break

        # 1) pause found -> part done -> execute now
        part = audio[part_start:]
        p = level_of(part)
        if LIVE and len(p) > 10:
            spoken = p > threshold(audio)
            pause_frames = int(LIVE_PAUSE / 0.02)
            if (
                spoken.any()
                and len(p) - (np.nonzero(spoken)[0][-1] + 1) >= pause_frames
                and np.count_nonzero(spoken) * 0.02 >= 0.4
            ):
                cut = part_start + (np.nonzero(spoken)[0][-1] + 1 + pause_frames // 2) * frame
                part_done(cut, audio, end_t=False)
                continue

        # 2) Live transcript: recognize the whole current part again (Parakeet is fast enough for that).
        #    Words that two passes agree on become FIXED (the last one is held back).
        open_windows = audio[max(part_start, len(audio) - int(15 * SAMPLERATE)) :]
        ticker, min_len = (0.3, 0.6) if RECOGNIZER == "parakeet" else (0.6, 1.0)
        if (
            LIVE
            and time.time() - last_run >= ticker
            and len(open_windows) >= SAMPLERATE * min_len
            and (level_of(open_windows) > threshold(audio)).any()
        ):
            last_run = time.time()
            now = [w for w, _s0, _e in recognize_words(open_windows, " ".join(texts))]
            same = 0
            while same < min(len(previous), len(now)) and _norm(previous[same]) == _norm(now[same]):
                same += 1
            if [_norm(w) for w in now[: len(fixed)]] == [_norm(w) for w in fixed]:
                ui(
                    "live_text",
                    " ".join(texts + fixed + now[len(fixed) : max(len(fixed), same - 1)]),
                    " ".join(now[max(len(fixed), same - 1) :]),
                )
            if same - 1 > len(fixed) and [_norm(w) for w in now[: len(fixed)]] == [_norm(w) for w in fixed]:
                new_fixed = now[len(fixed) : same - 1]
                fixed += new_fixed
                print("  ▸ " + " ".join(new_fixed))
                type_out(new_fixed)
            previous = now
        time.sleep(0.05)

    if not texts:
        if _max_level < 1e-4:  # only zeros: Windows blocks the microphone or it is muted
            print(
                "  "
                + T(
                    "The microphone sends no sound. Check: Windows Settings > Privacy & security > "
                    "Microphone > allow desktop apps. Or choose another microphone in Lino Dive."
                )
            )
            ui("error", T("No sound from the microphone"))
            beep(False)
            return
        print("  " + T("Nothing recognized."))
        ui("error", T("Didn't catch that"))
        beep(False)
        return
    total = " ".join(texts)
    print(
        f"{T('Dictation') if cmd_mode == 'dictation' else T('You')}: {total}   "
        f"[{T('done {s} s after you started speaking', s=f'{time.time() - t0:.1f}')}]"
    )
    if cmd_mode == "dictation":
        ui("done", T("Inserted"))
        beep(True)
    if buffer:  # Claude was busy when the key was pressed -> hint / after that
        _as_hint_or_command(total, cmd_mode, prefetch, t0)


def _as_hint_or_command(text, cmd_mode, prefetch, t0):
    """Speech while Claude works on ANOTHER task: a hint, 'after that ...' or 'stop'."""
    t1 = time.time()
    if cmd_mode == "command" and _claude_working:
        small = text.lower().strip(" .!?")
        if re.fullmatch(r"(?:stopp?|stop|abbrechen|hör auf|halt|cancel|stop it)", small):
            print("  -> " + T("Cancelled!"))
            key_down(CANCEL_KEY)
            return
        m = re.match(
            r"(?:danach|anschließend|anschliessend|dann|after that|afterwards|then)\s*,?\s*(.+)", text, re.IGNORECASE
        )
        if m:
            text = m.group(1)
        else:
            try:
                with open(pcs.HINT_FILE, "a", encoding="utf-8") as f:
                    f.write(text + " ")
                print("  " + T("-> hint for Claude (arrives at its next step)"))
                ui("hint", text)
                sound("hint")
            except Exception as error:
                print(f"  could not send the hint: {error}")
            return
    _jobs.put((cmd_mode, text, prefetch, t0, t1, -1))


def _run_dictation(text, t1, silent=False):
    with auto.UIAutomationInitializerInThread():
        try:
            old = auto.GetClipboardText()
        except Exception:
            old = None
        auto.SetClipboardText(text)
        pyautogui.hotkey("ctrl", "v")
        time.sleep(0.15)
        if old is not None:
            auto.SetClipboardText(old)  # restore the old clipboard
    if not silent:
        print("  " + T("Inserted   [{s} s]", s=f"{time.time() - t1:.2f}") + "\n")
        beep(True)


def _run_command(text, prefetch, t0, t1, nr=-1):
    # 1) local router
    if ROUTER_ON:
        try:
            core = text.split("\n(")[0].replace(CONTINUATION, "")
            msg = router(core)
        except Exception as error:
            msg = None
            print(f"  (router: {error} -> giving it to Claude)")
        if msg:
            print("  " + T("Instant: {text}", text=msg) + f"   [Router {time.time() - t1:.2f} s]\n")
            ui("instant", msg)
            beep(True)
            return

    # 2) Claude - with the prefetched state if it is still current
    global SESSION
    if not FAST.fpath:
        print(T("ERROR: 'claude' was not found. Is Claude Code installed?"))
        return
    SESSION = choose_session(text)
    state, source = None, "read now"
    if prefetch and prefetch["time"] > _last_done:
        prefetch["thread"].join(timeout=2)
        state = prefetch["result"]
        source = "prefetched"
    if not state:
        state = _read_state()
    t_state = time.time()
    print("  " + T("{name} is working ...", name=SESSION.name) + f"   [{source}, {t_state - t1:.2f} s]")
    ui("working", SESSION.name)
    global _claude_working, _claude_for_id
    try:
        os.remove(pcs.HINT_FILE)  # drop old hints nobody picked up
    except Exception:
        pass
    _claude_for_id = nr
    _claude_working = True
    try:
        result = SESSION.ask(f"{state}{lessons_for(text)}\n\nCommand: {text}")
    finally:
        _claude_working = False
    t2 = time.time()
    if result is None:
        last = " ".join(list(SESSION.error_lines)[-3:])[:300]
        print("  " + T("Cancelled or error.") + f" {last}\n")
        if time.time() - _cancel_time < 10:
            ui("error", T("Cancelled"))
        else:
            ui(
                "error",
                (list(SESSION.error_lines)[-1][:180] if SESSION.error_lines else "")
                or T("Claude stopped unexpectedly. See Activity in Lino Dive."),
            )
        beep(False)
        threading.Thread(target=SESSION.warm_up, daemon=True).start()
        return
    answer = (result.get("result") or "").strip()
    rounds = result.get("num_turns", "?")
    print(
        f"  {SESSION.name}: {answer}   [{t2 - t_state:.2f} s, {rounds} {T('rounds')} | {T('total')} {t2 - t0:.2f} s]\n"
    )
    if result.get("is_error"):
        ui("error", answer[:200] or T("Something went wrong"))
    else:
        ui("done", "" if answer.strip(" .!").upper() == "OK" else answer)
    beep(not result.get("is_error"))
    # hints Claude did not pick up any more (it was done already) -> run them as a continuation
    try:
        with open(pcs.HINT_FILE, encoding="utf-8") as f:
            open_windows = f.read().strip()
        os.remove(pcs.HINT_FILE)
        if open_windows:
            _jobs.put(("command", f"{CONTINUATION}{open_windows}", None, time.time(), time.time(), nr))
            return
    except FileNotFoundError:
        pass
    _after_command(SESSION, rounds)


def _after_command(session, rounds):
    """After long tasks: let Claude write down lessons and start the session fresh."""
    try:
        rounds = int(rounds)
    except (TypeError, ValueError):
        return
    if rounds >= LEARN_AFTER_ROUNDS and session.alive():
        t = time.time()
        print("  " + T("Remembering what worked") + " ...", end="", flush=True)
        session.ask(LEARN_PROMPT)
        print(f" ({time.time() - t:.1f} s)")
    if rounds >= FRESH_AFTER_ROUNDS:
        session.halt()
        threading.Thread(target=session.warm_up, daemon=True).start()
        print("  (fresh session - old screenshots would slow every round)\n")


def worker():
    """Works through the queue one by one."""
    global _busy, _last_done
    while True:
        cmd_mode, text, prefetch, t0, t1, nr = _jobs.get()
        _busy = True
        try:
            if cmd_mode == "dictation":
                _run_dictation(text, t1)
            else:
                _run_command(text, prefetch, t0, t1, nr)
        except Exception as error:
            print(f"  error: {error}")
            beep(False)
        finally:
            _last_done = time.time()
            _busy = False


def key_down(pressed_key):
    global _is_recording, _recording, _mode, _live_id, _max_level, _cancel_time
    if pressed_key in (TALK_KEY, DICTATE_KEY) and not _is_recording:
        _max_level = 0.0
        _mode = "dictation" if pressed_key == DICTATE_KEY else "command"
        _recording = []
        _live_id += 1
        # If Claude works on ANOTHER task, the speech is collected (hint / "after that").
        buffer = _mode == "command" and (_claude_working or _busy)
        _is_recording = True
        sound("start")
        prefetch = None
        if _mode == "command" and not buffer:
            _start_prefetch()
            prefetch = _prefetch
        print(
            T("Dictating ...")
            if _mode == "dictation"
            else (T("Listening (hint) ...") if buffer else T("Listening ..."))
        )
        ui(
            "listening",
            T("Dictating") if _mode == "dictation" else (T("Hint for Claude") if buffer else T("Listening")),
        )
        threading.Thread(target=live_recording, args=(_live_id, _mode, prefetch, buffer), daemon=True).start()
    elif pressed_key == CANCEL_KEY:
        _cancel_time = time.time()
        dropped = 0
        while not _jobs.empty():
            try:
                _jobs.get_nowait()
                dropped += 1
            except queue.Empty:
                break
        if SESSION.alive() and _busy:
            SESSION.halt()
        print("  " + T("Cancelled!") + (f" (-{dropped})" if dropped else ""))
        ui("error", T("Cancelled"))


def key_up(pressed_key):
    global _is_recording
    if pressed_key in (TALK_KEY, DICTATE_KEY) and _is_recording:
        _is_recording = False  # live_recording notices this and handles the last piece
        sound("stop")


if __name__ == "__main__":
    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
    if not FAST.fpath:
        print("@@ERROR " + T("ERROR: 'claude' was not found. Is Claude Code installed?"), flush=True)
        sys.exit(1)

    # start the Claude sessions now in the background (while the speech model loads)
    print(
        T("Starting Claude sessions in the background ({names}) ...", names=" + ".join(x.name for x in all_sessions()))
    )
    for x in all_sessions():
        threading.Thread(target=x.warm_up, daemon=True).start()

    if RECOGNIZER == "parakeet":
        try:
            import onnx_asr

            print(T("Loading speech recognition ...") + " (Parakeet)")
            MODEL = onnx_asr.load_model(PARAKEET_MODEL, quantization="int8")
            MODEL_TIMED = MODEL.with_timestamps()
            MODEL.recognize(np.zeros(SAMPLERATE, dtype=np.float32), sample_rate=SAMPLERATE)  # warm up
        except Exception as error:
            print(f"Parakeet: {error}")
            RECOGNIZER = "whisper"
    if RECOGNIZER == "whisper":
        try:
            from faster_whisper import WhisperModel
        except ImportError:
            print("@@ERROR " + T("The speech recognition could not be loaded. Run the installer again."), flush=True)
            for x in all_sessions():
                x.halt()
            sys.exit(3)
        print(T("Loading speech recognition ...") + f" (Whisper {WHISPER_MODEL})")
        MODEL = WhisperModel(
            WHISPER_MODEL, device="cpu", compute_type="int8", cpu_threads=max(4, (os.cpu_count() or 8))
        )
        print("Warming up the speech recognition ...")
        list(MODEL.transcribe(np.zeros(SAMPLERATE, dtype=np.float32), language=LANGUAGE, beam_size=1)[0])

    device_idx = None
    inputs = [(i, d["name"]) for i, d in enumerate(sd.query_devices()) if d["max_input_channels"] > 0]
    if MICROPHONE:
        for i, name in inputs:
            if MICROPHONE.lower() in name.lower():
                device_idx = i
                break
        if device_idx is None:
            print(T("Microphone '{name}' not found, using the Windows default.", name=MICROPHONE))
    default_dev = sd.query_devices(device_idx if device_idx is not None else sd.default.device[0])
    print(T("Microphone: {name}", name=default_dev["name"]))

    threading.Thread(target=worker, daemon=True).start()

    try:
        stream = sd.InputStream(
            device=device_idx, samplerate=SAMPLERATE, channels=1, dtype="float32", callback=audio_callback
        )
        stream.start()
    except Exception as error:
        print(
            "@@ERROR "
            + T("No microphone could be opened. Plug one in or choose another one in Settings.")
            + f" ({error})",
            flush=True,
        )
        for x in all_sessions():
            x.halt()
        sys.exit(2)
    with stream:
        try:
            _make_sounds()
        except Exception:
            pass
        print(
            "\n"
            + T(
                "Ready! Hold {talk} = command | hold {dictate} = dictate | {cancel} = cancel",
                talk=config.key_label(CFG["talk_key"]),
                dictate=config.key_label(CFG["dictate_key"]),
                cancel=config.key_label(CFG["cancel_key"]),
            )
            + "\n",
            flush=True,
        )
        print("@@READY", flush=True)  # for the launcher
        listener = keyboard.Listener(on_press=key_down, on_release=key_up)
        listener.start()
        if any(str(CFG[k]).startswith("mouse_") for k in ("talk_key", "dictate_key", "cancel_key")):
            from pynput import mouse

            def _mouse(_x, _y, btn, pressed):
                (key_down if pressed else key_up)(btn)

            mouse_listener = mouse.Listener(on_click=_mouse)
            mouse_listener.start()
        if OVERLAY_ON and OVERLAY_AVAILABLE:
            import signal

            app = QApplication(sys.argv)
            OVERLAY = Overlay("Lino Dive", recordable=bool(CFG["show_in_recordings"]))
            # the launcher stops us: clean up
            app.aboutToQuit.connect(lambda: [x.halt() for x in all_sessions()])
            signal.signal(signal.SIGINT, lambda *_: app.quit())  # Ctrl + C still quits
            wake = QTimer()
            wake.timeout.connect(lambda: None)  # so Python notices Ctrl + C
            wake.start(200)
            app.exec()
        else:
            if OVERLAY_ON:
                print("(Overlay off: PySide6 is missing. Install it with: py -m pip install PySide6)")
            try:
                listener.join()
            except KeyboardInterrupt:
                pass
        listener.stop()
    for x in all_sessions():
        x.halt()
