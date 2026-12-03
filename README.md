# WinParallel

[![Windows pilot](https://github.com/damian100/WinParallelTest/actions/workflows/windows-pilot.yml/badge.svg?event=pull_request)](https://github.com/damian100/WinParallelTest/actions/workflows/windows-pilot.yml) · [한국어 사용 가이드](README.ko.md)

**WinParallel runs real Windows GUI tests in parallel and replays failed cases against a new build.** Each GUI case gets its own app copy, working files, and hidden Windows desktop. The included editor tests invoke Save, wait for the modified indicator to clear, and read the file back from disk.

## Try it with Notepad++

Open PowerShell in the repository root on a signed-in Windows x64 machine. WinParallel supports Python 3.12 and later. These commands use 3.12.

```powershell
py -3.12 -m venv .venv
$wpPython = (Resolve-Path '.\.venv\Scripts\python.exe').Path
& $wpPython -m pip install -e .
& $wpPython .\scripts\windows_pilot.py
```

The pilot downloads portable Notepad++ and the Ghost desktop backend, then verifies both downloads against pinned SHA-256 hashes. It runs the same three inputs directly with Ghost and pytest using one and three workers, then with WinParallel using three workers.

| Case | What must happen to the file |
| --- | --- |
| `save` | The unique marker reaches disk with both trailing spaces intact. |
| `convert-lf` | Every CRLF becomes LF and the document text stays intact. |
| `cancel-save-as` | Cancelling the dialog leaves the file untouched. A subsequent Save writes the edit. |

All three cases should pass. The pilot then runs a separate experiment with the same build and input. One profile strips the two trailing spaces before saving. A successful pilot ends with this line.

```text
Save control: trim-on-save FAIL, ordinary-save PASS
```

That `FAIL` means the byte comparison caught the missing `20 20` at the end of the file. Open `save-control.json` in the printed output directory to see both verdicts and `"confirmed": true`. The adjacent `comparison.json` records each worker configuration, its outcomes, and elapsed time.

**Prefer classic Windows Notepad?** With the classic Windows component installed, run the command below in the same PowerShell window. Its `preserve-lf` case checks that an existing LF file keeps its line endings after an edit. The suite supports English and Korean menus.

```powershell
& $wpPython .\scripts\windows_pilot.py --editor classic-notepad
```

## Test your own project

Put a `winparallel.toml` in the project root. The smallest manifest runs a single command. This is the one WinParallel uses for its own test suite.

```toml
[commands]
test = ["{python}", "-m", "pytest", "-q"]
```

From that project’s root, run the verifier with the Python environment you set up above.

```powershell
& $wpPython -m winparallel verify --workspace .
```

For a CMake desktop app, start with the example that packages an executable, checks four named CTest cases, and opens and closes the **Find action** dialog with F1 and Escape. Its manifest also shows how worktrees share a lock for tests that need the host desktop. [Manifest](examples/damian-host/winparallel.toml) · [Build script](examples/damian-host/tools/winparallel/build-host.ps1) · [GUI case](examples/damian-host/winparallel_damian_gui.py)

WinParallel reads each CTest case from its JUnit report. A skipped or missing required case is `BLOCKED` even when CTest exits with `0`.

## Parallel worktrees with Codex

Register the local MCP server once using the absolute Python path from the quick start. For project GUI checks, make `ghost-mcp.exe` available on the server’s `PATH` or pass `--env 'WP_GHOST=C:\tools\ghost\ghost-mcp.exe'` before `--` with the path to your copy.

```powershell
codex mcp add winparallel -- $wpPython -m winparallel.mcp_server
```

1. **Assign a worktree.** The main session creates a Git worktree for each feature and gives its absolute path to the agent responsible.
2. **Test and repair.** Each agent calls `verify_workspace(workspace)` in its own worktree. After fixing a GUI failure, it passes `stages.gui.report` to `retest_gui(workspace, gui_report)` to replay the failed inputs on a fresh build. It then runs the full suite.
3. **Verify the integration.** The main session merges the features and calls `verify_workspace(workspace, expected_commit)` with the full integration commit SHA. WinParallel checks the worktree is clean and at that commit both before and after the run.

## Read a failure

Start with the first unsuccessful stage in `runs/<run-id>/verification.json`. It points to the stage log and, for GUI runs, a `report.json` with the build hash and case verdicts.

| Evidence | What to look for |
| --- | --- |
| `<case>/result.json` | The case verdict, the reason, and the input seed for replay |
| `<case>/steps.jsonl` | The sequence of window actions and, for file checks, `expected_hex` beside `observed_hex` |
| `<case>/ghost.stderr.log` | Backend startup or communication errors |
| `<case>/failure.png` | The owned window at failure time, when a capture was available |

After fixing a GUI failure, use the original verification report to replay just the `FAIL` cases on the new build. Once they pass, run the full `verify` again.

```powershell
$previous = Get-Content -Raw -LiteralPath (Read-Host 'Path to the failed verification.json') | ConvertFrom-Json
& $wpPython -m winparallel verify --workspace . --retest-gui $previous.stages.gui.report
```

`verify` exits with `0` for `PASS`, `1` for `FAIL`, and `2` for `BLOCKED`.

Pull requests run pytest and both editor pilots on Windows Server 2022, with three rounds per editor. To inspect a CI run, download `windows-pilot-results` for Notepad++ or `windows-classic-notepad-results` for classic Notepad. [Windows CI runs](https://github.com/damian100/WinParallelTest/actions/workflows/windows-pilot.yml) · [Workflow definition](.github/workflows/windows-pilot.yml)
