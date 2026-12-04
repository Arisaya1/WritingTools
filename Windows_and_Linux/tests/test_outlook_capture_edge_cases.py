"""
Edge cases where Writing Tools "can't see" the text in an Outlook draft.

The Windows/Linux build never reads a window's text. It injects Ctrl+C into
whatever app is focused and polls the clipboard (`_fire_ctrl_c_and_capture_async`
in WritingToolApp.py). Anything that stops that round trip looks, to the user,
like "it can't see my draft". These tests drive the *real* capture code against
fakes (see fakes.py) to pin down where that round trip breaks.

How to read the results
-----------------------
* Plain passing tests: either the control case, or "documents current
  behaviour" for a limitation (the test name says which).
* `xfail(strict=True)`: a reproduced bug. The test asserts the behaviour we
  would want; it currently fails for the reason given. When someone fixes the
  bug the strict xfail turns into a failure, which is the cue to delete the
  marker.

Limits: no Windows, no Outlook and no real clipboard were involved. The
editor is a model of Word's documented shortcuts (fakes.WordStyleEditor).
"""
import threading
from types import SimpleNamespace

import pytest

from fakes import FakeClipboard, FakeClock, FakeKeyboard, WordStyleEditor

BODY = "Hi team, plz fix teh typo in this sentance. Thanks"
SELECTION = "plz fix teh typo in this sentance"
ORIGINAL_CLIPBOARD = "text the user copied earlier"


def run_capture(app_module, monkeypatch, *, held=frozenset({"ctrl"}),
                clipboard_formats=None, locked_until=0.0, latency=0.05,
                copy_formats=None, selection=SELECTION):
    """Run one hotkey -> Ctrl+C -> clipboard-poll cycle against the fakes."""
    clock = FakeClock()
    clipboard = FakeClipboard(
        clock, locked_until=clock.now + locked_until,
        **(clipboard_formats if clipboard_formats is not None
           else {"text": ORIGINAL_CLIPBOARD}))
    editor = WordStyleEditor(clock, clipboard, BODY, selection,
                             latency=latency, copy_formats=copy_formats)
    keyboard = FakeKeyboard(editor, physically_held=held)

    monkeypatch.setattr(app_module, "pyperclip", clipboard)
    monkeypatch.setattr(app_module, "pykeyboard", keyboard)
    monkeypatch.setattr(app_module, "time", clock)

    holder = app_module._SelectedTextHolder()
    app = SimpleNamespace(
        _capture_lock=threading.Lock(),
        clear_clipboard=app_module.WritingToolApp.clear_clipboard,
        CAPTURE_DEADLINE_S=app_module.WritingToolApp.CAPTURE_DEADLINE_S,
    )
    app_module.WritingToolApp._fire_ctrl_c_and_capture_async(app, holder)
    assert holder.ready.wait(5), "capture thread never finished"
    return SimpleNamespace(holder=holder, clipboard=clipboard, editor=editor,
                           clock=clock, keyboard=keyboard)


# --------------------------------------------------------------------------
# Control
# --------------------------------------------------------------------------
def test_control_default_hotkey_reads_selection(app_module, monkeypatch):
    """ctrl+space (default): injected chord is a clean Ctrl+C and is read back."""
    r = run_capture(app_module, monkeypatch, held=frozenset({"ctrl"}))

    assert r.holder.text == SELECTION
    assert r.clipboard.formats == {"text": ORIGINAL_CLIPBOARD}  # restored


# --------------------------------------------------------------------------
# 1. Held hotkey modifiers must not corrupt the injected chord (FIXED)
#    The user's Shift/Alt from e.g. ctrl+shift+j are still held when Ctrl+C is
#    injected. Without releasing them Outlook/Word would get Ctrl+Shift+C (Copy
#    Formatting) or Ctrl+Alt+C (inserts ©). The capture now releases them first.
# --------------------------------------------------------------------------
@pytest.mark.parametrize("hotkey,held", [
    pytest.param("ctrl+shift+j", frozenset({"ctrl", "shift"}), id="shift-in-hotkey"),
    pytest.param("ctrl+alt+j", frozenset({"ctrl", "alt"}), id="alt-in-hotkey"),
    pytest.param("ctrl+alt+shift+j", frozenset({"ctrl", "alt", "shift"}), id="both"),
])
def test_hotkey_modifiers_must_not_change_the_copy_chord(
        app_module, monkeypatch, hotkey, held):
    r = run_capture(app_module, monkeypatch, held=held)

    problems = []
    if r.holder.text != SELECTION:
        problems.append(f"selection read as {r.holder.text!r}")
    if r.editor.body != BODY:
        problems.append(f"draft was edited to {r.editor.body!r}")
    assert not problems, f"hotkey {hotkey!r}: " + "; ".join(problems)


# --------------------------------------------------------------------------
# 2. Clipboard can't be cleared -> the *previous* clipboard must not be
#    returned as if it were the selection (FIXED: text equal to the backup is
#    not accepted early when the clear failed)
# --------------------------------------------------------------------------
def test_locked_clipboard_must_not_return_stale_text(app_module, monkeypatch):
    # Clipboard is held by another process for the first 0.3 s (long enough
    # for clear_clipboard to fail, short enough for the later reads to work);
    # the editor's copy lands at 0.5 s.
    r = run_capture(app_module, monkeypatch, locked_until=0.3, latency=0.5)

    assert r.holder.text == SELECTION


def test_locked_clipboard_selection_equal_to_old_clipboard_still_read(
        app_module, monkeypatch):
    """If the selection is identical to what was already on the clipboard, the
    stale-text guard only delays the read until the deadline; it still wins."""
    r = run_capture(app_module, monkeypatch, locked_until=0.3, latency=0.5,
                    selection=ORIGINAL_CLIPBOARD)

    assert r.holder.text == ORIGINAL_CLIPBOARD


# --------------------------------------------------------------------------
# 3. Slow editor: Ctrl+C is honoured, but late
# --------------------------------------------------------------------------
def test_slow_copy_within_deadline_is_read(app_module, monkeypatch):
    """A busy Outlook taking 2.5 s used to read as empty (old 2 s deadline)."""
    r = run_capture(app_module, monkeypatch, latency=2.5)

    assert r.holder.text == SELECTION


def test_documents_copy_slower_than_deadline_reads_as_empty(app_module, monkeypatch):
    """Documents current behaviour: past the deadline means 'no selection'."""
    r = run_capture(app_module, monkeypatch,
                    latency=app_module.WritingToolApp.CAPTURE_DEADLINE_S + 0.5)

    assert r.holder.text == ""


@pytest.mark.xfail(
    strict=True, raises=AssertionError,
    reason="the copy that lands after the deadline is written to the "
           "clipboard *after* the user's clipboard was restored, silently "
           "replacing it with the selected text")
def test_late_copy_must_not_clobber_restored_clipboard(app_module, monkeypatch):
    r = run_capture(app_module, monkeypatch,
                    latency=app_module.WritingToolApp.CAPTURE_DEADLINE_S + 0.5)
    r.clock.advance(1.0)  # let the slow editor finish its copy

    assert r.clipboard.formats == {"text": ORIGINAL_CLIPBOARD}


# --------------------------------------------------------------------------
# 4. Selection has no text representation (inline picture, logo, etc.)
# --------------------------------------------------------------------------
def test_documents_image_only_selection_shows_generic_error(app_module, monkeypatch):
    """
    Documents current behaviour: an image-only selection yields '' and the user
    just sees "Please select text to use this option." even though something
    *was* selected.
    """
    r = run_capture(app_module, monkeypatch,
                    copy_formats={"image": b"\x89PNG..."}, selection="[logo]")
    assert r.holder.text == ""

    emitted = []
    app = SimpleNamespace(
        current_text_holder=r.holder,
        show_message_signal=SimpleNamespace(emit=lambda *a: emitted.append(a)),
        options={"Proofread": {"open_in_window": False}},
        CAPTURE_WAIT_S=app_module.WritingToolApp.CAPTURE_WAIT_S,
    )
    app_module.WritingToolApp.process_option_thread(app, "Proofread")

    assert len(emitted) == 1
    title, message = emitted[0]
    assert title == "Error"
    assert message.startswith("Please select text to use this option.")
    assert "could not copy it" in message


# --------------------------------------------------------------------------
# 5. Adjacent (not a read failure): capture destroys non-text clipboard data
# --------------------------------------------------------------------------
@pytest.mark.xfail(
    strict=True, raises=AssertionError,
    reason="backup is taken with pyperclip.paste() (text only, '' for an "
           "image) and clear/restore go through pyperclip.copy(), which "
           "empties every format")
def test_capture_must_preserve_non_text_clipboard(app_module, monkeypatch):
    # e.g. a chart copied from Excel, about to be pasted into the draft
    r = run_capture(app_module, monkeypatch,
                    clipboard_formats={"image": b"\x89PNG chart"})

    assert r.clipboard.formats == {"image": b"\x89PNG chart"}
