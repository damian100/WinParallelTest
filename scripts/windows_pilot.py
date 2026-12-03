"""Run the two direct Ghost baselines and the managed pilot on the same Windows PC."""

import argparse
import asyncio
import ctypes
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from ctypes import wintypes
from pathlib import Path
from uuid import uuid4
from zipfile import ZipFile

from winparallel import classic_notepad, notepad
from winparallel.evidence import write_json
from winparallel.suites import DEFAULT_EDITOR, SUITES
from winparallel.workspace import TestSession

NPP = "https://github.com/notepad-plus-plus/notepad-plus-plus/releases/download/v8.9.9.1/npp.8.9.9.1.portable.x64.zip"
GHOST = "https://github.com/NORTHTEKDevs/ghost/releases/download/v0.24.8/ghost-windows-x64.zip"
NPP_SHA256 = "cbcefa34677e10fe6dd19802f7d6b3b9860cd6de62afeaae7680e09c51b47779"
GHOST_SHA256 = "f2fc2ba6158d492efa9c2f1572e6a2b225c20675b49432643b61eac8732fa27d"


def download(url, expected, directory):
    path = directory / url.rsplit("/", 1)[1]
    with urllib.request.urlopen(url, timeout=60) as source, path.open("xb") as output:
        shutil.copyfileobj(source, output)
    with path.open("rb") as source:
        if hashlib.file_digest(source, "sha256").hexdigest() != expected:
            raise ValueError(f"SHA-256 mismatch for {path.name}")
    return path


def desktop_sample():
    if os.name != "nt":
        return None
    user32 = ctypes.windll.user32
    user32.GetForegroundWindow.restype = wintypes.HWND
    point = wintypes.POINT()
    hwnd = user32.GetForegroundWindow()
    if hwnd and user32.GetCursorPos(ctypes.byref(point)):
        return hwnd, (point.x, point.y)
    return None


def measure(command, env, directory):
    previous = desktop_sample()
    samples = focus_changes = cursor_changes = 0
    start = time.monotonic()
    with (
        (directory / "console.log").open("w", encoding="utf-8") as log,
        subprocess.Popen(command, env=env, stdout=log, stderr=subprocess.STDOUT) as proc,
    ):
        while True:
            current = desktop_sample()
            if current is not None:
                samples += 1
                if previous is not None:
                    focus_changes += current[0] != previous[0]
                    cursor_changes += current[1] != previous[1]
            previous = current
            if proc.poll() is not None:
                break
            time.sleep(0.05)
    return {
        "command_exit": proc.returncode, "wall_seconds": round(time.monotonic() - start, 3),
        "desktop_samples": samples, "focus_changes": focus_changes if samples else None,
        "cursor_changes": cursor_changes if samples else None,
    }


def compare(build, ghost, root, repeats, *, editor=DEFAULT_EDITOR):
    measurements = []
    with build.open("rb") as stream:
        build_hash = hashlib.file_digest(stream, "sha256").hexdigest()
    with ghost.open("rb") as stream:
        ghost_hash = hashlib.file_digest(stream, "sha256").hexdigest()
    experiment = {"editor": editor, "build": build.name, "build_sha256": build_hash, "ghost_sha256": ghost_hash,
                  "platform": platform.platform(), "measurements": measurements}
    modes = ["direct-1", "direct-3", "runner-3"]
    for index in range(repeats):
        env = {**os.environ, "WP_EDITOR": editor, "WP_BUILD": str(build), "WP_GHOST": str(ghost),
               "WP_EXPERIMENT_SEED": f"{root.name}-{index}"}
        env.pop("WP_RUN_DIR", None)
        # Rotate which mode runs first so every warm run doesn't favour one mode.
        for mode in modes:
            directory = root / f"{index + 1}-{mode}"
            directory.mkdir()
            if mode == "runner-3":
                command = [sys.executable, "-m", "winparallel", "run", "--editor", editor, "--build", str(build),
                           "--ghost", str(ghost), "--jobs", "3", "--workspace", str(root / "workspace"),
                           "--out", str(directory / "runs")]
            else:
                command = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
                           "--basetemp", str(directory / "work"), "--pyargs", "winparallel.pilot"]
                if mode == "direct-3":
                    command.extend(["-n", "3", "--max-worker-restart=0"])
            row = measure(command, env, directory)
            statuses = {}
            for path in directory.rglob("result.json"):
                result = json.loads(path.read_text(encoding="utf-8"))
                statuses[result["case"]] = result["status"]
            row.update(round=index + 1, mode=mode, seed=env["WP_EXPERIMENT_SEED"],
                       outcomes={case: statuses.get(case, "BLOCKED") for case in SUITES[editor].cases})
            measurements.append(row)
            write_json(root / "comparison.json", experiment)
            print(f"{mode}: {row['wall_seconds']} s, {row['outcomes']}", flush=True)
        modes = modes[1:] + modes[:1]
    incomplete = any(row["command_exit"] or set(row["outcomes"].values()) != {"PASS"} for row in measurements)
    return int(incomplete)


def trim_on_save(profile, case):
    notepad.prepare_profile(profile, case, trim_before_save=True)


def check_save_oracle(build, ghost, root, *, editor=DEFAULT_EDITOR):
    """Read the real saved file after an intentional trim and an ordinary save."""
    seed = uuid4().hex
    results = []
    for trim, name in ((True, "trim-on-save"), (False, "ordinary-save")):
        directory = root / name
        directory.mkdir()
        if editor == classic_notepad.EDITOR:
            session = TestSession.standalone("save", seed, directory, editor=editor)
            outcome = asyncio.run(classic_notepad.run_session(build, session, str(ghost), trim_before_save=trim))
        else:
            # Both controls press F9 before Save. Only the trim profile binds F9.
            setup = trim_on_save if trim else notepad.prepare_profile
            outcome = asyncio.run(notepad.run_case(
                build, str(ghost), "save", seed, directory, configure_profile=setup, before_save_key="F9",
            ))
        write_json(directory / "result.json", outcome)
        results.append(outcome)
    expected = f"winparallel-{seed}".encode()
    altered = root / "trim-on-save" / f"wp-{seed}.txt"
    caught = results[0]["status"] == "FAIL" and altered.is_file() and altered.read_bytes() == expected
    cleaned = all(result["processes"] and all(p["termination_confirmed"] for p in result["processes"])
                  for result in results)
    confirmed = caught and results[1]["status"] == "PASS" and cleaned
    write_json(root / "save-control.json", {"editor": editor, "seed": seed, "confirmed": confirmed, "cases": results})
    print(f"Save control: trim-on-save {results[0]['status']}, ordinary-save {results[1]['status']}", flush=True)
    return confirmed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--editor", choices=SUITES, default=DEFAULT_EDITOR, help="Editor suite to compare")
    parser.add_argument("--build", type=Path, help="Existing editor ZIP (default: use the suite's reference build)")
    parser.add_argument("--ghost", type=Path, help="Existing ghost-mcp.exe (default: fetch the pinned release)")
    parser.add_argument("--out", type=Path, default=Path("runs"))
    parser.add_argument("--repeat", type=int, default=1)
    args = parser.parse_args()
    if os.name != "nt":
        parser.error("The native desktop pilot requires Windows")
    if args.repeat < 1:
        parser.error("--repeat must be at least 1")
    with tempfile.TemporaryDirectory(prefix="wp-download-") as temporary:
        folder = Path(temporary)
        if args.build:
            build = args.build.resolve(strict=True)
        elif args.editor == classic_notepad.EDITOR:
            build = folder / "classic-notepad.zip"
            classic_notepad.snapshot_system_build(build)
        else:
            build = download(NPP, NPP_SHA256, folder)
        if args.ghost:
            ghost = args.ghost.resolve(strict=True)
        else:
            with ZipFile(download(GHOST, GHOST_SHA256, folder)) as archive:
                ghost = Path(archive.extract("ghost-mcp.exe", folder))
        root = args.out.resolve() / f"comparison-{uuid4().hex}"
        root.mkdir(parents=True)
        print(root, flush=True)
        comparison_exit = compare(build, ghost, root, args.repeat, editor=args.editor)
        control_passed = check_save_oracle(build, ghost, root, editor=args.editor)
        return comparison_exit or int(not control_passed)


if __name__ == "__main__":
    raise SystemExit(main())
