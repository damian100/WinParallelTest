"""Select CTest cases and verify the evidence from this invocation."""

import os
import re
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path
from xml.etree import ElementTree


@dataclass(frozen=True)
class CTestGroup:
    build_dir: Path
    configuration: str | None
    required: tuple[str, ...]

    def command(self) -> list[str]:
        command = ["ctest", "--test-dir", str(self.build_dir), "--output-on-failure"]
        if self.configuration:
            command.extend(["-C", self.configuration])
        if self.required:
            pattern = "|".join(re.escape(name) for name in self.required)
            command.extend(["-R", f"^({pattern})$"])
        return command


def check_source(build_dir: Path, root: Path) -> None:
    build_dir = build_dir.resolve()
    if not build_dir.is_relative_to(root) or not build_dir.is_dir():
        raise ValueError(f"CTest requires an existing build directory in this worktree: {build_dir}")
    cache = build_dir / "CMakeCache.txt"
    if cache.is_file():
        for line in cache.read_text(encoding="utf-8-sig", errors="replace").splitlines():
            field, _, value = line.partition("=")
            if field == "CMAKE_HOME_DIRECTORY:INTERNAL" and not Path(value).resolve().is_relative_to(root):
                raise ValueError(f"CTest cache belongs to a different source checkout: {value}")
            if field == "CMAKE_CACHEFILE_DIR:INTERNAL" and Path(value).resolve() != build_dir:
                raise ValueError(f"CTest cache belongs to a different build directory: {value}")


def read_groups(table: dict, root: Path) -> dict[str, CTestGroup]:
    groups = {}
    if not isinstance(table, dict):
        raise ValueError("ctest must contain named tables, for example [ctest.host]")
    for name, options in table.items():
        if (not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", name) or not isinstance(options, dict)
                or options.keys() - {"build_dir", "configuration", "required"}):
            raise ValueError(f"Invalid [ctest.{name}] group or setting")
        build_dir = options.get("build_dir", "build")
        if not isinstance(build_dir, str) or not build_dir:
            raise ValueError(f"ctest.{name}.build_dir must name a directory in the worktree")
        configuration = options.get("configuration")
        if configuration is not None and (not isinstance(configuration, str) or not configuration):
            raise ValueError(f"ctest.{name}.configuration must name a build configuration")
        required = options.get("required", [])
        if (not isinstance(required, list) or not all(isinstance(case, str) and case for case in required)
                or len(required) != len(set(required)) or ("required" in options and not required)):
            raise ValueError(f"ctest.{name}.required must contain unique, nonempty CTest names")
        groups[f"ctest.{name}"] = CTestGroup(root / build_dir, configuration, tuple(required))
    return groups


def junit_command(command: list[str], root: Path, evidence: Path, *, check_worktree: bool) -> tuple[list[str], Path | None]:
    """Capture private JUnit evidence and preserve an explicitly requested output."""
    rewritten = [command[0]]
    build_dir = root
    requested = None
    arguments = iter(command[1:])
    for argument in arguments:
        option, separator, value = argument.partition("=")
        if option not in ("--test-dir", "--output-junit"):
            rewritten.append(argument)
            continue
        if not separator:
            value = next(arguments, "")
        if not value:
            raise ValueError(f"{option} requires a path")
        if option == "--test-dir":
            build_dir = root / value
            rewritten.extend([option, value])
        else:
            requested = value
    rewritten.extend(["--output-junit", str(evidence)])
    if check_worktree:
        check_source(build_dir, root)
    return rewritten, (build_dir / requested).resolve() if requested is not None else None


def _case_status(case: ElementTree.Element) -> str:
    status = case.get("status", "").casefold()
    if case.find("skipped") is not None or status in {"notrun", "disabled", "skipped"}:
        return "SKIPPED"
    if case.find("failure") is not None or case.find("error") is not None or status in {"fail", "failed", "error"}:
        return "FAIL"
    return "PASS" if status in {"", "run", "passed"} else "BLOCKED"


def assess(result: dict, evidence: Path, required: tuple[str, ...], requested: Path | None) -> None:
    result["junit"] = str(evidence)
    result["required"] = list(required)
    if result["exit_code"] is None:
        return
    try:
        suite = ElementTree.parse(evidence).getroot()
    except ElementTree.ParseError as error:
        raise ValueError(f"Invalid CTest JUnit evidence: {error}") from error
    if suite.tag not in {"testsuite", "testsuites"}:
        raise ValueError(f"Unexpected CTest JUnit document: {suite.tag}")
    cases = {}
    for case in suite.iter("testcase"):
        name = case.get("name")
        if not name or name in cases:
            raise ValueError(f"Missing or duplicate CTest case name: {name!r}")
        cases[name] = _case_status(case)
    if suite.get("tests") is not None and int(suite.attrib["tests"]) != len(cases):
        raise ValueError("CTest JUnit total disagrees with the number of case records")
    missing = sorted(set(required) - cases.keys())
    counts = {s: sum(outcome == s for outcome in cases.values()) for s in ("PASS", "FAIL", "SKIPPED", "BLOCKED")}
    result.update(cases=cases, counts=counts, missing=missing)
    if requested and requested != evidence:
        requested.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=requested.parent, delete=False) as stream:
            staged = Path(stream.name)
        try:
            shutil.copyfile(evidence, staged)
            os.replace(staged, requested)
        finally:
            staged.unlink(missing_ok=True)
    if counts["FAIL"]:
        result.update(status="FAIL", detail="CTest reported failed cases")
    elif not cases or missing or counts["SKIPPED"] or counts["BLOCKED"]:
        result.update(status="BLOCKED", detail="CTest did not execute and pass all selected cases")
    elif any(int(suite.get(key, "0")) > 0 for key in ("failures", "errors", "skipped", "disabled")):
        result.update(status="BLOCKED", detail="CTest summary disagrees with the case evidence")
    elif result["exit_code"] != 0:
        result.update(status="BLOCKED", detail="CTest exit code disagrees with the case evidence")
