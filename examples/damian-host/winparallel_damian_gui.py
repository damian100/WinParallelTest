"""Exercise the debugger's offline action dialog on its owned hidden desktop."""

import subprocess

from winparallel.project import ProjectSuite
from winparallel.runner import unpack_executable


def prepare(archive, runtime):
    return unpack_executable(archive, runtime, "damian-gui.exe")


async def exercise(desktop, app, case, seed, evidence):
    await desktop.launch(subprocess.list2cmdline([str(app)]))
    main = await desktop.observe("main_window", lambda window: window.title.startswith("Damian Debugger"))

    def action_dialog(window):
        return window.key != main and window.title == "Find action"

    await desktop.expect_window("action_dialog_initially_closed", action_dialog, absent=True)
    await desktop.press_key(main, "F1")
    dialog = await desktop.expect_window("f1_opens_action_dialog", action_dialog)
    await desktop.press_key(dialog, "Escape")
    await desktop.expect_window("escape_closes_action_dialog", action_dialog, absent=True)


SUITE = ProjectSuite(("action-dialog",), 1, prepare, exercise)
