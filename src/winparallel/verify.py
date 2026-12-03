"""Run the build and tests for an assigned workspace and record each stage."""

import json
import os
import re
import subprocess
import sys
import time
import tomllib
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, is_zipfile

from . import ctest
from .classic_notepad import EDITOR as CLASSIC_NOTEPAD
from .evidence import write_json
from .resources import hold_resources, read_resources
from .workspace import Workspace, file_digest


def _table(config: dict, name: str, allowed: set[str]) -> dict:
    table = config.get(name, {})
    if not isinstance(table, dict) or table.keys() - allowed:
        raise ValueError(f"[{name}] accepts only these settings: {', '.join(sorted(allowed))}")
    return table


def _configuration(config_path: Path):
    config = tomllib.loads(config_path.read_text(encoding="utf-8-sig"))
    if config.keys() - {"commands", "gui", "ctest", "resources"}:
        raise ValueError("winparallel.toml accepts commands, gui, ctest, and resources tables")
    commands = _table(config, "commands", {"build", "test"})
    for name, command in commands.items():
        if (not isinstance(command, list) or not command or not command[0]
                or not all(isinstance(arg, str) for arg in command)):
            raise ValueError(f"commands.{name} must be an array starting with an executable name")
    gui = _table(config, "gui", {"editor", "jobs"})
    groups = ctest.read_groups(config.get("ctest", {}), config_path.parent)
    if "gui" in config:
        editor = gui.get("editor")
        if not isinstance(editor, str) or not editor:
            raise ValueError("gui.editor must name a WinParallel suite")
        jobs = gui.get("jobs", 1)
        if type(jobs) is not int or jobs not in (1, 2, 3):
            raise ValueError("gui.jobs must be 1, 2, or 3")
        if editor != CLASSIC_NOTEPAD and "build" not in commands:
            raise ValueError("Configure commands.build to write the GUI ZIP to WINPARALLEL_ARTIFACT")
    elif "test" not in commands and not groups:
        raise ValueError("Configure a functional test, a CTest group, or a GUI suite")
    stages = commands.keys() | groups.keys() | ({"gui"} if gui else set())
    locks, timeout = read_resources(config.get("resources", {}), stages)
    return commands, gui, groups, locks, timeout


def _program(name: str, directory: Path) -> str:
    if name == "{python}":
        return sys.executable
    if "/" in name or "\\" in name:
        return str((directory / name).resolve())
    return name


def _run_stage(name: str, command: list[str], root: Path, env: dict, log: Path, stdin: int | None) -> dict:
    argv = [_program(command[0], root), *command[1:]]
    result = {"command": argv, "log": str(log), "exit_code": None}
    try:
        with log.open("wb") as stream:
            proc = subprocess.run(
                argv, cwd=root, env=env, stdin=stdin, stdout=stream, stderr=subprocess.STDOUT, check=False,
            )
    except (OSError, ValueError) as error:
        return {**result, "status": "BLOCKED", "detail": str(error)}
    except KeyboardInterrupt:
        return {**result, "status": "BLOCKED", "detail": "Interrupted"}
    code = proc.returncode
    if code == 0:
        status = "PASS"
    elif code < 0 or (name == "gui" and code != 1):
        status = "BLOCKED"
    else:
        status = "FAIL"
    return {**result, "status": status, "exit_code": code}


def _finish_package(artifact: Path, directory: Path) -> dict:
    if artifact.is_symlink() or directory.is_symlink() or directory.is_junction():
        raise ValueError("The run's GUI package must be produced inside its staging directory")
    has_directory = directory.is_dir() and any(directory.iterdir())
    if artifact.is_file():
        if has_directory:
            raise ValueError("The build produced both a GUI ZIP and a populated package directory")
        if not is_zipfile(artifact):
            raise ValueError(f"Invalid ZIP at WINPARALLEL_ARTIFACT: {artifact}")
    else:
        if not has_directory:
            raise ValueError("Build produced neither WINPARALLEL_ARTIFACT nor files in WINPARALLEL_PACKAGE_DIR")
        staged = artifact.with_suffix(".partial")
        try:
            with ZipFile(staged, "w", ZIP_DEFLATED) as package:
                file_count = 0
                for folder, directories, files in directory.walk(on_error=_raise_walk_error):
                    directories.sort()
                    for name in [*directories, *sorted(files)]:
                        entry = folder / name
                        if entry.is_symlink() or entry.is_junction():
                            raise ValueError(f"Linked GUI package entry: {entry}")
                        if entry.is_file():
                            file_count += 1
                        elif not entry.is_dir():
                            raise ValueError(f"Unsupported GUI package entry: {entry}")
                        package.write(entry, entry.relative_to(directory))
                if not file_count:
                    raise ValueError("The GUI package directory contains no files")
            staged.replace(artifact)
        finally:
            staged.unlink(missing_ok=True)
    return {"artifact": str(artifact), "sha256": file_digest(artifact)}


def _raise_walk_error(error: OSError) -> None:
    raise error


def _check_gui_result(result: dict, output: Path, workspace: Workspace, digest: str | None) -> None:
    reports = list(output.glob("*/report.json"))
    if len(reports) != 1:
        raise ValueError("The GUI runner did not produce a single test report")
    path = reports[0]
    gui = json.loads(path.read_text(encoding="utf-8"))
    result["report"] = str(path)
    if gui["workspace"]["id"] != workspace.id or gui["exit_code"] != result["exit_code"]:
        raise ValueError("GUI report and verification stage disagree on workspace or outcome")
    if digest and gui["build"]["sha256"] != digest:
        raise ValueError("GUI report identifies a different build than the completed build stage")


def _commit_problem(source: dict, expected: str) -> str | None:
    if source["commit"] != expected:
        return f"Expected source commit {expected}, observed {source['commit']}"
    if source["dirty"] is None:
        return "Git could not confirm worktree cleanliness"
    if source["dirty"]:
        return "Committed-source verification requires a clean worktree. Check generated files and source edits."
    return None


@dataclass(frozen=True)
class _StageRunner:
    workspace: Workspace
    directory: Path
    env: dict[str, str]
    stdin: int | None
    pinned: bool

    def execute(self, name: str, command: list[str], result: dict, group: ctest.CTestGroup | None, digest: str | None) -> None:
        root = self.workspace.root
        direct_ctest = name == "test" and Path(command[0]).name.lower() in {"ctest", "ctest.exe"}
        if group and result.get("resources"):
            command = [*command, "--parallel", "1"]
        if group or direct_ctest:
            junit = self.directory / f"{name}.xml"
            command, requested = ctest.junit_command(command, root, junit, check_worktree=bool(group) or self.pinned)
        result.update(_run_stage(name, command, root, self.env, Path(result["log"]), self.stdin))
        if group or direct_ctest:
            ctest.assess(result, junit, group.required if group else (), requested)
        elif name == "build" and self.env["WINPARALLEL_ARTIFACT"] and result["status"] == "PASS":
            artifact = Path(self.env["WINPARALLEL_ARTIFACT"])
            result.update(_finish_package(artifact, Path(self.env["WINPARALLEL_PACKAGE_DIR"])))
        elif name == "gui" and result["exit_code"] is not None:
            _check_gui_result(result, self.directory / "gui", self.workspace, digest)


def verify_workspace(
    directory: Path, output: Path | None, ghost: str, previous: Path | None,
    *, notify: Callable[[str], None] | None = None, stdin: int | None = None, expected_commit: str | None = None,
) -> tuple[Path, dict]:
    announce = notify or (lambda _message: None)
    root = directory.resolve()
    config = root / "winparallel.toml"
    commands, gui, groups, locks, wait_seconds = _configuration(config)
    if expected_commit is not None:
        if not re.fullmatch(r"(?:[a-fA-F0-9]{40}|[a-fA-F0-9]{64})", expected_commit):
            raise ValueError("expected_commit must be a full Git commit hash")
        expected_commit = expected_commit.lower()
    if previous is not None:
        if not gui:
            raise ValueError("--retest-gui requires a configured [gui] suite")
        previous = previous.resolve(strict=True)

    workspace = Workspace.open(root)
    started = datetime.now(UTC)
    run = workspace.new_run(started, output)
    report_path = run / "verification.json"
    artifact = run / "app.zip" if gui and "build" in commands else None
    package_dir = run / "package"
    if artifact:
        package_dir.mkdir()
    gui_output = run / "gui"
    env = {
        **os.environ, "WINPARALLEL_RUN_DIR": str(run), "WINPARALLEL_ARTIFACT": str(artifact) if artifact else "",
        "WINPARALLEL_PACKAGE_DIR": str(package_dir) if artifact else "",
    }
    runner = _StageRunner(workspace, run, env, stdin, expected_commit is not None)

    stages = {name: commands[name] for name in ("build", "test") if name in commands}
    if "build" in stages and "{package_dir}" in stages["build"]:
        if not artifact:
            raise ValueError("{package_dir} requires a GUI suite and a build command")
        stages["build"] = [str(package_dir) if arg == "{package_dir}" else arg for arg in stages["build"]]
    stages.update({name: group.command() for name, group in groups.items()})
    if gui:
        gui_command = [sys.executable, "-m", "winparallel"]
        gui_command.extend(["retest", str(previous)] if previous else ["run"])
        gui_command.extend([
            "--workspace", str(root), "--editor", gui["editor"], "--jobs", str(1 if locks.get("gui") else gui.get("jobs", 1)),
            "--ghost", _program(ghost, Path.cwd()), "--out", str(gui_output),
        ])
        if artifact:
            gui_command.extend(["--build", str(artifact)])
        stages["gui"] = gui_command

    results = {name: {"status": "PENDING"} for name in stages}
    report = {
        "schema": 1, "run_id": run.name, "started_utc": started.isoformat(),
        "workspace": workspace.manifest(), "config": str(config),
        "scope": "gui-failures" if previous else "full", "gui_retest_from": str(previous) if previous else None,
        "status": "RUNNING", "stages": results, "expected_commit": expected_commit,
    }
    announce(f"Verification report: {report_path}")
    write_json(report_path, report)
    problem = _commit_problem(report["workspace"]["source"], expected_commit) if expected_commit else None
    status = "BLOCKED" if problem else "PASS"
    for name, command in stages.items():
        if status != "PASS":
            results[name] = {"status": "SKIPPED"}
            continue
        names = locks.get(name, [])
        log = run / f"{name}.log"
        result = results[name] = {"command": command, "log": str(log), "exit_code": None}
        if names:
            announce(f"{name}: waiting for {', '.join(names)}")
            result.update(status="WAITING", resources=names)
            write_json(report_path, report)
        waiting = time.monotonic()
        try:
            with hold_resources(names, wait_seconds):
                if names:
                    result["resource_wait_seconds"] = round(time.monotonic() - waiting, 3)
                result["status"] = "RUNNING"
                write_json(report_path, report)
                announce(f"{name}: running ({log})")
                runner.execute(name, command, result, groups.get(name), results.get("build", {}).get("sha256"))
        except (OSError, ValueError, KeyError, TypeError) as error:
            result.update(status="BLOCKED", detail=str(error))
            with log.open("ab") as stream:
                stream.write(f"\nWinParallel: {error}\n".encode("utf-8"))
        status = result["status"]
        detail = f" ({result['detail']})" if "detail" in result else ""
        announce(f"{name}: {status}{detail}")
        write_json(report_path, report)

    if expected_commit and not problem:
        report["source_after"] = workspace.manifest()["source"]
        problem = _commit_problem(report["source_after"], expected_commit)
    if problem:
        status = "BLOCKED"
        report["detail"] = problem
        announce(problem)
    exit_code = {"PASS": 0, "FAIL": 1, "BLOCKED": 2}[status]
    report.update(status=status, exit_code=exit_code)
    write_json(report_path, report)
    announce(f"{status}  {report_path}")
    return report_path, report
