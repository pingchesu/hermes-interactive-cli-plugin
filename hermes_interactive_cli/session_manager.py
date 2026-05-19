"""Session lifecycle, persistence, and dispatch wiring."""

from __future__ import annotations

import json
import os
import re
import shlex
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional

from .adapters import Adapter, get_adapter, redact_command
from .paths import atomic_write_text, plugin_state_dir
from .sanitize import strip_ansi, tail_lines

DispatchFn = Callable[[str, Dict[str, Any]], Any]


def _env_session_key() -> Optional[str]:
    """Derive a session key from Hermes session env vars, if available.

    Messaging gateway sessions expose platform/chat/thread pieces. The TUI
    slash-command path exposes a single opaque ``HERMES_SESSION_KEY`` instead;
    prefer it when present so plugin slash commands in the same TUI session can
    find the session started by earlier plugin slash commands.
    """
    direct = (os.environ.get("HERMES_SESSION_KEY") or "").strip()
    if direct:
        return direct
    platform = os.environ.get("HERMES_SESSION_PLATFORM")
    chat_id = os.environ.get("HERMES_SESSION_CHAT_ID")
    thread_id = os.environ.get("HERMES_SESSION_THREAD_ID")
    parts = [p for p in (platform, chat_id, thread_id) if p]
    if not parts:
        return None
    return ":".join(parts)


def derive_session_key(
    explicit: Optional[str],
    cli: Optional[str],
    workdir: Optional[str],
) -> str:
    """Choose a stable session key for this call."""
    if explicit:
        return explicit.strip()
    env = _env_session_key()
    if env:
        return env
    cli_part = cli or "unknown"
    wd_part = workdir or "cwd"
    return f"default:{cli_part}:{wd_part}"


@dataclass
class SessionRecord:
    session_key: str
    session_id: str
    cli: str
    workdir: str
    command: str
    created_at: float
    last_used_at: float
    exit_strategy: str
    warnings: List[str] = field(default_factory=list)
    auto_trust_armed: bool = False
    closed: bool = False


def _coerce_dispatch_result(result: Any) -> Dict[str, Any]:
    """Hermes tool dispatch returns either a JSON string or a dict."""
    if result is None:
        return {}
    if isinstance(result, dict):
        return result
    if isinstance(result, (bytes, bytearray)):
        try:
            result = result.decode("utf-8", errors="replace")
        except Exception:
            return {"raw": repr(result)}
    if isinstance(result, str):
        try:
            return json.loads(result)
        except json.JSONDecodeError:
            return {"raw": result}
    return {"raw": repr(result)}


def _is_local_terminal_env() -> bool:
    return (os.environ.get("TERMINAL_ENV") or "local").lower() == "local"


def _redact_launch_from_payload(value: Any, launch_cmd: str, display_cmd: str) -> Any:
    """Recursively replace the real launch command in dispatch diagnostics."""
    if isinstance(value, str):
        redacted = value.replace(launch_cmd, display_cmd)
        try:
            launch_tokens = shlex.split(launch_cmd)
            display_tokens = shlex.split(display_cmd)
        except ValueError:
            return redacted
        for launch_token, display_token in zip(launch_tokens, display_tokens):
            if "<redacted>" not in display_token:
                continue
            redacted = redacted.replace(launch_token, display_token)
            if "=" in launch_token:
                key, token_value = launch_token.split("=", 1)
                quoted_value = shlex.quote(token_value)
                for raw_form in (
                    f"{key}={token_value}",
                    f"{key}={quoted_value}",
                    f'{key}="{token_value}"',
                    f"{key}='{token_value}'",
                ):
                    redacted = redacted.replace(raw_form, display_token)
                # Dispatch diagnostics may echo only a prefix of a shell-quoted
                # env assignment (e.g. `FOO='hello`). Redact the whole observed
                # assignment fragment rather than trying to preserve partial text.
                redacted = re.sub(
                    rf"(?<![A-Za-z0-9_]){re.escape(key)}=(?:'[^']*'?|\"[^\"]*\"?|\S*)",
                    display_token,
                    redacted,
                )
        return redacted
    if isinstance(value, dict):
        return {k: _redact_launch_from_payload(v, launch_cmd, display_cmd) for k, v in value.items()}
    if isinstance(value, list):
        return [_redact_launch_from_payload(v, launch_cmd, display_cmd) for v in value]
    return value


def _dispatch_failed(out: Dict[str, Any]) -> bool:
    return out.get("success") is False or bool(out.get("error"))


def _dispatch_error(out: Dict[str, Any], default: str) -> str:
    return str(out.get("error") or default)


class SessionManager:
    """Tracks `interactive_cli` sessions and dispatches against terminal/process."""

    def __init__(
        self,
        ctx: Any = None,
        *,
        dispatch: Optional[DispatchFn] = None,
        state_dir: Optional[Path] = None,
    ) -> None:
        self._ctx = ctx
        self._dispatch_override = dispatch
        self._state_dir = plugin_state_dir(state_dir)
        self._state_path = self._state_dir / "sessions.json"
        self._lock = threading.RLock()
        self._sessions: Dict[str, SessionRecord] = {}
        self._load()

    # --- dispatch wiring -------------------------------------------------

    def _dispatch(self, name: str, args: Dict[str, Any]) -> Dict[str, Any]:
        fn: Optional[DispatchFn] = self._dispatch_override
        if fn is None and self._ctx is not None:
            fn = getattr(self._ctx, "dispatch_tool", None)
        if fn is None:
            raise RuntimeError(
                "interactive-cli: no dispatch_tool available — pass `dispatch=` or a ctx."
            )
        return _coerce_dispatch_result(fn(name, args))

    # --- persistence -----------------------------------------------------

    def _load(self) -> None:
        try:
            if not self._state_path.exists():
                return
            data = json.loads(self._state_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        if not isinstance(data, dict):
            return
        for key, raw in (data.get("sessions") or {}).items():
            try:
                self._sessions[key] = SessionRecord(**raw)
            except TypeError:
                continue

    def _persist(self) -> None:
        payload = {
            "sessions": {key: asdict(rec) for key, rec in self._sessions.items()},
            "saved_at": time.time(),
        }
        try:
            atomic_write_text(self._state_path, json.dumps(payload, indent=2))
        except OSError:
            # Persistence is best-effort: in-memory state is still correct.
            pass

    # --- public API ------------------------------------------------------

    @property
    def state_path(self) -> Path:
        return self._state_path

    def resolve(
        self,
        session_key: Optional[str],
        session_id: Optional[str],
    ) -> Optional[SessionRecord]:
        with self._lock:
            if session_key and session_key in self._sessions:
                return self._sessions[session_key]
            if session_id:
                for rec in self._sessions.values():
                    if rec.session_id == session_id:
                        return rec
            if session_key is None and session_id is None:
                env_key = _env_session_key()
                if env_key and env_key in self._sessions:
                    return self._sessions[env_key]
                if not env_key:
                    active = [rec for rec in self._sessions.values() if not rec.closed]
                    if len(active) == 1:
                        return active[0]
            return None

    def list_sessions(self) -> List[Dict[str, Any]]:
        with self._lock:
            return [asdict(rec) for rec in self._sessions.values()]

    # --- actions ---------------------------------------------------------

    def start(
        self,
        *,
        cli: str,
        workdir: str,
        session_key: Optional[str] = None,
        command: Optional[str] = None,
        env_overrides: Optional[Mapping[str, str]] = None,
        prompt: Optional[str] = None,
        auto_trust: bool = False,
    ) -> Dict[str, Any]:
        env_overrides = dict(env_overrides or {})
        warnings: List[str] = []

        if not _is_local_terminal_env():
            warnings.append(
                "TERMINAL_ENV is not 'local'; interactive CLIs may not behave correctly."
            )

        wd_path = Path(workdir).expanduser() if workdir else None
        if wd_path is None or not str(wd_path):
            return {
                "success": False,
                "action": "start",
                "error": "workdir is required for 'start'",
            }
        if not wd_path.exists() or not wd_path.is_dir():
            return {
                "success": False,
                "action": "start",
                "error": f"workdir does not exist or is not a directory: {wd_path}",
            }

        try:
            adapter: Adapter = get_adapter(cli, command=command)
        except ValueError as exc:
            return {"success": False, "action": "start", "error": str(exc)}

        for validator in adapter.workdir_validators:
            msg = validator(str(wd_path))
            if msg:
                warnings.append(msg)
        warnings.extend(adapter.warnings)

        try:
            launch_cmd = adapter.build_command(env_overrides, str(wd_path))
        except ValueError as exc:
            return {"success": False, "action": "start", "error": str(exc)}
        display_cmd = redact_command(launch_cmd, env_overrides)

        key = derive_session_key(session_key, cli, str(wd_path))

        with self._lock:
            existing = self._sessions.get(key)
            if existing and not existing.closed:
                # Reuse if still alive — let caller decide via `status`/`stop`.
                return {
                    "success": False,
                    "action": "start",
                    "error": (
                        f"session_key {key!r} is already active "
                        f"(session_id={existing.session_id}); stop it first."
                    ),
                    "session_key": key,
                    "session_id": existing.session_id,
                }

        terminal_args = {
            "command": launch_cmd,
            "background": True,
            "pty": True,
            "workdir": str(wd_path),
        }
        raw = self._dispatch("terminal", terminal_args)
        session_id = raw.get("session_id") or raw.get("id")
        if _dispatch_failed(raw) or not session_id:
            return {
                "success": False,
                "action": "start",
                "error": _dispatch_error(raw, "terminal dispatch did not return a session_id"),
                "raw": _redact_launch_from_payload(raw, launch_cmd, display_cmd),
                "warnings": warnings,
            }

        now = time.time()
        record = SessionRecord(
            session_key=key,
            session_id=str(session_id),
            cli=adapter.name,
            workdir=str(wd_path),
            command=display_cmd,
            created_at=now,
            last_used_at=now,
            exit_strategy=adapter.exit_strategy,
            warnings=list(warnings),
            auto_trust_armed=bool(auto_trust) and adapter.name == "claude",
        )
        with self._lock:
            self._sessions[key] = record
            self._persist()

        result: Dict[str, Any] = {
            "success": True,
            "action": "start",
            "session_key": key,
            "session_id": record.session_id,
            "cli": record.cli,
            "workdir": record.workdir,
            "command": record.command,
            "warnings": warnings,
        }

        if record.auto_trust_armed:
            trust_outcome = self._maybe_auto_trust(record, adapter)
            if trust_outcome:
                result["auto_trust"] = trust_outcome
                if trust_outcome.get("error"):
                    result["success"] = False
                    result["error"] = trust_outcome["error"]

        if prompt:
            send_result = self.send(session_key=key, prompt=prompt, raw=False)
            result["initial_send"] = send_result
            if send_result.get("success") is not True:
                result["success"] = False
                result["error"] = send_result.get("error") or "initial prompt send failed"

        return result

    # ------------------------------------------------------------------

    def _maybe_auto_trust(
        self,
        record: SessionRecord,
        adapter: Adapter,
        *,
        poll_attempts: int = 6,
        poll_interval: float = 0.4,
    ) -> Dict[str, Any]:
        """Press Enter once if Claude's trust prompt is detected."""
        if adapter.name != "claude" or not adapter.trust_hints:
            return {"applied": False, "reason": "adapter does not support auto-trust"}
        for _ in range(max(1, poll_attempts)):
            snapshot = self._dispatch("process", {"action": "poll", "session_id": record.session_id})
            if _dispatch_failed(snapshot):
                return {
                    "applied": False,
                    "error": _dispatch_error(snapshot, "auto-trust poll failed"),
                    "raw": snapshot,
                }
            text = strip_ansi(snapshot.get("output") or snapshot.get("data") or "")
            if any(hint.lower() in text.lower() for hint in adapter.trust_hints):
                submit = self._dispatch("process", {"action": "submit", "session_id": record.session_id, "data": ""})
                if _dispatch_failed(submit):
                    return {
                        "applied": False,
                        "error": _dispatch_error(submit, "auto-trust submit failed"),
                        "raw": submit,
                    }
                with self._lock:
                    record.auto_trust_armed = False
                    self._persist()
                return {"applied": True}
            time.sleep(poll_interval)
        return {"applied": False, "reason": "no trust prompt observed"}

    def send(
        self,
        *,
        session_key: Optional[str] = None,
        session_id: Optional[str] = None,
        prompt: str = "",
        raw: bool = False,
    ) -> Dict[str, Any]:
        record = self.resolve(session_key, session_id)
        if record is None:
            return {
                "success": False,
                "action": "send",
                "error": "no matching session found",
            }
        action = "write" if raw else "submit"
        if not isinstance(prompt, str):
            return {
                "success": False,
                "action": "send",
                "error": "prompt must be a string",
                "session_key": record.session_key,
                "session_id": record.session_id,
            }
        out = self._dispatch(
            "process",
            {"action": action, "session_id": record.session_id, "data": prompt},
        )
        record.last_used_at = time.time()
        with self._lock:
            self._persist()
        failed = _dispatch_failed(out)
        return {
            "success": not failed,
            "action": "send",
            "session_key": record.session_key,
            "session_id": record.session_id,
            "cli": record.cli,
            "raw": raw,
            "dispatched": out,
            **({"error": _dispatch_error(out, "process send failed")} if failed else {}),
        }

    def poll(
        self,
        *,
        session_key: Optional[str] = None,
        session_id: Optional[str] = None,
        lines: Optional[int] = None,
    ) -> Dict[str, Any]:
        record = self.resolve(session_key, session_id)
        if record is None:
            return {"success": False, "action": "poll", "error": "no matching session found"}
        out = self._dispatch("process", {"action": "poll", "session_id": record.session_id})
        if _dispatch_failed(out):
            return {
                "success": False,
                "action": "poll",
                "session_key": record.session_key,
                "session_id": record.session_id,
                "cli": record.cli,
                "error": _dispatch_error(out, "process poll failed"),
                "raw": out,
            }
        raw_text = out.get("output") or out.get("data") or ""
        clean = strip_ansi(raw_text)
        if lines is not None:
            clean = tail_lines(clean, int(lines))
        return {
            "success": True,
            "action": "poll",
            "session_key": record.session_key,
            "session_id": record.session_id,
            "cli": record.cli,
            "status": out.get("status") or out.get("state"),
            "output": clean,
            "raw_available": bool(raw_text and raw_text != clean),
        }

    def log(
        self,
        *,
        session_key: Optional[str] = None,
        session_id: Optional[str] = None,
        offset: int = 0,
        limit: int = 200,
    ) -> Dict[str, Any]:
        record = self.resolve(session_key, session_id)
        if record is None:
            return {"success": False, "action": "log", "error": "no matching session found"}
        out = self._dispatch(
            "process",
            {
                "action": "log",
                "session_id": record.session_id,
                "offset": int(offset),
                "limit": int(limit),
            },
        )
        text = out.get("output") or out.get("data") or ""
        if _dispatch_failed(out):
            return {
                "success": False,
                "action": "log",
                "session_key": record.session_key,
                "session_id": record.session_id,
                "cli": record.cli,
                "error": _dispatch_error(out, "process log failed"),
                "raw": out,
            }
        return {
            "success": True,
            "action": "log",
            "session_key": record.session_key,
            "session_id": record.session_id,
            "cli": record.cli,
            "offset": offset,
            "limit": limit,
            "log": strip_ansi(text),
        }

    def stop(
        self,
        *,
        session_key: Optional[str] = None,
        session_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        record = self.resolve(session_key, session_id)
        if record is None:
            return {"success": False, "action": "stop", "error": "no matching session found"}

        warnings: List[str] = []
        outcomes: List[Dict[str, Any]] = []
        strategy = record.exit_strategy

        if strategy == "slash_exit":
            outcomes.append(
                self._dispatch(
                    "process",
                    {"action": "submit", "session_id": record.session_id, "data": "/exit"},
                )
            )
        elif strategy == "ctrl_c":
            # Ctrl-C twice usually escapes nested prompts.
            outcomes.append(
                self._dispatch(
                    "process",
                    {"action": "write", "session_id": record.session_id, "data": "\x03"},
                )
            )
        elif strategy == "close":
            outcomes.append(
                self._dispatch("process", {"action": "close", "session_id": record.session_id})
            )
        else:  # pragma: no cover - defensive
            warnings.append(f"unknown exit_strategy {strategy!r}; falling back to kill")

        # Always fall back to kill so we don't leak processes.
        outcomes.append(
            self._dispatch("process", {"action": "kill", "session_id": record.session_id})
        )

        with self._lock:
            record.closed = True
            record.last_used_at = time.time()
            self._persist()

        return {
            "success": not any(_dispatch_failed(out) for out in outcomes),
            "action": "stop",
            "session_key": record.session_key,
            "session_id": record.session_id,
            "cli": record.cli,
            "exit_strategy": strategy,
            "warnings": warnings,
            "dispatched": outcomes,
        }

    def status(
        self,
        *,
        session_key: Optional[str] = None,
        session_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        record = self.resolve(session_key, session_id)
        if record is None:
            return {"success": False, "action": "status", "error": "no matching session found"}
        return {"success": True, "action": "status", **asdict(record)}


def make_handler(manager: SessionManager) -> Callable[..., str]:
    """Build the JSON-string-returning tool handler bound to `manager`."""

    def handler(params: Optional[Dict[str, Any]] = None, **kwargs: Any) -> str:
        payload: Dict[str, Any] = dict(params or {})
        # Hermes occasionally passes kwargs instead of params=dict.
        for key, value in kwargs.items():
            if key == "task_id":
                continue
            payload.setdefault(key, value)
        try:
            return json.dumps(_dispatch_action(manager, payload), ensure_ascii=False)
        except Exception as exc:  # pragma: no cover - defensive surface
            return json.dumps(
                {"success": False, "action": payload.get("action"), "error": f"{type(exc).__name__}: {exc}"},
                ensure_ascii=False,
            )

    return handler


def _dispatch_action(manager: SessionManager, payload: Dict[str, Any]) -> Dict[str, Any]:
    action = (payload.get("action") or "").strip().lower()
    if not action:
        return {"success": False, "error": "missing 'action'"}

    session_key = payload.get("session_key")
    session_id = payload.get("session_id")

    if action == "start":
        cli = payload.get("cli")
        if not cli:
            return {"success": False, "action": "start", "error": "'cli' is required for start"}
        workdir = payload.get("workdir")
        if not workdir:
            return {"success": False, "action": "start", "error": "'workdir' is required for start"}
        return manager.start(
            cli=cli,
            workdir=workdir,
            session_key=session_key,
            command=payload.get("command"),
            env_overrides=payload.get("env_overrides") or {},
            prompt=payload.get("prompt"),
            auto_trust=bool(payload.get("auto_trust", False)),
        )
    if action == "send":
        prompt = payload.get("prompt")
        if prompt is None:
            return {"success": False, "action": "send", "error": "'prompt' is required for send"}
        return manager.send(
            session_key=session_key,
            session_id=session_id,
            prompt=prompt,
            raw=bool(payload.get("raw", False)),
        )
    if action == "poll":
        return manager.poll(
            session_key=session_key,
            session_id=session_id,
            lines=payload.get("lines"),
        )
    if action == "log":
        return manager.log(
            session_key=session_key,
            session_id=session_id,
            offset=int(payload.get("offset", 0) or 0),
            limit=int(payload.get("limit", 200) or 200),
        )
    if action == "stop":
        return manager.stop(session_key=session_key, session_id=session_id)
    if action == "list":
        return {"success": True, "action": "list", "sessions": manager.list_sessions()}
    if action == "status":
        return manager.status(session_key=session_key, session_id=session_id)

    return {"success": False, "error": f"unknown action: {action!r}"}


__all__ = [
    "SessionManager",
    "SessionRecord",
    "derive_session_key",
    "make_handler",
]
