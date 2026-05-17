"""Filesystem helpers for plugin state."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import Optional


def hermes_home() -> Path:
    """Resolve the Hermes home directory.

    Prefers `HERMES_HOME`, falls back to `~/.hermes`. We deliberately avoid
    importing any Hermes internals so the plugin works in test/smoke contexts.
    """
    explicit = os.environ.get("HERMES_HOME")
    if explicit:
        return Path(explicit).expanduser()
    return Path.home() / ".hermes"


def plugin_state_dir(override: Optional[Path] = None) -> Path:
    """Directory where per-session state files live."""
    if override is not None:
        return Path(override)
    return hermes_home() / "interactive-cli"


def atomic_write_text(path: Path, content: str) -> None:
    """Atomically replace `path` with `content`."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=path.name + ".",
        suffix=".tmp",
        dir=str(path.parent),
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except FileNotFoundError:
            pass
        raise
