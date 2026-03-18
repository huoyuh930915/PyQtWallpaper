"""
desktop_win32.py — Windows-specific helpers for embedding a Qt window behind
the desktop icons (WorkerW layer).

Python/ctypes port of:
  Wallpaper/utils.cpp  — Utils::GetWorkerW()
  Wallpaper/wallpaper.cpp — SetParent / SetWindowPos embedding code

How the WorkerW trick works
---------------------------
1. Send the undocumented 0x052c message to the Progman window so Windows
   spawns a WorkerW layer above SHELLDLL_DefView.
2. Enumerate top-level windows to find that WorkerW handle.
3. Call SetParent(our_hwnd, workerW) so our window lives behind the icons.
4. SetWindowPos to keep it there and ensure it never steals focus.
"""

import ctypes
import ctypes.wintypes as wintypes

# ---------------------------------------------------------------------------
# ctypes setup
# ---------------------------------------------------------------------------

user32 = ctypes.windll.user32

SMTO_NORMAL    = 0x0000
HWND_TOP       = 0
SWP_NOSIZE     = 0x0001
SWP_NOMOVE     = 0x0002
SWP_NOACTIVATE = 0x0010
WS_EX_NOACTIVATE = 0x08000000

# Use c_void_p for HWND on 64-bit Windows — wintypes.HWND is c_void_p,
# but without explicit argtypes ctypes falls back to 32-bit int and overflows.
_HWND  = ctypes.c_void_p
_LPCWSTR = wintypes.LPCWSTR

# Declare argtypes / restype for every function that touches HWNDs so that
# 64-bit handle values are marshalled correctly.
user32.FindWindowW.restype  = _HWND
user32.FindWindowW.argtypes = [_LPCWSTR, _LPCWSTR]

user32.FindWindowExW.restype  = _HWND
user32.FindWindowExW.argtypes = [_HWND, _HWND, _LPCWSTR, _LPCWSTR]

user32.SendMessageTimeoutW.restype  = ctypes.c_size_t
user32.SendMessageTimeoutW.argtypes = [
    _HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
    wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_ulong),
]

user32.EnumWindows.restype  = wintypes.BOOL
# argtypes set below after WNDENUMPROC is defined

user32.SetParent.restype  = _HWND
user32.SetParent.argtypes = [_HWND, _HWND]

user32.SetWindowPos.restype  = wintypes.BOOL
user32.SetWindowPos.argtypes = [
    _HWND, _HWND,
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    wintypes.UINT,
]

# RECT structure used by GetWindowRect
class RECT(ctypes.Structure):
    _fields_ = [
        ("left",   ctypes.c_long),
        ("top",    ctypes.c_long),
        ("right",  ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]

user32.GetWindowRect.restype  = wintypes.BOOL
user32.GetWindowRect.argtypes = [_HWND, ctypes.POINTER(RECT)]

user32.MoveWindow.restype  = wintypes.BOOL
user32.MoveWindow.argtypes = [
    _HWND,
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    wintypes.BOOL,
]

SW_HIDE = 0
SW_SHOWNORMAL = 1
SW_SHOW = 5

user32.ShowWindow.restype  = wintypes.BOOL
user32.ShowWindow.argtypes = [_HWND, ctypes.c_int]

# Callback type: BOOL CALLBACK EnumWindowsProc(HWND hwnd, LPARAM lParam)
# Use c_void_p for hwnd so 64-bit handles are never truncated.
WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, _HWND, wintypes.LPARAM)
user32.EnumWindows.argtypes = [WNDENUMPROC, wintypes.LPARAM]

user32.InvalidateRect.restype  = wintypes.BOOL
user32.InvalidateRect.argtypes = [_HWND, ctypes.c_void_p, wintypes.BOOL]

# RDW_INVALIDATE | RDW_ERASE | RDW_ALLCHILDREN | RDW_UPDATENOW
RDW_INVALIDATE   = 0x0001
RDW_ERASE        = 0x0004
RDW_ALLCHILDREN  = 0x0080
RDW_UPDATENOW    = 0x0100

user32.RedrawWindow.restype  = wintypes.BOOL
user32.RedrawWindow.argtypes = [_HWND, ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT]

import logging as _log
_dw_log = _log.getLogger(__name__)

# Module-level handle cache so get_worker_w() only enumerates windows once
# per call to setup_progman_layers().
_worker_w: wintypes.HWND = None
_shell_defview: wintypes.HWND = None


def setup_progman_layers() -> wintypes.HWND:
    """
    Send the undocumented 0x052c message to the Progman window, which makes
    Windows create (or expose) a WorkerW layer above SHELLDLL_DefView.
    Enumerate top-level windows to locate that WorkerW handle.

    Returns the WorkerW HWND (same value as get_worker_w() after this call).
    Mirrors Utils::GetWorkerW() from utils.cpp exactly.
    """
    global _worker_w
    _worker_w = None

    progman = user32.FindWindowW("Progman", None)
    if not progman:
        raise RuntimeError("Could not find Progman window — is this Windows?")

    # Split WorkerW layer with undocumented message (same as C++ original)
    result = ctypes.c_ulong(0)
    user32.SendMessageTimeoutW(
        progman, 0x052C, 0, 0,
        SMTO_NORMAL, 1000,
        ctypes.byref(result),
    )

    # EnumWindows callback — mirrors EnumWindowsProc from utils.cpp
    def _enum_proc(hwnd: wintypes.HWND, _lparam: wintypes.LPARAM) -> wintypes.BOOL:
        global _worker_w, _shell_defview
        defview = user32.FindWindowExW(hwnd, None, "SHELLDLL_DefView", None)
        if defview:
            _shell_defview = defview
            _worker_w = user32.FindWindowExW(None, hwnd, "WorkerW", None)
        return True  # continue enumeration

    user32.EnumWindows(WNDENUMPROC(_enum_proc), 0)

    return _worker_w


def get_worker_w() -> wintypes.HWND:
    """
    Return the cached WorkerW HWND.  Call setup_progman_layers() first.
    """
    global _worker_w
    if _worker_w is None:
        setup_progman_layers()
    return _worker_w

def show_worker_w(show: bool) -> None:
    """
    Show or hide the WorkerW layer itself.  This is not usually necessary, but
    can be used to hide the wallpaper window without leaving a stale frame.
    """
    hwnd = get_worker_w()
    if hwnd:
        user32.ShowWindow(hwnd, SW_SHOW if show else SW_HIDE)

def repaint_shell_defview() -> None:
    """
    Force SHELLDLL_DefView (the desktop-icons host window) to repaint itself
    and all its children.  Call this after hiding the wallpaper window so the
    desktop returns to a clean state instead of leaving a stale frame.
    """
    global _shell_defview
    if _shell_defview is None:
        setup_progman_layers()
    hwnd = _shell_defview
    if not hwnd:
        print("repaint_shell_defview: SHELLDLL_DefView handle not found")
        return
    user32.ShowWindow(hwnd, SW_SHOWNORMAL)
    user32.RedrawWindow(
        hwnd, None, None,
        RDW_INVALIDATE | RDW_ERASE | RDW_ALLCHILDREN | RDW_UPDATENOW,
    )
    print("repaint_shell_defview: RedrawWindow sent to SHELLDLL_DefView (hwnd=%s)" % hwnd)


# SetWindowPos flags / z-order sentinels
HWND_BOTTOM    = 1
SWP_FRAMECHANGED = 0x0020

# GetWindowLongW / SetWindowLongW index constants
GWL_STYLE   = -16
GWL_EXSTYLE = -20

# Common window style bits we need to restore after un-parenting
WS_POPUP       = 0x80000000
WS_VISIBLE     = 0x10000000
WS_EX_TOOLWINDOW = 0x00000080

user32.GetWindowLongW.restype  = ctypes.c_long
user32.GetWindowLongW.argtypes = [_HWND, ctypes.c_int]

user32.SetWindowLongW.restype  = ctypes.c_long
user32.SetWindowLongW.argtypes = [_HWND, ctypes.c_int, ctypes.c_long]


def embed_hwnd(child_hwnd: int, parent_hwnd: int) -> None:
    """
    Re-parent *child_hwnd* under *parent_hwnd* (the WorkerW layer) so it
    appears behind desktop icons without stealing focus.

    Mirrors the SetParent + SetWindowPos block in Wallpaper::Wallpaper().
    """
    user32.SetParent(child_hwnd, parent_hwnd)
    user32.SetWindowPos(
        child_hwnd,
        HWND_TOP,
        0, 0, 0, 0,
        SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE,
    )


def unembed_hwnd(child_hwnd: int) -> None:
    """
    Reverse of embed_hwnd: remove *child_hwnd* from the WorkerW parent,
    restoring it as an independent top-level window.

    Steps:
      1. SetParent(hwnd, NULL)  — detach from WorkerW.
      2. Restore WS_POPUP style so Windows treats it as a proper top-level.
      3. SetWindowPos with SWP_FRAMECHANGED to flush the style change.
    """
    user32.SetParent(child_hwnd, None)
    # After SetParent(NULL) the WS_CHILD bit gets set by the OS on some builds;
    # forcibly re-apply WS_POPUP | WS_VISIBLE so the window behaves as a
    # normal top-level.
    style = user32.GetWindowLongW(child_hwnd, GWL_STYLE)
    style &= ~0x40000000          # clear WS_CHILD
    style |= WS_POPUP | WS_VISIBLE
    user32.SetWindowLongW(child_hwnd, GWL_STYLE, style)
    user32.SetWindowPos(
        child_hwnd,
        HWND_BOTTOM,
        0, 0, 0, 0,
        SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE | SWP_FRAMECHANGED,
    )


def position_child_at_screen(
    child_hwnd: int,
    parent_hwnd: int,
    screen_x: int,
    screen_y: int,
    width: int,
    height: int,
) -> None:
    """
    Move *child_hwnd* (already re-parented under *parent_hwnd*) so that it
    covers the virtual-desktop rectangle (*screen_x*, *screen_y*, *width*,
    *height*).

    After SetParent, child coordinates are relative to the parent's client
    area, not the virtual desktop.  This function queries the parent's
    screen position via GetWindowRect and subtracts it to convert.
    """
    parent_rect = RECT()
    user32.GetWindowRect(parent_hwnd, ctypes.byref(parent_rect))
    rel_x = screen_x - parent_rect.left
    rel_y = screen_y - parent_rect.top
    _dw_log.debug(
        "position_child_at_screen: screen(%d,%d) parent_origin(%d,%d) "
        "-> rel(%d,%d) size(%dx%d)",
        screen_x, screen_y, parent_rect.left, parent_rect.top,
        rel_x, rel_y, width, height,
    )
    user32.MoveWindow(child_hwnd, rel_x, rel_y, width, height, True)


def show_hwnd(hwnd: int, visible: bool) -> None:
    """
    Show or hide a window using Win32 ShowWindow.  Required for child windows
    that have been reparented via SetParent, where Qt's hide()/show() no
    longer travel through Win32's visibility mechanism.
    """
    user32.ShowWindow(hwnd, SW_SHOW if visible else SW_HIDE)
