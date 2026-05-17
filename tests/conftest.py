"""Shared pytest fixtures."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Callable, Dict, List, Tuple

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


class FakeDispatcher:
    """Records dispatch_tool calls and returns scripted JSON responses."""

    def __init__(self) -> None:
        self.calls: List[Tuple[str, Dict[str, Any]]] = []
        self._responders: Dict[str, Callable[[Dict[str, Any]], Any]] = {}
        self._counters: Dict[str, int] = {}
        # Sensible defaults.
        self.set_responder("terminal", lambda args: {"session_id": self._next_session_id()})
        self.set_responder("process", self._default_process)

    def _next_session_id(self) -> str:
        n = self._counters.get("terminal", 0) + 1
        self._counters["terminal"] = n
        return f"sess-{n}"

    def _default_process(self, args: Dict[str, Any]) -> Dict[str, Any]:
        action = args.get("action")
        if action == "poll":
            return {"output": "", "status": "running"}
        if action == "log":
            return {"output": "", "offset": args.get("offset", 0)}
        if action in ("submit", "write", "close", "kill"):
            return {"success": True, "action": action}
        if action == "list":
            return {"processes": []}
        return {"success": True}

    def set_responder(self, name: str, responder: Callable[[Dict[str, Any]], Any]) -> None:
        self._responders[name] = responder

    def __call__(self, name: str, args: Dict[str, Any]) -> str:
        self.calls.append((name, dict(args)))
        responder = self._responders.get(name)
        if responder is None:
            return json.dumps({"success": False, "error": f"no responder for {name}"})
        result = responder(args)
        return json.dumps(result)

    def calls_for(self, name: str) -> List[Dict[str, Any]]:
        return [args for n, args in self.calls if n == name]


@pytest.fixture()
def fake_dispatch() -> FakeDispatcher:
    return FakeDispatcher()


@pytest.fixture()
def state_dir(tmp_path: Path) -> Path:
    d = tmp_path / "icli-state"
    d.mkdir()
    return d


@pytest.fixture()
def workdir(tmp_path: Path) -> Path:
    wd = tmp_path / "project"
    wd.mkdir()
    return wd


@pytest.fixture()
def git_workdir(tmp_path: Path) -> Path:
    wd = tmp_path / "git-project"
    wd.mkdir()
    (wd / ".git").mkdir()
    return wd
