"""Test double for Ghost's stdio protocol. No Windows GUI is used here."""

import json
import os
import re
import sys
from pathlib import Path

PNG = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jprsAAAAASUVORK5CYII="


class App:
    def __init__(self):
        self.pid = os.getpid()
        self.main = self.pid * 4
        self.dialog = False
        self.dirty = False
        self.window_reads = 0
        self.desktop = None
        self.document = None
        self.fault = None

    def tool(self, name, args):
        if name == "ghost_focus_policy":
            return {"policy": "background", "locked": True}
        if name == "ghost_desktop_create":
            self.desktop = args["id"]
            return {"id": self.desktop, "real_input_supported": False}
        if name == "ghost_desktop_close":
            assert args["id"] == self.desktop
            return {"ok": True, "terminated_pids": [] if self.fault == "uncertain-cleanup" else [self.pid]}
        assert args["desktop"] == self.desktop
        if name == "ghost_desktop_launch":
            match = re.fullmatch(r'(.+) -multiInst -nosession -noPlugin -settingsDir="([^"]+)" "([^"]+)"', args["command"])
            assert match
            executable, settings, doc = match.groups()
            app = Path(executable.strip('"'))
            assert app == Path(os.environ["GHOST_LAUNCH_ALLOW"])
            self.fault = app.read_text(encoding="utf-8")
            self.settings = (Path(settings) / "shortcuts.xml").read_text(encoding="utf-8")
            self.document = Path(doc)
            self.buffer = self.document.read_bytes()
            return {"pid": self.pid, "invisible": True}
        if name == "ghost_desktop_windows":
            self.window_reads += 1
            pid = self.pid + 1 if self.fault == "changed-owner" and self.window_reads > 1 else self.pid
            title = ("*" if self.dirty else "") + self.document.name + " - Notepad++"
            windows = [{"hwnd": self.main, "pid": pid, "title": title},
                       {"hwnd": self.main + 2, "pid": self.pid + 2, "title": title}]
            if self.dialog:
                windows.append({"hwnd": self.main + 1, "pid": self.pid, "title": "Save As"})
            return {"windows": windows}
        hwnd = args["hwnd"]
        assert hwnd == self.main + self.dialog
        if name == "ghost_desktop_capture":
            return {"png_base64": PNG, "background": True}
        if name == "ghost_desktop_type":
            self.buffer = args["text"].encode()
            self.dirty = True
        elif name == "ghost_desktop_press":
            key = args["key"]
            if key == "F9" and 'id="45002"' in self.settings:
                self.buffer = self.buffer.replace(b"\r\n", b"\n")
                self.dirty = True
            elif key == "F9" and 'id="41008"' in self.settings:
                self.dialog = True
            elif key == "Escape" and self.dialog:
                self.dialog = False
            elif key == "F6" and self.dirty:
                plain_save = self.settings.count("<Shortcut ") == 1
                # Faulty build clears its modified flag and acknowledges the save but loses the write.
                if not (self.fault == "dropped-save" and plain_save):
                    if 'wParam="42024"' in self.settings:
                        self.buffer = self.buffer.rstrip(b" ")
                    self.document.write_bytes(self.buffer)
                self.dirty = False
            else:
                raise ValueError(f"Unexpected key {key}")
        else:
            raise ValueError(name)
        return {"ok": True, "background": True}


def serve():
    app = App()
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
    serve()
