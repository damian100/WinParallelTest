from . import classic_notepad, notepad

DEFAULT_EDITOR = "notepad++"
SUITES = {
    DEFAULT_EDITOR: notepad,
    classic_notepad.EDITOR: classic_notepad,
}
