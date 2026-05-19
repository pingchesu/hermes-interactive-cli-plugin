import json
from pathlib import Path

import pytest

from hermes_interactive_cli.session_manager import (
    SessionManager,
    derive_session_key,
    make_handler,
)


# --- session-key derivation ---------------------------------------------------

def test_derive_explicit_wins(monkeypatch):
    monkeypatch.setenv("HERMES_SESSION_PLATFORM", "slack")
    monkeypatch.setenv("HERMES_SESSION_CHAT_ID", "C1")
    assert derive_session_key("my-key", "claude", "/tmp") == "my-key"


def test_derive_from_env_when_no_explicit(monkeypatch):
    monkeypatch.delenv("HERMES_SESSION_KEY", raising=False)
    monkeypatch.setenv("HERMES_SESSION_PLATFORM", "slack")
    monkeypatch.setenv("HERMES_SESSION_CHAT_ID", "C1")
    monkeypatch.setenv("HERMES_SESSION_THREAD_ID", "T9")
    assert derive_session_key(None, "claude", "/tmp") == "slack:C1:T9"


def test_derive_prefers_direct_hermes_session_key(monkeypatch):
    monkeypatch.setenv("HERMES_SESSION_KEY", "tui-session-123")
    monkeypatch.setenv("HERMES_SESSION_PLATFORM", "slack")
    monkeypatch.setenv("HERMES_SESSION_CHAT_ID", "C1")
    assert derive_session_key(None, "claude", "/tmp") == "tui-session-123"


def test_derive_fallback_default(monkeypatch):
    for k in ("HERMES_SESSION_KEY", "HERMES_SESSION_PLATFORM", "HERMES_SESSION_CHAT_ID", "HERMES_SESSION_THREAD_ID"):
        monkeypatch.delenv(k, raising=False)
    assert derive_session_key(None, "claude", "/tmp/proj") == "default:claude:/tmp/proj"


# --- start ------------------------------------------------------------------

def test_start_rejects_missing_workdir(fake_dispatch, state_dir, tmp_path):
    mgr = SessionManager(dispatch=fake_dispatch, state_dir=state_dir)
    result = mgr.start(cli="claude", workdir=str(tmp_path / "nope"))
    assert result["success"] is False
    assert "workdir" in result["error"]


def test_start_dispatches_terminal_with_pty_background(fake_dispatch, state_dir, workdir):
    mgr = SessionManager(dispatch=fake_dispatch, state_dir=state_dir)
    result = mgr.start(cli="claude", workdir=str(workdir), session_key="k1")
    assert result["success"] is True
    assert result["session_key"] == "k1"
    assert result["session_id"] == "sess-1"
    term_calls = fake_dispatch.calls_for("terminal")
    assert len(term_calls) == 1
    args = term_calls[0]
    assert args["background"] is True
    assert args["pty"] is True
    assert args["workdir"] == str(workdir)
    assert "claude" in args["command"]


def test_start_persists_session(fake_dispatch, state_dir, workdir):
    mgr = SessionManager(dispatch=fake_dispatch, state_dir=state_dir)
    mgr.start(cli="claude", workdir=str(workdir), session_key="persist-me")
    raw = json.loads((state_dir / "sessions.json").read_text())
    assert "persist-me" in raw["sessions"]


def test_start_redacts_env_override_values_from_state_and_response(fake_dispatch, state_dir, workdir):
    mgr = SessionManager(dispatch=fake_dispatch, state_dir=state_dir)
    result = mgr.start(
        cli="custom",
        command="python -q",
        workdir=str(workdir),
        session_key="redact-me",
        env_overrides={"VISIBLE_SETTING": "nonsecret-value"},
    )
    assert result["success"] is True
    assert "nonsecret-value" in fake_dispatch.calls_for("terminal")[0]["command"]
    assert "nonsecret-value" not in result["command"]
    assert "VISIBLE_SETTING=<redacted>" in result["command"]
    raw = json.loads((state_dir / "sessions.json").read_text())
    persisted = raw["sessions"]["redact-me"]["command"]
    assert "nonsecret-value" not in persisted
    assert "<redacted>" in persisted


def test_start_rejects_sensitive_env_override_keys(fake_dispatch, state_dir, workdir):
    mgr = SessionManager(dispatch=fake_dispatch, state_dir=state_dir)
    result = mgr.start(
        cli="custom",
        command="python -q",
        workdir=str(workdir),
        session_key="secret-env",
        env_overrides={"API_KEY": "super-secret"},
    )
    assert result["success"] is False
    assert "sensitive" in result["error"]
    assert fake_dispatch.calls_for("terminal") == []


def test_start_failure_redacts_echoed_launch_command(state_dir, workdir):
    def dispatch(name, args):
        if name == "terminal":
            return {
                "success": False,
                "error": "launch failed",
                "echo": {"command": args["command"]},
            }
        return {"success": True}

    mgr = SessionManager(dispatch=dispatch, state_dir=state_dir)
    result = mgr.start(
        cli="custom",
        command="python -q",
        workdir=str(workdir),
        session_key="launch-fail",
        env_overrides={"VISIBLE_SETTING": "nonsecret-value"},
    )
    assert result["success"] is False
    raw_json = json.dumps(result["raw"])
    assert "nonsecret-value" not in raw_json
    assert "VISIBLE_SETTING=<redacted>" in raw_json


def test_start_failure_redacts_partial_echoed_launch_command(state_dir, workdir):
    def dispatch(name, args):
        if name == "terminal":
            return {
                "success": False,
                "error": "launch failed",
                "echo": args["command"].split()[0],
            }
        return {"success": True}

    mgr = SessionManager(dispatch=dispatch, state_dir=state_dir)
    result = mgr.start(
        cli="custom",
        command="python -q",
        workdir=str(workdir),
        session_key="launch-fail-partial",
        env_overrides={"VISIBLE_SETTING": "hello world"},
    )
    raw_json = json.dumps(result["raw"])
    assert "hello" not in raw_json
    assert "world" not in raw_json
    assert "VISIBLE_SETTING=<redacted>" in raw_json


def test_start_failure_honors_terminal_error_even_with_session_id(state_dir, workdir):
    def dispatch(name, args):
        if name == "terminal":
            return {"success": False, "error": "launch failed", "session_id": "bad-sid"}
        return {"success": True}

    mgr = SessionManager(dispatch=dispatch, state_dir=state_dir)
    result = mgr.start(
        cli="custom",
        command="python -q",
        workdir=str(workdir),
        session_key="launch-fail-with-id",
    )
    assert result["success"] is False
    assert result["error"] == "launch failed"
    assert mgr.resolve("launch-fail-with-id", None) is None


def test_start_duplicate_session_key_refuses(fake_dispatch, state_dir, workdir):
    mgr = SessionManager(dispatch=fake_dispatch, state_dir=state_dir)
    first = mgr.start(cli="claude", workdir=str(workdir), session_key="dupe")
    second = mgr.start(cli="claude", workdir=str(workdir), session_key="dupe")
    assert first["success"]
    assert not second["success"]
    assert "already active" in second["error"]


def test_start_sends_initial_prompt_via_process(fake_dispatch, state_dir, workdir):
    mgr = SessionManager(dispatch=fake_dispatch, state_dir=state_dir)
    mgr.start(cli="claude", workdir=str(workdir), session_key="k", prompt="hello")
    submits = [a for a in fake_dispatch.calls_for("process") if a.get("action") == "submit"]
    assert any(a.get("data") == "hello" for a in submits)


def test_start_initial_prompt_failure_marks_start_failed(fake_dispatch, state_dir, workdir):
    mgr = SessionManager(dispatch=fake_dispatch, state_dir=state_dir)
    fake_dispatch.set_responder("process", lambda args: {"error": "stdin closed"})
    result = mgr.start(cli="claude", workdir=str(workdir), session_key="k", prompt="hello")
    assert result["success"] is False
    assert result["error"] == "stdin closed"
    assert result["initial_send"]["success"] is False


def test_start_codex_warns_outside_git(fake_dispatch, state_dir, workdir):
    mgr = SessionManager(dispatch=fake_dispatch, state_dir=state_dir)
    result = mgr.start(cli="codex", workdir=str(workdir), session_key="c")
    assert result["success"] is True
    assert any("git" in w for w in result["warnings"])


def test_start_custom_requires_command(fake_dispatch, state_dir, workdir):
    mgr = SessionManager(dispatch=fake_dispatch, state_dir=state_dir)
    result = mgr.start(cli="custom", workdir=str(workdir), session_key="c")
    assert result["success"] is False


def test_start_terminal_non_local_warns(fake_dispatch, state_dir, workdir, monkeypatch):
    monkeypatch.setenv("TERMINAL_ENV", "docker")
    mgr = SessionManager(dispatch=fake_dispatch, state_dir=state_dir)
    result = mgr.start(cli="claude", workdir=str(workdir), session_key="k")
    assert any("TERMINAL_ENV" in w for w in result["warnings"])


def test_start_auto_trust_off_by_default(fake_dispatch, state_dir, workdir):
    mgr = SessionManager(dispatch=fake_dispatch, state_dir=state_dir)
    result = mgr.start(cli="claude", workdir=str(workdir), session_key="k")
    # No polls during auto-trust should happen when disabled.
    process_polls = [a for a in fake_dispatch.calls_for("process") if a.get("action") == "poll"]
    assert process_polls == []
    assert "auto_trust" not in result


def test_start_auto_trust_presses_enter_when_prompt_shown(state_dir, workdir):
    state = {"poll_count": 0}

    def process_responder(args):
        action = args.get("action")
        if action == "poll":
            state["poll_count"] += 1
            return {"output": "Do you trust the files in this folder?", "status": "running"}
        return {"success": True}

    class Dispatcher:
        def __init__(self):
            self.calls = []

        def __call__(self, name, args):
            self.calls.append((name, dict(args)))
            if name == "terminal":
                return json.dumps({"session_id": "abc"})
            return json.dumps(process_responder(args))

    disp = Dispatcher()
    mgr = SessionManager(dispatch=disp, state_dir=state_dir)
    result = mgr.start(
        cli="claude",
        workdir=str(workdir),
        session_key="k",
        auto_trust=True,
    )
    assert result["auto_trust"]["applied"] is True
    # An empty submit must have happened.
    submits = [a for n, a in disp.calls if n == "process" and a.get("action") == "submit"]
    assert any(a.get("data") == "" for a in submits)


def test_start_auto_trust_poll_failure_marks_start_failed(state_dir, workdir):
    def dispatch(name, args):
        if name == "terminal":
            return json.dumps({"session_id": "abc"})
        return json.dumps({"success": False, "error": "poll unavailable"})

    mgr = SessionManager(dispatch=dispatch, state_dir=state_dir)
    result = mgr.start(cli="claude", workdir=str(workdir), session_key="k", auto_trust=True)
    assert result["success"] is False
    assert result["error"] == "poll unavailable"
    assert result["auto_trust"]["applied"] is False


def test_start_auto_trust_submit_failure_marks_start_failed(state_dir, workdir):
    def dispatch(name, args):
        if name == "terminal":
            return json.dumps({"session_id": "abc"})
        if args.get("action") == "poll":
            return json.dumps({"output": "Do you trust the files in this folder?", "status": "running"})
        return json.dumps({"error": "submit unavailable"})

    mgr = SessionManager(dispatch=dispatch, state_dir=state_dir)
    result = mgr.start(cli="claude", workdir=str(workdir), session_key="k", auto_trust=True)
    assert result["success"] is False
    assert result["error"] == "submit unavailable"
    assert result["auto_trust"]["applied"] is False


# --- send / poll / log / stop / status / list -------------------------------

def _started(fake_dispatch, state_dir, workdir, cli="claude", key="s1"):
    mgr = SessionManager(dispatch=fake_dispatch, state_dir=state_dir)
    mgr.start(cli=cli, workdir=str(workdir), session_key=key)
    return mgr


def test_send_uses_submit_by_default(fake_dispatch, state_dir, workdir):
    mgr = _started(fake_dispatch, state_dir, workdir)
    fake_dispatch.calls.clear()
    out = mgr.send(session_key="s1", prompt="hi there")
    assert out["success"]
    proc = fake_dispatch.calls_for("process")
    assert proc and proc[0]["action"] == "submit"
    assert proc[0]["data"] == "hi there"


def test_send_raw_uses_write(fake_dispatch, state_dir, workdir):
    mgr = _started(fake_dispatch, state_dir, workdir)
    fake_dispatch.calls.clear()
    mgr.send(session_key="s1", prompt="\t", raw=True)
    proc = fake_dispatch.calls_for("process")
    assert proc[0]["action"] == "write"


def test_send_unknown_session(fake_dispatch, state_dir):
    mgr = SessionManager(dispatch=fake_dispatch, state_dir=state_dir)
    out = mgr.send(session_key="ghost", prompt="hi")
    assert out["success"] is False


def test_send_without_key_uses_lone_active_session(fake_dispatch, state_dir, workdir, monkeypatch):
    for k in ("HERMES_SESSION_KEY", "HERMES_SESSION_PLATFORM", "HERMES_SESSION_CHAT_ID", "HERMES_SESSION_THREAD_ID"):
        monkeypatch.delenv(k, raising=False)
    mgr = _started(fake_dispatch, state_dir, workdir, key="only-active")
    fake_dispatch.calls.clear()
    out = mgr.send(prompt="hi")
    assert out["success"] is True
    assert out["session_key"] == "only-active"


def test_send_without_key_is_ambiguous_with_multiple_active_sessions(fake_dispatch, state_dir, workdir, monkeypatch):
    for k in ("HERMES_SESSION_KEY", "HERMES_SESSION_PLATFORM", "HERMES_SESSION_CHAT_ID", "HERMES_SESSION_THREAD_ID"):
        monkeypatch.delenv(k, raising=False)
    mgr = _started(fake_dispatch, state_dir, workdir, key="a")
    mgr.start(cli="claude", workdir=str(workdir), session_key="b")
    out = mgr.send(prompt="hi")
    assert out["success"] is False
    assert out["error"] == "no matching session found"


def test_send_propagates_process_error_payload(fake_dispatch, state_dir, workdir):
    mgr = _started(fake_dispatch, state_dir, workdir)
    fake_dispatch.set_responder("process", lambda args: {"error": "stdin closed"})
    out = mgr.send(session_key="s1", prompt="hi")
    assert out["success"] is False
    assert out["error"] == "stdin closed"


def test_poll_strips_ansi(fake_dispatch, state_dir, workdir):
    mgr = _started(fake_dispatch, state_dir, workdir)
    fake_dispatch.set_responder(
        "process",
        lambda args: {"output": "\x1b[31mred\x1b[0m hello", "status": "running"},
    )
    out = mgr.poll(session_key="s1")
    assert out["output"] == "red hello"
    assert out["raw_available"] is True


def test_poll_tails_lines(fake_dispatch, state_dir, workdir):
    mgr = _started(fake_dispatch, state_dir, workdir)
    text = "\n".join(f"line{i}" for i in range(20))
    fake_dispatch.set_responder("process", lambda args: {"output": text, "status": "running"})
    out = mgr.poll(session_key="s1", lines=3)
    assert out["output"].splitlines() == ["line17", "line18", "line19"]


def test_poll_propagates_process_failure(fake_dispatch, state_dir, workdir):
    mgr = _started(fake_dispatch, state_dir, workdir)
    fake_dispatch.set_responder(
        "process",
        lambda args: {"success": False, "error": "poll failed"},
    )
    out = mgr.poll(session_key="s1")
    assert out["success"] is False
    assert out["error"] == "poll failed"
    assert out["raw"] == {"success": False, "error": "poll failed"}


def test_poll_propagates_error_payload_without_success_flag(fake_dispatch, state_dir, workdir):
    mgr = _started(fake_dispatch, state_dir, workdir)
    fake_dispatch.set_responder("process", lambda args: {"error": "process not found"})
    out = mgr.poll(session_key="s1")
    assert out["success"] is False
    assert out["error"] == "process not found"


def test_poll_propagates_error_payload_even_with_partial_output(fake_dispatch, state_dir, workdir):
    mgr = _started(fake_dispatch, state_dir, workdir)
    fake_dispatch.set_responder(
        "process",
        lambda args: {"error": "process failed", "output": "partial output", "status": "dead"},
    )
    out = mgr.poll(session_key="s1")
    assert out["success"] is False
    assert out["error"] == "process failed"
    assert out["raw"]["output"] == "partial output"


def test_log_passes_offset_limit(fake_dispatch, state_dir, workdir):
    mgr = _started(fake_dispatch, state_dir, workdir)
    fake_dispatch.calls.clear()
    fake_dispatch.set_responder("process", lambda args: {"output": "x"})
    mgr.log(session_key="s1", offset=5, limit=10)
    proc = fake_dispatch.calls_for("process")[0]
    assert proc == {"action": "log", "session_id": "sess-1", "offset": 5, "limit": 10}


def test_log_propagates_process_error_payload(fake_dispatch, state_dir, workdir):
    mgr = _started(fake_dispatch, state_dir, workdir)
    fake_dispatch.set_responder("process", lambda args: {"error": "log unavailable"})
    out = mgr.log(session_key="s1")
    assert out["success"] is False
    assert out["error"] == "log unavailable"


def test_stop_claude_sends_slash_exit_then_kill(fake_dispatch, state_dir, workdir):
    mgr = _started(fake_dispatch, state_dir, workdir, cli="claude")
    fake_dispatch.calls.clear()
    out = mgr.stop(session_key="s1")
    assert out["success"]
    proc = fake_dispatch.calls_for("process")
    actions = [c["action"] for c in proc]
    assert actions[0] == "submit"
    assert any(c["action"] == "submit" and c.get("data") == "/exit" for c in proc)
    assert actions[-1] == "kill"


def test_stop_codex_sends_ctrl_c_then_kill(fake_dispatch, state_dir, git_workdir):
    mgr = _started(fake_dispatch, state_dir, git_workdir, cli="codex", key="c1")
    fake_dispatch.calls.clear()
    mgr.stop(session_key="c1")
    proc = fake_dispatch.calls_for("process")
    assert proc[0]["action"] == "write"
    assert proc[0]["data"] == "\x03"
    assert proc[-1]["action"] == "kill"


def test_stop_opencode_sends_ctrl_c_then_kill(fake_dispatch, state_dir, workdir):
    mgr = _started(fake_dispatch, state_dir, workdir, cli="opencode", key="o1")
    fake_dispatch.calls.clear()
    mgr.stop(session_key="o1")
    proc = fake_dispatch.calls_for("process")
    assert proc[0]["data"] == "\x03"
    assert proc[-1]["action"] == "kill"


def test_status_returns_metadata(fake_dispatch, state_dir, workdir):
    mgr = _started(fake_dispatch, state_dir, workdir)
    out = mgr.status(session_key="s1")
    assert out["success"]
    assert out["cli"] == "claude"
    assert out["workdir"] == str(workdir)
    assert "command" in out


def test_list_includes_started_sessions(fake_dispatch, state_dir, workdir):
    mgr = _started(fake_dispatch, state_dir, workdir, key="a")
    mgr.start(cli="claude", workdir=str(workdir), session_key="b")
    listing = mgr.list_sessions()
    keys = sorted(s["session_key"] for s in listing)
    assert keys == ["a", "b"]


def test_persistence_round_trip(fake_dispatch, state_dir, workdir):
    mgr = _started(fake_dispatch, state_dir, workdir, key="persistent")
    mgr2 = SessionManager(dispatch=fake_dispatch, state_dir=state_dir)
    rec = mgr2.resolve("persistent", None)
    assert rec is not None
    assert rec.cli == "claude"
    assert rec.session_id == "sess-1"


# --- handler glue -----------------------------------------------------------

def test_handler_dispatches_actions(fake_dispatch, state_dir, workdir):
    mgr = SessionManager(dispatch=fake_dispatch, state_dir=state_dir)
    handler = make_handler(mgr)

    raw = handler({"action": "start", "cli": "claude", "workdir": str(workdir), "session_key": "h"})
    parsed = json.loads(raw)
    assert parsed["success"] is True
    assert parsed["session_key"] == "h"

    raw = handler({"action": "send", "session_key": "h", "prompt": "hi"})
    assert json.loads(raw)["success"] is True

    raw = handler({"action": "list"})
    assert any(s["session_key"] == "h" for s in json.loads(raw)["sessions"])

    raw = handler({"action": "status", "session_key": "h"})
    assert json.loads(raw)["cli"] == "claude"


def test_handler_returns_error_for_unknown_action(fake_dispatch, state_dir):
    mgr = SessionManager(dispatch=fake_dispatch, state_dir=state_dir)
    handler = make_handler(mgr)
    parsed = json.loads(handler({"action": "frobnicate"}))
    assert parsed["success"] is False


def test_handler_requires_action(fake_dispatch, state_dir):
    mgr = SessionManager(dispatch=fake_dispatch, state_dir=state_dir)
    handler = make_handler(mgr)
    parsed = json.loads(handler({}))
    assert parsed["success"] is False
