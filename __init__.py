"""Hermes directory-plugin shim.

Hermes loads `__init__.py` from the plugin root. The real package lives in
`hermes_interactive_cli` so the same code works both as a directory plugin
and as an importable package.
"""

from __future__ import annotations

try:
    from .hermes_interactive_cli import register
except ImportError:  # pragma: no cover - fallback for older loaders / pytest
    import sys
    from pathlib import Path

    plugin_dir = Path(__file__).resolve().parent
    if str(plugin_dir) not in sys.path:
        sys.path.insert(0, str(plugin_dir))
    from hermes_interactive_cli import register  # type: ignore[no-redef]

__all__ = ["register"]
