"""
Diagnostics for the Ctrl+C -> clipboard text capture.

Writing Tools reads the user's selection by injecting Ctrl+C and polling the
clipboard. When that fails the user only sees "Please select text to use this
option.", which says nothing about *why*. These helpers record what Windows
can tell us about the round trip, so a log from a failing machine (e.g. classic
Outlook) shows where it broke:

* which window/process had focus when Ctrl+C was injected;
* whether that process is elevated while we are not (UIPI silently drops
  injected keystrokes in that case);
* the clipboard sequence number before/after (did *anything* write to the
  clipboard?);
* which clipboard formats were present at the end (was there text at all,
  or only HTML/RTF/an image?).

Privacy: window titles of mail windows contain subjects, so only the window
*class* and the process *executable name* are recorded. Clipboard contents are
never logged, only format names and text length.

Every function is a no-op that returns None/[] on non-Windows platforms or if
any Win32 call fails; diagnostics must never break the capture itself.
"""
import logging
import os
import sys

IS_WINDOWS = sys.platform == "win32"

# Set by main.setup_logging() once the log file is open.
log_path = None

if IS_WINDOWS:
    import ctypes
    from ctypes import wintypes

    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)

    _user32.GetForegroundWindow.restype = wintypes.HWND
    _user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    _user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    _user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    _user32.GetClipboardSequenceNumber.restype = wintypes.DWORD
    _user32.GetClipboardOwner.restype = wintypes.HWND
    _user32.EnumClipboardFormats.argtypes = [wintypes.UINT]
    _user32.EnumClipboardFormats.restype = wintypes.UINT
    _user32.GetClipboardFormatNameW.argtypes = [wintypes.UINT, wintypes.LPWSTR, ctypes.c_int]
    _user32.OpenClipboard.argtypes = [wintypes.HWND]
    _user32.GetKeyState.argtypes = [ctypes.c_int]
    _user32.GetKeyState.restype = ctypes.c_short
    _user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
    _user32.GetAsyncKeyState.restype = ctypes.c_short

    class _GUITHREADINFO(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("flags", wintypes.DWORD),
            ("hwndActive", wintypes.HWND),
            ("hwndFocus", wintypes.HWND),
            ("hwndCapture", wintypes.HWND),
            ("hwndMenuOwner", wintypes.HWND),
            ("hwndMoveSize", wintypes.HWND),
            ("hwndCaret", wintypes.HWND),
            ("rcCaret", wintypes.RECT),
        ]

    _user32.GetGUIThreadInfo.argtypes = [wintypes.DWORD, ctypes.POINTER(_GUITHREADINFO)]

    _kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _kernel32.OpenProcess.restype = wintypes.HANDLE
    _kernel32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    _advapi32.OpenProcessToken.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    _advapi32.GetTokenInformation.argtypes = [
        wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD)]

    _PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    _TOKEN_QUERY = 0x0008
    _TokenElevation = 20

    # Standard clipboard formats that have no registered name.
    _STANDARD_FORMATS = {
        1: "CF_TEXT", 2: "CF_BITMAP", 3: "CF_METAFILEPICT", 7: "CF_OEMTEXT",
        8: "CF_DIB", 13: "CF_UNICODETEXT", 14: "CF_ENHMETAFILE", 15: "CF_HDROP",
        16: "CF_LOCALE", 17: "CF_DIBV5",
    }

    _VK = {"ctrl": 0x11, "shift": 0x10, "alt": 0x12, "lwin": 0x5B, "rwin": 0x5C,
           "space": 0x20, "c": 0x43}


def _safe(fn):
    """Decorator: diagnostics never raise and are inert off Windows."""
    def wrapper(*args, **kwargs):
        if not IS_WINDOWS:
            return None
        try:
            return fn(*args, **kwargs)
        except Exception as e:  # pragma: no cover - Windows only
            logging.debug(f"capture diagnostics: {fn.__name__} failed: {e}")
            return None
    wrapper.__name__ = fn.__name__
    return wrapper


@_safe
def clipboard_sequence_number():
    """Increments every time any process changes the clipboard."""
    return int(_user32.GetClipboardSequenceNumber())


@_safe
def _process_exe(pid):
    handle = _kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return None
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(len(buf))
        if _kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return os.path.basename(buf.value)
        return None
    finally:
        _kernel32.CloseHandle(handle)


@_safe
def _process_elevated(pid=None):
    """True/False if known, None if it can't be determined (e.g. access denied,
    which by itself often means the target is elevated and we are not)."""
    if pid is None:
        proc = _kernel32.GetCurrentProcess()
        close = False
    else:
        proc = _kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not proc:
            return None
        close = True
    try:
        token = wintypes.HANDLE()
        if not _advapi32.OpenProcessToken(proc, _TOKEN_QUERY, ctypes.byref(token)):
            return None
        try:
            elevated = wintypes.DWORD()
            size = wintypes.DWORD()
            if not _advapi32.GetTokenInformation(
                    token, _TokenElevation, ctypes.byref(elevated),
                    ctypes.sizeof(elevated), ctypes.byref(size)):
                return None
            return bool(elevated.value)
        finally:
            _kernel32.CloseHandle(token)
    finally:
        if close:
            _kernel32.CloseHandle(proc)


@_safe
def _class_name(hwnd):
    if not hwnd:
        return None
    buf = ctypes.create_unicode_buffer(256)
    _user32.GetClassNameW(hwnd, buf, len(buf))
    return buf.value


@_safe
def foreground_info():
    """
    Describe the window that will receive the injected Ctrl+C: the top-level
    window's class, the class of the control with keyboard focus inside it
    (in classic Outlook the compose body is a Word control, class `_WwG`),
    the owning executable and whether it is elevated.
    """
    hwnd = _user32.GetForegroundWindow()
    if not hwnd:
        return {"foreground": None}
    pid = wintypes.DWORD()
    tid = _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    info = {
        "exe": _process_exe(pid.value),
        "pid": pid.value,
        "window_class": _class_name(hwnd),
        "focus_class": None,
        "elevated": _process_elevated(pid.value),
    }
    gti = _GUITHREADINFO()
    gti.cbSize = ctypes.sizeof(gti)
    if _user32.GetGUIThreadInfo(tid, ctypes.byref(gti)):
        info["focus_class"] = _class_name(gti.hwndFocus)
        info["has_caret"] = bool(gti.hwndCaret)
    return info


@_safe
def self_elevated():
    return _process_elevated(None)


@_safe
def keys_down():
    """Physically/logically held keys of interest right now (async state)."""
    return sorted(name for name, vk in _VK.items()
                  if _user32.GetAsyncKeyState(vk) & 0x8000)


@_safe
def clipboard_formats():
    """Names of the formats currently on the clipboard (no contents)."""
    if not _user32.OpenClipboard(None):
        return ["<OpenClipboard failed: clipboard held by another process>"]
    try:
        names = []
        fmt = _user32.EnumClipboardFormats(0)
        while fmt:
            name = _STANDARD_FORMATS.get(fmt)
            if name is None:
                buf = ctypes.create_unicode_buffer(128)
                if _user32.GetClipboardFormatNameW(fmt, buf, len(buf)):
                    name = buf.value
                else:
                    name = f"#{fmt}"
            names.append(name)
            fmt = _user32.EnumClipboardFormats(fmt)
        return names
    finally:
        _user32.CloseClipboard()


@_safe
def clipboard_owner_exe():
    hwnd = _user32.GetClipboardOwner()
    if not hwnd:
        return None
    pid = wintypes.DWORD()
    _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return _process_exe(pid.value)


def log_before_injection():
    """Log the target of the Ctrl+C. Returns the clipboard sequence number."""
    if not IS_WINDOWS:
        return None
    fg = foreground_info()
    seq = clipboard_sequence_number()
    logging.info(
        f"[capture] target={fg} self_elevated={self_elevated()} "
        f"keys_down={keys_down()} clipboard_seq={seq}")
    if fg and fg.get("elevated") is None and self_elevated() is False:
        logging.warning(
            "[capture] could not query the target process; if it runs as "
            "administrator and Writing Tools does not, Windows will silently "
            "drop the injected Ctrl+C (UIPI)")
    return seq


def log_after_capture(seq_before, text_len, elapsed, clear_ok):
    """Log what the clipboard looked like once polling finished."""
    if not IS_WINDOWS:
        logging.info(f"[capture] text_len={text_len} elapsed={elapsed:.2f}s clear_ok={clear_ok}")
        return
    seq_after = clipboard_sequence_number()
    changed = (seq_before is not None and seq_after is not None and seq_after != seq_before)
    logging.info(
        f"[capture] text_len={text_len} elapsed={elapsed:.2f}s clear_ok={clear_ok} "
        f"clipboard_seq {seq_before}->{seq_after} (changed={changed}) "
        f"owner={clipboard_owner_exe()} formats={clipboard_formats()} "
        f"foreground_now={foreground_info()}")


def empty_selection_message():
    """Text of the error shown when nothing came back from Ctrl+C."""
    msg = 'Please select text to use this option.'
    hint = ('\n\nIf text was already selected, Writing Tools could not copy it '
            'from that app (for example the app is busy, runs as administrator, '
            'or blocks copying).')
    if log_path:
        hint += f' Details are in the log file:\n{log_path}'
    return msg + hint
