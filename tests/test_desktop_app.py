"""Tests for the all-in-one standalone desktop package entrypoint."""

from __future__ import annotations

import os
import stat
from pathlib import Path

from aibrain import __version__, desktop_app
from aibrain.harness.cli import project_roots
from aibrain.settings import Settings


def test_prepare_workspace_initializes_once_and_is_idempotent(tmp_path, monkeypatch):
    monkeypatch.delenv("BRAIN_TOKEN", raising=False)
    data = tmp_path / "sumiq-brain"

    first = desktop_app.prepare_workspace(data, brain_name="my-brain")
    assert first["first_run"] is True
    assert (data / "vault" / "brain.yaml").is_file()
    assert (data / "vault" / "index.md").is_file()
    assert (data / "config" / "config.yaml").is_file()
    assert (data / "config" / "recipes").is_dir()
    assert (data / "workspaces").is_dir()
    assert (data / "harness").is_dir()
    token_file = Path(first["token_file"])
    assert token_file.is_file()
    assert len(str(first["token"])) == 64
    if os.name != "nt":
        assert stat.S_IMODE(token_file.stat().st_mode) == 0o600

    # Second launch reuses existing vault, config, and MCP token.
    second = desktop_app.prepare_workspace(data, brain_name="other-name")
    assert second["first_run"] is False
    assert second["token"] == first["token"]


def test_desktop_version_and_subcommand_dispatch(capsys, tmp_path):
    assert desktop_app.run_desktop(["--version"]) == 0
    assert f"sumiq-brain v{__version__}" in capsys.readouterr().out

    # Built-in connector subcommand works from the same all-in-one binary.
    assert desktop_app.run_desktop(["connect", "--version"]) == 0
    assert "sumiq-brain-connector protocol v1" in capsys.readouterr().out

    # Standard `brain` CLI subcommands dispatch through `run_desktop`.
    vault_dir = tmp_path / "cli-vault"
    assert desktop_app.run_desktop(["init", str(vault_dir), "--no-git"]) == 0
    assert (vault_dir / "brain.yaml").is_file()
    assert desktop_app.run_desktop(["check", str(vault_dir)]) == 0
    assert "no problems found" in capsys.readouterr().out


def test_project_roots_merges_env_var(tmp_path, monkeypatch):
    extra = tmp_path / "my-repos"
    extra.mkdir()
    monkeypatch.setenv("BRAIN_PROJECT_ROOTS", str(extra))
    roots = project_roots(Settings({}, {}))
    assert extra in roots
