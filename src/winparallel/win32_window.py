"""Send native messages within a verified Ghost desktop."""

import asyncio
import ctypes
import re
from ctypes import wintypes

import win32api
import win32con
import win32gui
import win32process

from .evidence import Blocked

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_user32.GetThreadDesktop.argtypes = [wintypes.DWORD]
_user32.GetThreadDesktop.restype = wintypes.HANDLE
_user32.OpenDesktopW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
_user32.OpenDesktopW.restype = wintypes.HANDLE
_user32.SetThreadDesktop.argtypes = [wintypes.HANDLE]
_user32.SetThreadDesktop.restype = wintypes.BOOL
_user32.CloseDesktop.argtypes = [wintypes.HANDLE]
_user32.CloseDesktop.restype = wintypes.BOOL


def _on_owned_desktop(name, pid, hwnd, action, *args):
    original = _user32.GetThreadDesktop(win32api.GetCurrentThreadId())
    if not original:
        raise ctypes.WinError(ctypes.get_last_error())
    access = win32con.DESKTOP_READOBJECTS | win32con.DESKTOP_WRITEOBJECTS
    private = _user32.OpenDesktopW(name, 0, False, access)
    if not private:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        if not _user32.SetThreadDesktop(private):
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            if win32process.GetWindowThreadProcessId(hwnd)[1] != pid:
                raise Blocked(f"Window {hwnd} is no longer owned by PID {pid}")
            return action(hwnd, *args)
        finally:
            if not _user32.SetThreadDesktop(original):
                raise ctypes.WinError(ctypes.get_last_error())
    finally:
        _user32.CloseDesktop(private)


async def on_owned_window(desktop, window, action, *args):
    name = desktop.native_name
    suffix = re.escape(desktop.id[:24])
    if name is None or re.fullmatch(rf"ghost-\d+-\d+-{suffix}", name) is None:
        raise Blocked("Ghost did not identify the private Win32 desktop")
    pid = await desktop.owned_pid(window)
    operation = asyncio.create_task(asyncio.to_thread(_on_owned_desktop, name, pid, window, action, *args))
    try:
        return await asyncio.shield(operation)
    except asyncio.CancelledError:
        # Finish the bounded native call before Ghost closes the desktop.
        await asyncio.gather(operation, return_exceptions=True)
        raise


def post_menu_command(hwnd: int, command_id: int) -> None:
    menu = win32gui.GetMenu(hwnd)
    if not menu:
        raise Blocked("No menu on the owned window")
    state = win32gui.GetMenuState(menu, command_id, win32con.MF_BYCOMMAND)
    if state in (-1, 0xffffffff) or state & (win32con.MF_DISABLED | win32con.MF_GRAYED):
        raise Blocked(f"Menu command {command_id} is unavailable on the owned window")
    win32gui.PostMessage(hwnd, win32con.WM_COMMAND, command_id, 0)
