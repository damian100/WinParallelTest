import json
from pathlib import Path
from uuid import uuid4

from .evidence import write_json
from .workspace import TestSession


def summarize(run: Path, request: dict, pytest_code: int, seconds: float) -> int:
    results = []
    for case, seed in request["seeds"].items():
        path = run / case / "result.json"
        identity = TestSession.from_request(request, run, case).identity() if request.get("schema") == 2 else {}
        try:
            result = json.loads(path.read_text(encoding="utf-8"))
            if (result["case"], result["seed"]) != (case, seed) or result["status"] not in {"PASS", "FAIL", "BLOCKED"}:
                raise ValueError("Result identity or outcome does not match this request")
            if any(result.get(key) != value for key, value in identity.items()):
                raise ValueError("Result belongs to another workspace, build, run, or test session")
        except (OSError, ValueError, KeyError, TypeError) as error:
            result = {**identity, "case": case, "seed": seed, "status": "BLOCKED", "detail": f"No valid worker result: {error}"}
            path.parent.mkdir(exist_ok=True)
            if path.is_file():
                rejected = path.with_name(f"rejected-{uuid4().hex}.json")
                path.rename(rejected)
                result["rejected_file"] = rejected.name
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
    if workspace := request.get("workspace"):
        lines[2:2] = [f"Workspace `{workspace['id']}` · Run `{request['run_id']}`", ""]
    if editor := request.get("editor"):
        lines[2:2] = [f"편집기 `{editor}`", ""]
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
