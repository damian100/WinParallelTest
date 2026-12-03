"""Exclusive stage resources shared by cooperating local WinParallel processes."""

import errno
import hashlib
import math
import os
import time
from contextlib import ExitStack, contextmanager
from pathlib import Path

if os.name == "nt":
    import msvcrt
else:
    import fcntl


def read_resources(table: dict, stages: set[str]) -> tuple[dict[str, list[str]], float]:
    if not isinstance(table, dict) or table.keys() - stages - {"wait_seconds"}:
        raise ValueError("[resources] keys must name configured stages or wait_seconds")
    timeout = table.get("wait_seconds", 300)
    if type(timeout) not in (int, float) or not math.isfinite(timeout) or timeout < 0:
        raise ValueError("resources.wait_seconds must be a finite, nonnegative number")
    resources = {}
    for stage, names in table.items():
        if stage == "wait_seconds":
            continue
        if not isinstance(names, list) or not all(isinstance(name, str) and name.strip() for name in names):
            raise ValueError(f"Resources for {stage} must be an array of resource names")
        resources[stage] = sorted({name.strip().casefold() for name in names})
    return resources, timeout


@contextmanager
def hold_resources(names: list[str], timeout: float):
    if not names:
        yield
        return
    directory = Path(os.environ.get("WINPARALLEL_LOCK_DIR", Path.home() / ".winparallel" / "locks"))
    if not directory.is_absolute():
        raise ValueError("WINPARALLEL_LOCK_DIR must be an absolute shared directory")
    directory.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + timeout
    # Closing the handle releases the OS lock, including after a process exit.
    # Keep the files: replacing a locked inode would create a second, independent lock.
    with ExitStack() as locks:
        for name in sorted(set(names)):
            digest = hashlib.sha256(name.encode("utf-8")).hexdigest()
            handle = locks.enter_context((directory / f"{digest}.lock").open("a+b"))
            handle.seek(0)
            while True:
                try:
                    if os.name == "nt":
                        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                    else:
                        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except OSError as error:
                    if error.errno not in {errno.EACCES, errno.EAGAIN, errno.EDEADLK}:
                        raise
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError(f"Resource still in use: {name}") from error
                    time.sleep(min(0.1, remaining))
        yield
