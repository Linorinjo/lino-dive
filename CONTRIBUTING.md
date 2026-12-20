# Contributing to Lino Dive

Thanks for helping! A few things that make it easier:

## Reporting a bug

Use **Issues → New issue → Bug report**. The most useful things are:

- what you said or did,
- what happened instead,
- the text from **Copy error for AI** (in the installer or in Lino Dive's *Activity* tab),
- your Windows version.

## Running it from source

You need Windows 10/11, Python 3.13 and Claude Code (signed in with a Pro or Max plan).

```powershell
py -3.13 -m pip install "mcp<2" uiautomation pyautogui pillow pynput sounddevice numpy "onnx-asr[cpu,hub]" PySide6 mss
claude mcp add lino-dive --scope user -- py -3.13 "C:\path\to\lino-dive\pc_control.py"
py -3.13 launcher.py
```

`engine.py` can also run on its own in a terminal (`py -3.13 engine.py`), which shows every log line.

## Code

- Keep it simple and readable – many people reading this are not programmers.
- Texts people see go through `T("...")` in `config.py`. Please add the German translation to `DE` if you can.
- The command language Claude uses (`act`) lives in `pc_control.py`. If you add a command, also describe it in
  the docstring of `act`, because that is what Claude reads.
- Format with `black -l 120 --skip-string-normalization`.

## Ideas that would help a lot

- Testing on different PCs (laptops, other languages, multiple monitors)
- More instant commands (`router` in `engine.py`)
- More languages for the interface
