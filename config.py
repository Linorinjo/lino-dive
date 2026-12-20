"""
Lino Dive - settings and languages.

settings.json lives next to this file. Every part of Lino Dive (voice engine, overlay, launcher,
installer) reads it through here, so a change in the launcher reaches everything.

Texts are written in English in the code. T("...") returns the German version when the
language is German (and the English text if there is no translation).
"""

import json
import os

VERSION = "0.1.1"
REPO_URL = "https://github.com/Linorinjo/lino-dive"

APP_DIR = os.path.dirname(os.path.abspath(__file__))
SETTINGS_FILE = os.path.join(APP_DIR, "settings.json")

DEFAULTS = {
    "language": "en",  # "en" | "de"
    "talk_key": "f9",  # hold to give a command
    "dictate_key": "f8",  # hold to type what you say
    "cancel_key": "f10",  # stop the current task
    "microphone": "",  # "" = Windows default, else part of the device name
    "fast_model": "haiku",  # short commands
    "big_model": "sonnet",  # long/creative tasks ("" = everything to the fast model)
    "sounds": True,
    "volume": 0.35,
    "overlay": True,
    "live": True,  # execute while you are still speaking
    "instant_commands": True,  # volume, scroll, open ... without Claude
    "start_with_windows": False,
    "listen_on_launch": True,  # launcher starts listening right away
    "show_in_recordings": False,  # overlay visible in screen recordings (for demo videos)
}


def load_settings():
    data_ = dict(DEFAULTS)
    try:
        with open(SETTINGS_FILE, encoding="utf-8") as f:
            stored = json.load(f)
        data_.update({k: v for k, v in stored.items() if k in DEFAULTS})
    except Exception:
        pass
    return data_


def save_settings(data_):
    clean = {k: data_.get(k, v) for k, v in DEFAULTS.items()}
    tmp = SETTINGS_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(clean, f, indent=2, ensure_ascii=False)
    os.replace(tmp, SETTINGS_FILE)


LANGUAGE = load_settings()["language"]


def set_language(code):
    global LANGUAGE
    LANGUAGE = code if code in ("en", "de") else "en"


def T(text, **values):
    if LANGUAGE == "de":
        text = DE.get(text, text)
    return text.format(**values) if values else text


# Key names as pynput uses them -> what people see
KEY_LABELS = {
    "ctrl_r": "Right Ctrl",
    "alt_r": "Right Alt",
    "alt_gr": "Alt Gr",
    "shift_r": "Right Shift",
    "caps_lock": "Caps Lock",
    "scroll_lock": "Scroll Lock",
    "pause": "Pause",
    "insert": "Insert",
    "home": "Home",
    "end": "End",
    "page_up": "Page Up",
    "page_down": "Page Down",
    "menu": "Menu",
    "print_screen": "Print",
    "num_lock": "Num Lock",
    "mouse_x1": "Mouse back button",
    "mouse_x2": "Mouse forward button",
    "mouse_middle": "Middle mouse button",
}


def ai_prompt(place, error_text):
    """Ready-to-paste text for ChatGPT / Claude / Gemini when something goes wrong."""
    import platform
    import sys

    source = REPO_URL or "Lino Dive (an open-source Windows voice control app built on Python, PySide6 and Claude Code)"
    last = "\n".join(str(error_text).strip().splitlines()[-40:])
    if LANGUAGE == "de":
        head = (
            f"Ich installiere bzw. benutze {source} (Version {VERSION}). Dabei ist im {place} ein Fehler "
            f"aufgetreten. Ich habe keine Programmiererfahrung. Erklär mir bitte Schritt für Schritt, was falsch "
            f"ist und wie ich es behebe."
        )
    else:
        head = (
            f"I'm installing / using {source} (version {VERSION}). Something went wrong in the {place}. "
            f"I'm not a programmer. Please explain step by step what's wrong and how I fix it."
        )
    return (
        f"{head}\n\nWindows: {platform.platform()}\nPython: {sys.version.split()[0]}\n\n"
        f"Error / Fehler:\n```\n{last}\n```"
    )


def key_label(name):
    if not name:
        return "—"
    if name.startswith("f") and name[1:].isdigit():
        return name.upper()
    if name in KEY_LABELS:
        return T(KEY_LABELS[name])
    return name.upper() if len(name) == 1 else name


DE = {
    # overlay
    "Listening": "Hört zu",
    "Dictating": "Diktieren",
    "Hint for Claude": "Hinweis für Claude",
    "Speak now…": "Sprich jetzt …",
    "Working": "Arbeitet",
    "On it": "Bin dran",
    "Done": "Fertig",
    "Instant": "Sofort",
    "Stopped": "Gestoppt",
    "Hint": "Hinweis",
    "Hint sent": "Hinweis gesendet",
    "Thinking…": "Denkt nach …",
    "Something went wrong": "Etwas ist schiefgelaufen",
    "Added to the task": "Zur Aufgabe hinzugefügt",
    "Inserted": "Eingefügt",
    "Cancelled": "Abgebrochen",
    "Didn't catch that": "Nicht verstanden",
    # Claude steps
    "Looking at the screen": "Schaut auf den Bildschirm",
    "Reading the window": "Liest das Fenster",
    "Checking open windows": "Prüft offene Fenster",
    "Making an image": "Erstellt ein Bild",
    "Remembering what worked": "Merkt sich, was geklappt hat",
    "Reading a file": "Liest eine Datei",
    "Looking for files": "Sucht Dateien",
    "Using Chrome": "Benutzt Chrome",
    "Click": "Klick",
    "Double-click": "Doppelklick",
    "Right-click": "Rechtsklick",
    "Type": "Tippe",
    "Press": "Drücke",
    "Scroll": "Scrolle",
    "Opening": "Öffne",
    "Switching to": "Wechsle zu",
    "Drag": "Ziehe",
    "Wait": "Warte",
    "Hold": "Halte",
    "Move mouse": "Bewege Maus",
    "Hold mouse": "Halte Maustaste",
    "Turn": "Drehe",
    # instant commands
    "Volume up": "Lauter",
    "Volume down": "Leiser",
    "Sound on/off": "Ton an/aus",
    "Play/Pause": "Play/Pause",
    "Next song": "Nächstes Lied",
    "Previous song": "Vorheriges Lied",
    "Maximized": "Maximiert",
    "Minimized": "Minimiert",
    "Showing desktop": "Desktop wird gezeigt",
    "Screenshot saved to Pictures": "Screenshot in Bilder gespeichert",
    "New tab": "Neuer Tab",
    "Tab closed": "Tab geschlossen",
    "Next tab": "Nächster Tab",
    "Back": "Zurück",
    "Reloaded": "Neu geladen",
    "Saved": "Gespeichert",
    "Undone": "Rückgängig gemacht",
    "Redone": "Wiederhergestellt",
    "Copied": "Kopiert",
    "Pasted": "Eingefügt",
    "Selected all": "Alles markiert",
    "Started a new conversation": "Neue Unterhaltung gestartet",
    "Scrolled down": "Nach unten gescrollt",
    "Scrolled up": "Nach oben gescrollt",
    "Switched to {name}": "Zu {name} gewechselt",
    "{name} is in front": "{name} ist vorne",
    "Opened {name}": "{name} geöffnet",
    "{name} is already closed": "{name} ist schon zu",
    "Closed {name}": "{name} geschlossen",
    # engine log
    "Starting Claude sessions in the background ({names}) ...": "Starte Claude-Sitzungen im Hintergrund ({names}) ...",
    "Loading speech recognition ...": "Lade Spracherkennung ...",
    "Microphone: {name}": "Mikrofon: {name}",
    "Microphone '{name}' not found, using the Windows default.": "Mikrofon '{name}' nicht gefunden, nehme Windows-Standard.",
    "Ready! Hold {talk} = command | hold {dictate} = dictate | {cancel} = cancel": "Bereit! {talk} halten = Befehl | {dictate} halten = diktieren | {cancel} = abbrechen",
    "Listening ...": "Ich höre zu ...",
    "Listening (hint) ...": "Ich höre zu (Hinweis) ...",
    "Dictating ...": "Diktat ...",
    "You": "Du",
    "Dictation": "Diktat",
    "done {s} s after you started speaking": "fertig {s} s nach Sprechbeginn",
    "Nothing recognized.": "Nichts verstanden.",
    "Instant: {text}": "Sofort: {text}",
    "{name} is working ...": "{name} arbeitet ...",
    "Cancelled or error.": "Abgebrochen oder Fehler.",
    "Cancelled!": "Abbruch!",
    "No sound from the microphone": "Kein Ton vom Mikrofon",
    "The speech recognition could not be loaded. Run the installer again.": "Die Spracherkennung konnte nicht geladen werden. Starte den Installer nochmal.",
    "Lino Dive stopped": "Lino Dive wurde beendet",
    "Lino Dive stopped unexpectedly. The last lines are in Activity.": "Lino Dive wurde unerwartet beendet. Die letzten Zeilen stehen im Verlauf.",
    "The microphone sends no sound. Check: Windows Settings > Privacy & security > Microphone > allow desktop apps. Or choose another microphone in Lino Dive.": "Das Mikrofon liefert keinen Ton. Prüfe: Windows-Einstellungen > Datenschutz und Sicherheit > Mikrofon > "
    "Desktop-Apps den Zugriff erlauben. Oder wähle in Lino Dive ein anderes Mikrofon.",
    "Claude stopped unexpectedly. See Activity in Lino Dive.": "Claude hat unerwartet aufgehört. Details im Verlauf von Lino Dive.",
    "No microphone could be opened. Plug one in or choose another one in Settings.": "Kein Mikrofon ließ sich öffnen. Steck eins an oder wähle in den Einstellungen ein anderes.",
    "rounds": "Runden",
    "total": "gesamt",
    "ERROR: 'claude' was not found. Is Claude Code installed?": "FEHLER: 'claude' wurde nicht gefunden. Ist Claude Code installiert?",
    "-> hint for Claude (arrives at its next step)": "-> Hinweis an Claude (kommt bei seinem nächsten Schritt an)",
    "Inserted   [{s} s]": "Eingefügt   [{s} s]",
    "({name}, because: {why})": "({name}, weil: {why})",
    # launcher
    "Not running": "Aus",
    "Starting …": "Startet …",
    "Listening for {key}": "Wartet auf {key}",
    "Stopping …": "Stoppt …",
    "Start": "Starten",
    "Stop": "Stoppen",
    "Hold {key} and say what you want.": "Halte {key} gedrückt und sag, was du willst.",
    "Hold {key} to type what you say.": "Halte {key}, um zu tippen, was du sagst.",
    "Home": "Start",
    "Settings": "Einstellungen",
    "Activity": "Verlauf",
    "Keys": "Tasten",
    "Talk": "Sprechen",
    "Dictate": "Diktieren",
    "Cancel": "Abbrechen",
    "Click, then press a key": "Klicken, dann Taste drücken",
    "Press a key or mouse button …": "Taste oder Maustaste drücken …",
    "Use a key you don't type with (F-keys, Insert, Pause, mouse side buttons).": "Nimm eine Taste, mit der du nicht schreibst (F-Tasten, Einfg, Pause, Maus-Seitentasten).",
    "That key is already used.": "Diese Taste ist schon vergeben.",
    "Voice": "Stimme",
    "Microphone": "Mikrofon",
    "Windows default": "Windows-Standard",
    "Language": "Sprache",
    "Claude": "Claude",
    "Short commands": "Kurze Befehle",
    "Big tasks": "Große Aufgaben",
    "Same as short commands": "Wie kurze Befehle",
    "Haiku · fastest": "Haiku · am schnellsten",
    "Sonnet · smarter": "Sonnet · schlauer",
    "Opus · smartest, slow": "Opus · am schlauesten, langsam",
    "Behaviour": "Verhalten",
    "Sounds": "Töne",
    "Volume": "Lautstärke",
    "Glass overlay at the top": "Glas-Leiste oben",
    "Act while I'm still talking": "Schon handeln, während ich rede",
    "Instant commands without Claude (volume, scroll, open …)": "Sofort-Befehle ohne Claude (Lautstärke, Scrollen, Öffnen …)",
    "Start with Windows": "Mit Windows starten",
    "Start listening when Lino Dive opens": "Beim Öffnen von Lino Dive gleich zuhören",
    "Show the overlay in screen recordings": "Glas-Leiste in Bildschirmaufnahmen zeigen",
    "For demo videos. Claude's screenshots then see it too.": "Für Demo-Videos. Claudes Screenshots sehen sie dann auch.",
    "Changes apply after a restart of the voice engine. Restart now?": "Änderungen gelten nach einem Neustart der Sprachsteuerung. Jetzt neu starten?",
    "Saved.": "Gespeichert.",
    "Restart now": "Jetzt neu starten",
    "Later": "Später",
    "Open": "Öffnen",
    "Quit Lino Dive": "Lino Dive beenden",
    "Lino Dive keeps running in the tray.": "Lino Dive läuft im Infobereich weiter.",
    "Setup is not finished": "Die Einrichtung ist nicht fertig",
    "Run the installer again": "Installer nochmal starten",
    "Claude Code is not installed.": "Claude Code ist nicht installiert.",
    "You are not signed in to Claude.": "Du bist nicht bei Claude angemeldet.",
    "Clear": "Leeren",
    "Copy": "Kopieren",
    "Nothing yet. Press Start and hold your talk key.": "Noch nichts. Drück auf Starten und halte deine Sprechtaste.",
    "Uses your own Claude plan through Claude Code.": "Nutzt dein eigenes Claude-Abo über Claude Code.",
    # installer
    "Install Lino Dive": "Lino Dive installieren",
    "Control your PC with your voice.": "Steuere deinen PC mit deiner Stimme.",
    "Hold a key, say what you want, and Claude does it: open apps, click, type, search, fill in forms.": "Taste halten, sagen, was du willst, und Claude macht es: Apps öffnen, klicken, tippen, suchen, "
    "Formulare ausfüllen.",
    "You need a Claude Pro or Max plan. Lino Dive uses it through Claude Code, the official app from Anthropic.": "Du brauchst ein Claude-Pro- oder Max-Abo. Lino Dive nutzt es über Claude Code, die offizielle App von "
    "Anthropic.",
    "What will be installed": "Was installiert wird",
    "Python packages for speech, the overlay and PC control": "Python-Pakete für Sprache, Overlay und PC-Steuerung",
    "Claude Code (if you don't have it yet)": "Claude Code (falls du es noch nicht hast)",
    "Speech recognition model, about 650 MB, runs on your PC": "Spracherkennung, etwa 650 MB, läuft auf deinem PC",
    "Lino Dive with shortcuts on the desktop and in the Start menu": "Lino Dive mit Verknüpfungen auf dem Desktop und im Startmenü",
    "Install": "Installieren",
    "Next": "Weiter",
    "Installing": "Wird installiert",
    "This takes a few minutes. You can keep using your PC.": "Das dauert ein paar Minuten. Du kannst den PC solange weiter benutzen.",
    "Python packages": "Python-Pakete",
    "Lino Dive files": "Lino-Dive-Dateien",
    "Claude Code": "Claude Code",
    "PC control for Claude": "PC-Steuerung für Claude",
    "Speech recognition": "Spracherkennung",
    "Shortcuts": "Verknüpfungen",
    "Windows components": "Windows-Komponenten",
    "If Windows asked for permission, click Try again and choose Yes.": "Falls Windows nach einer Erlaubnis gefragt hat: Klick auf Nochmal versuchen und dann auf Ja.",
    "No microphone found. Plug one in, then start Lino Dive.": "Kein Mikrofon gefunden. Steck eins an und starte dann Lino Dive.",
    "Something went wrong. Please send this text to the developer:": "Etwas ist schiefgelaufen. Bitte schick diesen Text an den Entwickler:",
    "waiting": "wartet",
    "working …": "läuft …",
    "done": "fertig",
    "already there": "schon da",
    "failed": "fehlgeschlagen",
    "Try again": "Nochmal versuchen",
    "Show details": "Details anzeigen",
    "Hide details": "Details ausblenden",
    "Sign in to Claude": "Bei Claude anmelden",
    "Lino Dive uses your own Claude account. A window opens, then your browser: sign in there and come back.": "Lino Dive nutzt dein eigenes Claude-Konto. Es öffnet sich ein Fenster und dann dein Browser: Melde dich "
    "dort an und komm zurück.",
    "Sign in": "Anmelden",
    "Waiting for you to sign in …": "Warte auf deine Anmeldung …",
    "Signed in": "Angemeldet",
    "Skip for now": "Später",
    "Copy error for AI": "Fehler für KI kopieren",
    "Copied. Paste it into ChatGPT, Claude or Gemini.": "Kopiert. Füg es in ChatGPT, Claude oder Gemini ein.",
    "installer": "Installer",
    "launcher": "Launcher",
    "Uninstall Lino Dive": "Lino Dive deinstallieren",
    "Uninstall": "Deinstallieren",
    "Uninstall …": "Deinstallieren …",
    "About": "Info",
    "This removes Lino Dive, its shortcuts, autostart and its connection to Claude Code.": "Das entfernt Lino Dive, die Verknüpfungen, den Autostart und die Verbindung zu Claude Code.",
    "Also delete the speech recognition model ({mb} MB)": "Auch die Spracherkennung löschen ({mb} MB)",
    "Also uninstall Claude Code (only if you don't use it for anything else)": "Auch Claude Code deinstallieren (nur, wenn du es sonst nicht benutzt)",
    "Python stays installed, other programs may need it.": "Python bleibt installiert, andere Programme brauchen es eventuell.",
    "Removing Lino Dive …": "Lino Dive wird entfernt …",
    "Lino Dive was removed. Thanks for trying it!": "Lino Dive wurde entfernt. Danke fürs Ausprobieren!",
    "Close": "Schließen",
    "Not signed in yet": "Noch nicht angemeldet",
    "You're all set": "Alles bereit",
    "Hold {key} anywhere and speak. Lino Dive shows what you say at the top of the screen.": "Halte überall {key} gedrückt und sprich. Lino Dive zeigt oben am Bildschirm, was du sagst.",
    "Try saying": "Probier zum Beispiel",
    "Open Lino Dive": "Lino Dive öffnen",
    "Finish": "Fertig",
    "Back_": "Zurück",
    "Something went wrong. Check the details and try again.": "Etwas hat nicht geklappt. Schau in die Details und versuch es nochmal.",
}
