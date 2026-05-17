"""Adapters describe how to launch and steer each supported CLI."""

from __future__ import annotations

import os
import shlex
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Mapping, Optional


_SENSITIVE_ENV_NAME_PARTS = (
    "TOKEN",
    "SECRET",
    "PASSWORD",
    "PASSWD",
    "API_KEY",
    "PRIVATE_KEY",
    "CREDENTIAL",
)


@dataclass(frozen=True)
class Adapter:
    """How to drive one interactive CLI."""

    name: str
    build_command: Callable[[Mapping[str, str], str], str]
    exit_strategy: str  # "slash_exit", "ctrl_c", "close"
    ready_hints: tuple[str, ...] = ()
    trust_hints: tuple[str, ...] = ()
    workdir_validators: tuple[Callable[[str], Optional[str]], ...] = ()
    warnings: tuple[str, ...] = ()


def _format_env_prefix(env_overrides: Mapping[str, str]) -> str:
    if not env_overrides:
        return ""
    parts: List[str] = []
    for key, value in env_overrides.items():
        if not _is_safe_env_key(key):
            raise ValueError(f"Invalid environment variable name: {key!r}")
        if _is_sensitive_env_key(key):
            raise ValueError(
                f"Refusing to put sensitive environment variable {key!r} in the launch command. "
                "Configure secrets in the CLI/provider directly instead."
            )
        parts.append(f"{key}={shlex.quote(str(value))}")
    return " ".join(parts)


def _is_safe_env_key(key: str) -> bool:
    if not key:
        return False
    if not (key[0].isalpha() or key[0] == "_"):
        return False
    return all(ch.isalnum() or ch == "_" for ch in key)


def _is_sensitive_env_key(key: str) -> bool:
    upper = key.upper()
    return any(part in upper for part in _SENSITIVE_ENV_NAME_PARTS)


def redact_command(command: str, env_overrides: Mapping[str, str]) -> str:
    """Return a display-safe command with leading environment values hidden.

    Hermes' terminal primitive currently accepts environment overrides only by
    embedding them in the shell command. The real command is needed for launch,
    but plugin state and tool responses should not persist caller-supplied
    values or auto-injected HOME/PATH values from the local Claude adapter.
    """
    try:
        tokens = shlex.split(command)
    except ValueError:
        return "<redacted launch command>"

    redacted_tokens: List[str] = []
    in_env_prefix = True
    for token in tokens:
        if in_env_prefix and "=" in token:
            key, _value = token.split("=", 1)
            if _is_safe_env_key(key):
                redacted_tokens.append(f"{key}=<redacted>")
                continue
        in_env_prefix = False
        redacted_tokens.append(shlex.quote(token))

    return " ".join(redacted_tokens)


def _claude_command(env_overrides: Mapping[str, str], workdir: str) -> str:
    """Build the Claude launch command.

    Prefers the user-local install at `~/.local/bin/claude` if present, with
    `HOME` and `PATH` set explicitly so subshell env doesn't shadow it.
    """
    local_claude = Path.home() / ".local" / "bin" / "claude"
    merged = dict(env_overrides)
    if local_claude.exists():
        merged.setdefault("HOME", str(Path.home()))
        existing_path = merged.get("PATH") or os.environ.get("PATH", "")
        local_bin = str(local_claude.parent)
        if local_bin not in existing_path.split(":"):
            merged["PATH"] = f"{local_bin}:{existing_path}" if existing_path else local_bin
        else:
            merged.setdefault("PATH", existing_path)
    prefix = _format_env_prefix(merged)
    base = "claude"
    return f"{prefix} {base}".strip()


def _codex_command(env_overrides: Mapping[str, str], workdir: str) -> str:
    prefix = _format_env_prefix(env_overrides)
    return f"{prefix} codex".strip()


def _opencode_command(env_overrides: Mapping[str, str], workdir: str) -> str:
    prefix = _format_env_prefix(env_overrides)
    return f"{prefix} opencode".strip()


def _codex_validate_workdir(workdir: str) -> Optional[str]:
    """Codex prefers running inside a git repo — emit a soft warning if not."""
    try:
        path = Path(workdir).resolve()
    except OSError:
        return f"workdir {workdir!r} is not resolvable"
    git_dir = path / ".git"
    cur = path
    # Walk upwards looking for a .git entry.
    for _ in range(64):
        if (cur / ".git").exists():
            return None
        if cur.parent == cur:
            break
        cur = cur.parent
    if git_dir.exists():
        return None
    return f"workdir {workdir} is not inside a git repository — codex may refuse to start"


CLAUDE_ADAPTER = Adapter(
    name="claude",
    build_command=_claude_command,
    exit_strategy="slash_exit",
    ready_hints=("❯", "trust this folder", "Do you trust", "permission"),
    trust_hints=("trust this folder", "Do you trust"),
)

CODEX_ADAPTER = Adapter(
    name="codex",
    build_command=_codex_command,
    exit_strategy="ctrl_c",
    ready_hints=("›", "codex>", "User:"),
    workdir_validators=(_codex_validate_workdir,),
)

OPENCODE_ADAPTER = Adapter(
    name="opencode",
    build_command=_opencode_command,
    exit_strategy="ctrl_c",
    ready_hints=("opencode>", ">"),
    warnings=("opencode does not accept '/exit' — use stop to send Ctrl+C.",),
)


def _custom_factory(command: str) -> Adapter:
    if not command or not command.strip():
        raise ValueError("custom adapter requires a non-empty command")
    cmd = command.strip()

    def build(env_overrides: Mapping[str, str], workdir: str) -> str:
        prefix = _format_env_prefix(env_overrides)
        return f"{prefix} {cmd}".strip()

    return Adapter(
        name="custom",
        build_command=build,
        exit_strategy="close",
    )


def get_adapter(cli: str, command: Optional[str] = None) -> Adapter:
    if cli == "claude":
        return CLAUDE_ADAPTER
    if cli == "codex":
        return CODEX_ADAPTER
    if cli == "opencode":
        return OPENCODE_ADAPTER
    if cli == "custom":
        return _custom_factory(command or "")
    raise ValueError(f"Unsupported cli: {cli!r}")


__all__ = [
    "Adapter",
    "CLAUDE_ADAPTER",
    "CODEX_ADAPTER",
    "OPENCODE_ADAPTER",
    "get_adapter",
    "redact_command",
]
