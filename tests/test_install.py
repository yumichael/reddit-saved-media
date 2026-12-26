"""Tests for install LaunchAgent rendering and file installation."""

import os
from pathlib import Path
import plistlib
import subprocess
import sys

from tests.helpers import REPO_ROOT, load_script


INSTALL_SCRIPT = REPO_ROOT / "install"
install_mod = load_script("install", "reddit_saved_install")


def test_python_dir_prefers_matching_stable_path_entry(tmp_path, monkeypatch):
    stable_bin = tmp_path / "stable_bin"
    stable_bin.mkdir()
    stable_python = stable_bin / "python3"
    stable_python.symlink_to(Path(sys.executable).resolve())

    # Outside a virtualenv, prefer the matching stable PATH directory.
    monkeypatch.setattr(sys, "prefix", sys.base_prefix)
    monkeypatch.setenv("PATH", f"{stable_bin}{os.pathsep}{os.environ.get('PATH', '')}")
    assert install_mod.python_dir() == (str(stable_bin), True)

    # Relative PATH entries become absolute without collapsing symlinked .. segments.
    target_deep = tmp_path / "target" / "deep"
    target_bin = tmp_path / "target" / "bin"
    target_deep.mkdir(parents=True)
    target_bin.mkdir(parents=True)
    (target_bin / "python3").symlink_to(Path(sys.executable).resolve())
    link = tmp_path / "link"
    link.symlink_to(target_deep)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", f"link/../bin{os.pathsep}{os.environ.get('PATH', '')}")
    assert install_mod.python_dir() == (f"{tmp_path}/link/../bin", True)

    # Inside a virtualenv, an external symlink to base python does not leave the virtualenv.
    venv_dir = tmp_path / "venv"
    venv_bin = venv_dir / "bin"
    venv_bin.mkdir(parents=True)
    venv_py = venv_bin / "python"
    venv_py.symlink_to(Path(sys.executable).resolve())
    monkeypatch.setattr(sys, "prefix", str(venv_dir))
    monkeypatch.setattr(sys, "executable", str(venv_py))
    monkeypatch.setenv("PATH", f"{stable_bin}{os.pathsep}{os.environ.get('PATH', '')}")
    assert install_mod.python_dir() == (str(venv_bin), False)

    # When PATH python3 points to a different binary outside a venv, fall back to sys.executable's parent.
    other_bin = tmp_path / "other_bin"
    other_bin.mkdir()
    other_python = other_bin / "python3"
    other_python.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    other_python.chmod(0o755)
    monkeypatch.setattr(sys, "prefix", sys.base_prefix)
    monkeypatch.setenv("PATH", str(other_bin))
    assert install_mod.python_dir() == (str(venv_bin), False)


def test_tool_path_preserves_original_path_order(tmp_path, monkeypatch):
    first_bin = tmp_path / "first_bin"
    second_bin = tmp_path / "second_bin"
    first_bin.mkdir()
    second_bin.mkdir()

    # gallery-dl exists in both bins (first_bin should win); python3 and other tools live in second_bin.
    for folder in (first_bin, second_bin):
        gdl = folder / "gallery-dl"
        gdl.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        gdl.chmod(0o755)
    for name in ("yt-dlp", "ffmpeg"):
        tool = second_bin / name
        tool.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        tool.chmod(0o755)
    (second_bin / "python3").symlink_to(Path(sys.executable).resolve())

    monkeypatch.setattr(sys, "prefix", sys.base_prefix)
    monkeypatch.setenv("PATH", f"{first_bin}{os.pathsep}{second_bin}")
    entries = install_mod.tool_path().split(os.pathsep)
    assert entries.index(str(first_bin)) < entries.index(str(second_bin))


def test_install_no_load_renders_valid_plist_and_copies_scripts(workspace, stub_tools, monkeypatch):
    launchagents = workspace["tmp"] / "LaunchAgents"
    monkeypatch.setenv("PATH", stub_tools["env"]()["PATH"])
    plist_path = install_mod.install(
        workspace["state"],
        workspace["inbox"],
        workspace["queue"],
        launchagents,
        load=False,
        mapping=workspace["mapping"],
    )
    assert plist_path.is_file()
    assert workspace["mapping"].is_file()
    for name in install_mod.SCRIPTS:
        installed = workspace["state"] / "bin" / name
        assert installed.is_file()

    with plist_path.open("rb") as f:
        definition = plistlib.load(f)
    assert definition["Label"] == "local.reddit-saved-media"
    assert definition["ProgramArguments"][0] == str(workspace["state"] / "bin/reddit-saved-schedule")
    assert str(workspace["inbox"]) in definition["ProgramArguments"]
    assert str(workspace["queue"]) in definition["ProgramArguments"]
    assert str(workspace["mapping"]) in definition["ProgramArguments"]
    assert definition["StandardOutPath"] == str(workspace["state"] / "run.log")
    assert str(stub_tools["bin_dir"]) in definition["EnvironmentVariables"]["PATH"]


def test_install_cli_no_load(workspace, stub_tools):
    # Invoke ./install directly so the shebang resolves via PATH to pytest's interpreter.
    fake_home = workspace["tmp"] / "home"
    fake_home.mkdir()
    env = stub_tools["env"](HOME=str(fake_home))
    res = subprocess.run(
        [
            INSTALL_SCRIPT, "--no-load",
            "--state", workspace["state"],
            "--inbox", workspace["inbox"],
            "--queue", workspace["queue"],
            "--mapping", workspace["mapping"],
        ],
        env=env, capture_output=True, text=True,
    )
    assert res.returncode == 0, res.stderr + res.stdout
    plist_path = fake_home / "Library/LaunchAgents/local.reddit-saved-media.plist"
    assert plist_path.is_file()
    assert (workspace["state"] / "paths.json").is_file()
    with plist_path.open("rb") as f:
        default_def = plistlib.load(f)
    assert "--no-notify" not in default_def["ProgramArguments"]

    res_quiet = subprocess.run(
        [
            INSTALL_SCRIPT, "--no-load", "--no-notify",
            "--state", workspace["state"],
            "--inbox", workspace["inbox"],
            "--queue", workspace["queue"],
            "--mapping", workspace["mapping"],
        ],
        env=env, capture_output=True, text=True,
    )
    assert res_quiet.returncode == 0, res_quiet.stderr + res_quiet.stdout
    with plist_path.open("rb") as f:
        quiet_def = plistlib.load(f)
    assert "--no-notify" in quiet_def["ProgramArguments"]


def test_bootstrap_agent_retries_transient_failure(tmp_path, monkeypatch, capsys):
    import pytest

    calls = []

    def fake_run(cmd, capture_output=True, text=True):
        calls.append(cmd)
        rc = 5 if len(calls) < 3 else 0
        return subprocess.CompletedProcess(cmd, rc, "", "Bootstrap failed: 5\n")

    monkeypatch.setattr(install_mod.subprocess, "run", fake_run)
    monkeypatch.setattr(install_mod.time, "sleep", lambda _: None)
    install_mod.bootstrap_agent("gui/501", tmp_path / "agent.plist", retries=5, initial_delay=0.01)
    assert len(calls) == 3

    # When retries are exhausted, captured launchctl diagnostics are printed before raising.
    def always_fail(cmd, capture_output=True, text=True):
        return subprocess.CompletedProcess(cmd, 5, "diag-out\n", "Bootstrap failed: 5: Input/output error\n")

    monkeypatch.setattr(install_mod.subprocess, "run", always_fail)
    with pytest.raises(subprocess.CalledProcessError):
        install_mod.bootstrap_agent("gui/501", tmp_path / "agent.plist", retries=2, initial_delay=0.01)
    captured = capsys.readouterr()
    assert "diag-out" in captured.out
    assert "Bootstrap failed: 5: Input/output error" in captured.err
