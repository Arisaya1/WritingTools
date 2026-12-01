# Why Writing Tools can fail to "see" text in an Outlook draft

Writing Tools never reads a window's text. On both platforms it **injects a copy
shortcut into whatever app is focused and then reads the clipboard**:

| Platform | Capture | Where |
|---|---|---|
| Windows / Linux | pynput presses Ctrl+C, then polls `pyperclip.paste()` for up to 2 s | `Windows_and_Linux/WritingToolApp.py` `_fire_ctrl_c_and_capture_async` |
| macOS | `CGEvent` posts Cmd+C, then waits for `NSPasteboard.changeCount` to change | `macOS/WritingTools/Services/ClipboardCoordinator.swift` `captureSelection` |

So "it can't see my draft" always means the copy → clipboard round trip broke,
or what came back was empty. The cases below are ranked roughly by how likely a
user is to hit them.

**Evidence levels.** *Reproduced* = covered by
`Windows_and_Linux/tests/test_outlook_capture_edge_cases.py`, which runs the real
capture code against fakes (clipboard semantics mirrored from pyperclip 1.11.0;
Outlook is **modelled** as a Word-engine editor using Word's documented
shortcuts). *Code-verified* = follows directly from the code, not run.
*Unverified* = plausible from platform documentation or general behaviour; needs
a real Outlook to confirm. Nothing here was run on Windows, macOS or Outlook.

## Windows / Linux

| # | Edge case | What the user sees | Evidence |
|---|---|---|---|
| W1 | **Caret in the draft but nothing selected.** The tool only ever reads a selection. | "Please select text to use this option." (`process_option_thread`, ~L707) | Code-verified. Probably the most common report, since users expect it to read the whole draft. |
| W2 | **Hotkey contains Shift or Alt** (e.g. `ctrl+shift+j`). The hotkey's modifiers are still physically down and the app presses Ctrl+C on top of them without releasing them, so Outlook receives Ctrl+Shift+C or Ctrl+Alt+C. In a Word-engine editor those are *Copy Formatting* (nothing copied) and *©* (**replaces the selected text**). The default `ctrl+space` is not affected. | Empty selection error; with Alt, the selected text in the draft is replaced by `©`. | Reproduced (modelled). Shortcut meanings come from Word's docs; unverified in Outlook. Applies to per-button hotkeys too. |
| W3 | **Clipboard can't be cleared.** `clear_clipboard()` swallows the error and the poll accepts *any* non-empty text, so the **previous clipboard content is returned as the selection** and wins the race against the real copy. A rewrite of the wrong text is then pasted over the user's selection. | Wrong text processed, no error. | Reproduced. The code path is certain; whether Outlook/Office holds the clipboard long enough to trigger it (pyperclip retries OpenClipboard for 0.5 s) is unverified. |
| W4 | **Outlook is slow to answer Ctrl+C** (busy, long thread, add-ins). The 2 s deadline passes and the capture reports empty. The copy that lands afterwards is written *after* the user's clipboard was restored, silently replacing it with the selection. | Empty selection error, then a changed clipboard. | Reproduced (the 2.5 s latency is invented to exercise the path). |
| W5 | **Selection has no text form** (inline picture, logo, signature image). `paste()` returns `''`; there is no image path on Windows/Linux. | Same generic "select text" error even though something is selected. | Reproduced. |
| W6 | **Outlook runs elevated, Writing Tools doesn't** (or the reverse). Windows UIPI drops injected keystrokes, and Microsoft documents that the failure is not reported to the caller. pynput ignores `SendInput`'s return value (`pynput/keyboard/_win32.py`, v1.8.2). | Empty selection error, no log entry. | Code-verified for the "ignored" half; UIPI behaviour unverified here. |
| W7 | **Copy blocked by policy** (IRM / "Do Not Forward" quoted text, sensitivity labels, endpoint DLP on clipboard). Ctrl+C does nothing, so the clipboard never changes. | Empty selection error. | Unverified; tenant-dependent. |
| W8 | **`ctrl+space` reaches Outlook too.** The hotkey listener doesn't suppress keys, and in a Word-engine editor Ctrl+Space is *Clear Formatting* (the README already notes this for Word). Capture still works, but the draft's formatting changes. | Formatting of the selection reset. | Code-verified (no suppression); matches the README's Word tip. |
| W9 | *Adjacent, not a read failure:* **capture wipes non-text clipboard data.** The backup is `pyperclip.paste()` (text only) and clear/restore use `pyperclip.copy()`, which empties every format. A copied Excel range or image waiting to be pasted into the draft is lost. | Clipboard silently emptied. | Reproduced. |

## macOS

Read from the code only; the project can't be built in the environment this was
written in.

| # | Edge case | What the user sees | Evidence |
|---|---|---|---|
| M1 | **Empty rich-text result hides the plain text.** `let text = attributed?.string ?? pb.string(forType: .string) ?? ""` (`ClipboardCoordinator.swift:67`): if Outlook's RTF/HTML parses into a *non-nil but empty* `NSAttributedString`, the non-empty plain-text flavour is ignored. Inline images/OLE objects in RTF also surface as `U+FFFC` placeholder characters in the text sent to the model. | Empty-selection result although the clipboard has text. | Code-verified logic; whether Outlook's pasteboard payloads trigger it is unverified. |
| M2 | **Failure is silent.** On the hotkey path `handleCommandExecutionError` only logs `noNewCopiedContent` / `emptySelection` (`AppDelegate.swift:251-269`). On the popup path an empty capture just opens the small 400×100 popup with no explanation (`AppDelegate.swift:229-242`). | Nothing happens, or an empty-looking popup. This matches "it can't see the text". | Code-verified. |
| M3 | **Accessibility trust is only checked in onboarding** (`OnboardingView.swift:10,156`). If it is revoked later, `CGEvent.post` is expected to be dropped without an error, so every capture times out. | Same as M2, in every app. | Unverified. |
| M4 | **Held modifiers are less of a risk than on Windows**: the posted event's flags are set to exactly `.maskCommand`, and the shortcut fires on key-up. An app that reads live modifier state instead of the event's flags could still see them. | Unlikely. | Code-verified; Outlook behaviour unverified. |

W1 (no selection) and W7 (copy blocked by policy) apply on macOS as well. W5 does
not: macOS also captures images, so an image-only selection isn't an empty read
there (but see M1 for images inside rich text). W6 is Windows-only.

## Suggested follow-ups (not in this PR)

- **W2:** before injecting Ctrl+C, wait until the hotkey's Shift/Alt/Win keys are
  physically released (or release them first) so the chord is exactly Ctrl+C.
- **W3/W4:** detect "new content" with `GetClipboardSequenceNumber` rather than
  "non-empty", and refuse to treat text as the selection when the clear step
  failed. Don't restore the backup if a late copy might still land (or extend the
  deadline adaptively).
- **W9:** only restore if the backup was text; better, back up/restore all formats.
- **W1/W5/W6:** replace the generic message with a specific one ("Nothing was
  copied. Select text first; if you did, check Outlook isn't elevated or busy").
- **M1:** use the plain string when the attributed string is empty.
- **M2/M3:** show a notification for `noNewCopiedContent` / `emptySelection`, and
  check `AXIsProcessTrusted()` at capture time.

## Quick manual checks on a real machine

1. Classic Outlook (Word engine) draft, hotkey `ctrl+shift+j`, select a sentence,
   trigger it → W2 predicts an empty read; with `ctrl+alt+j`, the sentence becomes `©`.
2. Start Outlook "Run as administrator" but Writing Tools normally, select text,
   trigger → W6.
3. Select only an inline picture, trigger → W5.
4. Put an image on the clipboard, trigger on a text selection, then paste → W9.
5. New Outlook / Outlook on the web: repeat 1 to see whether Ctrl+Shift+C behaves
   differently outside the Word engine.

## Running the tests

```
cd Windows_and_Linux
pip install pytest
python -m pytest tests            # 3 pass, 5 xfail (known bugs)
python -m pytest tests --runxfail # shows each bug's failing assertion
```
