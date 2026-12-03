import asyncio
import hashlib
import os
import subprocess
import tempfile
import time
from pathlib import Path, PureWindowsPath
from uuid import NAMESPACE_URL, uuid4, uuid5
from zipfile import ZipFile

from .evidence import Blocked, Evidence, Mismatch, error_detail
from .ghost import Desktop, hidden_desktop


CASES = ("save", "convert-lf", "cancel-save-as")
SUITE_VERSION = 1


def new_seed(case: str) -> str:
    experiment = os.environ.get("WP_EXPERIMENT_SEED")
    return uuid5(NAMESPACE_URL, f"winparallel/{experiment}/{case}").hex if experiment else uuid4().hex


def unpack_portable(archive: Path, target: Path) -> Path:
    with ZipFile(archive) as package:
        for member in package.namelist():
            path = PureWindowsPath(member)
            if path.anchor or ".." in path.parts or ":" in member:
                raise Blocked(f"Invalid portable ZIP member: {member!r}")
        package.extractall(target)
    apps = [p for p in target.rglob("notepad++.exe") if p.is_file()]
    if len(apps) != 1:
        raise Blocked("Expected one notepad++.exe in the portable ZIP")
    app = apps[0]
    (app.parent / "doLocalConf.xml").touch()
    return app


def prepare_profile(profile: Path, case: str) -> None:
    profile.mkdir()
    # Notepad++ menuCmdID.h. F6 invokes Save. F9 invokes the case's second command.
    commands = [(41006, 117)]
    if case == "convert-lf":
        commands.append((45002, 120))
    elif case == "cancel-save-as":
        commands.append((41008, 120))
    shortcuts = "".join(
        f'<Shortcut id="{command}" Ctrl="no" Alt="no" Shift="no" Key="{key}"/>'
        for command, key in commands
    )
    (profile / "shortcuts.xml").write_text(
        f"<NotepadPlus><InternalCommands>{shortcuts}</InternalCommands></NotepadPlus>", encoding="utf-8"
    )
    (profile / "config.xml").write_text(
        '<NotepadPlus><GUIConfigs><GUIConfig name="noUpdate">yes</GUIConfig></GUIConfigs></NotepadPlus>',
        encoding="utf-8",
    )


async def exercise(desktop: Desktop, app: Path, case: str, token: str, evidence: Evidence) -> None:
    profile = evidence.directory / "profile"
    document = evidence.directory / f"wp-{token}.txt"
    marker = f"winparallel-{token}"
    if case == "save":
        marker += "  "  # Trailing spaces are part of the expected document.
    original = f"{marker}\r\nsecond\r\n".encode() if case == "convert-lf" else b""
    expected = original.replace(b"\r\n", b"\n") if case == "convert-lf" else marker.encode()
    document.write_bytes(original)
    evidence.record("seed_file", file=document.name, initial_hex=original.hex())
    # Notepad++ parses the quotes after '=' in -settingsDir itself.
    executable = subprocess.list2cmdline([str(app)])
    await desktop.launch(f'{executable} -multiInst -nosession -noPlugin -settingsDir="{profile}" "{document}"')
    main = await desktop.observe("document_open", lambda w: document.name in w["title"] and "Notepad++" in w["title"])

    if case == "convert-lf":
        await desktop.to_window("press", main, key="F9")
    else:
        await desktop.to_window("type", main, text=marker)
    await desktop.observe("document_modified", lambda w: w["hwnd"] == main and w["title"].startswith("*"))

    if case == "cancel-save-as":
        await desktop.to_window("press", main, key="F9")
        dialog = await desktop.observe(
            "save_as_open", lambda w: w["hwnd"] != main
            and w["title"].strip().rstrip(".…").casefold() in {"save as", "다른 이름으로 저장"},
        )
        await desktop.to_window("press", dialog, key="Escape")
        await desktop.observe("save_as_closed", lambda w: w["hwnd"] == dialog, absent=True)
        evidence.expect_bytes(document, original)
        await desktop.observe("edit_retained", lambda w: w["hwnd"] == main and w["title"].startswith("*"))

    await desktop.to_window("press", main, key="F6")
    await desktop.observe(
        "document_marked_saved",
        lambda w: w["hwnd"] == main and document.name in w["title"] and not w["title"].startswith("*"),
    )
    evidence.expect_bytes(document, expected)


async def run_case(archive: Path, server: str, case: str, seed: str, directory: Path,
                   *, configure_profile=prepare_profile) -> dict:
    evidence = Evidence(directory)
    status, detail = "BLOCKED", "The case did not finish"
    try:
        with tempfile.TemporaryDirectory(prefix="wp-app-") as temporary:
            app = unpack_portable(archive, Path(temporary))
            async with hidden_desktop(server, app, evidence) as desktop:
                try:
                    async with asyncio.timeout(90):
                        profile = directory / "profile"
                        configure_profile(profile, case)
                        shortcut_hash = hashlib.sha256((profile / "shortcuts.xml").read_bytes()).hexdigest()
                        evidence.record("profile_prepared", shortcuts_sha256=shortcut_hash)
                        await exercise(desktop, app, case, seed, evidence)
                except Exception as error:
                    status = "FAIL" if isinstance(error, Mismatch) else "BLOCKED"
                    detail = error_detail(error)
                    try:
                        await desktop.capture_failure()
                    except Exception as capture_error:
                        evidence.record("capture_unavailable", reason=error_detail(capture_error))
                else:
                    status, detail = "PASS", "All expected file bytes observed"
    except Exception as error:
        problem = error_detail(error)
        evidence.record("setup_or_teardown_error", reason=problem)
        if status == "FAIL":
            detail += f" | Cleanup: {problem}"
        else:
            detail = f"{detail} | {problem}" if detail != "The case did not finish" else problem
            status = "BLOCKED"
    return {
        "case": case, "seed": seed, "status": status, "detail": detail, "backend": evidence.backend,
        "seconds": round(time.monotonic() - evidence.start, 3),
    }
