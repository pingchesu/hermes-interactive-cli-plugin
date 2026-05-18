"""Slash-command parser for `/icli`."""

from __future__ import annotations

import json
import shlex
from typing import Any, Callable, Dict

Handler = Callable[[Dict[str, Any]], str]


USAGE = (
    "Usage: /icli <subcommand>\n"
    "  start <cli> <workdir>     launch claude|codex|opencode in workdir\n"
    "  start cli=<cli> workdir=<dir>  same as above, using named args\n"
    "  send <message...>         send a prompt to the current session\n"
    "  poll                      show the latest output\n"
    "  log                       show full log\n"
    "  stop                      stop the current session\n"
    "  list                      list known sessions\n"
    "  status                    show current session metadata"
)

_START_KEY_ALIASES = {
    "cli": "cli",
    "workdir": "workdir",
    "cwd": "workdir",
    "dir": "workdir",
    "path": "workdir",
    "session_key": "session_key",
    "session-key": "session_key",
    "command": "command",
    "auto_trust": "auto_trust",
    "auto-trust": "auto_trust",
}


def _clean_arg(value: str) -> str:
    """Remove common chat/Markdown wrappers around a single argument."""
    text = value.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in {"'", '"', "`"}:
        return text[1:-1]
    if len(text) >= 2 and text[0] == "<" and text[-1] == ">":
        return text[1:-1]
    return text


def _parse_bool(value: str) -> bool:
    return value.strip().lower() in {"1", "true", "yes", "y", "on"}


def parse(raw_args: str) -> Dict[str, Any]:
    """Parse `/icli ...` argument string into a tool-call payload.

    Returns a dict ready to pass to the `interactive_cli` handler, or a dict
    `{"_error": "..."}` to signal a parse error.
    """
    if raw_args is None:
        return {"_error": USAGE}
    text = raw_args.strip()
    if not text:
        return {"_error": USAGE}

    try:
        tokens = shlex.split(text)
    except ValueError as exc:
        return {"_error": f"Could not parse arguments: {exc}"}

    if not tokens:
        return {"_error": USAGE}

    sub = tokens[0].lower()
    rest = tokens[1:]

    if sub == "start":
        if len(rest) < 2:
            return {"_error": "Usage: /icli start <claude|codex|opencode> <workdir>"}

        named: Dict[str, str] = {}
        positional = []
        for token in rest:
            if "=" in token:
                raw_key, raw_value = token.split("=", 1)
                key = _START_KEY_ALIASES.get(raw_key.strip().lower())
                if key:
                    named[key] = _clean_arg(raw_value)
                    continue
            positional.append(_clean_arg(token))

        cli = named.pop("cli", None)
        workdir = named.pop("workdir", None)
        if cli is None and positional:
            cli = positional.pop(0)
        if workdir is None and positional:
            workdir = positional.pop(0)
        if positional:
            return {"_error": f"Unexpected extra arguments for start: {' '.join(positional)}"}
        if not cli or not workdir:
            return {"_error": "Usage: /icli start <claude|codex|opencode> <workdir>"}

        payload: Dict[str, Any] = {"action": "start", "cli": cli.lower(), "workdir": workdir}
        if "session_key" in named:
            payload["session_key"] = named.pop("session_key")
        if "command" in named:
            payload["command"] = named.pop("command")
        if "auto_trust" in named:
            payload["auto_trust"] = _parse_bool(named.pop("auto_trust"))
        if named:
            return {"_error": f"Unknown start option(s): {', '.join(sorted(named))}"}
        return payload
    if sub == "send":
        if not rest:
            return {"_error": "Usage: /icli send <message>"}
        # Preserve original (post-`send`) text verbatim so quoting matches user intent.
        prompt = text[len("send"):].strip()
        return {"action": "send", "prompt": prompt}
    if sub == "poll":
        return {"action": "poll"}
    if sub == "log":
        payload: Dict[str, Any] = {"action": "log"}
        if rest:
            try:
                payload["limit"] = int(rest[0])
            except ValueError:
                return {"_error": "Usage: /icli log [limit]"}
        return payload
    if sub == "stop":
        return {"action": "stop"}
    if sub == "list":
        return {"action": "list"}
    if sub == "status":
        return {"action": "status"}

    return {"_error": f"Unknown subcommand: {sub!r}\n{USAGE}"}


def handle_slash(raw_args: str, handler: Handler) -> str:
    payload = parse(raw_args)
    if "_error" in payload:
        return payload["_error"]
    return handler(payload)
