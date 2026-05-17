"""Hermes Interactive CLI plugin registration."""

from __future__ import annotations

from typing import Any

from .schemas import INTERACTIVE_CLI_SCHEMA
from .session_manager import SessionManager, make_handler
from .slash import handle_slash

__version__ = "0.1.0"


def register(ctx: Any) -> None:
    """Register the `interactive_cli` tool and `/icli` slash command."""
    manager = SessionManager(ctx=ctx)
    handler = make_handler(manager)

    ctx.register_tool(
        name="interactive_cli",
        toolset="terminal",
        schema=INTERACTIVE_CLI_SCHEMA,
        handler=handler,
        description=(
            "Manage interactive CLI sessions (Claude Code, Codex, OpenCode, custom). "
            "Actions: start, send, poll, log, stop, list, status."
        ),
        emoji="🤖",
    )

    def _slash(raw_args: str) -> str:
        return handle_slash(raw_args, handler=handler)

    ctx.register_command(
        "icli",
        handler=_slash,
        description="Manage Hermes interactive CLI sessions",
        args_hint="start <cli> <workdir> | send <msg> | poll | log | stop | list | status",
    )


__all__ = ["register", "__version__"]
