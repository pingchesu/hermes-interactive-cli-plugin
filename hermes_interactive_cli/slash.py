"""Slash-command parser for `/icli`."""

from __future__ import annotations

import json
import shlex
from typing import Any, Callable, Dict

Handler = Callable[[Dict[str, Any]], str]


USAGE = (
    "Usage: /icli <subcommand>\n"
    "  start <cli> <workdir>     launch claude|codex|opencode in workdir\n"
    "  send <message...>         send a prompt to the current session\n"
    "  poll                      show the latest output\n"
    "  log                       show full log\n"
    "  stop                      stop the current session\n"
    "  list                      list known sessions\n"
    "  status                    show current session metadata"
)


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
        cli = rest[0].lower()
        workdir = rest[1]
        return {"action": "start", "cli": cli, "workdir": workdir}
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
