"""The direct Ghost/pytest baseline and the build-to-build runner share these tests."""

import asyncio
import json
import os
from functools import partial
from pathlib import Path

import pytest

from . import classic_notepad, notepad
from .evidence import write_json
from .ghost import hidden_desktop
from .suites import DEFAULT_EDITOR, SUITES
from .workspace import TestSession as Session

EDITOR = os.environ.get("WP_EDITOR", DEFAULT_EDITOR)


@pytest.mark.parametrize("case", SUITES[EDITOR].CASES)
def test_document(case, tmp_path):
    if run_path := os.environ.get("WP_RUN_DIR"):
        run = Path(run_path)
        request = json.loads((run / "request.json").read_text(encoding="utf-8"))
        if request.get("editor", DEFAULT_EDITOR) != EDITOR:
            pytest.fail("BLOCKED: worker editor does not match the requested suite", pytrace=False)
        session = Session.from_request(request, run, case)
        session.directory.mkdir()
        archive = request["build"]["artifact"]
    else:
        archive = os.environ.get("WP_BUILD")
        if not archive:
            pytest.fail("BLOCKED: set WP_BUILD to the editor ZIP", pytrace=False)
        session = Session.standalone(case, notepad.new_seed(case), tmp_path, editor=EDITOR)
    server = os.environ.get("WP_GHOST", "ghost-mcp")
    archive_path = Path(archive).resolve()
    if EDITOR == classic_notepad.EDITOR:
        result = asyncio.run(classic_notepad.run_session(archive_path, session, server))
    else:
        result = asyncio.run(notepad.run_session(archive_path, session, partial(hidden_desktop, server)))
    write_json(session.directory / "result.json", result)
    if result["status"] != "PASS":
        pytest.fail(f"{result['status']}: {result['detail']}\nEvidence: {session.directory}", pytrace=False)
