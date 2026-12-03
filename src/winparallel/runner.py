"""Execute a GUI case in a private copy of its build and collect the verdict."""

import asyncio
import tempfile
import time
from collections.abc import Awaitable, Callable
from pathlib import Path, PureWindowsPath
from zipfile import ZipFile

from .evidence import Blocked, Evidence, Mismatch, error_detail
from .gui import BackendFactory, GuiSession
from .workspace import TestSession

CASE_TIMEOUT_SECONDS = 90
type PrepareApp = Callable[[Path, Path], Path]
type Exercise = Callable[[GuiSession, Path, str, str, Evidence], Awaitable[None]]


def unpack_executable(archive: Path, target: Path, executable: str) -> Path:
    with ZipFile(archive) as package:
        for member in package.namelist():
            path = PureWindowsPath(member)
            if path.anchor or ".." in path.parts or ":" in member:
                raise Blocked(f"Invalid portable ZIP member: {member!r}")
        package.extractall(target)
    apps = [path for path in target.rglob(executable) if path.is_file()]
    if len(apps) != 1:
        raise Blocked(f"Expected one {executable} in the portable ZIP")
    return apps[0]


async def execute_session(archive: Path, session: TestSession, backend: BackendFactory,
                          prepare: PrepareApp, exercise: Exercise, *, timeout=CASE_TIMEOUT_SECONDS) -> dict:
    case, seed, directory = session.case, session.seed, session.directory
    evidence = Evidence(directory, session.id)
    status, detail = "BLOCKED", "The case did not finish"
    try:
        session.runtime_root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=session.id[:12] + "-", dir=session.runtime_root) as temporary:
            runtime = Path(temporary).resolve()
            app = prepare(archive, runtime).resolve(strict=True)
            if not app.is_relative_to(runtime) or not app.is_file():
                raise Blocked("The suite must prepare its executable inside the private runtime directory")
            async with backend(app, evidence) as desktop:
                deadline = asyncio.timeout(timeout)
                try:
                    async with deadline:
                        await exercise(desktop, app, case, seed, evidence)
                except Exception as error:  # Classify errors at the session boundary.
                    status = "FAIL" if isinstance(error, Mismatch) else "BLOCKED"
                    detail = f"{case} exceeded {timeout} s" if deadline.expired() else error_detail(error)
                    try:
                        await desktop.capture_failure()
                    except Exception as capture_error:
                        evidence.record("capture_unavailable", reason=error_detail(capture_error))
                else:
                    status, detail = "PASS", "All configured assertions passed"
    except Exception as error:  # Persist setup and teardown failures.
        problem = error_detail(error)
        evidence.record("setup_or_teardown_error", reason=problem)
        if status == "FAIL":
            detail += f" | Cleanup: {problem}"
        else:
            detail = f"{detail} | {problem}" if detail != "The case did not finish" else problem
            status = "BLOCKED"
    return {
        **session.identity(), "case": case, "seed": seed, "status": status, "detail": detail,
        "backend": evidence.backend, "processes": evidence.processes,
        "seconds": round(time.monotonic() - evidence.start, 3),
    }
