"""The direct Ghost/pytest baseline and the build-to-build runner share these tests."""

import asyncio
import json
import os
from functools import partial
from pathlib import Path

import pytest

from .evidence import write_json
from .ghost import hidden_desktop
from .notepad import CASES, new_seed, run_session
from .workspace import TestSession as Session


@pytest.mark.parametrize("case", CASES)
def test_document(case, tmp_path):
    if run_path := os.environ.get("WP_RUN_DIR"):
        run = Path(run_path)
        request = json.loads((run / "request.json").read_text(encoding="utf-8"))
        session = Session.from_request(request, run, case)
        session.directory.mkdir()
        archive = request["build"]["artifact"]
    else:
        archive = os.environ.get("WP_BUILD")
        if not archive:
            pytest.fail("BLOCKED: set WP_BUILD to the Notepad++ portable ZIP", pytrace=False)
        session = Session.standalone(case, new_seed(case), tmp_path)
    server = os.environ.get("WP_GHOST", "ghost-mcp")
    result = asyncio.run(run_session(Path(archive).resolve(), session, partial(hidden_desktop, server)))
    write_json(session.directory / "result.json", result)
    if result["status"] != "PASS":
        pytest.fail(f"{result['status']}: {result['detail']}\nEvidence: {session.directory}", pytrace=False)
