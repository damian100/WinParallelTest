import asyncio
import json
import subprocess
import sys
from datetime import timedelta
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


def test_mcp_discovers_tools_and_returns_each_worktrees_verification(tmp_path):
    worktrees = [tmp_path / "feature a", tmp_path / "feature b"]
    main, feature = worktrees
    subprocess.run(["git", "init", "-q", "-b", "main", str(main)], check=True)
    subprocess.run(["git", "-C", str(main), "-c", "user.name=WinParallel", "-c", "user.email=winparallel@example.invalid",
                    "commit", "-q", "--allow-empty", "-m", "fixture"], check=True)
    subprocess.run(["git", "-C", str(main), "worktree", "add", "-q", "-b", "feature", str(feature)], check=True)
    commit = subprocess.check_output(["git", "-C", str(main), "rev-parse", "HEAD"], text=True).strip()
    for root, exit_code in zip(worktrees, [0, 1], strict=True):
        check_command = f"import sys; assert sys.stdin.read() == ''; raise SystemExit({exit_code})"
        command = json.dumps(["{python}", "-c", check_command])
        (root / "winparallel.toml").write_text(
            f"[commands]\ntest = {command}\n", encoding="utf-8",
        )

    async def check():
        parameters = StdioServerParameters(command=sys.executable, args=["-m", "winparallel.mcp_server"])
        async with (
            stdio_client(parameters) as (reader, writer),
            ClientSession(reader, writer, read_timeout_seconds=timedelta(seconds=20)) as client,
        ):
            await client.initialize()
            assert {tool.name for tool in (await client.list_tools()).tools} == {"verify_workspace", "retest_gui"}
            results = await asyncio.gather(*(
                client.call_tool("verify_workspace", {"workspace": str(root)}) for root in worktrees
            ))
            for root, result, status in zip(worktrees, results, ["PASS", "FAIL"], strict=True):
                assert not result.isError
                outcome = result.structuredContent
                assert outcome["workspace"] == str(root) and outcome["status"] == status
                report_path = Path(outcome["report"])
                assert report_path.is_relative_to(root / "runs")
                report = json.loads(report_path.read_text(encoding="utf-8"))
                assert report["workspace"]["source"]["commit"] == commit
                assert report["stages"]["test"]["log"] == outcome["stages"]["test"]["log"]

    asyncio.run(check())
