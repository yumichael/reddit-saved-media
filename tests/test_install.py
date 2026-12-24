"""Tests for install LaunchAgent rendering and file installation."""

import plistlib
import subprocess
import sys

from tests.helpers import REPO_ROOT, load_script


INSTALL_SCRIPT = REPO_ROOT / "install"
install_mod = load_script("install", "reddit_saved_install")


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
    # Verify CLI invocation succeeds with --no-load into an isolated HOME LaunchAgents dir.
    fake_home = workspace["tmp"] / "home"
    fake_home.mkdir()
    env = stub_tools["env"](HOME=str(fake_home))
    res = subprocess.run(
        [
            sys.executable, INSTALL_SCRIPT, "--no-load",
            "--state", workspace["state"],
            "--inbox", workspace["inbox"],
            "--queue", workspace["queue"],
            "--mapping", workspace["mapping"],
        ],
        env=env, capture_output=True, text=True,
    )
    assert res.returncode == 0, res.stderr + res.stdout
    assert (fake_home / "Library/LaunchAgents/local.reddit-saved-media.plist").is_file()
