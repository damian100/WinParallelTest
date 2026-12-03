"""The direct Ghost/pytest baseline and the build-to-build runner share these tests."""

import asyncio
import json
import os
from pathlib import Path

import pytest

from .evidence import write_json
from .notepad import CASES, new_seed, run_case


@pytest.mark.parametrize("case", CASES)
def test_document(case, tmp_path):
    archive = os.environ.get("WP_BUILD")
    if not archive:
        pytest.fail("BLOCKED: set WP_BUILD to the Notepad++ portable ZIP", pytrace=False)
    seed = new_seed(case)
    directory = tmp_path
    if run_path := os.environ.get("WP_RUN_DIR"):
        run = Path(run_path)
        request = json.loads((run / "request.json").read_text(encoding="utf-8"))
        seed = request["seeds"][case]
        directory = run / case
        directory.mkdir()
    server = os.environ.get("WP_GHOST", "ghost-mcp")
    result = asyncio.run(run_case(Path(archive).resolve(), server, case, seed, directory.resolve()))
    write_json(directory / "result.json", result)
    if result["status"] != "PASS":
        pytest.fail(f"{result['status']}: {result['detail']}\nEvidence: {directory}", pytrace=False)
