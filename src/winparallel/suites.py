import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from functools import partial
from importlib import import_module
from pathlib import Path

from . import classic_notepad, notepad
from .evidence import Blocked
from .ghost import hidden_desktop
from .project import ProjectSuite
from .runner import execute_session
from .workspace import TestSession

type RunSession = Callable[[Path, TestSession, str], Awaitable[dict]]


@dataclass(frozen=True)
class EditorSuite:
    cases: tuple[str, ...]
    version: int
    run_session: RunSession


async def _notepad_session(archive: Path, session: TestSession, server: str) -> dict:
    return await notepad.run_session(archive, session, partial(hidden_desktop, server))

DEFAULT_EDITOR = "notepad++"
SUITES = {
    DEFAULT_EDITOR: EditorSuite(notepad.CASES, notepad.SUITE_VERSION, _notepad_session),
    classic_notepad.EDITOR: EditorSuite(
        classic_notepad.CASES, classic_notepad.SUITE_VERSION, classic_notepad.run_session,
    ),
}


def resolve_suite(editor: str, *, allow_project: bool) -> EditorSuite:
    if editor in SUITES:
        return SUITES[editor]
    prefix, _, module = editor.partition(":")
    if prefix != "python" or re.fullmatch(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*", module, re.ASCII) is None:
        raise ValueError(f"Unknown editor suite {editor!r}")
    if not allow_project:
        raise ValueError(f"Select the trusted project module explicitly with --editor {editor}")
    try:
        specification = getattr(import_module(module), "SUITE", None)
    except ImportError as error:
        raise ValueError(f"Could not import editor suite {module}: {error}") from error
    if not isinstance(specification, ProjectSuite):
        raise ValueError(f"{module} must define SUITE as a winparallel.project.ProjectSuite")
    cases = specification.cases
    if not isinstance(cases, tuple) or not cases or any(
        not isinstance(case, str) or re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", case) is None
        or re.fullmatch(r"con|prn|aux|nul|com[1-9]|lpt[1-9]", case) is not None
        for case in cases
    ) or len(cases) != len(set(cases)):
        raise ValueError("Project case IDs must be unique lowercase names usable as Windows directories")
    if type(specification.version) is not int or specification.version < 1:
        raise ValueError("Project suite version must be a positive integer")
    if not callable(specification.prepare) or not callable(specification.exercise):
        raise ValueError("Project suites require a prepare function and an async exercise function")

    async def exercise(desktop, app, case, seed, evidence):
        await specification.exercise(desktop, app, case, seed, evidence)
        if not evidence.processes or not (evidence.file_checks or evidence.window_checks):
            raise Blocked("The project case must launch its app and check saved file bytes or an owned window")

    async def run(archive, session, server):
        return await execute_session(
            archive, session, partial(hidden_desktop, server), specification.prepare, exercise,
        )

    return EditorSuite(cases, specification.version, run)
