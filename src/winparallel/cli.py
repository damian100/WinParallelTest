import argparse
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path
from uuid import uuid4

from . import classic_notepad
from .evidence import write_json
from .notepad import new_seed
from .reports import summarize
from .suites import DEFAULT_EDITOR, SUITES
from .workspace import Workspace


def failed_inputs(path: Path) -> tuple[str, dict[str, str], dict]:
    previous = json.loads(path.read_text(encoding="utf-8"))
    editor = previous.get("editor", DEFAULT_EDITOR)
    suite = SUITES.get(editor)
    if suite is None:
        raise ValueError(f"The report uses an unsupported editor: {editor!r}")
    if previous["schema"] not in (1, 2) or previous["suite_version"] != suite.SUITE_VERSION:
        raise ValueError("The report uses a different suite version")
    seeds = {}
    for result in previous["cases"]:
        if result["status"] == "FAIL":
            case, seed = result["case"], result["seed"]
            if case not in suite.CASES or case in seeds or not re.fullmatch(r"[0-9a-f]{32}", seed):
                raise ValueError("Invalid case or seed in the source report")
            seeds[case] = seed
    if not seeds:
        raise ValueError("The source report contains no FAIL cases to retest")
    return editor, seeds, {
        "report": str(path.resolve()), "build_sha256": previous["build"]["sha256"],
        "workspace_id": previous.get("workspace", {}).get("id"), "run_id": previous.get("run_id"),
    }


def run_tests(args) -> int:
    parent = None
    editor = args.editor or DEFAULT_EDITOR
    if args.command == "retest":
        editor, seeds, parent = failed_inputs(args.report)
        if args.editor is not None and args.editor != editor:
            raise ValueError(f"The source report targets {editor}, but --editor selects {args.editor}")
    else:
        cases = args.case or SUITES[editor].CASES
        invalid = set(cases).difference(SUITES[editor].CASES)
        if invalid:
            raise ValueError(f"{editor} does not support these cases: {', '.join(sorted(invalid))}")
        seeds = {case: new_seed(case) for case in cases}
    if args.build is None and editor != classic_notepad.EDITOR:
        raise ValueError("--build is required for Notepad++")

    workspace = Workspace.open(args.workspace)
    if args.build is not None:
        build = workspace.import_build(args.build)
    else:
        with tempfile.TemporaryDirectory(prefix="wp-classic-") as temporary:
            archive = Path(temporary) / "classic-notepad.zip"
            source = classic_notepad.snapshot_system_build(archive)
            build = workspace.import_build(archive, source=source, origin="windows-system")
    server = shutil.which(args.ghost) or args.ghost
    started = datetime.now(UTC)
    run = workspace.new_run(started, args.out)
    request = {
        "schema": 2, "editor": editor, "suite_version": SUITES[editor].SUITE_VERSION,
        "run_id": run.name, "started_utc": started.isoformat(),
        "workspace": workspace.manifest(), "build": build.manifest(), "seeds": seeds, "parent": parent,
        "sessions": {case: uuid4().hex for case in seeds},
        "platform": platform.platform(), "jobs": args.jobs, "ghost": server,
        "versions": {name: version(name) for name in ("winparallel", "pytest", "pytest-xdist", "mcp")},
    }
    write_json(run / "request.json", request)
    env = {
        **os.environ, "WP_EDITOR": editor, "WP_BUILD": str(build.archive),
        "WP_GHOST": server, "WP_RUN_DIR": str(run),
    }
    pilot = Path(__file__).with_name("pilot.py")
    command = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"]
    if args.jobs > 1:
        command.extend(["-n", str(min(args.jobs, len(seeds))), "--max-worker-restart=0"])
    command.extend(f"{pilot}::test_document[{case}]" for case in seeds)
    print(f"Workspace: {workspace.id}\nRun directory: {run}", flush=True)
    start = time.monotonic()
    try:
        code = subprocess.run(command, env=env, check=False).returncode
    except KeyboardInterrupt:
        code = 2
    return summarize(run, request, code, time.monotonic() - start)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Windows editor GUI regression tests")
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="Test an editor in isolated sessions")
    case_names = sorted({case for suite in SUITES.values() for case in suite.CASES})
    run.add_argument("--case", choices=case_names, action="append", help="Select a case (repeatable)")
    retest = commands.add_parser("retest", help="Repeat FAIL cases from a prior report")
    retest.add_argument("report", type=Path)
    for command in (run, retest):
        command.add_argument("--editor", choices=SUITES, help="Editor suite (defaults to Notepad++ for a new run)")
        command.add_argument("--build", type=Path, help="Editor ZIP (classic Notepad can use the installed executable)")
        command.add_argument("--ghost", default=os.environ.get("WP_GHOST", "ghost-mcp"), help="Ghost stdio server executable")
        command.add_argument("--jobs", choices=(1, 2, 3), type=int, default=3)
        command.add_argument("--workspace", type=Path, default=Path.cwd(), help="Source checkout or local test workspace")
        command.add_argument("--out", type=Path, help="Report directory (default: WORKSPACE/runs)")
    args = parser.parse_args(argv)
    try:
        return run_tests(args)
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.exit(2, f"winparallel: {error}\n")
