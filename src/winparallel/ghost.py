import asyncio
import base64
import json
from collections.abc import Callable
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from .evidence import Blocked, Evidence
from .gui import Window, WindowKey


async def call(session: ClientSession, tool: str, **arguments) -> dict:
    response = await session.call_tool(tool, arguments)
    text = next((part.text for part in response.content if part.type == "text"), "")
    try:
        envelope = json.loads(text)
    except ValueError as error:
        raise Blocked(f"{tool}: {text or 'missing tool response'}") from error
    if not isinstance(envelope, dict):
        raise Blocked(f"{tool} returned an unexpected response")
    if response.isError or envelope.get("ok") is not True:
        raise Blocked(f"{tool}: {envelope.get('error', 'unsuccessful tool call')}")
    if not isinstance(envelope.get("data"), dict):
        raise Blocked(f"{tool} returned no result data")
    return envelope["data"]


class Desktop:
    def __init__(self, session: ClientSession, desktop_id: str, evidence: Evidence):
        self.session = session
        self.id = desktop_id
        self.evidence = evidence
        self.pid = None
        self.last_window = None

    async def launch(self, command: str) -> None:
        launch = await call(self.session, "ghost_desktop_launch", desktop=self.id, command=command)
        if launch.get("invisible") is not True or not isinstance(launch.get("pid"), int) or launch["pid"] <= 0:
            raise Blocked("Ghost could not confirm the hidden launch and PID")
        self.pid = launch["pid"]
        self.evidence.launched(self.pid, self.id, command)

    async def windows(self) -> list[dict]:
        reply = await call(self.session, "ghost_desktop_windows", desktop=self.id)
        return [window for window in reply["windows"] if window["pid"] == self.pid]

    async def observe(
        self, label: str, matches: Callable[[Window], bool], *, absent: bool = False,
    ) -> int | None:
        deadline = asyncio.get_running_loop().time() + 12
        while True:
            windows = await self.windows()
            found = [w for w in windows if matches(Window(w["hwnd"], w["title"]))]
            if len(found) > 1:
                raise Blocked(f"Ambiguous windows while waiting for {label}")
            if absent and not found:
                self.evidence.record(label)
                return None
            if found and not absent:
                self.last_window = found[0]["hwnd"]
                self.evidence.record(label, **found[0])
                return self.last_window
            if asyncio.get_running_loop().time() >= deadline:
                self.evidence.record("window_timeout", waiting_for=label, owned_windows=windows)
                raise Blocked(f"Timed out waiting for {label}")
            await asyncio.sleep(0.1)

    async def to_window(self, action: str, hwnd: WindowKey, **arguments) -> dict:
        if not any(w["hwnd"] == hwnd for w in await self.windows()):
            raise Blocked(f"Window {hwnd} is no longer owned by PID {self.pid} on {self.id}")
        self.last_window = hwnd
        self.evidence.record(action, hwnd=hwnd, **arguments)
        return await call(self.session, f"ghost_desktop_{action}", desktop=self.id, hwnd=hwnd, **arguments)

    async def type_text(self, window: WindowKey, text: str) -> None:
        await self.to_window("type", window, text=text)

    async def press_key(self, window: WindowKey, key: str) -> None:
        await self.to_window("press", window, key=key)

    async def capture_failure(self) -> None:
        if self.last_window is None:
            self.evidence.record("capture_unavailable", reason="No owned window was identified")
            return
        reply = await self.to_window("capture", self.last_window)
        image = base64.b64decode(reply["png_base64"], validate=True)
        if not image.startswith(b"\x89PNG\r\n\x1a\n"):
            raise Blocked("Ghost returned an invalid PNG")
        (self.evidence.directory / "failure.png").write_bytes(image)


@asynccontextmanager
async def hidden_desktop(server: str, app: Path, evidence: Evidence):
    parameters = StdioServerParameters(command=server, env={
        "GHOST_FOCUS_LOCK": "on", "GHOST_FOCUS_POLICY": "background",
        "GHOST_SHELL": "off", "GHOST_SHELL_WARM": "off", "GHOST_LAUNCH_ALLOW": str(app),
    })
    with (evidence.directory / "ghost.stderr.log").open("w", encoding="utf-8") as log:
        async with (
            stdio_client(parameters, errlog=log) as (reader, writer),
            ClientSession(reader, writer, read_timeout_seconds=timedelta(seconds=20)) as session,
        ):
            info = await session.initialize()
            evidence.backend = {"name": info.serverInfo.name, "version": info.serverInfo.version}
            evidence.record("backend", **evidence.backend)
            policy = await call(session, "ghost_focus_policy")
            if policy.get("policy") != "background" or policy.get("locked") is not True:
                raise Blocked("Ghost did not confirm a locked background focus policy")
            desktop = Desktop(session, "wp-" + evidence.session_id, evidence)
            created = await call(session, "ghost_desktop_create", id=desktop.id)
            try:
                if created.get("id") != desktop.id or created.get("real_input_supported") is not False:
                    raise Blocked("Ghost did not confirm the requested hidden desktop")
                yield desktop
            finally:
                closed = await call(session, "ghost_desktop_close", id=desktop.id)
                evidence.record("desktop_closed", **closed)
                terminated = closed.get("terminated_pids", [])
                for process in evidence.processes:
                    process["termination_confirmed"] = closed.get("ok") is True and process["pid"] in terminated
                if closed.get("ok") is not True or (
                    desktop.pid is not None and desktop.pid not in terminated
                ):
                    raise Blocked("Ghost could not confirm application cleanup")
