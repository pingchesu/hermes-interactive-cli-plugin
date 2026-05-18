import json

import pytest

from hermes_interactive_cli.slash import handle_slash, parse


def test_parse_empty_returns_usage():
    assert "Usage" in parse("")["_error"]
    assert "Usage" in parse("   ")["_error"]


def test_parse_start_requires_two_args():
    assert "_error" in parse("start")
    assert "_error" in parse("start claude")
    out = parse("start claude /tmp/proj")
    assert out == {"action": "start", "cli": "claude", "workdir": "/tmp/proj"}


def test_parse_start_accepts_named_args():
    assert parse("start claude workdir=/tmp/proj") == {
        "action": "start",
        "cli": "claude",
        "workdir": "/tmp/proj",
    }
    assert parse("start cli=claude workdir=/tmp/proj") == {
        "action": "start",
        "cli": "claude",
        "workdir": "/tmp/proj",
    }
    assert parse("start workdir=/tmp/proj cli=claude session_key=abc auto_trust=true") == {
        "action": "start",
        "cli": "claude",
        "workdir": "/tmp/proj",
        "session_key": "abc",
        "auto_trust": True,
    }


def test_parse_start_strips_chat_wrappers_from_workdir():
    assert parse("start claude `/tmp/proj`")["workdir"] == "/tmp/proj"
    assert parse("start claude </tmp/proj>")["workdir"] == "/tmp/proj"


def test_parse_start_quoted_workdir():
    out = parse('start claude "/tmp/some path"')
    assert out["workdir"] == "/tmp/some path"


def test_parse_send_keeps_message_verbatim():
    out = parse('send hello "world" with spaces')
    assert out["action"] == "send"
    assert out["prompt"] == 'hello "world" with spaces'


def test_parse_send_requires_body():
    assert "_error" in parse("send")


def test_parse_simple_actions():
    assert parse("poll") == {"action": "poll"}
    assert parse("stop") == {"action": "stop"}
    assert parse("list") == {"action": "list"}
    assert parse("status") == {"action": "status"}


def test_parse_log_optional_limit():
    assert parse("log") == {"action": "log"}
    assert parse("log 50") == {"action": "log", "limit": 50}
    assert "_error" in parse("log abc")


def test_parse_unknown_subcommand():
    assert "Unknown subcommand" in parse("frobnicate things")["_error"]


def test_handle_slash_dispatches_to_handler(monkeypatch):
    captured = {}

    def fake_handler(payload):
        captured.update(payload)
        return json.dumps({"ok": True})

    out = handle_slash("poll", handler=fake_handler)
    assert json.loads(out) == {"ok": True}
    assert captured == {"action": "poll"}


def test_handle_slash_returns_error_text_unchanged():
    out = handle_slash("", handler=lambda p: "should not run")
    assert "Usage" in out
