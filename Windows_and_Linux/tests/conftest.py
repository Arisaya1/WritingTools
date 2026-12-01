"""
Test bootstrap for the Windows/Linux app.

`WritingToolApp` lives in a QApplication subclass that imports PySide6,
pynput, pyperclip and the whole `ui` package at module level. None of that is
needed (or safe: pynput refuses to import without a display) to exercise the
clipboard-capture logic, so we stub every heavy import *before* the module is
loaded. The tests never touch a real clipboard or keyboard.

Run from `Windows_and_Linux/`:

    pip install pytest
    python -m pytest tests
"""
import os
import sys
import types
from unittest.mock import MagicMock

import pytest

APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)


def _install_stubs():
    # Plain MagicMock modules for everything the capture code never calls.
    for name in (
        "darkdetect", "pyperclip", "pynput", "pynput.keyboard",
        "aiprovider", "update_checker",
    ):
        sys.modules[name] = MagicMock()

    # `ui` is imported as a package (`import ui.AboutWindow` ...).
    ui_pkg = types.ModuleType("ui")
    ui_pkg.__path__ = []
    sys.modules["ui"] = ui_pkg
    for sub in ("AboutWindow", "CustomPopupWindow", "OnboardingWindow",
                "ResponseWindow", "SettingsWindow"):
        mod = MagicMock()
        sys.modules[f"ui.{sub}"] = mod
        setattr(ui_pkg, sub, mod)

    # PySide6: WritingToolApp subclasses QApplication and decorates methods
    # with Slot(...), so those two need to behave like a real class / an
    # identity decorator. Everything else can stay a MagicMock.
    qt_core = MagicMock()
    qt_core.Signal = lambda *a, **k: None
    qt_core.Slot = lambda *a, **k: (lambda fn: fn)
    qt_widgets = MagicMock()
    qt_widgets.QApplication = type("QApplication", (), {})
    qt_gui = MagicMock()
    pyside = types.ModuleType("PySide6")
    pyside.QtCore, pyside.QtGui, pyside.QtWidgets = qt_core, qt_gui, qt_widgets
    sys.modules["PySide6"] = pyside
    sys.modules["PySide6.QtCore"] = qt_core
    sys.modules["PySide6.QtGui"] = qt_gui
    sys.modules["PySide6.QtWidgets"] = qt_widgets


_install_stubs()


@pytest.fixture(scope="session")
def app_module():
    import WritingToolApp
    return WritingToolApp
