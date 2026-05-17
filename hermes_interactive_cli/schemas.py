"""JSON schema for the `interactive_cli` tool."""

from __future__ import annotations

SUPPORTED_CLIS = ["claude", "codex", "opencode", "custom"]
SUPPORTED_ACTIONS = ["start", "send", "poll", "log", "stop", "list", "status"]


INTERACTIVE_CLI_SCHEMA = {
    "name": "interactive_cli",
    "description": (
        "Manage interactive CLI sessions (Claude Code, Codex, OpenCode, or a custom command). "
        "Built on top of Hermes terminal+process primitives. Sessions are tracked by an "
        "explicit session_key, or derived automatically from the current Hermes chat."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": SUPPORTED_ACTIONS,
                "description": (
                    "start: launch an interactive CLI. "
                    "send: deliver a prompt to the running session. "
                    "poll: return recent output and status. "
                    "log: paginated full log. "
                    "stop: shut the session down cleanly. "
                    "list: enumerate known sessions. "
                    "status: report session metadata only."
                ),
            },
            "cli": {
                "type": "string",
                "enum": SUPPORTED_CLIS,
                "description": "Which interactive CLI to launch (used by 'start').",
            },
            "workdir": {
                "type": "string",
                "description": "Absolute working directory for the CLI (required for 'start').",
            },
            "session_key": {
                "type": "string",
                "description": (
                    "Stable key to reference this session across calls. If omitted, derived "
                    "from Hermes session env vars or 'default:<cli>:<workdir>'."
                ),
            },
            "session_id": {
                "type": "string",
                "description": "Underlying process session id from Hermes terminal/process registry.",
            },
            "command": {
                "type": "string",
                "description": "Override the adapter command (required when cli='custom').",
            },
            "env_overrides": {
                "type": "object",
                "description": (
                    "Optional non-secret environment variables to prepend to the launch command. "
                    "Secret-looking keys are refused because terminal launches do not have a separate env channel; "
                    "accepted values are redacted from plugin state and responses."
                ),
                "additionalProperties": {"type": "string"},
            },
            "prompt": {
                "type": "string",
                "description": "Initial prompt to send after the CLI is ready ('start'), or the message body ('send').",
            },
            "auto_trust": {
                "type": "boolean",
                "default": False,
                "description": (
                    "If true, press Enter once if Claude Code shows its 'Do you trust this folder?' "
                    "prompt. Defaults to false. Never auto-confirms any other permission prompt."
                ),
            },
            "raw": {
                "type": "boolean",
                "default": False,
                "description": "If true, send the prompt as raw stdin (no trailing Enter). Defaults to false.",
            },
            "lines": {
                "type": "integer",
                "minimum": 1,
                "description": "Max output lines for 'poll'.",
            },
            "offset": {
                "type": "integer",
                "minimum": 0,
                "description": "Starting line offset for 'log'.",
            },
            "limit": {
                "type": "integer",
                "minimum": 1,
                "description": "Max lines for 'log'.",
            },
        },
        "required": ["action"],
    },
}
