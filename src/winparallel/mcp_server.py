"""Expose configured WinParallel worktree checks over local MCP stdio."""

import asyncio
import os
import subprocess
from pathlib import Path
from typing import Any, NotRequired, TypedDict

from mcp.server.fastmcp import FastMCP

from .verify import verify_workspace as run_verification


mcp = FastMCP(
    "WinParallel",
    instructions=(
        "Run the build, functional tests, and Windows GUI checks declared in a trusted project's "
        "winparallel.toml. Give each agent its assigned absolute local worktree path. Check CTest case "
        "outcomes and stage evidence. After a GUI fix use retest_gui on the original failed inputs. "
        "Use verify_workspace with expected_commit for the full feature or integration check."
    ),
)


class VerificationResult(TypedDict):
    workspace: str
    status: str
    exit_code: int
    scope: NotRequired[str | None]
    report: NotRequired[str | None]
    stages: NotRequired[dict[str, dict[str, Any]] | None]
    source: NotRequired[dict[str, Any] | None]
    expected_commit: NotRequired[str | None]
    detail: NotRequired[str | None]


def _verify(workspace: str, gui_report: str | None = None, expected_commit: str | None = None) -> VerificationResult:
    root = Path(workspace)
    previous = Path(gui_report) if gui_report is not None else None
    try:
        if not root.is_absolute():
            raise ValueError("workspace must be an absolute path to the assigned worktree")
        if previous is not None and not previous.is_absolute():
            raise ValueError("gui_report must be the absolute path to the prior GUI report.json")
        report_path, report = run_verification(
            root, None, os.environ.get("WP_GHOST", "ghost-mcp"), previous, stdin=subprocess.DEVNULL,
            expected_commit=expected_commit,
        )
    except (OSError, ValueError, KeyError, TypeError) as error:
        return {"workspace": workspace, "status": "BLOCKED", "exit_code": 2, "detail": str(error)}

    return {
        "workspace": report["workspace"]["root"], "status": report["status"], "exit_code": report["exit_code"],
        "scope": report["scope"], "report": str(report_path),
        "source": report["workspace"]["source"], "expected_commit": report["expected_commit"], "detail": report.get("detail"),
        "stages": {
            name: {key: value for key, value in result.items() if key != "command"}
            for name, result in report["stages"].items()
        },
    }


@mcp.tool()
async def verify_workspace(workspace: str, expected_commit: str | None = None) -> VerificationResult:
    """Build and run all configured checks in the assigned absolute worktree path.

    The worktree must contain its project's winparallel.toml. Returns the verdict, stage logs,
    and verification.json path. Supply the full expected_commit for a clean, committed
    feature or integration result. Required CTest skips and missing cases block that result.
    """
    return await asyncio.to_thread(_verify, workspace, expected_commit=expected_commit)


@mcp.tool()
async def retest_gui(workspace: str, gui_report: str) -> VerificationResult:
    """Build again and repeat GUI FAIL cases with their original inputs.

    Pass the assigned absolute worktree path and the prior stages.gui.report path. After
    the focused retest passes, call verify_workspace to check the full project suite.
    """
    return await asyncio.to_thread(_verify, workspace, gui_report)


if __name__ == "__main__":
    mcp.run(transport="stdio")
