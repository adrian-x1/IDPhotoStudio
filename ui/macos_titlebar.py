"""AppKit styling and mouse input for the unified Qt titlebar on macOS."""

from __future__ import annotations

import ctypes
from ctypes import c_bool, c_char_p, c_double, c_long, c_ulong, c_void_p
from functools import cache
import sys
from typing import Any

from PySide6.QtCore import QPointF, Qt
from PySide6.QtWidgets import QApplication, QWidget

MACOS_HEADER_HEIGHT = 52
MACOS_TRAFFIC_LIGHT_INSET = 92

_NS_WINDOW_TITLE_HIDDEN = 1
_NS_TITLEBAR_SEPARATOR_NONE = 1
_NS_TOOLBAR_STYLE_UNIFIED = 3
_NS_LEFT_MOUSE_DOWN = 1
_NS_CONTROL_MODIFIER = 1 << 18


class _NSPoint(ctypes.Structure):
    _fields_ = [("x", c_double), ("y", c_double)]


@cache
def _objc() -> ctypes.CDLL:
    lib = ctypes.CDLL("/usr/lib/libobjc.dylib")
    lib.sel_registerName.argtypes = [c_char_p]
    lib.sel_registerName.restype = c_void_p
    lib.objc_getClass.argtypes = [c_char_p]
    lib.objc_getClass.restype = c_void_p
    return lib


def _msg(
    lib: ctypes.CDLL,
    receiver: int,
    selector: str,
    restype: Any = c_void_p,
    argtypes: tuple[Any, ...] = (),
    *args: Any,
) -> Any:
    send = ctypes.CFUNCTYPE(restype, c_void_p, c_void_p, *argtypes)(
        ("objc_msgSend", lib)
    )
    return send(receiver, lib.sel_registerName(selector.encode("ascii")), *args)


def _string(lib: ctypes.CDLL, value: bytes) -> int:
    return _msg(
        lib, lib.objc_getClass(b"NSString"), "stringWithUTF8String:",
        c_void_p, (c_char_p,), value,
    )


def prepare_unified_titlebar(window: QWidget) -> bool:
    """Extend the Qt client area into the titlebar before creating the window."""
    if sys.platform != "darwin" or QApplication.platformName() != "cocoa":
        return False
    window.setWindowFlags(
        window.windowFlags()
        | Qt.WindowType.ExpandedClientAreaHint
        | Qt.WindowType.NoTitleBarBackgroundHint
    )
    window.setAttribute(Qt.WidgetAttribute.WA_ContentsMarginsRespectsSafeArea, False)
    return True


def style_unified_titlebar(window: QWidget) -> bool:
    """Keep the real window controls and align them with the dark Qt toolbar."""
    lib = _objc()
    ns_window = _msg(lib, int(window.winId()), "window")
    if not ns_window:
        return False

    dark_aqua = _msg(
        lib, lib.objc_getClass(b"NSAppearance"), "appearanceNamed:",
        c_void_p, (c_void_p,), _string(lib, b"NSAppearanceNameDarkAqua"),
    )
    _msg(lib, ns_window, "setAppearance:", None, (c_void_p,), dark_aqua)
    _msg(lib, ns_window, "setTitlebarAppearsTransparent:", None, (c_bool,), True)
    _msg(lib, ns_window, "setTitleVisibility:", None, (c_long,), _NS_WINDOW_TITLE_HIDDEN)
    _msg(
        lib, ns_window, "setTitlebarSeparatorStyle:",
        None, (c_long,), _NS_TITLEBAR_SEPARATOR_NONE,
    )

    # An empty AppKit toolbar sets the traffic lights' centerline to 26 pt.
    toolbar = _msg(lib, lib.objc_getClass(b"NSToolbar"), "alloc")
    toolbar = _msg(
        lib, toolbar, "initWithIdentifier:",
        c_void_p, (c_void_p,), _string(lib, b"IDPhotoStudioUnifiedHeader"),
    )
    _msg(lib, ns_window, "setToolbar:", None, (c_void_p,), toolbar)
    _msg(lib, toolbar, "release", None)
    _msg(lib, ns_window, "setToolbarStyle:", None, (c_long,), _NS_TOOLBAR_STYLE_UNIFIED)
    return True


def handle_titlebar_press(event: int, header: QWidget) -> bool:
    """Hand presses on the empty toolbar directly to the window server."""
    if not event:
        return False
    lib = _objc()
    if _msg(lib, event, "type", c_ulong) != _NS_LEFT_MOUSE_DOWN:
        return False
    if _msg(lib, event, "modifierFlags", c_ulong) & _NS_CONTROL_MODIFIER:
        return False

    window = header.window()
    if (
        window.isFullScreen()
        or QApplication.activeModalWidget() is not None
        or QApplication.activePopupWidget() is not None
    ):
        return False
    ns_window = _msg(lib, event, "window")
    if not ns_window:
        return False

    location = _msg(lib, event, "locationInWindow", _NSPoint)
    point = _msg(
        lib, _msg(lib, ns_window, "contentView"), "convertPoint:fromView:",
        _NSPoint, (_NSPoint, c_void_p), location, None,
    )
    pos = QPointF(point.x, point.y)
    if (
        window.childAt(pos) is not header
        or header.mapFrom(window, pos).x() < MACOS_TRAFFIC_LIGHT_INSET
    ):
        return False

    if _msg(lib, event, "clickCount", c_long) == 2:
        _double_click(lib, ns_window)
    else:
        # AppKit takes ownership of the gesture and returns immediately.
        _msg(lib, ns_window, "performWindowDragWithEvent:", None, (c_void_p,), event)
    return True


def _double_click(lib: ctypes.CDLL, ns_window: int) -> None:
    defaults = _msg(lib, lib.objc_getClass(b"NSUserDefaults"), "standardUserDefaults")
    value = _msg(
        lib, defaults, "stringForKey:",
        c_void_p, (c_void_p,), _string(lib, b"AppleActionOnDoubleClick"),
    )
    action = _msg(lib, value, "UTF8String", c_char_p) if value else b"Maximize"
    if action == b"Minimize":
        _msg(lib, ns_window, "performMiniaturize:", None, (c_void_p,), None)
    elif action in (b"Maximize", b"Fill"):
        _msg(lib, ns_window, "performZoom:", None, (c_void_p,), None)
