"""macOS native unified titlebar bridge (zero third-party dependencies).

Fuses the native macOS traffic-light window controls directly into the top
header bar via Qt's ExpandedClientAreaHint + AppKit's unified NSToolbar style,
so the close / minimize / zoom buttons sit concentrically inside our darkroom
header without an extra system title bar above it.

The bridge only runs with Qt's Cocoa platform plugin.
"""

from __future__ import annotations

import ctypes
from ctypes import c_bool, c_char_p, c_double, c_long, c_ulong, c_void_p
import sys
from typing import Any

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication, QWidget

# Matches macOS Unified Toolbar concentric traffic-light vertical rhythm:
# 19px top inset + 14px button diameter + 19px bottom = 52px (center y = 26px).
HEADER_HEIGHT = 52
# Clears the native traffic-light cluster (x = 19..79) with 13px breathing room.
MACOS_TRAFFIC_LIGHT_INSET = 92

_NS_WINDOW_TITLE_HIDDEN = 1
_NS_TITLEBAR_SEPARATOR_STYLE_NONE = 1
_NS_WINDOW_TOOLBAR_STYLE_UNIFIED = 3
_NS_EVENT_TYPE_LEFT_MOUSE_DOWN = 1
_NS_EVENT_MODIFIER_FLAG_CONTROL = 1 << 18
_TOOLBAR_IDENTIFIER = b"IDPhotoStudioUnifiedHeader"

_OBJC_LIB: ctypes.CDLL | None = None


class _NSPoint(ctypes.Structure):
    _fields_ = [("x", c_double), ("y", c_double)]


def is_macos_cocoa() -> bool:
    """Return True only when running on macOS with the real Cocoa QPA plugin."""
    return sys.platform == "darwin" and QGuiApplication.platformName() == "cocoa"


def _objc() -> ctypes.CDLL | None:
    global _OBJC_LIB
    if _OBJC_LIB is not None:
        return _OBJC_LIB
    try:
        lib = ctypes.cdll.LoadLibrary("/usr/lib/libobjc.dylib")
    except OSError:
        return None
    lib.sel_registerName.argtypes = [c_char_p]
    lib.sel_registerName.restype = c_void_p
    lib.objc_getClass.argtypes = [c_char_p]
    lib.objc_getClass.restype = c_void_p
    _OBJC_LIB = lib
    return lib


def _sel(lib: ctypes.CDLL, name: str) -> int:
    return int(lib.sel_registerName(name.encode("ascii")))


def _msg(
    lib: ctypes.CDLL,
    obj: int,
    selector: str,
    restype: Any = c_void_p,
    argtypes: tuple[Any, ...] = (),
    *args: Any,
) -> Any:
    fn = ctypes.CFUNCTYPE(restype, c_void_p, c_void_p, *argtypes)(
        ("objc_msgSend", lib)
    )
    return fn(obj, _sel(lib, selector), *args)


def _responds(lib: ctypes.CDLL, obj: int, selector: str) -> bool:
    return bool(
        _msg(lib, obj, "respondsToSelector:", c_bool, (c_void_p,), _sel(lib, selector))
    )


def _ns_window(window: QWidget) -> tuple[ctypes.CDLL, int] | None:
    if not is_macos_cocoa():
        return None
    lib = _objc()
    if lib is None:
        return None
    ns_view = int(window.winId())
    if not ns_view:
        return None
    ns_win = _msg(lib, ns_view, "window")
    if not ns_win:
        return None
    return lib, int(ns_win)


def prepare_macos_unified_titlebar(
    window: QWidget,
    content: QWidget | None = None,
) -> bool:
    """Configure Qt flags so content fills behind the transparent macOS titlebar."""
    if not is_macos_cocoa():
        return False
    flags = window.windowFlags()
    expanded_hint = getattr(Qt.WindowType, "ExpandedClientAreaHint", None)
    no_bg_hint = getattr(Qt.WindowType, "NoTitleBarBackgroundHint", None)
    if expanded_hint is not None:
        flags |= expanded_hint
    if no_bg_hint is not None:
        flags |= no_bg_hint
    window.setWindowFlags(flags)

    safe_area_attr = getattr(
        Qt.WidgetAttribute,
        "WA_ContentsMarginsRespectsSafeArea",
        None,
    )
    if safe_area_attr is not None:
        window.setAttribute(safe_area_attr, False)
        if content is not None:
            content.setAttribute(safe_area_attr, False)
    return True


def disable_safe_area_margins(widget: QWidget) -> None:
    """Prevent Qt from pushing a widget down under the fused macOS titlebar."""
    if not is_macos_cocoa():
        return
    safe_area_attr = getattr(
        Qt.WidgetAttribute,
        "WA_ContentsMarginsRespectsSafeArea",
        None,
    )
    if safe_area_attr is not None:
        widget.setAttribute(safe_area_attr, False)


def apply_macos_unified_titlebar(window: QWidget) -> bool:
    """Finish AppKit unified titlebar styling once the NSWindow is realized."""
    resolved = _ns_window(window)
    if resolved is None:
        return False
    lib, ns_win = resolved

    ns_string_cls = lib.objc_getClass(b"NSString")
    ns_appearance_cls = lib.objc_getClass(b"NSAppearance")
    ns_toolbar_cls = lib.objc_getClass(b"NSToolbar")
    if not (ns_string_cls and ns_appearance_cls and ns_toolbar_cls):
        return False

    # Force dark window chrome so traffic-light shading & corners fit the darkroom UI.
    if _responds(lib, ns_win, "setAppearance:"):
        dark_name = _msg(
            lib,
            ns_string_cls,
            "stringWithUTF8String:",
            c_void_p,
            (c_char_p,),
            b"NSAppearanceNameDarkAqua",
        )
        dark_appearance = _msg(
            lib,
            ns_appearance_cls,
            "appearanceNamed:",
            c_void_p,
            (c_void_p,),
            dark_name,
        )
        if dark_appearance:
            _msg(lib, ns_win, "setAppearance:", None, (c_void_p,), dark_appearance)

    if _responds(lib, ns_win, "setTitlebarAppearsTransparent:"):
        _msg(lib, ns_win, "setTitlebarAppearsTransparent:", None, (c_bool,), True)

    if _responds(lib, ns_win, "setTitleVisibility:"):
        _msg(
            lib,
            ns_win,
            "setTitleVisibility:",
            None,
            (c_ulong,),
            _NS_WINDOW_TITLE_HIDDEN,
        )

    if _responds(lib, ns_win, "setTitlebarSeparatorStyle:"):
        _msg(
            lib,
            ns_win,
            "setTitlebarSeparatorStyle:",
            None,
            (c_long,),
            _NS_TITLEBAR_SEPARATOR_STYLE_NONE,
        )

    # An empty Unified NSToolbar centers the native traffic lights at y=26px
    # (19px top inset + 14px dot) and keeps them locked across resize/fullscreen.
    if _responds(lib, ns_win, "setToolbar:"):
        existing = _msg(lib, ns_win, "toolbar")
        if not existing:
            ident = _msg(
                lib,
                ns_string_cls,
                "stringWithUTF8String:",
                c_void_p,
                (c_char_p,),
                _TOOLBAR_IDENTIFIER,
            )
            toolbar_alloc = _msg(lib, ns_toolbar_cls, "alloc")
            toolbar = _msg(
                lib,
                toolbar_alloc,
                "initWithIdentifier:",
                c_void_p,
                (c_void_p,),
                ident,
            )
            if toolbar:
                if _responds(lib, toolbar, "setShowsBaselineSeparator:"):
                    _msg(
                        lib,
                        toolbar,
                        "setShowsBaselineSeparator:",
                        None,
                        (c_bool,),
                        False,
                    )
                _msg(lib, ns_win, "setToolbar:", None, (c_void_p,), toolbar)
                _msg(lib, toolbar, "release", None)

    if _responds(lib, ns_win, "setToolbarStyle:"):
        _msg(
            lib,
            ns_win,
            "setToolbarStyle:",
            None,
            (c_ulong,),
            _NS_WINDOW_TOOLBAR_STYLE_UNIFIED,
        )

    return True


def handle_macos_titlebar_mouse_down(event: int, header: QWidget) -> bool:
    """Give AppKit the original press when it lands in the empty Qt header."""
    if not event or not is_macos_cocoa():
        return False
    lib = _objc()
    if lib is None or (
        _msg(lib, event, "type", c_ulong) != _NS_EVENT_TYPE_LEFT_MOUSE_DOWN
    ):
        return False
    if _msg(lib, event, "modifierFlags", c_ulong) & _NS_EVENT_MODIFIER_FLAG_CONTROL:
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

    content_view = _msg(lib, ns_window, "contentView")
    location = _msg(lib, event, "locationInWindow", _NSPoint)
    point = _msg(
        lib,
        content_view,
        "convertPoint:fromView:",
        _NSPoint,
        (_NSPoint, c_void_p),
        location,
        None,
    )
    pos = QPointF(point.x, point.y)
    if (
        window.childAt(pos) is not header
        or header.mapFrom(window, pos).x() < MACOS_TRAFFIC_LIGHT_INSET
    ):
        return False

    if _msg(lib, event, "clickCount", c_long) == 2:
        return perform_macos_titlebar_double_click(window)
    # AppKit takes over tracking asynchronously, including long presses and
    # accessibility drags. Qt must not start a second move for this press.
    _msg(lib, ns_window, "performWindowDragWithEvent:", None, (c_void_p,), event)
    return True


def perform_macos_titlebar_double_click(window: QWidget) -> bool:
    """Mirror macOS's system title-bar double-click preference (Zoom / Minimize / None)."""
    resolved = _ns_window(window)
    if resolved is None:
        return False
    lib, ns_win = resolved

    action = "Maximize"
    ns_defaults_cls = lib.objc_getClass(b"NSUserDefaults")
    ns_string_cls = lib.objc_getClass(b"NSString")
    if ns_defaults_cls and ns_string_cls:
        defaults = _msg(lib, ns_defaults_cls, "standardUserDefaults")
        key = _msg(
            lib,
            ns_string_cls,
            "stringWithUTF8String:",
            c_void_p,
            (c_char_p,),
            b"AppleActionOnDoubleClick",
        )
        raw = _msg(lib, defaults, "stringForKey:", c_void_p, (c_void_p,), key)
        if raw:
            utf8 = _msg(lib, raw, "UTF8String", c_char_p)
            if utf8:
                action = utf8.decode("utf-8", errors="ignore")

    if action == "None":
        return True
    if action == "Minimize":
        if _responds(lib, ns_win, "performMiniaturize:"):
            _msg(lib, ns_win, "performMiniaturize:", None, (c_void_p,), 0)
            return True
        window.showMinimized()
        return True

    if _responds(lib, ns_win, "performZoom:"):
        _msg(lib, ns_win, "performZoom:", None, (c_void_p,), 0)
        return True
    if window.isMaximized():
        window.showNormal()
    else:
        window.showMaximized()
    return True
