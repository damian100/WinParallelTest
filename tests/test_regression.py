import hashlib
import json
import os
import runpy
import shlex
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from zipfile import ZipFile

import pytest

from winparallel import classic_notepad
from winparallel.cli import main, summarize
from winparallel.evidence import Blocked, write_json
from winparallel.notepad import CASES, unpack_portable
from winparallel.workspace import TestSession as Session


def build(path, behavior):
    with ZipFile(path, "w") as package:
        package.writestr("notepad++.exe", behavior)
    return path


@pytest.fixture
def ghost(tmp_path):
    source = Path(__file__).parent / "fixtures" / "ghost_stdio.py"
    if os.name == "nt":
        wrapper = tmp_path / "ghost-test.cmd"
        wrapper.write_text(f'@"{sys.executable}" "{source}"\n', encoding="utf-8")
    else:
        wrapper = tmp_path / "ghost-test"
        wrapper.write_text(f"#!/bin/sh\nexec {shlex.quote(sys.executable)} {shlex.quote(str(source))}\n", encoding="utf-8")
        wrapper.chmod(0o755)
    return wrapper


def run_cli(*args, expected):
    command = [sys.executable, "-m", "winparallel", *map(str, args)]
    proc = subprocess.run(command, capture_output=True, text=True, timeout=100, check=False)
    assert proc.returncode == expected, (proc.stdout, proc.stderr)
    return proc.stdout


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def test_three_workers_and_retest_only_the_lost_write(tmp_path, ghost):
    broken = build(tmp_path / "broken.zip", "dropped-save")
    fixed = build(tmp_path / "fixed.zip", "working")
    output = tmp_path / "first run"
    first_workspace = tmp_path / "feature-a"
    run_cli("run", "--build", broken, "--ghost", ghost, "--out", output, "--jobs", 3,
            "--workspace", first_workspace, expected=1)
    report_path, = output.glob("*/report.json")
    before = report_path.read_bytes()
    report = read(report_path)
    assert report["counts"] == {"PASS": 2, "FAIL": 1, "BLOCKED": 0}
    assert [r["case"] for r in report["cases"] if r["status"] == "FAIL"] == ["save"]
    assert report["build"]["sha256"] == hashlib.sha256(broken.read_bytes()).hexdigest()
    assert len(set(report["seeds"].values())) == 3
    assert len(set(report["sessions"].values())) == 3
    assert Path(report["build"]["artifact"]).read_bytes() == broken.read_bytes()
    assert Path(report["build"]["artifact"]).is_relative_to(first_workspace)
    assert not list(Path(report["workspace"]["runtime_root"]).iterdir())
    desktops = set()
    for case in CASES:
        directory = report_path.parent / case
        result = read(directory / "result.json")
        assert result["workspace_id"] == report["workspace"]["id"] == report["build"]["workspace_id"]
        assert result["build_sha256"] == report["build"]["sha256"]
        assert result["session_id"] == report["sessions"][case]
        process, = result["processes"]
        assert process["session_id"] == result["session_id"] and process["termination_confirmed"] is True
        steps = [json.loads(line) for line in (directory / "steps.jsonl").read_text(encoding="utf-8").splitlines()]
        assert steps[0]["step"] == "backend" and steps[0]["name"] == "winparallel-contract-double"
        desktops.add(next(s["desktop"] for s in steps if s["step"] == "launch"))
        assert steps[-1]["step"] == ("process_exited" if os.name == "nt" else "desktop_closed")
        assert (directory / "profile" / "shortcuts.xml").exists()
        if case == "save":
            assert any(s["step"] == "document_marked_saved" for s in steps)
            assert any(s["step"] == "check_file" and s["observed_hex"] == "" and s["expected_hex"] for s in steps)
            assert (directory / "failure.png").read_bytes().startswith(b"\x89PNG")
        if case == "cancel-save-as":
            assert [s["step"] for s in steps if s["step"] in {"save_as_open", "save_as_closed", "check_file"}] == [
                "save_as_open", "save_as_closed", "check_file", "check_file",
            ]
    assert len(desktops) == 3

    output = tmp_path / "second run"
    run_cli("retest", report_path, "--build", fixed, "--ghost", ghost, "--out", output,
            "--workspace", tmp_path / "integration", expected=0)
    new_path, = output.glob("*/report.json")
    new = read(new_path)
    assert new["counts"] == {"PASS": 1, "FAIL": 0, "BLOCKED": 0}
    assert new["seeds"] == {"save": report["seeds"]["save"]}
    assert new["parent"]["build_sha256"] == report["build"]["sha256"] != new["build"]["sha256"]
    assert new["parent"]["report"] == str(report_path)
    assert new["sessions"]["save"] != report["sessions"]["save"]
    assert new["parent"]["workspace_id"] == report["workspace"]["id"] != new["workspace"]["id"]
    assert report_path.read_bytes() == before
    run_cli("retest", new_path, "--build", fixed, "--out", output, expected=2)
    assert len(list(output.iterdir())) == 1


def test_pre_workspace_report_retests_through_the_cli(tmp_path, ghost):
    seed = "0123" * 8
    legacy = tmp_path / "legacy.json"
    legacy.write_text(json.dumps({
        "schema": 1, "suite_version": 1, "build": {"sha256": "a" * 64},
        "cases": [{"case": "save", "seed": seed, "status": "FAIL"}],
    }), encoding="utf-8")
    workspace = tmp_path / "workspace"
    run_cli("retest", legacy, "--build", build(tmp_path / "new.zip", "working"),
            "--ghost", ghost, "--workspace", workspace, "--jobs", 1, expected=0)
    path, = (workspace / "runs").glob("*/report.json")
    report = read(path)
    assert report["schema"] == 2 and report["seeds"] == {"save": seed}
    assert report["parent"]["workspace_id"] is None
    assert report["cases"][0]["status"] == "PASS"


def test_classic_retest_uses_the_original_editor_and_case(tmp_path, monkeypatch):
    seed = "a1" * 16
    prior = tmp_path / "previous.json"
    write_json(prior, {
        "schema": 2, "suite_version": 1, "editor": "classic-notepad",
        "build": {"sha256": "a" * 64},
        "cases": [{"case": "preserve-lf", "seed": seed, "status": "FAIL"}],
    })
    archive = tmp_path / "fixed.zip"
    with ZipFile(archive, "w") as package:
        package.writestr("notepad.exe", "fixture")

    def worker(command, env, check):
        assert command[-1].endswith("::test_document[preserve-lf]")
        assert env["WP_EDITOR"] == "classic-notepad"
        run = Path(env["WP_RUN_DIR"])
        request = read(run / "request.json")
        session = Session.from_request(request, run, "preserve-lf")
        session.directory.mkdir()
        write_json(session.directory / "result.json", {
            **session.identity(), "case": session.case, "seed": session.seed, "status": "PASS",
        })
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr("winparallel.cli.subprocess.run", worker)
    workspace = tmp_path / "integration"
    args = ["retest", str(prior), "--build", str(archive), "--workspace", str(workspace)]
    assert main(args) == 0
    path, = (workspace / "runs").glob("*/report.json")
    report = read(path)
    assert report["editor"] == "classic-notepad"
    assert report["seeds"] == {"preserve-lf": seed}
    with pytest.raises(SystemExit) as mismatch:
        main([*args, "--editor", "notepad++"])
    assert mismatch.value.code == 2


@pytest.mark.skipif(os.name != "nt", reason="Classic Notepad is a Windows component")
def test_classic_snapshot_preserves_resources_and_has_stable_bytes(tmp_path, monkeypatch):
    system = tmp_path / "Windows" / "System32"
    locale = system / "ko-KR"
    locale.mkdir(parents=True)
    exe = system / "notepad.exe"
    exe.write_bytes(b"classic fixture")
    (locale / "notepad.exe.mui").write_bytes(b"Korean resources")
    monkeypatch.setenv("SystemRoot", str(system.parent))
    first = tmp_path / "first.zip"
    second = tmp_path / "second.zip"
    assert classic_notepad.snapshot_system_build(first) == exe
    classic_notepad.snapshot_system_build(second)
    assert first.read_bytes() == second.read_bytes()
    with ZipFile(first) as package:
        assert package.read("notepad.exe") == b"classic fixture"
        assert package.read("ko-KR/notepad.exe.mui") == b"Korean resources"


def test_classic_document_title_can_hide_the_extension():
    document = Path("wp-session.txt")
    assert classic_notepad._matches_document("wp-session - Notepad", document)
    assert classic_notepad._matches_document("wp-session.txt - Windows 메모장", document)
    assert not classic_notepad._matches_document("wp-session-other - Notepad", document)


def test_project_suite_runs_only_after_the_case_launches_and_checks_bytes(tmp_path, ghost, monkeypatch):
    extension = tmp_path / "suite-fixture"
    extension.mkdir()
    (extension / "project_gui.py").write_text(
        """from winparallel.notepad import exercise as save, prepare_profile, unpack_portable
from winparallel.project import ProjectSuite

async def exercise(desktop, app, case, seed, evidence):
    if case == "project-save":
        prepare_profile(evidence.directory / "profile", "save")
        await save(desktop, app, "save", seed, evidence)

SUITE = ProjectSuite(("project-save", "no-operation"), 3, unpack_portable, exercise)
""", encoding="utf-8",
    )
    existing = os.environ.get("PYTHONPATH")
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join(filter(None, (str(extension), existing))))
    workspace = tmp_path / "project"
    run_cli("run", "--editor", "python:project_gui", "--build", build(tmp_path / "app.zip", "working"),
            "--workspace", workspace, "--ghost", ghost, "--jobs", 2, expected=2)
    path, = (workspace / "runs").glob("*/report.json")
    report = read(path)
    assert report["editor"] == "python:project_gui" and report["suite_version"] == 3
    assert [(case["case"], case["status"]) for case in report["cases"]] == [
        ("project-save", "PASS"), ("no-operation", "BLOCKED"),
    ]


def test_retest_requires_explicit_selection_of_a_project_suite(tmp_path, monkeypatch, capsys):
    marker = tmp_path / "imported"
    (tmp_path / "foreign_gui.py").write_text(
        f"from pathlib import Path\nPath({str(marker)!r}).touch()\n", encoding="utf-8",
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    prior = tmp_path / "previous.json"
    write_json(prior, {
        "schema": 2, "editor": "python:foreign_gui", "suite_version": 1,
        "build": {"sha256": "a" * 64},
        "cases": [{"case": "save", "seed": "b" * 32, "status": "FAIL"}],
    })
    with pytest.raises(SystemExit) as rejected:
        main(["retest", str(prior), "--build", str(build(tmp_path / "app.zip", "working"))])
    assert rejected.value.code == 2
    assert "Select the trusted project module explicitly" in capsys.readouterr().err
    assert not marker.exists()


def test_two_host_clients_keep_identical_cases_in_separate_workspaces(tmp_path, ghost, monkeypatch):
    monkeypatch.setenv("WP_EXPERIMENT_SEED", "shared-input")
    archive = build(tmp_path / "editor.zip", "working")
    output = tmp_path / "reports"

    def invoke(workspace):
        run_cli("run", "--workspace", workspace, "--build", archive, "--ghost", ghost,
                "--out", output, "--case", "save", "--jobs", 1, expected=0)

    roots = [tmp_path / "agent-a", tmp_path / "agent-b"]
    with ThreadPoolExecutor(max_workers=2) as clients:
        list(clients.map(invoke, roots))
    reports = [read(path) for path in output.glob("*/report.json")]
    assert {Path(r["workspace"]["root"]) for r in reports} == set(roots)
    assert len({r["seeds"]["save"] for r in reports}) == 1
    assert len({r["build"]["sha256"] for r in reports}) == 1
    assert len({r["build"]["artifact"] for r in reports}) == 2
    assert len({r["workspace"]["id"] for r in reports}) == 2
    assert len({r["sessions"]["save"] for r in reports}) == 2
    for report in reports:
        result = report["cases"][0]
        assert result["status"] == "PASS" and result["processes"][0]["session_id"] == result["session_id"]


def test_verify_rebuilds_and_retests_only_failed_gui_cases_in_each_workspace(tmp_path, ghost):
    workspace_a, workspace_b = tmp_path / "feature a", tmp_path / "feature b"
    for root, behavior in ((workspace_a, "dropped-save"), (workspace_b, "working")):
        root.mkdir()
        (root / "app.txt").write_text(behavior, encoding="utf-8")
        (root / "winparallel.toml").write_text(
            '[commands]\nbuild = ["{python}", "build.py"]\ntest = ["{python}", "test_app.py"]\n'
            '[gui]\neditor = "notepad++"\n', encoding="utf-8",
        )
        (root / "build.py").write_text(
            'import os\nfrom pathlib import Path\nfrom zipfile import ZipFile\n'
            'with ZipFile(os.environ["WINPARALLEL_ARTIFACT"], "w") as archive:\n'
            '    archive.write(Path("app.txt"), "notepad++.exe")\n', encoding="utf-8",
        )
        (root / "test_app.py").write_text(
            'from pathlib import Path\nassert Path("app.txt").read_text() in {"dropped-save", "working"}\n',
            encoding="utf-8",
        )
    output = tmp_path / "shared reports"
    (workspace_b / "winparallel.toml").write_text(
        '[commands]\nbuild = ["{python}", "build.py", "{package_dir}"]\ntest = ["{python}", "test_app.py"]\n'
        '[gui]\neditor = "notepad++"\n', encoding="utf-8",
    )
    (workspace_b / "build.py").write_text(
        'import os, sys\nfrom pathlib import Path\n'
        'directory = Path(sys.argv[1])\nassert directory == Path(os.environ["WINPARALLEL_PACKAGE_DIR"])\n'
        '(directory / "notepad++.exe").write_bytes(Path("app.txt").read_bytes())\n'
        '(directory / "lib").mkdir()\n(directory / "lib" / "resource.txt").write_bytes(b"resource")\n'
        '(directory / "profiles").mkdir()\n',
        encoding="utf-8",
    )
    with ThreadPoolExecutor(max_workers=2) as clients:
        a = clients.submit(run_cli, "verify", "--workspace", workspace_a, "--ghost", ghost, "--out", output, expected=1)
        b = clients.submit(run_cli, "verify", "--workspace", workspace_b, "--ghost", ghost, "--out", output, expected=0)
        a.result()
        b.result()

    reports = {Path(report["workspace"]["root"]): report for report in map(read, output.glob("*/verification.json"))}
    assert reports[workspace_a]["status"] == "FAIL" and reports[workspace_b]["status"] == "PASS"
    assert len({report["workspace"]["id"] for report in reports.values()}) == 2
    assert all(report["stages"]["build"]["status"] == report["stages"]["test"]["status"] == "PASS"
               for report in reports.values())
    first_path = Path(reports[workspace_a]["stages"]["gui"]["report"])
    first = read(first_path)
    other = read(Path(reports[workspace_b]["stages"]["gui"]["report"]))
    assert first["counts"] == {"PASS": 2, "FAIL": 1, "BLOCKED": 0}
    assert first["build"]["file"] == reports[workspace_a]["stages"]["build"]["artifact"]
    assert first["build"]["file"] != other["build"]["file"]
    with ZipFile(other["build"]["file"]) as archive:
        assert archive.read("lib/resource.txt") == b"resource"
        assert archive.getinfo("profiles/").is_dir()
    assert other["build"]["sha256"] == reports[workspace_b]["stages"]["build"]["sha256"]
    assert set(first["sessions"].values()).isdisjoint(other["sessions"].values())

    (workspace_a / "app.txt").write_text("working", encoding="utf-8")
    run_cli("verify", "--workspace", workspace_a, "--ghost", ghost, "--retest-gui", first_path, expected=0)
    retry_path, = (workspace_a / "runs").glob("*/verification.json")
    retry = read(retry_path)
    fixed = read(Path(retry["stages"]["gui"]["report"]))
    assert retry["scope"] == "gui-failures" and retry["status"] == "PASS"
    assert fixed["counts"] == {"PASS": 1, "FAIL": 0, "BLOCKED": 0}
    assert fixed["seeds"] == {"save": first["seeds"]["save"]}
    assert fixed["parent"]["report"] == str(first_path)
    assert fixed["build"]["sha256"] != first["build"]["sha256"]


def test_verify_requires_a_fresh_build_even_if_a_previous_archive_exists(tmp_path):
    build(tmp_path / "app.zip", "working")
    (tmp_path / "winparallel.toml").write_text(
        '[commands]\nbuild = ["{python}", "-c", "pass"]\n[gui]\neditor = "notepad++"\n', encoding="utf-8",
    )
    run_cli("verify", "--workspace", tmp_path, expected=2)
    report_path, = (tmp_path / "runs").glob("*/verification.json")
    report = read(report_path)
    assert report["status"] == "BLOCKED"
    assert report["stages"]["build"]["status"] == "BLOCKED"
    assert "WINPARALLEL_ARTIFACT" in report["stages"]["build"]["detail"]
    assert report["stages"]["gui"]["status"] == "SKIPPED"


def test_verify_records_a_functional_failure_and_its_log(tmp_path):
    (tmp_path / "winparallel.toml").write_text('[commands]\ntest = ["{python}", "check.py"]\n', encoding="utf-8")
    (tmp_path / "check.py").write_text('print("Unexpected result")\nraise SystemExit(2)\n', encoding="utf-8")
    run_cli("verify", "--workspace", tmp_path, expected=1)
    report_path, = (tmp_path / "runs").glob("*/verification.json")
    report = read(report_path)
    stage = report["stages"]["test"]
    assert report["status"] == stage["status"] == "FAIL"
    assert stage["exit_code"] == 2 and Path(stage["log"]).read_text().strip() == "Unexpected result"


def test_changed_window_owner_blocks_input(tmp_path, ghost):
    archive = build(tmp_path / "owner.zip", "changed-owner")
    output = tmp_path / "runs"
    run_cli("run", "--build", archive, "--ghost", ghost, "--out", output, "--jobs", 1, "--case", "save",
            "--workspace", tmp_path, expected=2)
    report_path, = output.glob("*/report.json")
    result, = read(report_path)["cases"]
    assert result["status"] == "BLOCKED" and "no longer owned" in result["detail"]
    steps = (report_path.parent / "save" / "steps.jsonl").read_text(encoding="utf-8")
    assert '"step": "type"' not in steps
    assert '"step": "press"' not in steps
    assert '"step": "capture_unavailable"' in steps


def test_unconfirmed_process_cleanup_blocks_a_passing_file_check(tmp_path, ghost):
    run_cli("run", "--build", build(tmp_path / "app.zip", "uncertain-cleanup"),
            "--workspace", tmp_path, "--ghost", ghost, "--case", "save", "--jobs", 1, expected=2)
    path, = (tmp_path / "runs").glob("*/report.json")
    result, = read(path)["cases"]
    assert result["status"] == "BLOCKED" and "cleanup" in result["detail"].lower()
    assert result["processes"][0]["termination_confirmed"] is False


@pytest.mark.skipif(os.name != "nt", reason="Windows verifies the launched process handle")
def test_reported_termination_without_process_exit_blocks_the_case(tmp_path, ghost):
    run_cli("run", "--build", build(tmp_path / "app.zip", "false-cleanup"),
            "--workspace", tmp_path, "--ghost", ghost, "--case", "save", "--jobs", 1, expected=2)
    path, = (tmp_path / "runs").glob("*/report.json")
    result = read(path)["cases"][0]
    assert result["status"] == "BLOCKED" and "remained alive" in result["detail"]
    assert result["processes"][0]["termination_confirmed"] is False


def test_comparison_drives_the_same_cases_and_inputs(tmp_path, ghost):
    script = Path(__file__).resolve().parents[1] / "scripts" / "windows_pilot.py"
    pilot = runpy.run_path(str(script))
    archive = build(tmp_path / "normal.zip", "working")
    root = tmp_path / "comparison"
    root.mkdir()
    assert pilot["compare"](archive, ghost, root, repeats=1) == 0
    assert pilot["check_save_oracle"](archive, ghost, root)
    control = read(root / "save-control.json")
    assert [r["status"] for r in control["cases"]] == ["FAIL", "PASS"]
    rows = read(root / "comparison.json")["measurements"]
    assert [row["mode"] for row in rows] == ["direct-1", "direct-3", "runner-3"]
    assert all(row["outcomes"] == dict.fromkeys(CASES, "PASS") for row in rows)
    inputs_by_mode = []
    for row in rows:
        results = [read(p) for p in (root / f"1-{row['mode']}").rglob("result.json")]
        inputs_by_mode.append({r["case"]: r["seed"] for r in results})
    assert inputs_by_mode[0] == inputs_by_mode[1] == inputs_by_mode[2]


def test_missing_worker_is_never_counted_as_pass(tmp_path):
    request = {"build": {"sha256": "a" * 64}, "parent": None, "seeds": {"save": "b" * 32}}
    assert summarize(tmp_path, request, 0, 0.1) == 2
    assert read(tmp_path / "report.json")["counts"]["BLOCKED"] == 1


def test_archive_cannot_write_outside_the_private_copy(tmp_path):
    archive = tmp_path / "bad.zip"
    with ZipFile(archive, "w") as package:
        package.writestr("../outside", b"x")
    with pytest.raises(Blocked):
        unpack_portable(archive, tmp_path / "copy")
    assert not (tmp_path / "outside").exists()
