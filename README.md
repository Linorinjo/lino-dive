<p align="center">
  <img src="assets/icon.png" width="96" alt="Lino Dive icon">
</p>

<h1 align="center">Lino Dive</h1>

<p align="center">
  Hold a key, say what you want, and Claude does it on your Windows PC.<br>
  Open apps, click, type, search the web, fill in forms, make images.
</p>

<p align="center">
  <img src="assets/demo.gif" width="800" alt="Demo: saying 'turn it up', 'open Chrome and search YouTube for lofi music' and 'play the first video'">
</p>

Lino Dive is a free, open-source voice control for Windows – an open alternative to ChatGPT Skydive
for Windows, which also works for personal plans in the EU (Skydive is Mac-only for now and not available on
personal plans in the EEA, UK and Switzerland). It uses **your own Claude plan** through
[Claude Code](https://code.claude.com/docs), the official command-line app from Anthropic. No API key, no extra costs.

Why I built it: every similar tool I tried wanted an API key and charged per request on top of the plan I already pay
for. Lino Dive runs on the Claude Pro or Max subscription you already have.

Instead of sending screenshots back and forth, it reads the buttons and fields of the window in front through the
Windows accessibility interface and gives Claude a numbered list. Claude answers with "click 3", and that is done
in milliseconds. Simple commands like *"turn it up"* or *"open Spotify"* don't even need Claude.

> **Status:** early version (0.1). It works well on my PC, but it has not been tested on many others yet.
> If something breaks, please [open an issue](../../issues) – see [Problems?](#problems) below.

<p align="center">
  <img src="assets/screenshots/overlay.png" width="560" alt="The glass overlay: listening, working, done, instant, cancelled">
</p>

## What you need

- Windows 10 or 11
- A **Claude Pro or Max** plan (Claude Code doesn't work with the free plan)
- A microphone
- About 2 GB of free space (most of it is the speech recognition model)

Everything else (Python, Claude Code, the speech model) is installed for you.

## Install

1. Download **`Lino-Dive.zip`** from the [latest release](../../releases/latest).
2. Right-click the file → **Extract All…** → **Extract**.
3. Open the extracted folder and double-click **`Install Lino Dive.bat`**.
   If Windows says *"Windows protected your PC"*, click **More info** → **Run anyway**
   (the file is not signed, that's all).

The setup window does the rest and asks you to sign in to Claude once in your browser.
At the end there's a **Lino Dive** shortcut on your desktop.

<p align="center">
  <img src="assets/screenshots/installer.png" width="420" alt="Installer">
</p>

## How to use it

| | |
|---|---|
| **Hold F9** and speak | a command – Lino Dive acts as soon as you pause |
| **Hold F8** and speak | dictation – what you say is typed where your cursor is |
| **F10** | cancel what Claude is doing |

Things you can say:

- *"Open Chrome and search YouTube for lofi music"*
- *"Turn it up"*, *"next song"*, *"scroll down"*, *"close the window"* (instant, without Claude)
- *"What is 12 times 7"*
- *"Which picture in my downloads is the sharpest?"*
- *"Make an Instagram post with my logo from Downloads and the text Grand Opening"*

While Claude is working you can keep talking: what you say is passed on as a hint
(*"no, the second one"*). Start with *"after that …"* to queue a new command, or say *"stop"*.

English and German work out of the box (the speech model understands 25 European languages,
the instant commands know English and German).

## Settings

Open Lino Dive from the desktop shortcut. You can change the keys (including mouse side buttons),
the microphone, the language, sounds, which Claude model handles short commands and big tasks, and more.
Closing the window keeps Lino Dive running in the tray next to the clock.

<p align="center">
  <img src="assets/screenshots/launcher.png" width="300" alt="Launcher">
  &nbsp;
  <img src="assets/screenshots/settings.png" width="300" alt="Settings">
</p>

## Problems?

Every error message in Lino Dive has a **Copy error for AI** button. It copies a ready-made text with your
Windows version and the error. Paste it into ChatGPT, Claude or Gemini – they usually know the fix.

If you'd rather ask an AI yourself, copy this and add your error:

```text
I'm installing Lino Dive (https://github.com/Linorinjo/lino-dive), a Windows voice control app
built on Python, PySide6 and Claude Code. Something went wrong. I'm not a programmer, please
explain step by step what's wrong and how I fix it.

My error:
<paste the error text or describe what happened>
```

Still stuck? [Open an issue](../../issues/new/choose) and paste the same text.

Common things:

- **Nothing happens when I hold F9 / "No sound from the microphone"** – Windows may block the microphone for desktop
  apps: *Settings → Privacy & security → Microphone → Let desktop apps access your microphone*.
  Or pick the right microphone in Lino Dive's settings.
- **"You are not signed in to Claude"** – click *Sign in* in Lino Dive, or run `claude auth login` in a terminal.
- **Claude says it hit a limit** – that's your Claude plan's usage limit, Lino Dive can't change it.

## How it works

```
 your voice ──► speech recognition (on your PC, Parakeet)
                    │
                    ├─► instant commands (volume, scroll, open, close, …) ──► done
                    │
                    └─► Claude Code session (Haiku for short commands, Sonnet for big tasks)
                            │  gets: your words + the numbered list of buttons in the front window
                            ▼
                        lino-dive MCP server (pc_control.py)
                            reads windows through UI Automation, clicks, types, presses keys,
                            takes a screenshot only when the list is not enough
```

| File | What it does |
|---|---|
| `engine.py` | hotkeys, live speech recognition, instant commands, the Claude Code sessions |
| `pc_control.py` | the MCP server Claude uses to see and control the PC |
| `overlay.py`, `glass.py` | the liquid-glass bar at the top of the screen |
| `launcher.py` | the Lino Dive window: start/stop, settings, activity |
| `installer.py`, `setup.ps1`, `Install Lino Dive.bat` | the setup |
| `uninstall.py` | removes everything again |
| `config.py` | settings and the English/German texts |

Lino Dive also learns: after long tasks Claude writes down what worked (`lessons.txt`) and gets those
notes the next time the same app is open.

## Privacy and safety

- Speech recognition runs **locally** on your PC. Only the recognized text, the list of controls in the front
  window and (when needed) a screenshot go to Claude – through your own Claude Code, like any other Claude Code use.
- Lino Dive listens only while you **hold** the key. It is not always listening.
- The overlay is hidden from screenshots, so Claude never sees it.
- Claude is told to never type passwords, buy anything, or delete/send things without asking.
  Lino Dive never types into terminal windows, never opens scripts or installers, and only opens files from your
  personal folders (Desktop, Downloads, Pictures, Documents, Music, Videos).
- **Emergency stop:** press F10, or move the mouse into the top-left corner of the screen.

Still: an AI is controlling your mouse and keyboard. Watch what it does, especially in the beginning.

## Uninstall

*Windows Settings → Apps → Installed apps → Lino Dive → Uninstall*, or in Lino Dive: *Settings → Uninstall…*

## Contributing

Ideas, bug reports and pull requests are welcome. See [CONTRIBUTING.md](CONTRIBUTING.md).

## License

[MIT](LICENSE) © Linorinjo

Lino Dive is an independent project. It is not made by, affiliated with, or endorsed by Anthropic.
"Claude" and "Claude Code" are trademarks of Anthropic.
