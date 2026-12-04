"""
Test doubles for the clipboard-capture path (`_fire_ctrl_c_and_capture_async`).

What is real and what is modelled
---------------------------------
* REAL: the app code under test (`WritingToolApp.py`), unmodified.
* MIRRORED from pyperclip 1.11.0's Windows backend (read from its source):
  - `copy('')` empties the clipboard (every format), `copy(text)` leaves
    text-only content;
  - `paste()` returns '' when there is no CF_UNICODETEXT (e.g. image-only);
  - both raise when OpenClipboard cannot be obtained (pyperclip retries for
    0.5 s first).
* MODELLED, not Outlook: `WordStyleEditor` implements the three Word
  shortcuts that matter for an injected Ctrl+C. Classic Outlook composes mail
  with Word's editor, but nothing here was run against Outlook itself.
"""
import threading


class FakeClock:
    """Virtual time: `sleep()` returns instantly and fires scheduled events."""

    def __init__(self, start=1000.0):
        self.now = start
        self._pending = []
        self._seq = 0
        self._lock = threading.Lock()

    def time(self):
        return self.now

    def sleep(self, seconds):
        self.advance(seconds)

    def advance(self, seconds):
        self.now += seconds
        with self._lock:
            due = sorted(p for p in self._pending if p[0] <= self.now)
            for p in due:
                self._pending.remove(p)
        for _, _, fn in due:
            fn()

    def call_in(self, delay, fn):
        with self._lock:
            self._pending.append((self.now + delay, self._seq, fn))
            self._seq += 1


class ClipboardLocked(Exception):
    """Stands in for pyperclip.PyperclipWindowsException (OpenClipboard failed)."""


class FakeClipboard:
    """pyperclip-compatible clipboard holding several formats at once."""

    def __init__(self, clock, locked_until=0.0, **formats):
        self.clock = clock
        self.locked_until = locked_until
        self.formats = dict(formats)

    def _open(self):
        if self.clock.now < self.locked_until:
            raise ClipboardLocked("Error calling OpenClipboard")

    # --- the pyperclip API used by WritingToolApp -------------------------
    def paste(self):
        self._open()
        return self.formats.get("text", "")

    def copy(self, text):
        self._open()
        self.formats = {"text": text} if text else {}

    # --- what an application (e.g. the editor) does -----------------------
    def app_set(self, **formats):
        self.formats = dict(formats)


class WordStyleEditor:
    """
    Minimal model of a Word-engine compose editor, reacting only to the
    chords an injected Ctrl+C can turn into (documented Word shortcuts):

        Ctrl+C        copy the selection
        Ctrl+Shift+C  Copy Formatting -> nothing is placed on the clipboard
        Ctrl+Alt+C    insert the copyright sign, replacing the selection
    """

    def __init__(self, clock, clipboard, body, selection,
                 latency=0.05, copy_formats=None):
        self.clock = clock
        self.clipboard = clipboard
        self.body = body
        self.selection = selection
        self.latency = latency
        self.copy_formats = copy_formats if copy_formats is not None else {"text": selection}

    def on_chord(self, modifiers, key):
        if key != "c":
            return
        if modifiers == {"ctrl"}:
            self.clock.call_in(
                self.latency, lambda: self.clipboard.app_set(**self.copy_formats))
        elif modifiers == {"ctrl", "shift"}:
            pass  # Copy Formatting: clipboard untouched
        elif modifiers == {"ctrl", "alt"}:
            self.body = self.body.replace(self.selection, "©", 1)


class FakeKeyboard:
    """
    Stands in for `pynput.keyboard`. `physically_held` is what the user still
    has down when the hotkey callback runs (e.g. {'ctrl', 'shift'} for
    ctrl+shift+j): the app's injected presses/releases are applied on top of it
    exactly as the OS would.
    """

    class _Key:
        class _Mod:
            def __init__(self, value):
                self.value = value

        ctrl = _Mod("ctrl")
        # pynput accepts Key members directly in press()/release().
        shift = "shift"
        alt = "alt"
        cmd = "cmd"

    Key = _Key

    def __init__(self, editor, physically_held=frozenset({"ctrl"})):
        self._editor = editor
        self._held = set(physically_held)
        self.events = []

    def Controller(self):  # noqa: N802 - mirrors pynput's class name
        return self

    def press(self, key):
        self.events.append(("press", key))
        self._held.add(key)
        if key == "c":
            self._editor.on_chord(self._held - {"c"}, "c")

    def release(self, key):
        self.events.append(("release", key))
        self._held.discard(key)
