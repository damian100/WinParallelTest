"""Operations used by the Windows pilot. Window references belong to one GUI session."""

from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from .evidence import Blocked, Evidence

type WindowKey = str | int


@dataclass(frozen=True)
class Window:
    key: WindowKey
    title: str


class WindowTimeout(Blocked):
    """A healthy GUI query did not observe the requested window condition in time."""


class GuiSession(Protocol):
    async def launch(self, command: str) -> None: ...
    async def observe(
        self, label: str, matches: Callable[[Window], bool], *, absent: bool = False,
    ) -> WindowKey | None: ...
    async def expect_window(
        self, label: str, matches: Callable[[Window], bool], *, absent: bool = False,
    ) -> WindowKey | None: ...
    async def type_text(self, window: WindowKey, text: str) -> None: ...
    async def press_key(self, window: WindowKey, key: str) -> None: ...
    async def capture_failure(self) -> None: ...


type BackendFactory = Callable[[Path, Evidence], AbstractAsyncContextManager[GuiSession]]


async def dismiss_save_as(desktop: GuiSession, main: WindowKey) -> None:
    dialog = await desktop.observe(
        "save_as_open", lambda w: w.key != main
        and w.title.strip().rstrip(".…").casefold() in {"save as", "다른 이름으로 저장"},
    )
    if dialog is None:
        raise Blocked("No owned Save As dialog was identified")
    await desktop.press_key(dialog, "Escape")
    await desktop.observe("save_as_closed", lambda w: w.key == dialog, absent=True)
