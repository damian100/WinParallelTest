# WinParallel development

- Work from the assigned worktree. Use a Python 3.12+ environment with `python -m pip install -e .` run from that worktree.
- Run `python -m winparallel verify --workspace .` for changes to the code. Read the resulting `verification.json` and the first failing stage's log. Fix failures within the assigned change and run verification again.
- When verifying a project with a GUI suite, read the GUI `report.json` linked from `verification.json`. Inspect the affected case's `result.json` and `steps.jsonl`. After a fix, run `python -m winparallel verify --workspace . --retest-gui <gui-report.json>` to rebuild and repeat the failing inputs. Run full `verify` after the focused retest passes.
- Use the Windows pilot in `README.md` when the change requires native editor testing and the Windows environment is available. Report the last full verification result, evidence paths, and any stage that could not run.
