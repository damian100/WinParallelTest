import asyncio
import json
import subprocess
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from pathlib import Path
from zipfile import ZipFile

import pytest

from winparallel.evidence import write_json
from winparallel.gui import Window
from winparallel.notepad import run_session
from winparallel.reports import summarize
from winparallel.workspace import TestSession as Session
from winparallel.workspace import Workspace


def portable(path, payload=b"reference"):
    with ZipFile(path, "w") as package:
        package.writestr("notepad++.exe", payload)
    return path


def test_atomic_registration_reuses_only_identical_artifacts(tmp_path):
    archive = portable(tmp_path / "input.zip")
    base = tmp_path / "alpha"

    def register(_):
        workspace = Workspace.open(base)
        build = workspace.import_build(archive)
        return workspace.id, build.archive

    with ThreadPoolExecutor(max_workers=6) as pool:
        registrations = set(pool.map(register, range(12)))
    (workspace_id, original), = registrations
    assert Workspace.open(base).id == workspace_id
    old_bytes = original.read_bytes()
    assert list((base / ".winparallel" / "builds").rglob("artifact.zip")) == [original]
    changed = Workspace.open(base).import_build(portable(archive, b"changed"))
    assert old_bytes == original.read_bytes()
    assert changed.archive != original
    assert changed.archive.read_bytes() == archive.read_bytes()


def test_existing_git_worktrees_are_distinct_workspaces(tmp_path):
    main = tmp_path / "main"
    feature = tmp_path / "feature"
    subprocess.run(["git", "init", "-q", "-b", "main", str(main)], check=True)
    subprocess.run(["git", "-C", str(main), "-c", "user.name=Pilot", "-c", "user.email=pilot@example.invalid",
                    "commit", "-q", "--allow-empty", "-m", "fixture"], check=True)
    subprocess.run(["git", "-C", str(main), "worktree", "add", "-q", "-b", "feature", str(feature)], check=True)
    a, b = Workspace.open(main), Workspace.open(feature)
    src_a, src_b = a.manifest()["source"], b.manifest()["source"]
    assert a.id != b.id and src_a["commit"] == src_b["commit"] and src_b["commit"]
    assert (src_a["branch"], src_b["branch"]) == ("main", "feature")
    assert Path(src_b["git_root"]).resolve() == feature
    archive = portable(tmp_path / "input.zip")
    a_build, b_build = a.import_build(archive), b.import_build(archive)
    assert a_build.sha256 == b_build.sha256 and a_build.archive != b_build.archive
    assert b_build.manifest()["source_commit"] is None


@pytest.mark.parametrize("foreign_key", ["workspace_id", "build_sha256", "run_id", "session_id", "editor"])
def test_foreign_worker_evidence_never_counts_as_pass(tmp_path, foreign_key):
    workspace = Workspace.open(tmp_path / "alpha")
    build = workspace.import_build(portable(tmp_path / "input.zip"))
    request = {"schema": 2, "workspace": workspace.manifest(), "build": build.manifest(), "run_id": "one",
               "editor": "classic-notepad",
               "parent": None, "sessions": {"save": "session-a"}, "seeds": {"save": "b" * 32}}
    session = Session.from_request(request, tmp_path, "save")
    session.directory.mkdir()
    injected = {**session.identity(), "case": session.case, "seed": session.seed, "status": "PASS", foreign_key: "other"}
    write_json(session.directory / "result.json", injected)
    assert summarize(tmp_path, request, 0, 0.1) == 2
    result = json.loads((session.directory / "result.json").read_text(encoding="utf-8"))
    assert result["status"] == "BLOCKED"
    assert json.loads((session.directory / result["rejected_file"]).read_text(encoding="utf-8")) == injected


def test_save_case_uses_backend_contract_without_native_handles(tmp_path):
    archive = portable(tmp_path / "input.zip")
    session = Session.standalone("save", "abc", tmp_path)
    document = tmp_path / "wp-abc.txt"

    class Editor:
        dirty = False
        column_open = False

        async def launch(self, command):
            assert str(document) in command

        async def observe(self, label, matches, *, absent=False):
            window = Window("editor", ("*" if self.dirty else "") + document.name + " - Notepad++")
            if self.column_open:
                window = Window("column", "Column / Multi-Selection Editor")
            if absent:
                assert not matches(window)
                return None
            assert matches(window)
            return window.key

        async def type_text(self, window, text):
            assert window == "column" and self.column_open
            self.content = text

        async def press_key(self, window, key):
            if (window, key) == ("editor", "F10"):
                self.column_open = True
            elif (window, key) == ("column", "Enter"):
                assert self.column_open
                self.column_open = False
                self.dirty = True
            else:
                assert (window, key) == ("editor", "F6") and self.dirty
                document.write_bytes(self.content.encode())
                self.dirty = False

        async def capture_failure(self):
            pass

    @asynccontextmanager
    async def reference_backend(app, evidence):
        assert app.is_file()
        yield Editor()

    result = asyncio.run(run_session(archive, session, reference_backend))
    assert result["status"] == "PASS" and document.read_bytes() == b"winparallel-abc  "


def test_timed_out_session_closes_backend_and_releases_runtime(tmp_path, monkeypatch):
    monkeypatch.setattr("winparallel.notepad.CASE_TIMEOUT_SECONDS", 0.05)
    archive = portable(tmp_path / "input.zip")
    runtime = tmp_path / "runtime"
    session = Session("attempt", "save", "abc", tmp_path, runtime)
    events = []

    class StalledEditor:
        async def launch(self, command):
            await asyncio.Event().wait()

        async def capture_failure(self):
            events.append("capture")

    @asynccontextmanager
    async def backend(app, evidence):
        try:
            yield StalledEditor()
        finally:
            events.append("close")

    result = asyncio.run(run_session(archive, session, backend))
    assert result["status"] == "BLOCKED" and "exceeded" in result["detail"]
    assert events == ["capture", "close"] and not list(runtime.iterdir())
