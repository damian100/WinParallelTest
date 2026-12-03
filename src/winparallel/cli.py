import argparse
import hashlib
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
from zipfile import is_zipfile

from .evidence import write_json
from .notepad import CASES, SUITE_VERSION, new_seed


def failed_inputs(path: Path) -> tuple[dict[str, str], dict]:
    previous = json.loads(path.read_text(encoding="utf-8"))
    if previous["schema"] != 1 or previous["suite_version"] != SUITE_VERSION:
        raise ValueError("The report uses a different suite version")
    seeds = {}
    for result in previous["cases"]:
        if result["status"] == "FAIL":
            case, seed = result["case"], result["seed"]
            if case not in CASES or case in seeds or not re.fullmatch(r"[0-9a-f]{32}", seed):
                raise ValueError("Invalid case or seed in the source report")
            seeds[case] = seed
    if not seeds:
        raise ValueError("The source report contains no FAIL cases to retest")
    return seeds, {"report": str(path.resolve()), "build_sha256": previous["build"]["sha256"]}


def summarize(run: Path, request: dict, pytest_code: int, seconds: float) -> int:
    results = []
    for case, seed in request["seeds"].items():
        path = run / case / "result.json"
        try:
            result = json.loads(path.read_text(encoding="utf-8"))
            if (result["case"], result["seed"]) != (case, seed) or result["status"] not in {"PASS", "FAIL", "BLOCKED"}:
                raise ValueError("Result identity or outcome does not match this request")
        except (OSError, ValueError, KeyError, TypeError) as error:
            result = {"case": case, "seed": seed, "status": "BLOCKED", "detail": f"No valid worker result: {error}"}
            path.parent.mkdir(exist_ok=True)
            write_json(path, result)
        results.append(result)
    counts = {key: sum(r["status"] == key for r in results) for key in ("PASS", "FAIL", "BLOCKED")}
    expected_pytest_code = 1 if counts["FAIL"] or counts["BLOCKED"] else 0
    if pytest_code != expected_pytest_code:
        exit_code = 2
    elif counts["FAIL"]:
        exit_code = 1
    else:
        exit_code = 2 if counts["BLOCKED"] else 0
    report = {**request, "cases": results, "counts": counts, "seconds": round(seconds, 3),
              "pytest_exit_code": pytest_code, "exit_code": exit_code}
    write_json(run / "report.json", report)
    backends = sorted({f"{r['backend']['name']} {r['backend']['version']}" for r in results if r.get("backend")})
    lines = [
        "# WinParallel", "", f"빌드 SHA-256 `{request['build']['sha256']}`", "",
        f"{request.get('platform', '')} · {', '.join(backends) or '백엔드 미확인'}", "",
        f"PASS {counts['PASS']} · FAIL {counts['FAIL']} · BLOCKED {counts['BLOCKED']} · {seconds:.2f}초",
        "", "| 케이스 | 결과 | 증거 |", "|---|---|---|",
    ]
    for result in results:
        case = result["case"]
        links = [f"[판정]({case}/result.json)"]
        for name in ("steps.jsonl", "failure.png"):
            if (run / case / name).is_file():
                links.append(f"[{name}]({case}/{name})")
        outcome = f"FAIL → {result['status']}" if request["parent"] else result["status"]
        lines.append(f"| {case} | {outcome} | {' · '.join(links)} |")
    if request["parent"]:
        lines.extend(["", f"이전 빌드 SHA-256 `{request['parent']['build_sha256']}`"])
    if pytest_code != expected_pytest_code:
        lines.extend(["", f"pytest 종료 코드 {pytest_code}. 실행 상태를 확인해야 합니다."])
    (run / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"PASS {counts['PASS']}  FAIL {counts['FAIL']}  BLOCKED {counts['BLOCKED']}\n{run / 'report.json'}", flush=True)
    return exit_code


def run_tests(args) -> int:
    parent = None
    if args.command == "retest":
        seeds, parent = failed_inputs(args.report)
    else:
        seeds = {case: new_seed(case) for case in (args.case or CASES)}
    build = args.build.resolve(strict=True)
    if not build.is_file():
        raise ValueError("Provide a Notepad++ portable ZIP file")
    server = shutil.which(args.ghost) or args.ghost
    started = datetime.now(UTC)
    with tempfile.TemporaryDirectory(prefix="wp-build-") as temporary:
        # Hash and launch from the same immutable input, even if a new build is produced concurrently.
        snapshot = Path(temporary) / "build.zip"
        shutil.copyfile(build, snapshot)
        if not is_zipfile(snapshot):
            raise ValueError("The build is not a ZIP archive")
        with snapshot.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        run = args.out.resolve() / (started.strftime("%Y%m%dT%H%M%SZ-") + uuid4().hex)
        run.mkdir(parents=True)
        request = {
            "schema": 1, "suite_version": SUITE_VERSION, "started_utc": started.isoformat(),
            "build": {"file": str(build), "sha256": digest}, "seeds": seeds, "parent": parent,
            "platform": platform.platform(), "jobs": args.jobs, "ghost": server,
            "versions": {name: version(name) for name in ("winparallel", "pytest", "pytest-xdist", "mcp")},
        }
        write_json(run / "request.json", request)
        env = {**os.environ, "WP_BUILD": str(snapshot), "WP_GHOST": server, "WP_RUN_DIR": str(run)}
        pilot = Path(__file__).with_name("pilot.py")
        command = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"]
        if args.jobs > 1:
            command.extend(["-n", str(min(args.jobs, len(seeds))), "--max-worker-restart=0"])
        command.extend(f"{pilot}::test_document[{case}]" for case in seeds)
        print(f"Run directory: {run}", flush=True)
        start = time.monotonic()
        try:
            code = subprocess.run(command, env=env, check=False).returncode
        except KeyboardInterrupt:
            code = 2
        return summarize(run, request, code, time.monotonic() - start)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Notepad++ GUI regression pilot")
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="Test a portable build in fresh profiles")
    run.add_argument("--case", choices=CASES, action="append", help="Select a case (repeatable)")
    retest = commands.add_parser("retest", help="Repeat FAIL cases from a prior report")
    retest.add_argument("report", type=Path)
    for command in (run, retest):
        command.add_argument("--build", required=True, type=Path, help="Path to the portable Notepad++ ZIP")
        command.add_argument("--ghost", default=os.environ.get("WP_GHOST", "ghost-mcp"), help="Ghost stdio server executable")
        command.add_argument("--jobs", choices=(1, 2, 3), type=int, default=3)
        command.add_argument("--out", type=Path, default=Path("runs"))
    args = parser.parse_args(argv)
    try:
        return run_tests(args)
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.exit(2, f"winparallel: {error}\n")
