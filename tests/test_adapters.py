from pathlib import Path

import pytest

from hermes_interactive_cli.adapters import (
    CLAUDE_ADAPTER,
    CODEX_ADAPTER,
    OPENCODE_ADAPTER,
    get_adapter,
)


def test_get_adapter_returns_correct_names():
    assert get_adapter("claude") is CLAUDE_ADAPTER
    assert get_adapter("codex") is CODEX_ADAPTER
    assert get_adapter("opencode") is OPENCODE_ADAPTER


def test_get_adapter_custom_requires_command():
    with pytest.raises(ValueError):
        get_adapter("custom")
    custom = get_adapter("custom", command="mytool --interactive")
    assert custom.name == "custom"
    cmd = custom.build_command({}, "/tmp")
    assert "mytool --interactive" in cmd


def test_get_adapter_unknown_raises():
    with pytest.raises(ValueError):
        get_adapter("emacs")


def test_claude_command_when_local_claude_exists(monkeypatch, tmp_path):
    fake_home = tmp_path / "home"
    (fake_home / ".local" / "bin").mkdir(parents=True)
    fake_claude = fake_home / ".local" / "bin" / "claude"
    fake_claude.write_text("#!/bin/sh\n")
    fake_claude.chmod(0o755)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: fake_home))
    monkeypatch.setenv("PATH", "/usr/bin")

    cmd = CLAUDE_ADAPTER.build_command({}, str(tmp_path))
    assert "HOME=" in cmd
    assert str(fake_home) in cmd
    assert "PATH=" in cmd
    assert str(fake_home / ".local" / "bin") in cmd
    assert cmd.endswith(" claude")


def test_claude_command_when_local_claude_missing(monkeypatch, tmp_path):
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: fake_home))
    cmd = CLAUDE_ADAPTER.build_command({}, str(tmp_path))
    assert cmd == "claude"


def test_codex_workdir_validator_warns_outside_git(workdir):
    msg = CODEX_ADAPTER.workdir_validators[0](str(workdir))
    assert msg is not None
    assert "git" in msg


def test_codex_workdir_validator_ok_inside_git(git_workdir):
    assert CODEX_ADAPTER.workdir_validators[0](str(git_workdir)) is None


def test_opencode_has_warning_about_slash_exit():
    assert any("/exit" in w for w in OPENCODE_ADAPTER.warnings)


def test_exit_strategies():
    assert CLAUDE_ADAPTER.exit_strategy == "slash_exit"
    assert CODEX_ADAPTER.exit_strategy == "ctrl_c"
    assert OPENCODE_ADAPTER.exit_strategy == "ctrl_c"


def test_env_overrides_quoted_safely():
    cmd = CODEX_ADAPTER.build_command({"FOO_BAR": "hello world; rm -rf /"}, "/tmp")
    # Value must be quoted, no unquoted semicolon allowed.
    assert "FOO_BAR=" in cmd
    # Whatever shell sees, the value must be a single shell-quoted token.
    assert "'hello world; rm -rf /'" in cmd


def test_env_overrides_rejects_invalid_key():
    with pytest.raises(ValueError):
        CODEX_ADAPTER.build_command({"BAD KEY": "x"}, "/tmp")
    with pytest.raises(ValueError):
        CODEX_ADAPTER.build_command({"1FIRST": "x"}, "/tmp")


def test_claude_ready_and_trust_hints():
    assert "❯" in CLAUDE_ADAPTER.ready_hints
    assert any("trust" in h.lower() for h in CLAUDE_ADAPTER.trust_hints)
    assert any("permission" in h.lower() for h in CLAUDE_ADAPTER.ready_hints)
