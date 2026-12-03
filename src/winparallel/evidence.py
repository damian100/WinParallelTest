import json
import time
from pathlib import Path
from uuid import uuid4


class Blocked(Exception):
    """The required test condition could not be observed."""


class Mismatch(Exception):
    """The observed application output contradicts the expected output."""


def write_json(path: Path, value: dict) -> None:
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def error_detail(error: Exception) -> str:
    if isinstance(error, ExceptionGroup):
        return " | ".join(error_detail(item) for item in error.exceptions)
    return f"{type(error).__name__}: {error}"


class Evidence:
    def __init__(self, directory: Path, session_id: str):
        self.directory = directory
        self.session_id = session_id
        self.backend: dict | None = None
        self.processes: list[dict] = []
        self.file_checks = 0
        self.window_checks = 0
        self.start = time.monotonic()

    def launched(self, pid: int, desktop: str, command: str) -> None:
        process = {"id": uuid4().hex, "session_id": self.session_id, "pid": pid,
                   "desktop": desktop, "termination_confirmed": False}
        self.processes.append(process)
        self.record("launch", process_id=process["id"], pid=pid, desktop=desktop, command=command)

    def record(self, step: str, **details) -> None:
        now = time.monotonic_ns()
        entry = {"seconds": round(now / 1e9 - self.start, 3), "monotonic_ns": now, "step": step, **details}
        with (self.directory / "steps.jsonl").open("a", encoding="utf-8") as log:
            log.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def expect_bytes(self, path: Path, expected: bytes) -> None:
        try:
            actual = path.read_bytes()
        except FileNotFoundError:
            actual = None
        self.record(
            "check_file", file=path.name, expected_hex=expected.hex(),
            observed_hex=None if actual is None else actual.hex(),
        )
        self.file_checks += 1
        if actual != expected:
            raise Mismatch(f"{path.name}: expected {expected!r}, observed {actual!r}")
