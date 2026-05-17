#!/usr/bin/env python3
"""End-to-end smoke test for the interactive-cli plugin.

Runs entirely against a fake dispatcher — no real Claude/Codex/OpenCode is
launched. Exits non-zero if any step fails.

Usage:
    python scripts/smoke_plugin.py
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Tuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from hermes_interactive_cli import register  # noqa: E402


class FakeDispatch:
    def __init__(self) -> None:
        self.calls: List[Tuple[str, Dict[str, Any]]] = []
        self._sid = 0
        self._poll_text = "❯ ready"

    def __call__(self, name: str, args: Dict[str, Any]) -> str:
        self.calls.append((name, dict(args)))
        if name == "terminal":
            self._sid += 1
            return json.dumps({"session_id": f"smoke-{self._sid}", "status": "running"})
        if name == "process":
            action = args.get("action")
            if action == "poll":
                return json.dumps({"output": self._poll_text, "status": "running"})
            if action == "log":
                return json.dumps({"output": "full log\n" + self._poll_text})
            return json.dumps({"success": True, "action": action})
        return json.dumps({"success": False, "error": f"no responder for {name}"})


class FakeCtx:
    def __init__(self, dispatch: FakeDispatch) -> None:
        self._dispatch = dispatch
        self.tool: Dict[str, Any] | None = None
        self.command: Dict[str, Any] | None = None

    def register_tool(self, **kwargs):
        self.tool = kwargs

    def register_command(self, name, **kwargs):
        self.command = {"name": name, **kwargs}

    def dispatch_tool(self, name, args):
        return self._dispatch(name, args)


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        workdir = Path(tmp) / "project"
        workdir.mkdir()
        os.environ["HERMES_HOME"] = str(Path(tmp) / "hermes-home")
        os.environ["HERMES_SESSION_PLATFORM"] = "smoke"
        os.environ["HERMES_SESSION_CHAT_ID"] = "chat"
        os.environ["HERMES_SESSION_THREAD_ID"] = "thread"

        dispatch = FakeDispatch()
        ctx = FakeCtx(dispatch)
        register(ctx)
        assert ctx.tool is not None, "tool was not registered"
        assert ctx.command is not None, "command was not registered"

        tool = ctx.tool["handler"]

        steps: List[Tuple[str, Dict[str, Any]]] = [
            ("start", {"action": "start", "cli": "claude", "workdir": str(workdir)}),
            ("send", {"action": "send", "prompt": "hello"}),
            ("poll", {"action": "poll", "lines": 5}),
            ("log", {"action": "log", "offset": 0, "limit": 10}),
            ("status", {"action": "status"}),
            ("list", {"action": "list"}),
        ]

        for label, payload in steps:
            raw = tool(payload)
            parsed = json.loads(raw)
            ok = parsed.get("success") is True
            marker = "ok" if ok else "FAIL"
            print(f"[{marker}] {label}: {raw}")
            if not ok:
                return 1

        slash = ctx.command["handler"]
        for label, raw in (("slash poll", slash("poll")), ("slash list", slash("list"))):
            parsed = json.loads(raw)
            ok = parsed.get("success") is True
            marker = "ok" if ok else "FAIL"
            print(f"[{marker}] {label}: {raw}")
            if not ok:
                return 1

        raw = tool({"action": "stop"})
        parsed = json.loads(raw)
        ok = parsed.get("success") is True
        marker = "ok" if ok else "FAIL"
        print(f"[{marker}] stop: {raw}")
        return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
