"""Smoke test for the top-level register(ctx) entry point."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Tuple

import pytest

from hermes_interactive_cli import register


class FakeCtx:
    def __init__(self, dispatch):
        self._dispatch = dispatch
        self.tools: List[Dict[str, Any]] = []
        self.commands: List[Dict[str, Any]] = []

    # mimic ctx surface used by register()
    def register_tool(self, **kwargs):
        self.tools.append(kwargs)

    def register_command(self, name, **kwargs):
        self.commands.append({"name": name, **kwargs})

    def dispatch_tool(self, name, args):
        return self._dispatch(name, args)


def test_register_registers_tool_and_command(fake_dispatch, state_dir, workdir, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(state_dir.parent / "hermes-home"))
    ctx = FakeCtx(fake_dispatch)
    register(ctx)
    assert len(ctx.tools) == 1
    tool = ctx.tools[0]
    assert tool["name"] == "interactive_cli"
    assert tool["toolset"] == "terminal"
    assert callable(tool["handler"])

    assert len(ctx.commands) == 1
    cmd = ctx.commands[0]
    assert cmd["name"] == "icli"
    assert callable(cmd["handler"])

    # The /icli command should round-trip through the handler.
    out = cmd["handler"](f"start claude {workdir}")
    parsed = json.loads(out)
    assert parsed["success"] is True
    assert parsed["cli"] == "claude"
