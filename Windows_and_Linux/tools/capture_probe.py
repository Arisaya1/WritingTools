"""
Windows-only probe: does an injected Ctrl+C reach the focused app (e.g.
classic Outlook), and what lands on the clipboard?

Run from the Windows_and_Linux folder, with the app's requirements installed:

    python tools\\capture_probe.py            # countdown mode
    python tools\\capture_probe.py --hotkey   # press Ctrl+Space like the real app

Countdown mode: for each copy method you get 5 seconds to click into the
Outlook email and select some text; the probe then injects the copy and
reports what happened. Hotkey mode: select text in Outlook and press
Ctrl+Space (Esc to quit); this reproduces the real app, keys still held and all.

Nothing is sent anywhere. The report shows the text *length* and the
clipboard *format names*, not the text (add --show-text to print the first
60 characters). Your clipboard is overwritten while it runs.

Paste the whole output into the GitHub issue/PR.
"""
import argparse
import ctypes
import ctypes.wintypes
import os
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import capture_diagnostics as diag  # noqa: E402

if not diag.IS_WINDOWS:
    sys.exit("This probe only runs on Windows.")

import pyperclip  # noqa: E402
from pynput import keyboard  # noqa: E402

WM_COPY = 0x0301
_wt = ctypes.wintypes
diag._user32.SendMessageTimeoutW.argtypes = [
    _wt.HWND, _wt.UINT, _wt.WPARAM, _wt.LPARAM, _wt.UINT, _wt.UINT, ctypes.c_void_p]
POLL_S = 6.0
kbd = keyboard.Controller()


def inject_like_app():
    """Exactly what WritingToolApp._fire_ctrl_c_and_capture_async sends."""
    for k in (keyboard.Key.shift, keyboard.Key.alt, keyboard.Key.cmd):
        kbd.release(k)
    kbd.press(keyboard.Key.ctrl.value)
    kbd.press('c')
    kbd.release('c')
    kbd.release(keyboard.Key.ctrl.value)


def inject_slow():
    """Same chord with 30 ms between events, in case Outlook needs time to
    see Ctrl down before 'c' arrives."""
    for k in (keyboard.Key.shift, keyboard.Key.alt, keyboard.Key.cmd):
        kbd.release(k)
        time.sleep(0.03)
    kbd.press(keyboard.Key.ctrl.value)
    time.sleep(0.03)
    kbd.press('c')
    time.sleep(0.03)
    kbd.release('c')
    time.sleep(0.03)
    kbd.release(keyboard.Key.ctrl.value)


def inject_wm_copy():
    """No keystrokes: send WM_COPY to the focused control. Word's editor may
    ignore it; useful to know either way."""
    info = diag._GUITHREADINFO()
    info.cbSize = ctypes.sizeof(info)
    hwnd = diag._user32.GetForegroundWindow()
    tid = diag._user32.GetWindowThreadProcessId(hwnd, None)
    if diag._user32.GetGUIThreadInfo(tid, ctypes.byref(info)) and info.hwndFocus:
        diag._user32.SendMessageTimeoutW(info.hwndFocus, WM_COPY, 0, 0, 0x0002, 2000, None)


METHODS = {"app": inject_like_app, "slow": inject_slow, "wm_copy": inject_wm_copy}


def trial(name, fn, show_text):
    print(f"\n=== method: {name} ===")
    print(f"keys held at trigger: {diag.keys_down()}")
    print(f"target: {diag.foreground_info()}  (probe elevated={diag.self_elevated()})")
    try:
        pyperclip.copy('')
        print("clear: ok")
    except Exception as e:
        print(f"clear: FAILED ({e})")
    seq0 = diag.clipboard_sequence_number()
    t0 = time.time()
    fn()
    print(f"injected in {(time.time() - t0) * 1000:.0f} ms")

    changed_at = text_at = None
    text, errors = '', 0
    while time.time() - t0 < POLL_S:
        if changed_at is None and diag.clipboard_sequence_number() != seq0:
            changed_at = time.time() - t0
        try:
            text = pyperclip.paste() or ''
        except Exception:
            errors += 1
            text = ''
        if text:
            text_at = time.time() - t0
            break
        time.sleep(0.05)

    fmt = lambda v: "never" if v is None else f"{v:.2f}s"  # noqa: E731
    print(f"clipboard changed after: {fmt(changed_at)}   text readable after: {fmt(text_at)}")
    print(f"paste() errors while polling: {errors}")
    print(f"text length: {len(text)}" + (f"  preview: {text[:60]!r}" if show_text else ""))
    print(f"owner: {diag.clipboard_owner_exe()}  formats: {diag.clipboard_formats()}")
    print(f"foreground after: {diag.foreground_info()}")
    if changed_at is None:
        print("VERDICT: nothing was written to the clipboard: the copy never reached the app "
              "or the app ignored it")
    elif text_at is None:
        print("VERDICT: the clipboard changed but has no readable text (check formats)")
    elif text_at > 2.0:
        print("VERDICT: text arrived, but later than the old 2 s deadline")
    else:
        print("VERDICT: OK")


def countdown_mode(methods, show_text):
    for name in methods:
        print(f"\nNext method: {name}. Click into the email and SELECT TEXT now...")
        for i in range(5, 0, -1):
            print(f"  {i}", end="", flush=True)
            time.sleep(1)
        print()
        trial(name, METHODS[name], show_text)


def hotkey_mode(show_text):
    print("Select text in Outlook and press Ctrl+Space. Esc quits.")
    done = threading.Event()

    def on_activate():
        # Run like the app: on a separate thread, immediately, keys still held.
        threading.Thread(target=trial, args=("app (via Ctrl+Space)", inject_like_app, show_text),
                         daemon=True).start()

    hotkeys = keyboard.GlobalHotKeys({'<ctrl>+<space>': on_activate, '<esc>': done.set})
    hotkeys.start()
    done.wait()
    hotkeys.stop()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--hotkey", action="store_true", help="trigger with Ctrl+Space like the app")
    ap.add_argument("--methods", default="app,slow,wm_copy", help="comma list for countdown mode")
    ap.add_argument("--show-text", action="store_true", help="print the first 60 chars captured")
    args = ap.parse_args()
    print(f"Python {sys.version.split()[0]} on {sys.platform}")
    if args.hotkey:
        hotkey_mode(args.show_text)
    else:
        countdown_mode([m.strip() for m in args.methods.split(",") if m.strip()], args.show_text)


if __name__ == "__main__":
    main()
