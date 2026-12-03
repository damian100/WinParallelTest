"""Operations used by the Windows pilot. Window references belong to one GUI session."""

from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from .evidence import Evidence

type WindowKey = str | int


@dataclass(frozen=True)
class Window:
    key: WindowKey
    title: str


class GuiSession(Protocol):
    async def launch(self, command: str) -> None: ...
    async def observe(
        self, label: str, matches: Callable[[Window], bool], *, absent: bool = False,
    ) -> WindowKey | None: ...
    async def type_text(self, window: WindowKey, text: str) -> None: ...
    async def press_key(self, window: WindowKey, key: str) -> None: ...
    async def capture_failure(self) -> None: ...


type BackendFactory = Callable[[Path, Evidence], AbstractAsyncContextManager[GuiSession]]
