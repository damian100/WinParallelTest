import hashlib
import json
import os
import runpy
import shlex
import subprocess
import sys
from pathlib import Path
from zipfile import ZipFile

import pytest

from winparallel.cli import summarize
from winparallel.evidence import Blocked
from winparallel.notepad import CASES, unpack_portable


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
    proc = subprocess.run(command, capture_output=True, text=True, timeout=100)
    assert proc.returncode == expected, (proc.stdout, proc.stderr)
    return proc.stdout


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def test_three_workers_and_retest_only_the_lost_write(tmp_path, ghost):
    broken = build(tmp_path / "broken.zip", "dropped-save")
    fixed = build(tmp_path / "fixed.zip", "working")
    output = tmp_path / "first run"
    run_cli("run", "--build", broken, "--ghost", ghost, "--out", output, "--jobs", 3, expected=1)
    report_path, = output.glob("*/report.json")
    before = report_path.read_bytes()
    report = read(report_path)
    assert report["counts"] == {"PASS": 2, "FAIL": 1, "BLOCKED": 0}
    assert [r["case"] for r in report["cases"] if r["status"] == "FAIL"] == ["save"]
    assert report["build"]["sha256"] == hashlib.sha256(broken.read_bytes()).hexdigest()
    assert len(set(report["seeds"].values())) == 3
    desktops = set()
    for case in CASES:
        directory = report_path.parent / case
        steps = [json.loads(line) for line in (directory / "steps.jsonl").read_text(encoding="utf-8").splitlines()]
        assert steps[0]["step"] == "backend" and steps[0]["name"] == "winparallel-contract-double"
        desktops.add(next(s["desktop"] for s in steps if s["step"] == "launch"))
        assert steps[-1]["step"] == "desktop_closed"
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
    run_cli("retest", report_path, "--build", fixed, "--ghost", ghost, "--out", output, expected=0)
    new_path, = output.glob("*/report.json")
    new = read(new_path)
    assert new["counts"] == {"PASS": 1, "FAIL": 0, "BLOCKED": 0}
    assert new["seeds"] == {"save": report["seeds"]["save"]}
    assert new["parent"]["build_sha256"] == report["build"]["sha256"] != new["build"]["sha256"]
    assert new["parent"]["report"] == str(report_path)
    assert report_path.read_bytes() == before
    run_cli("retest", new_path, "--build", fixed, "--out", output, expected=2)
    assert len(list(output.iterdir())) == 1


def test_changed_window_owner_blocks_input(tmp_path, ghost):
    archive = build(tmp_path / "owner.zip", "changed-owner")
    output = tmp_path / "runs"
    run_cli("run", "--build", archive, "--ghost", ghost, "--out", output, "--jobs", 1, "--case", "save", expected=2)
    report_path, = output.glob("*/report.json")
    result, = read(report_path)["cases"]
    assert result["status"] == "BLOCKED" and "no longer owned" in result["detail"]
    steps = (report_path.parent / "save" / "steps.jsonl").read_text(encoding="utf-8")
    assert '"step": "type"' not in steps
    assert '"step": "capture_unavailable"' in steps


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
