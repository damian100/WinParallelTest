"""Classic Notepad interactions on a Ghost-owned Windows desktop."""

import asyncio
import ctypes
import re
from ctypes import wintypes
from pathlib import Path

import win32api
import win32con
import win32gui
import win32process

from .evidence import Blocked
from .ghost import Desktop
from .gui import WindowKey
from .win32_window import on_owned_window

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_user32.GetMenuStringW.argtypes = [
    wintypes.HMENU, wintypes.UINT, wintypes.LPWSTR, ctypes.c_int, wintypes.UINT,
]
_user32.GetMenuStringW.restype = ctypes.c_int

_MENU_LABELS = {
    "save": {"save", "저장"},
    "save as": {"save as", "다른 이름으로 저장"},
}


def require_classic_menu(app: Path) -> None:
    try:
        resource = win32api.LoadLibraryEx(str(app), 0, win32con.LOAD_LIBRARY_AS_DATAFILE)
        try:
            menus = win32api.EnumResourceNames(resource, win32con.RT_MENU)
        finally:
            win32api.FreeLibrary(resource)
    except win32api.error as error:
        raise Blocked(f"No classic Notepad menu resource in {app.name}") from error
    if not menus:
        raise Blocked(f"No classic Notepad menu resource in {app.name}")


def _process_image(pid: int) -> Path:
    access = win32con.PROCESS_QUERY_INFORMATION | win32con.PROCESS_VM_READ
    process = win32api.OpenProcess(access, False, pid)
    try:
        return Path(win32process.GetModuleFileNameEx(process, 0))
    finally:
        process.Close()


def _edit_message(hwnd, message, wparam=0, lparam=0):
    editor = win32gui.FindWindowEx(hwnd, 0, "Edit", None)
    if not editor:
        raise Blocked("No Edit control in the owned classic Notepad window")
    _, result = win32gui.SendMessageTimeout(editor, message, wparam, lparam, win32con.SMTO_ABORTIFHUNG, 1000)
    return result


def _replace(hwnd, start, end, text):
    _edit_message(hwnd, win32con.EM_SETSEL, start, end)
    _edit_message(hwnd, win32con.EM_REPLACESEL, 1, text)


def _post_file_command(hwnd, command):
    menu = win32gui.GetMenu(hwnd)
    file_menu = win32gui.GetSubMenu(menu, 0) if menu else 0
    if not file_menu:
        raise Blocked("No classic File menu on the owned Notepad window")
    ids = []
    for position in range(win32gui.GetMenuItemCount(file_menu)):
        text = ctypes.create_unicode_buffer(256)
        _user32.GetMenuStringW(file_menu, position, text, len(text), win32con.MF_BYPOSITION)
        label = text.value.split("\t", 1)[0]
        label = re.sub(r"\s*\(&[A-Za-z]\)", "", label).replace("&", "").strip().rstrip(".…").casefold()
        if label in _MENU_LABELS[command]:
            ids.append(win32gui.GetMenuItemID(file_menu, position))
    if len(ids) != 1 or not 0 < ids[0] <= 0xffff:
        raise Blocked(f"Could not identify a unique classic Notepad {command} command")
    win32gui.PostMessage(hwnd, win32con.WM_COMMAND, ids[0], 0)
    return ids[0]


class ClassicDesktop(Desktop):
    async def verify_image(self, window: WindowKey, app: Path) -> None:
        pid = await self.owned_pid(window)
        image = await asyncio.to_thread(_process_image, pid)
        if image != app:
            raise Blocked(f"Classic Notepad launch used {image} instead of the private executable")
        self.evidence.record("process_image", pid=pid, image=str(image))

    async def type_text(self, window: WindowKey, text: str) -> None:
        await on_owned_window(self, window, _replace, 0, 0, text)
        self.evidence.record("type", hwnd=window, text=text)

    async def trim_save_control(self, window: WindowKey, end: int) -> None:
        await on_owned_window(self, window, _replace, end - 2, end, "")
        self.evidence.record("trim_save_control", hwnd=window)

    async def file_command(self, window: WindowKey, command: str) -> None:
        command_id = await on_owned_window(self, window, _post_file_command, command)
        self.evidence.record("file_command", hwnd=window, command=command, command_id=command_id)

    async def observe_modified(self, window: WindowKey, label: str, expected: bool) -> None:
        deadline = asyncio.get_running_loop().time() + 12
        while True:
            modified = bool(await on_owned_window(self, window, _edit_message, win32con.EM_GETMODIFY))
            if modified == expected:
                self.evidence.record(label, hwnd=window, modified=modified)
                return
            if asyncio.get_running_loop().time() >= deadline:
                self.evidence.record("window_timeout", hwnd=window, waiting_for=label, modified=modified)
                raise Blocked(f"Timed out waiting for {label}")
            await asyncio.sleep(0.1)
