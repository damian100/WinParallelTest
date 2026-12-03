"""Save tests for the Windows component that provides classic Notepad."""

import os
import subprocess
from contextlib import asynccontextmanager
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from .evidence import Blocked, Evidence
from .ghost import hidden_desktop
from .gui import dismiss_save_as
from .runner import execute_session, unpack_executable
from .workspace import TestSession

if TYPE_CHECKING:
    from .classic_win32 import ClassicDesktop

EDITOR = "classic-notepad"
CASES = ("save", "preserve-lf", "cancel-save-as")
SUITE_VERSION = 1


def snapshot_system_build(archive: Path) -> Path:
    """Stage the installed classic executable and any installed MUI resources."""
    if os.name != "nt":
        raise ValueError("Classic Notepad requires Windows")
    system = Path(os.environ["SystemRoot"]) / "System32"
    app = system / "notepad.exe"
    if not app.is_file():
        raise ValueError("The classic Notepad system component is unavailable")
    members = [app, *sorted(system.glob("*/notepad.exe.mui"))]
    with ZipFile(archive, "x") as package:
        for path in members:
            entry = ZipInfo(path.relative_to(system).as_posix())
            package.writestr(entry, path.read_bytes(), compress_type=ZIP_DEFLATED)
    return app


@asynccontextmanager
async def _desktop(server, app, evidence):
    from .classic_win32 import ClassicDesktop

    async with hidden_desktop(server, app, evidence, desktop_class=ClassicDesktop) as desktop:
        yield desktop


def _prepare(archive: Path, target: Path) -> Path:
    if os.name != "nt":
        raise Blocked("Classic Notepad requires Windows")
    from .classic_win32 import require_classic_menu

    app = unpack_executable(archive, target, "notepad.exe")
    require_classic_menu(app)
    return app


def _matches_document(title: str, document: Path) -> bool:
    # Windows may hide the known .txt extension in the title bar.
    caption = title.removeprefix("*").partition(" - ")[0].strip().casefold()
    return caption in {document.name.casefold(), document.stem.casefold()}


async def exercise(desktop: "ClassicDesktop", app: Path, case: str, token: str, evidence: Evidence,
                   *, trim_before_save: bool = False) -> None:
    document = evidence.directory / f"wp-{token}.txt"
    marker = f"winparallel-{token}"
    if case == "save":
        marker += "  "
    original = b"first\nsecond\n" if case == "preserve-lf" else b""
    expected = marker.encode() + original
    document.write_bytes(original)
    evidence.record("seed_file", file=document.name, initial_hex=original.hex(), expected_hex=expected.hex())
    await desktop.launch(subprocess.list2cmdline([str(app), str(document)]))
    main = await desktop.observe("document_open", lambda w: _matches_document(w.title, document))
    if main is None:
        raise Blocked("No owned classic Notepad document window was identified")
    await desktop.verify_image(main, app)
    await desktop.type_text(main, marker)
    await desktop.observe_modified(main, "document_modified", True)

    if case == "cancel-save-as":
        await desktop.file_command(main, "save as")
        await dismiss_save_as(desktop, main)
        evidence.expect_bytes(document, original)
        await desktop.observe_modified(main, "edit_retained", True)

    if trim_before_save:
        await desktop.trim_save_control(main, len(marker))
    await desktop.file_command(main, "save")
    await desktop.observe_modified(main, "document_marked_saved", False)
    evidence.expect_bytes(document, expected)


async def run_session(archive: Path, session: TestSession, server: str, *, trim_before_save: bool = False) -> dict:
    if trim_before_save and session.case != "save":
        raise ValueError("The trim control requires the save case")
    scenario = partial(exercise, trim_before_save=trim_before_save)
    return await execute_session(archive, session, partial(_desktop, server), _prepare, scenario)
