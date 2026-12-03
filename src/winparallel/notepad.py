import hashlib
import os
import subprocess
from functools import partial
from pathlib import Path
from uuid import NAMESPACE_URL, uuid4, uuid5

from .evidence import Blocked, Evidence
from .gui import BackendFactory, GuiSession, WindowKey, dismiss_save_as
from .runner import CASE_TIMEOUT_SECONDS, execute_session, unpack_executable
from .workspace import TestSession

CASES = ("save", "convert-lf", "cancel-save-as")
SUITE_VERSION = 1
# Notepad++ menuCmdID.h.
SAVE_COMMAND = 41006
SAVE_AS_COMMAND = 41008
TRIM_COMMAND = 42024
COLUMN_EDITOR_COMMAND = 42034
CONVERT_LF_COMMAND = 45002


def new_seed(case: str) -> str:
    experiment = os.environ.get("WP_EXPERIMENT_SEED")
    return uuid5(NAMESPACE_URL, f"winparallel/{experiment}/{case}").hex if experiment else uuid4().hex


def unpack_portable(archive: Path, target: Path) -> Path:
    app = unpack_executable(archive, target, "notepad++.exe")
    (app.parent / "doLocalConf.xml").touch()
    return app


def prepare_profile(profile: Path, case: str, *, trim_before_save: bool = False) -> None:
    profile.mkdir()
    # Notepad++ menuCmdID.h. F6 saves. F9 invokes a case-specific command.
    commands = [(SAVE_COMMAND, 117)]
    if case == "convert-lf":
        commands.append((CONVERT_LF_COMMAND, 120))
    elif case == "cancel-save-as":
        commands.append((SAVE_AS_COMMAND, 120))
    elif trim_before_save:
        commands.append((TRIM_COMMAND, 120))
    if case != "convert-lf":
        commands.append((COLUMN_EDITOR_COMMAND, 121))  # F10 opens Column Editor.
    shortcuts = "".join(
        f'<Shortcut id="{command}" Ctrl="no" Alt="no" Shift="no" Key="{key}"/>'
        for command, key in commands
    )
    (profile / "shortcuts.xml").write_text(
        f"<NotepadPlus><InternalCommands>{shortcuts}</InternalCommands></NotepadPlus>", encoding="utf-8"
    )
    config = '<NotepadPlus><GUIConfigs><GUIConfig name="noUpdate">yes</GUIConfig></GUIConfigs>'
    if case != "convert-lf":
        config += '<ColumnEditor choice="text"/>'
    (profile / "config.xml").write_text(config + "</NotepadPlus>", encoding="utf-8")


async def _document_command(desktop: GuiSession, window: WindowKey, command_id: int, shortcut: str) -> None:
    if invoke_menu := getattr(desktop, "invoke_menu", None):
        await invoke_menu(window, command_id, shortcut)
    else:
        await desktop.press_key(window, shortcut)


async def exercise(desktop: GuiSession, app: Path, case: str, token: str, evidence: Evidence,
                   *, before_save_key: str | None = None) -> None:
    profile = evidence.directory / "profile"
    document = evidence.directory / f"wp-{token}.txt"
    marker = f"winparallel-{token}"
    if case == "save":
        marker += "  "  # Trailing spaces are part of the expected document.
    original = f"{marker}\r\nsecond\r\n".encode() if case == "convert-lf" else b""
    expected = original.replace(b"\r\n", b"\n") if case == "convert-lf" else marker.encode()
    document.write_bytes(original)
    evidence.record("seed_file", file=document.name, initial_hex=original.hex(), expected_hex=expected.hex())
    # Notepad++ parses the quotes after '=' in -settingsDir itself.
    executable = subprocess.list2cmdline([str(app)])
    await desktop.launch(f'{executable} -multiInst -nosession -noPlugin -settingsDir="{profile}" "{document}"')
    main = await desktop.observe("document_open", lambda w: document.name in w.title and "Notepad++" in w.title)
    if main is None:
        raise Blocked("No owned document window was identified")

    if case == "convert-lf":
        await _document_command(desktop, main, CONVERT_LF_COMMAND, "F9")
    else:
        # Ghost sends UTF-16 WM_SETTEXT. Use the dialog's standard Edit control
        # because Scintilla in the document window reads it as a byte string.
        await _document_command(desktop, main, COLUMN_EDITOR_COMMAND, "F10")
        editor = await desktop.observe(
            "column_editor_open",
            lambda w: w.key != main and w.title.strip().casefold() in {
                "column / multi-selection editor", "column editor", "열 편집기",
            },
        )
        if editor is None:
            raise Blocked("No owned Column Editor dialog was identified")
        await desktop.type_text(editor, marker)
        await desktop.press_key(editor, "Enter")
        await desktop.observe("column_editor_closed", lambda w: w.key == editor, absent=True)
    await desktop.observe("document_modified", lambda w: w.key == main and w.title.startswith("*"))

    if case == "cancel-save-as":
        await _document_command(desktop, main, SAVE_AS_COMMAND, "F9")
        await dismiss_save_as(desktop, main)
        evidence.expect_bytes(document, original)
        await desktop.observe("edit_retained", lambda w: w.key == main and w.title.startswith("*"))

    if before_save_key is not None:
        # The control compares different bindings for this same shortcut.
        await desktop.press_key(main, before_save_key)
    await _document_command(desktop, main, SAVE_COMMAND, "F6")
    await desktop.observe(
        "document_marked_saved",
        lambda w: w.key == main and document.name in w.title and not w.title.startswith("*"),
    )
    evidence.expect_bytes(document, expected)


async def run_case(archive: Path, server: str, case: str, seed: str, directory: Path,
                   *, configure_profile=prepare_profile, before_save_key: str | None = None) -> dict:
    """Direct Ghost baseline, also used by the native save control."""
    from .ghost import hidden_desktop

    session = TestSession.standalone(case, seed, directory)
    return await run_session(
        archive, session, partial(hidden_desktop, server),
        configure_profile=configure_profile, before_save_key=before_save_key,
    )


async def run_session(archive: Path, session: TestSession, backend: BackendFactory,
                      *, configure_profile=prepare_profile, before_save_key: str | None = None) -> dict:
    async def scenario(desktop, app, case, seed, evidence):
        profile = evidence.directory / "profile"
        configure_profile(profile, case)
        shortcut_hash = hashlib.sha256((profile / "shortcuts.xml").read_bytes()).hexdigest()
        evidence.record("profile_prepared", shortcuts_sha256=shortcut_hash)
        await exercise(desktop, app, case, seed, evidence, before_save_key=before_save_key)

    return await execute_session(
        archive, session, backend, unpack_portable, scenario, timeout=CASE_TIMEOUT_SECONDS,
    )
