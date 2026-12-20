"""
Lino Dive - PC control: an MCP server that lets Claude Code operate your Windows PC.

Idea: instead of screenshots, the server reads the controls of the active window through
the Windows accessibility interface (UI Automation) as text. Claude gets a numbered list
("[3] Button 'Save'") and only has to say "click 3". That is much faster and cheaper than images.

Emergency stop: move the mouse into the top-left corner of the screen -> stops at once.
"""

import ctypes
import io
import json
import os
import tempfile
import time

# Important: before all other imports, so every coordinate is a real pixel
# (otherwise clicks land next to the target at 125 % / 150 % Windows scaling).
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    pass

import pyautogui
import uiautomation as auto
from mcp.server.fastmcp import FastMCP, Image
from PIL import ImageGrab

pyautogui.FAILSAFE = True  # mouse in the top-left corner = emergency stop
pyautogui.FAILSAFE_POINTS = [(0, 0)]  # ONLY top-left (the default, all 4 corners, triggers by accident)
pyautogui.PAUSE = 0.02
auto.SetGlobalSearchTimeout(1)

# control types you can do something with
INTERACTIVE = {
    "ButtonControl",
    "EditControl",
    "HyperlinkControl",
    "MenuItemControl",
    "ListItemControl",
    "TabItemControl",
    "CheckBoxControl",
    "RadioButtonControl",
    "ComboBoxControl",
    "TreeItemControl",
    "SplitButtonControl",
    "DataItemControl",
    "SliderControl",
    "SpinnerControl",
    "MenuBarControl",
}
SHORT_NAMES = {
    "ButtonControl": "Button",
    "EditControl": "Text field",
    "HyperlinkControl": "Link",
    "MenuItemControl": "Menu item",
    "ListItemControl": "List item",
    "TabItemControl": "Tab",
    "CheckBoxControl": "Checkbox",
    "RadioButtonControl": "Option",
    "ComboBoxControl": "Dropdown",
    "TreeItemControl": "Tree item",
    "SplitButtonControl": "Button",
    "DataItemControl": "Cell",
    "SliderControl": "Slider",
    "SpinnerControl": "Number field",
    "MenuBarControl": "Menu bar",
    "TextControl": "Text",
}

GUIDE = """You control a Windows PC.
- Windows from the last task may be closed by now: check the state first (window_list / elements),
  unless it was already sent to you. App not open -> start it.
- `elements` returns numbered controls. ALWAYS act with `act` (all known steps at once, one line per step,
  always with in_window). The result already contains the new list.
- Prefer shortcuts and menus over dragging (Paint resize: Ctrl+W; windows: Win+arrows;
  Canva: click the element -> 'Position' -> Top/Middle/Bottom, type width/height).
  Drag only if needed: positions via elements(with_positions=True) or screenshot(region=...).
- App/file on the desktop, in the Start menu or in Downloads: `open <name or path>` (don't search/click).
- `screenshot` only when the list is not enough (games, images, canvas apps).
- GAMES: normal mouse/keys are often ignored. Use hold / press / hold_mouse / mouse_click / turn and
  act(then="image") to see what happened after each small step. Work in small steps (aim and check first,
  then act), but group what belongs together, e.g. mine + pick up ("hold_mouse left 3" + "hold w 0.6")
  or moving several inventory items in ONE act.
  In menus/inventory use the normal mouse (click_xy, right_click_xy, drag - all image coordinates).
- Images/posts (logo + text, thumbnail, collage): `make_image` instead of a graphics app.
- LONG TASKS: first make a short plan with milestones in the right order (what do I need for what?),
  work through it step by step and check progress after each milestone.
- DEAD ENDS: if 3 attempts in a row bring nothing (same picture, no progress), change the strategy AT ONCE
  instead of repeating. Use what is there instead of chasing the original way.
- USER HINT in a tool result: follow it at once, it has priority over your plan.
- When you found a working way after failed attempts: call `remember` once (one short sentence).
- The user cannot approve anything while you work and does not want to do anything himself.
  Blocked way -> other way.
- Never type passwords, never buy anything, never delete or send anything without asking."""

mcp = FastMCP("lino-dive", instructions=GUIDE)

_elements: dict[int, tuple[int, int, str]] = {}  # number -> (x, y, description)
_rects: dict[int, tuple[int, int, int, int]] = {}  # number -> (left, top, right, bottom)
_screenshot_scale = 1.0
_screenshot_offset = (0, 0)  # for region screenshots: top-left corner of the region


def _from_image(x: float, y: float) -> tuple[int, int]:
    """Converts coordinates in the last screenshot to real screen pixels."""
    return (int(_screenshot_offset[0] + x * _screenshot_scale), int(_screenshot_offset[1] + y * _screenshot_scale))


def _drag(x1: int, y1: int, x2: int, y2: int, dur: float = 0.4):
    """Real drag: move there, button down, move slowly (many small steps), release.
    Many apps only react if the movement is not one jump."""
    pyautogui.moveTo(x1, y1)
    time.sleep(0.05)
    pyautogui.mouseDown()
    time.sleep(0.08)
    pyautogui.moveTo(x1 + (x2 - x1) * 0.1, y1 + (y2 - y1) * 0.1, duration=0.05)  # small nudge
    pyautogui.moveTo(x2, y2, duration=max(0.1, dur))
    time.sleep(0.08)
    pyautogui.mouseUp()


# terminal windows (PowerShell, command prompt, Windows Terminal, Claude Code)
TERMINAL_CLASSES = {"CASCADIA_HOSTING_WINDOW_CLASS", "ConsoleWindowClass", "PseudoConsoleWindow"}
TERMINAL_WORDS = ("powershell", "eingabeaufforderung", "command prompt", "claude code", "cmd.exe")
ALLOWED_IN_TERMINAL = {"win", "alt+tab", "esc"}


def _active_window() -> tuple[str, str]:
    """Name and window class of the window in front."""
    with auto.UIAutomationInitializerInThread():
        f = auto.GetForegroundControl()
        if not f:
            return "", ""
        return (f.Name or ""), (f.ClassName or "")


def _is_terminal(name: str, cls_name: str) -> bool:
    return cls_name in TERMINAL_CLASSES or any(w in name.lower() for w in TERMINAL_WORDS)


def _no_terminal():
    """Safety: never type into a terminal (commands would end up in PowerShell)."""
    name, cls_name = _active_window()
    if _is_terminal(name, cls_name):
        raise RuntimeError(
            f"A terminal is in front ({name!r}), not the wanted app. Nothing typed. "
            "The app was probably closed. Check with `window_list` and start it again if needed."
        )


def _ensure_window(window_name: str):
    """Makes sure the wanted window is in front. Error if it is not open."""
    name, _ = _active_window()
    if window_name.lower() in name.lower():
        return
    with auto.UIAutomationInitializerInThread():
        for w in auto.GetRootControl().GetChildren():
            if w.ControlTypeName == "WindowControl" and window_name.lower() in (w.Name or "").lower():
                try:
                    w.SetActive()
                    w.SetFocus()
                except Exception:
                    pass
                time.sleep(0.3)
                return
    raise RuntimeError(
        f"Window {window_name!r} is not open (maybe closed). Nothing done. "
        f"Start it first, e.g. with 'start {window_name}'."
    )


# ---------- element list: read fast + share with engine.py ----------
# engine.py already reads the list WHILE you speak and sends it to Claude with the command.
# So that the numbers here in the server are the same, the list is shared through this file.
LIST_FILE = os.path.join(tempfile.gettempdir(), "lino_dive_list.json")
# engine.py puts spoken hints here while Claude is still working.
HINT_FILE = os.path.join(tempfile.gettempdir(), "lino_dive_hint.txt")
_list_time = 0.0  # when this server last made/loaded a list itself


def _user_hint() -> str:
    """Picks up a hint from the user (once) and returns it as eye-catching text."""
    try:
        with open(HINT_FILE, encoding="utf-8") as f:
            text = f.read().strip()
        os.remove(HINT_FILE)
    except Exception:
        return ""
    return f"\n\n>>> USER HINT (just spoken, has PRIORITY - adjust your plan now): {text} <<<" if text else ""


def _element_fast(window, kinds: set, max_count: int):
    """Fast way (esp. browsers/Canva/Electron): Windows filters itself (FindAll) and returns all
    properties in ONE go (CacheRequest) instead of asking every element one by one.
    Returns a list of (type, name, (l, t, r, b), value). Raises on problems."""
    client = auto._AutomationClient.instance()
    uia = client.IUIAutomation
    P = auto.PropertyId
    cache = uia.CreateCacheRequest()
    for pid in (
        P.ControlTypeProperty,
        P.NameProperty,
        P.AutomationIdProperty,
        P.BoundingRectangleProperty,
        P.IsOffscreenProperty,
        P.ValueValueProperty,
    ):
        cache.AddProperty(pid)
    name_to_id = {v: k for k, v in auto.ControlTypeNames.items()}
    condition = None
    for kind in kinds:
        if kind not in name_to_id:
            continue
        c = uia.CreatePropertyCondition(P.ControlTypeProperty, name_to_id[kind])
        condition = c if condition is None else uia.CreateOrCondition(condition, c)
    condition = uia.CreateAndCondition(condition, uia.CreatePropertyCondition(P.IsOffscreenProperty, False))
    hits = window.Element.FindAllBuildCache(auto.TreeScope.Descendants, condition, cache)
    result = []
    for i in range(hits.Length):
        if len(result) >= max_count:
            break
        el = hits.GetElement(i)
        r = el.CachedBoundingRectangle
        val = ""
        try:
            val = el.GetCachedPropertyValue(P.ValueValueProperty) or ""
        except Exception:
            pass
        result.append(
            (
                auto.ControlTypeNames.get(el.CachedControlType, ""),
                (el.CachedName or el.CachedAutomationId or ""),
                (r.left, r.top, r.right, r.bottom),
                str(val),
            )
        )
    return result


def _element_slow(window, kinds: set, max_count: int):
    """Old, safe way (fallback): walk the tree element by element."""
    result = []
    start = time.time()
    for c, _depth in auto.WalkControl(window, includeTop=False, maxDepth=40):
        if time.time() - start > 4 or len(result) >= max_count:
            break
        try:
            kind = c.ControlTypeName
            if kind not in kinds or c.IsOffscreen:
                continue
            r = c.BoundingRectangle
            val = ""
            if kind == "EditControl":
                try:
                    val = c.GetValuePattern().Value or ""
                except Exception:
                    pass
            result.append((kind, (c.Name or c.AutomationId or ""), (r.left, r.top, r.right, r.bottom), val))
        except Exception:
            continue
    return result


def _build_list(with_text: bool = False, max_count: int = 150, with_positions: bool = False):
    """Reads the active window. Returns (text_for_claude, elements, rects)."""
    with auto.UIAutomationInitializerInThread():
        window = auto.GetForegroundControl()
        if not window:
            return "No active window found.", {}, {}
        kinds = INTERACTIVE | ({"TextControl"} if with_text else set())
        lines = [f"Active window: {window.Name!r}"]
        if _is_terminal(window.Name or "", window.ClassName or ""):
            lines.append(
                "WARNING: this is a terminal. Don't type anything here! "
                "The wanted app is probably not open -> start it or switch to it."
            )
        # get a bit more than shown, because some are filtered out below
        try:
            raw = _element_fast(window, kinds, max_count * 3)
        except Exception:
            raw = _element_slow(window, kinds, max_count * 3)

    new_items, rects = {}, {}
    for kind, name, (l, t, r, b), val in raw:
        if len(new_items) >= max_count:
            lines.append(f"... (only the first {max_count} elements shown)")
            break
        if r - l <= 2 or b - t <= 2:
            continue
        name = name.strip().replace("\n", " ")[:80]
        if not name and kind != "EditControl":
            continue
        extra = f" (content: {val[:40]!r})" if kind == "EditControl" and val else ""
        nr = len(new_items) + 1
        text = f"{SHORT_NAMES.get(kind, kind)} {name!r}{extra}"
        new_items[nr] = ((l + r) // 2, (t + b) // 2, text)
        rects[nr] = (l, t, r, b)
        pos = f" @({l},{t})-({r},{b})" if with_positions else ""
        lines.append(f"[{nr}] {text}{pos}")
    if not new_items:
        lines.append("No elements found. Tip: use `screenshot` (e.g. in games).")
    return "\n".join(lines), new_items, rects


def snapshot(max_count: int = 120) -> str:
    """For engine.py: make the list and share it in LIST_FILE. Returns the text for Claude."""
    text, new_items, rects = _build_list(max_count=max_count)
    data = {
        "time": time.time(),
        "elements": {str(k): list(v) for k, v in new_items.items()},
        "rects": {str(k): list(v) for k, v in rects.items()},
    }
    tmp = LIST_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, LIST_FILE)
    return text


def _load_shared_list():
    """Did engine.py make a NEWER list than this server? Then take over its numbers."""
    global _elements, _rects, _list_time
    try:
        with open(LIST_FILE, encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return
    if data.get("time", 0) > _list_time:
        _elements = {int(k): (v[0], v[1], v[2]) for k, v in data.get("elements", {}).items()}
        _rects = {int(k): tuple(v) for k, v in data.get("rects", {}).items()}
        _list_time = data["time"]


def _make_list(with_text: bool = False, max_count: int = 150, with_positions: bool = False) -> str:
    """Reads the active window and remembers the numbered elements."""
    global _elements, _rects, _list_time
    text, new_items, rects = _build_list(with_text, max_count, with_positions)
    _elements, _rects, _list_time = new_items, rects, time.time()
    return text


def _after(then_elements: bool, msg: str) -> str:
    if not then_elements:
        return msg
    time.sleep(0.25)  # give the window a moment to react
    return msg + "\n\n" + _make_list()


@mcp.tool()
def elements(with_text: bool = False, max_count: int = 150, with_positions: bool = False) -> str:
    """Lists the controls of the active window with numbers.
    with_text=True also shows plain texts (to read content).
    with_positions=True shows the rectangles in real screen pixels (left,top)-(right,bottom),
    e.g. to find corners for dragging."""
    return _make_list(with_text, max_count, with_positions) + _user_hint()


@mcp.tool()
def window_list() -> str:
    """Shows all open windows."""
    with auto.UIAutomationInitializerInThread():
        names = [w.Name for w in auto.GetRootControl().GetChildren() if w.ControlTypeName == "WindowControl" and w.Name]
    return "Open windows:\n" + "\n".join(f"- {n}" for n in names)


def switch_window(name_part: str, then_elements: bool = True) -> str:
    """Brings an open window to the front. Part of the name is enough, e.g. 'Chrome'."""
    with auto.UIAutomationInitializerInThread():
        for w in auto.GetRootControl().GetChildren():
            if w.ControlTypeName == "WindowControl" and name_part.lower() in (w.Name or "").lower():
                try:
                    w.SetActive()
                    w.SetFocus()
                except Exception:
                    pass
                return _after(then_elements, f"Switched to: {w.Name}")
    return f"No window with {name_part!r} found. Use `window_list`."


def start_program(name: str, then_elements: bool = True) -> str:
    """Starts an app through the Windows search, e.g. 'Calculator', 'Paint', 'Chrome'."""
    previous, _ = _active_window()
    pyautogui.press("win")
    time.sleep(0.3)
    with auto.UIAutomationInitializerInThread():
        auto.SetClipboardText(name)
    pyautogui.hotkey("ctrl", "v")
    time.sleep(0.45)  # the Windows search needs a moment for results
    pyautogui.press("enter")
    # instead of a fixed wait: continue as soon as a new window is in front (max. 5 s)
    end_t = time.time() + 5
    while time.time() < end_t:
        time.sleep(0.1)
        now, _ = _active_window()
        if now and now != previous and now.lower() not in ("suche", "suchen", "search", "start"):
            break
    time.sleep(0.2)  # the window is there, let it finish building
    return _after(then_elements, f"Started: {name}")


# ---------- game input (real hardware events through SendInput) ----------
# Games capture the mouse and only react to RELATIVE movement and held keys.
_ULONG_PTR = ctypes.c_size_t


class _KI(ctypes.Structure):
    _fields_ = [
        ("wVk", ctypes.c_ushort),
        ("wScan", ctypes.c_ushort),
        ("dwFlags", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
        ("dwExtraInfo", _ULONG_PTR),
    ]


class _MI(ctypes.Structure):
    _fields_ = [
        ("dx", ctypes.c_long),
        ("dy", ctypes.c_long),
        ("mouseData", ctypes.c_ulong),
        ("dwFlags", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
        ("dwExtraInfo", _ULONG_PTR),
    ]


class _HI(ctypes.Structure):
    _fields_ = [("uMsg", ctypes.c_ulong), ("wParamL", ctypes.c_ushort), ("wParamH", ctypes.c_ushort)]


class _INPUT_U(ctypes.Union):
    _fields_ = [("ki", _KI), ("mi", _MI), ("hi", _HI)]


class _INPUT(ctypes.Structure):
    _fields_ = [("type", ctypes.c_ulong), ("u", _INPUT_U)]


_VK = {
    "shift": 0x10,
    "ctrl": 0x11,
    "strg": 0x11,
    "alt": 0x12,
    "space": 0x20,
    "leertaste": 0x20,
    "enter": 0x0D,
    "tab": 0x09,
    "esc": 0x1B,
    "backspace": 0x08,
    "left": 0x25,
    "up": 0x26,
    "right": 0x27,
    "down": 0x28,
}
_EXTENDED = {0x25, 0x26, 0x27, 0x28}  # arrow keys need the "extended" flag


def _vk(name: str) -> int:
    n = name.strip().lower()
    if n in _VK:
        return _VK[n]
    if len(n) == 1 and (n.isalpha() or n.isdigit()):
        return ord(n.upper())
    if n.startswith("f") and n[1:].isdigit() and 1 <= int(n[1:]) <= 12:
        return 0x6F + int(n[1:])
    raise ValueError(f"Unknown key {name!r}")


def _send(*events):
    arr = (_INPUT * len(events))(*events)
    ctypes.windll.user32.SendInput(len(events), arr, ctypes.sizeof(_INPUT))


def _key_event(vk: int, release: bool):
    scan = ctypes.windll.user32.MapVirtualKeyW(vk, 0)
    flags = 0x0008 | (0x0002 if release else 0) | (0x0001 if vk in _EXTENDED else 0)  # SCANCODE | KEYUP | EXTENDED
    e = _INPUT(type=1)
    e.u.ki = _KI(0, scan, flags, 0, 0)
    return e


def _mouse_event(flags: int, dx: int = 0, dy: int = 0):
    e = _INPUT(type=0)
    e.u.mi = _MI(dx, dy, 0, flags, 0, 0)
    return e


_MOUSE = {"left": (0x0002, 0x0004), "right": (0x0008, 0x0010), "middle": (0x0020, 0x0040)}


def _hold(keys: list, seconds: float, mouse_btn: str = ""):
    """Press keys (and/or a mouse button) together, hold, release."""
    seconds = max(0.02, min(float(seconds), 10))
    vks = [_vk(t) for t in keys if t]
    for vk in vks:
        _send(_key_event(vk, False))
    if mouse_btn:
        _send(_mouse_event(_MOUSE[mouse_btn][0]))
    time.sleep(seconds)
    if mouse_btn:
        _send(_mouse_event(_MOUSE[mouse_btn][1]))
    for vk in reversed(vks):
        _send(_key_event(vk, True))


def _turn(dx: int, dy: int, dur: float = 0.15):
    """Relative mouse movement in many small steps (turns the camera in games)."""
    steps = max(1, int(max(abs(dx), abs(dy)) / 15))
    gx = gy = 0
    for i in range(1, steps + 1):
        zx, zy = round(dx * i / steps), round(dy * i / steps)
        _send(_mouse_event(0x0001, zx - gx, zy - gy))
        gx, gy = zx, zy
        time.sleep(dur / steps)


# ---------- open files and desktop apps ----------
_ME = os.path.expanduser("~")
_DESKTOPS = [
    os.path.join(_ME, "Desktop"),
    os.path.join(_ME, "OneDrive", "Desktop"),
    os.path.join(os.environ.get("PUBLIC", r"C:\Users\Public"), "Desktop"),
]
_START_MENUS = [
    os.path.join(os.environ.get("APPDATA", ""), r"Microsoft\Windows\Start Menu\Programs"),
    os.path.join(os.environ.get("PROGRAMDATA", r"C:\ProgramData"), r"Microsoft\Windows\Start Menu\Programs"),
]
_FILE_FOLDERS = _DESKTOPS + [
    os.path.join(_ME, n)
    for n in (
        "Downloads",
        "Pictures",
        "Documents",
        "Music",
        "Videos",
        os.path.join("OneDrive", "Bilder"),
        os.path.join("OneDrive", "Pictures"),
        os.path.join("OneDrive", "Dokumente"),
        os.path.join("OneDrive", "Documents"),
    )
]
_PROGRAM_EXTENSIONS = (".exe", ".lnk", ".url", ".appref-ms")


def _is_inside(fpath: str, folders: list) -> bool:
    fpath = os.path.normcase(os.path.realpath(fpath))
    return any(o and fpath.startswith(os.path.normcase(os.path.realpath(o)) + os.sep) for o in folders)


def find_on_desktop(name: str):
    """Searches the desktop / Start menu for an app or shortcut whose name matches."""
    name = name.lower().replace(" ", "")
    hits = []
    for root in _DESKTOPS + _START_MENUS:
        if not os.path.isdir(root):
            continue
        for folder, _below, files in os.walk(root):
            if folder.count(os.sep) - root.count(os.sep) > 2:
                continue
            for d in files:
                base, ext = os.path.splitext(d)
                if ext.lower() in _PROGRAM_EXTENSIONS and name in base.lower().replace(" ", ""):
                    hits.append(os.path.join(folder, d))
    hits.sort(key=lambda p: (not _is_inside(p, _DESKTOPS), len(os.path.basename(p))))
    return hits[0] if hits else None


def open_file(fpath: str) -> str:
    """Opens a file with its app or starts an app from the desktop/Start menu.
    Apps (.exe/.lnk ...) only from the desktop or Start menu - never from Downloads (safety)."""
    fpath = os.path.expandvars(os.path.expanduser(fpath.strip().strip('"')))
    if not os.path.exists(fpath):
        found = find_on_desktop(os.path.basename(fpath))
        if not found:
            raise RuntimeError(f"Not found: {fpath}")
        fpath = found
    ext = os.path.splitext(fpath)[1].lower()
    if ext in (".bat", ".cmd", ".ps1", ".vbs", ".js", ".msi", ".reg"):
        raise RuntimeError("I don't open scripts or installers (safety).")
    is_program = ext in _PROGRAM_EXTENSIONS
    if is_program and not _is_inside(fpath, _DESKTOPS + _START_MENUS):
        raise RuntimeError("I only start apps from the desktop or the Start menu (safety).")
    if not is_program and not _is_inside(fpath, _FILE_FOLDERS):
        raise RuntimeError("I only open files from Desktop, Downloads, Pictures, Documents, Music, Videos.")
    os.startfile(fpath)
    return f"opened: {fpath}"


# ---------- the command language of `act` ----------
# German words still work (older lessons and prompts may use them).
ALIASES = {
    "klicke": "click",
    "doppelklick": "double_click",
    "rechtsklick": "right_click",
    "tippe": "type",
    "schreibe": "write",
    "taste": "key",
    "tasten": "key",
    "keys": "key",
    "scrolle": "scroll",
    "klicke_xy": "click_xy",
    "rechtsklick_xy": "right_click_xy",
    "doppelklick_xy": "double_click_xy",
    "klicke_xy_echt": "click_xy_real",
    "ziehe": "drag",
    "ziehe_bild": "drag",
    "ziehe_echt": "drag_real",
    "maus": "move",
    "maus_echt": "move_real",
    "warte": "wait",
    "starte": "start",
    "fenster": "window",
    "liste": "list",
    "oeffne": "open",
    "öffne": "open",
    "halte": "hold",
    "druecke": "press",
    "drücke": "press",
    "halte_maus": "hold_mouse",
    "klick": "mouse_click",
    "dreh": "turn",
}
WORD_ALIASES = {
    "links": "left",
    "rechts": "right",
    "mitte": "middle",
    "runter": "down",
    "hoch": "up",
    "nach unten": "down",
    "nach oben": "up",
}


def command_name(word: str) -> str:
    """'klicke' -> 'click', 'click' -> 'click'."""
    w = word.strip().lower()
    return ALIASES.get(w, w)


def _word(w: str) -> str:
    return WORD_ALIASES.get(w.strip().lower(), w.strip().lower())


def _one_step(line: str) -> str:
    """Runs one line of `act` and returns a short message."""
    command, _, rest = line.strip().partition(" ")
    command = command_name(command)
    rest = rest.strip()

    if command in ("click", "double_click", "right_click"):
        nr = int(rest)
        if nr not in _elements:
            raise ValueError(f"Number {nr} is not in the current list")
        x, y, text = _elements[nr]
        pyautogui.click(
            x, y, clicks=2 if command == "double_click" else 1, button="right" if command == "right_click" else "left"
        )
        return f"{command} [{nr}] {text}"
    # All x/y values are coordinates in the LAST screenshot. "_real" at the end: real screen pixels
    # (e.g. from elements(with_positions=True)). That way scaling never gets mixed up.
    if command in ("click_xy", "right_click_xy", "double_click_xy", "click_xy_real"):
        parts = rest.replace(",", " ").split()
        x, y = float(parts[0]), float(parts[1])
        if not command.endswith("_real"):
            x, y = _from_image(x, y)
        btn = "right" if (command == "right_click_xy" or "right" in [_word(p) for p in parts[2:]]) else "left"
        pyautogui.click(int(x), int(y), clicks=2 if command == "double_click_xy" else 1, button=btn)
        return f"{command} ({int(x)}, {int(y)})"
    if command in ("drag", "drag_real"):
        z = [float(v) for v in rest.replace(",", " ").split()[:4]]
        if command != "drag_real":
            (z[0], z[1]), (z[2], z[3]) = _from_image(z[0], z[1]), _from_image(z[2], z[3])
        _drag(int(z[0]), int(z[1]), int(z[2]), int(z[3]))
        return f"drag ({int(z[0])},{int(z[1])}) -> ({int(z[2])},{int(z[3])})"
    if command in ("move", "move_real"):
        x, y = (float(v) for v in rest.replace(",", " ").split()[:2])
        if command == "move":
            x, y = _from_image(x, y)
        pyautogui.moveTo(int(x), int(y), duration=0.1)
        return f"{command} ({int(x)}, {int(y)})"
    if command in ("type", "write") or (command == "key" and rest.lower().replace(" ", "") not in ALLOWED_IN_TERMINAL):
        _no_terminal()  # safety: never type into a terminal

    if command == "type":  # through the clipboard, handles any character
        with auto.UIAutomationInitializerInThread():
            auto.SetClipboardText(rest)
        pyautogui.hotkey("ctrl", "v")
        return f"type {rest[:40]!r}"
    if command == "write":  # real keystrokes (plain characters only)
        pyautogui.write(rest, interval=0.01)
        return f"write {rest[:40]!r}"
    if command == "key":
        parts = [t.strip().lower() for t in rest.split("+") if t.strip()]
        parts = ["ctrl" if p == "strg" else p for p in parts]
        pyautogui.hotkey(*parts) if len(parts) > 1 else pyautogui.press(parts[0])
        return f"key {rest}"
    if command == "scroll":
        parts = rest.split()
        direction = _word(parts[0]) if parts else "down"
        steps = int(parts[1]) if len(parts) > 1 else 5
        pyautogui.scroll(-120 * steps if direction == "down" else 120 * steps)
        return f"scroll {direction} {steps}"
    # --- game commands (real hardware events) ---
    if command in ("hold", "press", "hold_mouse", "mouse_click", "turn"):
        _no_terminal()
    if command == "hold":  # hold w 2 | hold w+space 1.5
        parts = rest.split()
        _hold(parts[0].split("+"), float(parts[1]) if len(parts) > 1 else 0.5)
        return f"hold {rest}"
    if command == "press":  # press e  (short key press as a hardware event)
        _hold(rest.split("+"), 0.06)
        return f"press {rest}"
    if command == "hold_mouse":  # hold_mouse left 3
        parts = rest.split()
        _hold([], float(parts[1]) if len(parts) > 1 else 0.5, mouse_btn=_word(parts[0]) if parts else "left")
        return f"hold_mouse {rest}"
    if command == "mouse_click":  # mouse_click left | right  (where the mouse is, without moving)
        _hold([], 0.05, mouse_btn=_word((rest or "left").split()[0]))
        return f"mouse_click {rest or 'left'}"
    if command == "turn":  # turn 300 -50  (relative; right/down positive)
        dx, dy = (int(float(v)) for v in (rest.replace(",", " ").split() + ["0"])[:2])
        _turn(dx, dy)
        return f"turn {dx} {dy}"

    if command == "open":  # open C:/.../Desktop/game.exe | open spotify
        result = open_file(rest)
        time.sleep(0.5)
        return result
    if command == "wait":
        time.sleep(min(float(rest or 0.5), 10))
        return f"wait {rest}s"
    if command == "start":
        start_program(rest, then_elements=False)
        return f"start {rest}"
    if command == "window":
        return switch_window(rest, then_elements=False)
    if command == "list":  # read the numbers again (e.g. after switching windows)
        time.sleep(0.3)
        _make_list()
        return "list read again"
    raise ValueError(f"Unknown command: {command!r}")


# ---------- lessons (what worked before) ----------
LESSONS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "lessons.txt")
MAX_PER_APP = 15
START_KNOWLEDGE: dict = {}  # optional: built-in knowledge per app
# notes about an old coordinate rule that is wrong since coordinates were unified -> removed
OUTDATED_NOTES = ("nimmt ECHTE Pixel", "Skalierung des LETZTEN Bildes", "x3.58", "im 960er-Bild")


def _write_lessons(lessons: dict):
    with open(LESSONS_FILE, "w", encoding="utf-8") as f:
        for app, items in lessons.items():
            for lesson in items:
                f.write(f"{app} | {lesson}\n")


def read_lessons() -> dict:
    """{app: [lesson, ...]} from lessons.txt (format: 'app | lesson' per line)."""
    result = {}
    try:
        with open(LESSONS_FILE, encoding="utf-8") as f:
            for line in f:
                if "|" in line:
                    app, lesson = line.split("|", 1)
                    result.setdefault(app.strip().lower(), []).append(lesson.strip())
    except FileNotFoundError:
        pass
    changed = False
    for app in list(result):
        before = len(result[app])
        result[app] = [l for l in result[app] if not any(w in l for w in OUTDATED_NOTES)]
        changed = changed or len(result[app]) != before
    for app, lessons in START_KNOWLEDGE.items():
        if app not in result:
            result[app] = list(lessons)
            changed = True
    if changed:
        try:
            _write_lessons(result)
        except Exception:
            pass
    return result


@mcp.tool()
def remember(app: str, lesson: str) -> str:
    """Remembers a way that works (or does NOT work) in an app, for next time.
    Short and concrete (max. 2 sentences). Coordinates only if they surely stay the same.
    Example: app="canva", lesson="Move text: Position -> Top works, dragging does not"."""
    app = app.strip().lower()[:40]
    lesson = " ".join(lesson.split())[:400]
    if not app or not lesson:
        return "Nothing remembered (empty)."
    lessons = read_lessons()
    items = lessons.setdefault(app, [])
    if lesson.lower() in (l.lower() for l in items):
        return "Already known."
    items.append(lesson)
    lessons[app] = items[-MAX_PER_APP:]
    _write_lessons(lessons)
    return f"Remembered for {app}."


@mcp.tool()
def act(steps: str, in_window: str = "", then: str = "list", pause: float = 0.05):
    """THE action tool. Runs one or more steps in order, one line per step:
      click 3 | double_click 3 | right_click 3   (number from the element list)
      type Hello world          (pastes text, any characters)
      write 12*7=               (real keystrokes, for calculator/games)
      key enter | key ctrl+s | key win+up
      scroll down 5 | scroll up 3
      ALL x/y = coordinates in the LAST screenshot image (whatever its size). "_real" = real screen pixels.
      click_xy 640 360 | right_click_xy 640 360 | double_click_xy 640 360
      drag 400 300 320 240      (from x1 y1 to x2 y2) | drag_real ... (real pixels)
      move 500 300              (just move the mouse) | move_real ...
      wait 0.5 | start Paint | window Chrome | list (read the numbers again)
      open spotify              (open app/file directly; searches desktop + Start menu, or a full path)
    GAMES (real hardware input):
      hold w 2                  (hold a key 2 s = walk) | hold w+space 1 (walk + jump)
      press e                   (short press, e.g. inventory) | press 1 (hotbar slot)
      hold_mouse left 3         (e.g. mine a block) | mouse_click right (e.g. place/use)
      turn 300 0                (turn the camera: right/down positive)
    then: "list" (element list), "image" (screenshot - for games/graphics, saves a call), "nothing".
    in_window: part of the window name (e.g. "Calculator"). If it is not open, NOTHING happens -> always give it
    (unless the first step is 'start ...'). On an error the remaining steps are skipped.
    At the end the new element list comes back automatically."""
    done_steps = []
    _load_shared_list()
    if in_window.strip():
        try:
            _ensure_window(in_window.strip())
            done_steps.append(f"OK  window {in_window!r} is in front")
        except RuntimeError as error:
            return f"ERROR: {error}\n\n" + window_list()
    for line in steps.strip().splitlines():
        if not line.strip():
            continue
        try:
            done_steps.append("OK  " + _one_step(line))
        except Exception as error:
            done_steps.append(f"ERROR in {line.strip()!r}: {error} -> stopped")
            break
        time.sleep(pause)
    text = "\n".join(done_steps) + _user_hint()
    then = {"liste": "list", "bild": "image", "nichts": "nothing"}.get(then, then)
    if then == "image":
        time.sleep(0.15)
        return [text, screenshot()]
    if then == "nothing":
        return text
    return _after(True, text)


# ---------- make images/posts without a mouse ----------
_HOME = os.path.expanduser("~")
_SAVE_FOLDERS = [
    os.path.join(_HOME, n)
    for n in (
        "Downloads",
        "Pictures",
        "Desktop",
        os.path.join("OneDrive", "Bilder"),
        os.path.join("OneDrive", "Pictures"),
        os.path.join("OneDrive", "Desktop"),
    )
]
# German layer keys still work
_LAYER_KEYS = {
    "typ": "type",
    "pfad": "path",
    "breite": "width",
    "hoehe": "height",
    "groesse": "size",
    "farbe": "color",
    "fett": "bold",
    "max_breite": "max_width",
    "kontur": "outline",
}
_LAYER_TYPES = {"bild": "image"}


def _font(size_px: int, bold: bool):
    from PIL import ImageFont

    names = ["segoeuib.ttf", "arialbd.ttf"] if bold else ["segoeui.ttf", "arial.ttf"]
    for n in names:
        try:
            return ImageFont.truetype(os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts", n), size_px)
        except Exception:
            continue
    try:
        return ImageFont.load_default(size=size_px)  # Pillow >= 10.1: scalable fallback font
    except TypeError:
        return ImageFont.load_default()


def _color(val, default):
    if not val:
        return default
    from PIL import ImageColor

    try:
        return ImageColor.getrgb(str(val))
    except Exception:
        return default


def _position(val, space: int, size_px: int, margin: int) -> int:
    """'center'/'top'/'bottom'/'left'/'right', percent like '25%' or pixels."""
    w = str(val).strip().lower() if val is not None else "center"
    if w in ("center", "middle", "mitte", "zentriert"):
        return (space - size_px) // 2
    if w in ("top", "left", "oben", "links"):
        return margin
    if w in ("bottom", "right", "unten", "rechts"):
        return space - size_px - margin
    if w.endswith("%"):
        return int(space * float(w[:-1]) / 100 - size_px / 2)
    return int(float(w))


def _is_center(val) -> bool:
    return str(val).strip().lower() in ("center", "middle", "mitte", "zentriert")


def _wrap(drawer, text: str, font_obj, max_width: int) -> list:
    lines = []
    for paragraph in str(text).split("\n"):
        current = ""
        for word in paragraph.split():
            sample = (current + " " + word).strip()
            if drawer.textlength(sample, font=font_obj) <= max_width or not current:
                current = sample
            else:
                lines.append(current)
                current = word
        lines.append(current)
    return lines


@mcp.tool()
def make_image(
    layers: str,
    filename: str = "post.png",
    width: int = 1080,
    height: int = 1080,
    background: str = "white",
    open_after: bool = True,
) -> str:
    """Makes a new image (e.g. Instagram post, thumbnail) from layers - no mouse needed.
    layers = JSON list, drawn from back to front. Possible layers:
      {"type": "image", "path": "C:/Users/.../Downloads/logo.png", "x": "center", "y": "center", "width": 600}
         (give width OR height, the aspect ratio stays; "width": "100%" = full image width)
      {"type": "text", "text": "This is the end", "x": "center", "y": "top", "size": 80,
         "color": "#111111", "bold": true, "max_width": 950, "outline": "white"}
    x: "left"/"center"/"right"/"30%"/pixels, y: "top"/"center"/"bottom"/"20%"/pixels.
    Sizes: 1080x1080 (square), 1080x1350 (4:5 post), 1080x1920 (story/reel), 1280x720 (thumbnail).
    Saved as a NEW file in Downloads (existing files are never overwritten).
    Then look at the result with the file Read tool and make it again if needed."""
    from PIL import Image as PILImage, ImageDraw

    try:
        items = json.loads(layers)
        if isinstance(items, dict):
            items = [items]
    except Exception as error:
        return f"ERROR: layers is not valid JSON ({error})."

    width, height = max(16, min(int(width), 4096)), max(16, min(int(height), 4096))
    canvas = PILImage.new("RGBA", (width, height), _color(background, (255, 255, 255)) + (255,))
    drawer = ImageDraw.Draw(canvas)
    margin = int(min(width, height) * 0.06)
    notes = []

    for nr, raw in enumerate(items, 1):
        e = {_LAYER_KEYS.get(k, k): v for k, v in raw.items()}
        kind = str(e.get("type", "")).lower()
        kind = _LAYER_TYPES.get(kind, kind)
        try:
            if kind == "image":
                source = PILImage.open(os.path.expandvars(os.path.expanduser(e["path"]))).convert("RGBA")
                if "width" in e:
                    bw = e["width"]
                    bw = int(width * float(str(bw)[:-1]) / 100) if str(bw).endswith("%") else int(bw)
                    bh = int(source.height * bw / source.width)
                elif "height" in e:
                    bh = e["height"]
                    bh = int(height * float(str(bh)[:-1]) / 100) if str(bh).endswith("%") else int(bh)
                    bw = int(source.width * bh / source.height)
                else:
                    bw, bh = source.width, source.height
                source = source.resize((max(1, bw), max(1, bh)), PILImage.LANCZOS)
                x = _position(e.get("x", "center"), width, bw, margin)
                y = _position(e.get("y", "center"), height, bh, margin)
                canvas.alpha_composite(source, (x, y))
                notes.append(f"layer {nr}: image {bw}x{bh} at ({x},{y})")
            elif kind == "text":
                font_obj = _font(int(e.get("size", 64)), bool(e.get("bold", True)))
                max_w = int(e.get("max_width", width - 2 * margin))
                lines = _wrap(drawer, e.get("text", ""), font_obj, max_w)
                gap = int(font_obj.size * 1.2) if hasattr(font_obj, "size") else 20
                block_h = gap * len(lines)
                block_w = max(int(drawer.textlength(z, font=font_obj)) for z in lines) if lines else 0
                y = _position(e.get("y", "center"), height, block_h, margin)
                color = _color(e.get("color"), (17, 17, 17))
                outline = _color(e.get("outline"), None)
                for i, line in enumerate(lines):
                    line_w = int(drawer.textlength(line, font=font_obj))
                    x_value = e.get("x", "center")
                    x = (
                        _position(x_value, width, line_w, margin)
                        if _is_center(x_value)
                        else _position(x_value, width, block_w, margin)
                    )
                    drawer.text(
                        (x, y + i * gap),
                        line,
                        font=font_obj,
                        fill=color,
                        stroke_width=max(2, int(e.get("size", 64)) // 18) if outline else 0,
                        stroke_fill=outline,
                    )
                notes.append(f"layer {nr}: text '{str(e.get('text', ''))[:30]}' ({len(lines)} lines) at y={y}")
            else:
                notes.append(f"layer {nr}: unknown type {kind!r} skipped")
        except Exception as error:
            notes.append(f"layer {nr}: ERROR {error}")

    # save safely: only into Downloads (or another picture folder), never overwrite
    folder = next((o for o in _SAVE_FOLDERS if os.path.isdir(o)), tempfile.gettempdir())
    base, ext = os.path.splitext(os.path.basename(filename) or "post.png")
    ext = ext.lower() if ext.lower() in (".png", ".jpg", ".jpeg") else ".png"
    dest = os.path.join(folder, base + ext)
    counter = 2
    while os.path.exists(dest):
        dest = os.path.join(folder, f"{base}_{counter}{ext}")
        counter += 1
    image = canvas.convert("RGB") if ext in (".jpg", ".jpeg") else canvas
    image.save(dest)
    if open_after:
        try:
            os.startfile(dest)
        except Exception:
            pass
    return f"Saved: {dest}\n" + "\n".join(notes)


@mcp.tool()
def screenshot(region: str = "", max_width: int = 1024):
    """Screenshot (scaled down). Only use it when `elements` is not enough.
    region="x,y,width,height" (real pixels) takes just that part in full sharpness -
    good for corners/handles or small details. Coordinates in that image work directly
    with click_xy / drag afterwards."""
    global _screenshot_scale, _screenshot_offset
    image = ImageGrab.grab()
    _screenshot_offset = (0, 0)
    if region.strip():
        x, y, w, h = (int(float(v)) for v in region.replace(" ", "").split(",")[:4])
        x, y = max(0, x), max(0, y)
        image = image.crop((x, y, min(image.width, x + w), min(image.height, y + h)))
        _screenshot_offset = (x, y)
    max_width = max(320, min(int(max_width), 1920))
    if image.width > max_width:
        _screenshot_scale = image.width / max_width
        image = image.resize((max_width, int(image.height / _screenshot_scale)))
    else:
        _screenshot_scale = 1.0
    buf = io.BytesIO()
    image.convert("RGB").save(buf, format="JPEG", quality=70)
    image_data = Image(data=buf.getvalue(), format="jpeg")
    hint = _user_hint()
    return [hint.strip(), image_data] if hint else image_data


if __name__ == "__main__":
    mcp.run()
