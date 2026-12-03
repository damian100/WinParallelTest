"""Filesystem ownership for imported builds and managed test runs."""

import hashlib
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from uuid import UUID, uuid4
from zipfile import is_zipfile


def _publish_directory(staged: Path, target: Path) -> bool:
    """Publish a populated directory atomically. Another publisher may have won."""
    try:
        staged.rename(target)
    except OSError:
        if not target.is_dir():
            raise
        return False
    return True


def file_digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _git(root: Path, *args: str) -> str | None:
    try:
        result = subprocess.run(
            ["git", "--no-optional-locks", "-C", str(root), *args], stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            encoding="utf-8", errors="replace", check=False, timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return result.stdout.strip() if result.returncode == 0 else None


@dataclass(frozen=True)
class Build:
    workspace_id: str
    sha256: str
    original: Path
    archive: Path
    origin: str = "import"

    def manifest(self) -> dict:
        return {
            "workspace_id": self.workspace_id, "sha256": self.sha256, "file": str(self.original),
            "artifact": str(self.archive), "origin": self.origin, "source_commit": None,
        }


@dataclass(frozen=True)
class Workspace:
    root: Path
    id: str

    @classmethod
    def open(cls, directory: Path):
        root = directory.resolve()
        state = root / ".winparallel"
        state.mkdir(parents=True, exist_ok=True)
        identity = state / "identity"
        if not identity.is_dir():
            with tempfile.TemporaryDirectory(dir=state) as temporary:
                staged = Path(temporary) / "identity"
                staged.mkdir()
                (staged / "id").write_text(uuid4().hex, encoding="ascii")
                _publish_directory(staged, identity)
        workspace_id = UUID((identity / "id").read_text(encoding="ascii")).hex
        return cls(root, workspace_id)

    @property
    def state(self) -> Path:
        return self.root / ".winparallel"

    def manifest(self) -> dict:
        git_root = _git(self.root, "rev-parse", "--show-toplevel") if (self.root / ".git").exists() else None
        status = _git(self.root, "status", "--porcelain", "--untracked-files=normal", "--ignore-submodules=none") if git_root else None
        return {
            "id": self.id, "root": str(self.root),
            "source": {
                "directory": str(self.root), "kind": "git" if git_root else "directory", "git_root": git_root,
                "commit": _git(self.root, "rev-parse", "--verify", "HEAD") if git_root else None,
                "branch": _git(self.root, "symbolic-ref", "--short", "-q", "HEAD") if git_root else None,
                "dirty": bool(status) if status is not None else None,
            },
            "runtime_root": str(self.state / "runtime"),
        }

    def import_build(self, path: Path, *, source: Path | None = None, origin: str = "import") -> Build:
        original = path.resolve(strict=True)
        builds = self.state / "builds"
        builds.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=builds) as temporary:
            staged = Path(temporary) / "entry"
            staged.mkdir()
            archive = staged / "artifact.zip"
            shutil.copyfile(original, archive)
            if not is_zipfile(archive):
                raise ValueError("The build is not a portable ZIP archive")
            digest = file_digest(archive)
            target = builds / digest
            published = _publish_directory(staged, target)
            artifact = target / "artifact.zip"
            if not published and file_digest(artifact) != digest:
                raise ValueError(f"The registered build does not match its SHA-256: {artifact}")
        return Build(self.id, digest, source if source is not None else original, artifact, origin)

    def new_run(self, started: datetime, output: Path | None) -> Path:
        root = output.resolve() if output is not None else self.root / "runs"
        run = root / (started.strftime("%Y%m%dT%H%M%SZ-") + uuid4().hex)
        run.mkdir(parents=True)
        return run


@dataclass(frozen=True)
class TestSession:
    id: str
    case: str
    seed: str
    directory: Path
    runtime_root: Path
    workspace_id: str | None = None
    build_sha256: str | None = None
    run_id: str | None = None
    editor: str | None = None

    @classmethod
    def from_request(cls, request: dict, run: Path, case: str):
        if request["workspace"]["id"] != request["build"]["workspace_id"]:
            raise ValueError("The requested build belongs to a different workspace")
        return cls(
            request["sessions"][case], case, request["seeds"][case], run / case,
            Path(request["workspace"]["runtime_root"]), request["workspace"]["id"], request["build"]["sha256"],
            request["run_id"], request.get("editor"),
        )

    @classmethod
    def standalone(cls, case: str, seed: str, directory: Path, *, editor: str | None = None):
        return cls(uuid4().hex, case, seed, directory, directory, editor=editor)

    def identity(self) -> dict:
        identity = {
            "workspace_id": self.workspace_id, "build_sha256": self.build_sha256,
            "run_id": self.run_id, "session_id": self.id,
        }
        if self.editor is not None:
            identity["editor"] = self.editor
        return identity
