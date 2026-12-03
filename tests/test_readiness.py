import asyncio
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from winparallel.evidence import Blocked, Evidence, Mismatch
from winparallel.ghost import Desktop
from winparallel.gui import WindowTimeout
from winparallel.verify import verify_workspace


@pytest.fixture
def ctest_project(tmp_path):
    if not shutil.which("ctest"):
        pytest.skip("CTest is required for the CTest integration tests")
    build = tmp_path / "build space"
    build.mkdir()
    python = Path(sys.executable).as_posix()
    with (build / "CTestTestfile.cmake").open("w", encoding="utf-8") as definitions:
        for name, code in [("pass.case", 0), ("skip", 77), ("disabled", 0), ("broken", 1)]:
            definitions.write(f'add_test("{name}" "{python}" "-c" "raise SystemExit({code})")\n')
        definitions.write('set_tests_properties(skip PROPERTIES SKIP_RETURN_CODE 77)\n')
        definitions.write('set_tests_properties(disabled PROPERTIES DISABLED TRUE)\n')
    return tmp_path


@pytest.mark.parametrize(("cases", "status"), [
    (["pass.case"], "PASS"), (["pass.case", "skip"], "BLOCKED"), (["pass.case", "missing"], "BLOCKED"),
    (["disabled"], "BLOCKED"), (["missing"], "BLOCKED"), (["broken", "skip"], "FAIL"),
])
def test_required_ctest_verdict_uses_actual_case_records(ctest_project, cases, status):
    root = ctest_project
    (root / "winparallel.toml").write_text(
        f'[ctest.host]\nbuild_dir = "build space"\nrequired = {json.dumps(cases)}\n', encoding="utf-8",
    )
    path, report = verify_workspace(root, None, "ghost-mcp", None)
    stage = report["stages"]["ctest.host"]
    assert report["status"] == stage["status"] == status
    assert Path(stage["junit"]).parent == path.parent
    if "skip" in cases and "broken" not in cases:
        assert stage["exit_code"] == 0
        assert stage["cases"] == {"pass.case": "PASS", "skip": "SKIPPED"}
    if "missing" in cases and "pass.case" in cases:
        assert stage["missing"] == ["missing"]


def test_direct_ctest_keeps_requested_junit_and_rejects_skipped_tests(ctest_project):
    root = ctest_project
    (root / "build space" / "existing.xml").write_text(
        '<testsuite tests="1"><testcase name="skip" status="run"/></testsuite>', encoding="utf-8",
    )
    (root / "winparallel.toml").write_text(
        '[commands]\ntest = ["ctest", "--test-dir", "build space", "-R", "^skip$", "--output-junit", "existing.xml"]\n',
        encoding="utf-8",
    )
    _, report = verify_workspace(root, None, "ghost-mcp", None)
    stage = report["stages"]["test"]
    assert stage["exit_code"] == 0 and report["status"] == "BLOCKED"
    assert Path(stage["junit"]).read_bytes() == (root / "build space" / "existing.xml").read_bytes()


def test_ctest_rejects_a_build_cache_from_another_checkout(ctest_project):
    root = ctest_project
    (root / "winparallel.toml").write_text('[ctest.host]\nbuild_dir = "build space"\n', encoding="utf-8")
    (root / "build space" / "CMakeCache.txt").write_text(
        f"CMAKE_HOME_DIRECTORY:INTERNAL={(root.parent / 'other').as_posix()}\n", encoding="utf-8",
    )
    _, report = verify_workspace(root, None, "ghost-mcp", None)
    assert report["status"] == "BLOCKED" and report["stages"]["ctest.host"]["exit_code"] is None
    assert "different source checkout" in report["stages"]["ctest.host"]["detail"]


def test_separate_processes_reserve_a_stage_resource_and_release_it(tmp_path, monkeypatch):
    monkeypatch.setenv("WINPARALLEL_LOCK_DIR", str(tmp_path / "shared locks"))
    first, second = tmp_path / "first", tmp_path / "second"
    for root in (first, second):
        root.mkdir()
        (root / "winparallel.toml").write_text(
            '[commands]\ntest = ["{python}", "check.py"]\n[resources]\ntest = ["vm-one"]\nwait_seconds = 0\n',
            encoding="utf-8",
        )
    (first / "check.py").write_text(
        'import time\nfrom pathlib import Path\nPath("entered").touch()\n'
        'end = time.monotonic() + 20\nwhile not Path("release").exists() and time.monotonic() < end:\n'
        '    time.sleep(.02)\n', encoding="utf-8",
    )
    (second / "check.py").write_text('from pathlib import Path\nPath("ran").touch()\n', encoding="utf-8")
    with subprocess.Popen([sys.executable, "-m", "winparallel", "verify", "--workspace", str(first)]) as process:
        try:
            deadline = time.monotonic() + 15
            while not (first / "entered").exists():
                assert process.poll() is None and time.monotonic() < deadline
                time.sleep(.03)
            _, blocked = verify_workspace(second, None, "ghost-mcp", None)
            assert blocked["status"] == "BLOCKED" and not (second / "ran").exists()
            assert "vm-one" in blocked["stages"]["test"]["detail"]
        finally:
            (first / "release").touch()
        assert process.wait(timeout=10) == 0
    _, done = verify_workspace(second, None, "ghost-mcp", None)
    assert done["status"] == "PASS" and (second / "ran").exists()


def test_expected_commit_is_checked_before_and_after_verification(tmp_path, monkeypatch):
    root = tmp_path
    def git(*args):
        return subprocess.check_output(["git", "-C", str(root), *args], text=True).strip()

    git("init", "-q")
    (root / ".gitignore").write_text("runs/\n.winparallel/\n", encoding="utf-8")
    (root / "winparallel.toml").write_text('[commands]\ntest = ["{python}", "check.py"]\n', encoding="utf-8")
    (root / "check.py").write_text(
        'import os\nfrom pathlib import Path\nif os.environ.get("WP_TEST_EDIT"):\n    Path("source.txt").write_text("changed")\n',
        encoding="utf-8",
    )
    (root / "source.txt").write_text("original", encoding="utf-8")
    git("add", ".")
    git("-c", "user.name=WinParallel", "-c", "user.email=test@example.invalid", "commit", "-qm", "fixture")
    head = git("rev-parse", "HEAD")
    _, wrong = verify_workspace(root, None, "ghost-mcp", None, expected_commit="0" * len(head))
    assert wrong["status"] == "BLOCKED" and wrong["stages"]["test"]["status"] == "SKIPPED"
    _, valid = verify_workspace(root, None, "ghost-mcp", None, expected_commit=head)
    assert valid["status"] == "PASS" and valid["source_after"]["commit"] == head
    monkeypatch.setenv("WP_TEST_EDIT", "1")
    _, changed = verify_workspace(root, None, "ghost-mcp", None, expected_commit=head)
    assert changed["status"] == "BLOCKED" and changed["stages"]["test"]["status"] == "PASS"
    assert changed["source_after"]["dirty"] is True
    _, dirty = verify_workspace(root, None, "ghost-mcp", None, expected_commit=head)
    assert dirty["status"] == "BLOCKED" and dirty["stages"]["test"]["status"] == "SKIPPED"


def test_window_assertions_distinguish_mismatch_from_backend_failure(tmp_path, monkeypatch):
    evidence = Evidence(tmp_path, "window-test")
    desktop = Desktop(None, "fixture", evidence)
    desktop.pid = os.getpid()
    if os.name == "nt":
        import win32api
        import win32con
        desktop.process = win32api.OpenProcess(win32con.SYNCHRONIZE, False, desktop.pid)
    try:
        async def timeout(*args, **kwargs):
            raise WindowTimeout("healthy window enumeration timed out")
        monkeypatch.setattr(desktop, "observe", timeout)
        with pytest.raises(Mismatch):
            asyncio.run(desktop.expect_window("dialog opens", lambda window: True))
        assert evidence.window_checks == 1

        async def unavailable(*args, **kwargs):
            raise Blocked("no owned desktop")
        monkeypatch.setattr(desktop, "observe", unavailable)
        with pytest.raises(Blocked):
            asyncio.run(desktop.expect_window("dialog opens", lambda window: True))
        assert evidence.window_checks == 1
    finally:
        if desktop.process is not None:
            desktop.process.Close()
