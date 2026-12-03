"""Test double for Ghost's stdio protocol. No Windows GUI is used here."""

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from xml.etree import ElementTree as ET

PNG = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jprsAAAAASUVORK5CYII="
COLUMN_EDITOR = "Column / Multi-Selection Editor"
SAVE_AS = "Save As"


class App:
    def __init__(self):
        self.pid = os.getpid()
        self.child = None
        self.main = self.pid * 4
        self.dialog = None
        self.dirty = False
        self.window_reads = 0
        self.desktop = None
        self.document = None
        self.fault = None

    def close_child(self):
        if self.child is not None:
            self.child.stdin.close()
            try:
                self.child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.child.kill()
                self.child.wait()
            self.child = None

    def tool(self, name, args):
        if name == "ghost_focus_policy":
            return {"policy": "background", "locked": True}
        if name == "ghost_desktop_create":
            self.desktop = args["id"]
            return {"id": self.desktop, "real_input_supported": False}
        if name == "ghost_desktop_close":
            assert args["id"] == self.desktop
            if self.fault != "false-cleanup":
                self.close_child()
            return {"ok": True, "terminated_pids": [] if self.fault == "uncertain-cleanup" else [self.pid]}
        assert args["desktop"] == self.desktop
        if name == "ghost_desktop_launch":
            match = re.fullmatch(r'(.+) -multiInst -nosession -noPlugin -settingsDir="([^"]+)" "([^"]+)"', args["command"])
            assert match
            executable, settings, doc = match.groups()
            app = Path(executable.strip('"'))
            assert app == Path(os.environ["GHOST_LAUNCH_ALLOW"])
            self.fault = app.read_text(encoding="utf-8")
            shortcuts = ET.parse(Path(settings) / "shortcuts.xml")
            self.commands = {
                shortcut.attrib["Key"]: shortcut.attrib["id"]
                for shortcut in shortcuts.findall("./InternalCommands/Shortcut")
            }
            self.column_mode = ET.parse(Path(settings) / "config.xml").find("ColumnEditor")
            self.document = Path(doc)
            self.buffer = self.document.read_bytes()
            if os.name == "nt":
                self.child = subprocess.Popen(
                    [sys.executable, "-c", "import sys; sys.stdin.buffer.read()"],
                    stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )
                self.pid = self.child.pid
                self.main = self.pid * 4
            return {"pid": self.pid, "invisible": True}
        if name == "ghost_desktop_windows":
            self.window_reads += 1
            pid = self.pid + 1 if self.fault == "changed-owner" and self.window_reads > 1 else self.pid
            title = ("*" if self.dirty else "") + self.document.name + " - Notepad++"
            windows = [{"hwnd": self.main, "pid": pid, "title": title},
                       {"hwnd": self.main + 2, "pid": self.pid + 2, "title": title}]
            if self.dialog:
                windows.append({"hwnd": self.main + 1, "pid": self.pid, "title": self.dialog})
            return {"windows": windows}
        hwnd = args["hwnd"]
        assert hwnd == self.main + (self.dialog is not None)
        if name == "ghost_desktop_capture":
            return {"png_base64": PNG, "background": True}
        if name == "ghost_desktop_type":
            assert self.dialog == COLUMN_EDITOR
            self.insert_text = args["text"].encode()
        elif name == "ghost_desktop_press":
            key = args["key"]
            if key == "F10":
                assert self.commands["121"] == "42034"
                assert self.column_mode is not None and self.column_mode.get("choice") == "text"
                self.dialog = COLUMN_EDITOR
            elif key == "Enter" and self.dialog == COLUMN_EDITOR:
                assert not self.buffer
                self.buffer = self.insert_text
                self.dirty = True
                self.dialog = None
            elif key == "F9":
                command = self.commands.get("120")
                if command == "45002":
                    self.buffer = self.buffer.replace(b"\r\n", b"\n")
                    self.dirty = True
                elif command == "41008":
                    self.dialog = SAVE_AS
                elif command == "42024":
                    self.buffer = self.buffer.rstrip(b" ")
                else:
                    assert command is None
            elif key == "Escape" and self.dialog == SAVE_AS:
                self.dialog = None
            elif key == "F6" and self.dirty:
                assert self.commands["117"] == "41006"
                plain_save = "120" not in self.commands
                # Faulty build clears its modified flag and acknowledges the save but loses the write.
                if not (self.fault == "dropped-save" and plain_save):
                    self.document.write_bytes(self.buffer)
                self.dirty = False
            else:
                raise ValueError(f"Unexpected key {key}")
        else:
            raise ValueError(name)
        return {"ok": True, "background": True}


def serve(app):
    for line in sys.stdin:
        request = json.loads(line)
        if "id" not in request:
            continue
        method, params = request["method"], request.get("params", {})
        if method == "initialize":
            result = {"protocolVersion": params["protocolVersion"], "capabilities": {"tools": {}},
                      "serverInfo": {"name": "winparallel-contract-double", "version": "1"}}
        elif method == "tools/list":
            result = {"tools": []}
        elif method == "tools/call":
            try:
                value = app.tool(params["name"], params["arguments"])
                envelope = {"ok": True, "data": value, "foreground": {"hwnd": 0, "title": ""}, "ms": 1}
                result = {"content": [{"type": "text", "text": json.dumps(envelope)}]}
            except (AssertionError, KeyError, OSError, ValueError) as exc:
                envelope = {"ok": False, "data": None, "error": repr(exc), "error_code": -32000}
                result = {"isError": True, "content": [{"type": "text", "text": json.dumps(envelope)}]}
        else:
            result = {}
        print(json.dumps({"jsonrpc": "2.0", "id": request["id"], "result": result}), flush=True)


if __name__ == "__main__":
    app = App()
    try:
        serve(app)
    finally:
        app.close_child()
