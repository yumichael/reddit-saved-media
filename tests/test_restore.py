"""Tests for reddit-saved-restore backup verification, LaunchAgent lifecycle, and filename rebuild."""

import fcntl
import hashlib
import json
from pathlib import Path
import plistlib
import sqlite3
import subprocess
import sys
import zipfile

import pytest

import reddit_saved_backup as backup
import reddit_saved_capture as capture_mod
import reddit_saved_config as config
import reddit_saved_metadata as metadata
from tests.helpers import PNG_1X1, REPO_ROOT, load_script, make_capture_json, make_post_data


RESTORE_SCRIPT = REPO_ROOT / "reddit-saved-restore"
DOWNLOAD_SCRIPT = REPO_ROOT / "reddit-saved-download"
restore_mod = load_script("reddit-saved-restore")


def _seed_archive_for_backup(state, mapping):
    db_path = state / "archive.sqlite3"
    with sqlite3.connect(db_path) as db:
        db.execute(
            "CREATE TABLE media (post_id TEXT, item INTEGER, filename TEXT NOT NULL, pending INTEGER NOT NULL, "
            "PRIMARY KEY (post_id, item))"
        )
        db.execute(
            "CREATE TABLE failures (post_id TEXT, item INTEGER, attempts INTEGER NOT NULL, PRIMARY KEY (post_id, item))"
        )
        db.execute("CREATE TABLE unresolved_posts (post_id TEXT PRIMARY KEY, reason TEXT NOT NULL)")
        db.execute("CREATE TABLE resolved_sources (post_id TEXT PRIMARY KEY, details TEXT NOT NULL)")
        metadata.create_tables(db)
        capture_mod.create_coverage_tables(db)

        db.execute("INSERT INTO media VALUES ('p1', 0, 'r_origami u_alice posted-2026-11-17 id-p1 single downloaded-2026-12-24 image-1x1 Crane.png', 0)")
        metadata.write_metadata(db, {
            "post_id": "p1",
            "item": 0,
            "subreddit": "origami",
            "author": "alice",
            "title": "Crane",
            "downloaded_at": "2026-12-24T12:00:00+00:00",
            "media_type": "image",
        })
        capture_mod.set_coverage_state(db, "p1", "2026-12-24T12:00:00+00:00", anchor_ids=["p1"])
    mapping.write_text('root = ""\n\n[subreddits]\norigami = ""\n', encoding="utf-8")
    (state / "picture-only-posts.txt").write_text("# silent\nvid1\n", encoding="utf-8")
    (state / "queue-creation-dates-before-2026-12-24.json").write_text('{"f1.png": 1700000000}\n', encoding="utf-8")


def test_parse_media_filename_round_trips_filename_for_and_rejects_non_matching():
    samples = [
        (
            {
                "post_id": "abc123",
                "item": 0,
                "gallery_size": None,
                "subreddit": "origami",
                "author": "alice",
                "title": "Folded vespa v1.2",
                "posted_at": "2026-11-17T05:30:00+00:00",
                "downloaded_at": "2026-12-24T10:00:00+00:00",
                "media_type": "image",
                "width": 2424,
                "height": 2424,
            },
            ".jpg",
        ),
        (
            {
                "post_id": "gal9",
                "item": 3,
                "gallery_size": 5,
                "subreddit": "generative",
                "author": "[deleted]",
                "title": "Layered study",
                "posted_at": None,
                "downloaded_at": "2026-12-24T10:00:00+00:00",
                "media_type": "image",
            },
            ".png",
        ),
        (
            {
                "post_id": "vid7",
                "item": 0,
                "gallery_size": None,
                "subreddit": "fractals",
                "author": None,
                "title": "Zoom loop",
                "posted_at": "2026-11-17T00:00:00+00:00",
                "downloaded_at": "2026-12-24T10:00:00+00:00",
                "media_type": "video",
                "width": 1280,
                "height": 720,
                "duration_ms": 5500,
                "has_audio": True,
            },
            ".mp4",
        ),
        (
            {
                "post_id": "gif4",
                "item": 2,
                "gallery_size": None,
                "subreddit": "origami",
                "author": "bob",
                "title": "Spin",
                "posted_at": "2026-11-17T00:00:00+00:00",
                "downloaded_at": "2026-12-24T10:00:00+00:00",
                "media_type": "gif",
                "width": 480,
                "height": 360,
            },
            ".gif",
        ),
    ]
    for details, suffix in samples:
        name = metadata.filename_for(details, suffix)
        parsed = restore_mod.parse_media_filename(name)
        assert parsed is not None, name
        assert parsed["post_id"] == details["post_id"]
        assert parsed["item"] == details["item"]
        assert parsed["gallery_size"] == details["gallery_size"]
        assert parsed["subreddit"] == details["subreddit"]
        assert parsed["author"] == details["author"]
        assert parsed["title"] == details["title"]
        assert parsed["media_type"] == details["media_type"]
        assert parsed.get("width") == details.get("width")
        assert parsed.get("height") == details.get("height")
        assert parsed.get("duration_ms") == details.get("duration_ms")
        assert parsed.get("has_audio") == details.get("has_audio")
        assert parsed["rebuilt_from_filename"] is True

    # Non-matching or malformed filenames return None.
    for bad in (
        ".DS_Store",
        "notes.txt",
        "IMG_1234.JPG",
        "r_origami u_alice posted-2026-02-31 id-p1 single downloaded-2026-12-24 image-1x1 Bad date.png",
        "r_origami u_alice posted-2026-11-17 id-P1 single downloaded-2026-12-24 image-1x1 Upper ID.png",
        "r_origami u_alice posted-2026-11-17 id-p1 item-00of05 downloaded-2026-12-24 image-1x1 Zero item.png",
        "r_origami u_alice posted-2026-11-17 id-p1 item-05of03 downloaded-2026-12-24 image-1x1 Out of range.png",
        "r_origami u_alice posted-2026-11-17 id-p1 single downloaded-2026-12-24 image-0x100 Zero width.png",
        "r_origami u_alice posted-2026-11-17 id-p1 single downloaded-2026-12-24 image-1x1 NoExt",
    ):
        assert restore_mod.parse_media_filename(bad) is None, bad


def test_restore_backup_verifies_sha256_respects_force_locks_and_rejects_bad_zips(workspace, python_env):
    _seed_archive_for_backup(workspace["state"], workspace["mapping"])
    config.save_configured_paths(workspace["state"], workspace["inbox"], workspace["queue"], workspace["mapping"])
    assert backup.backup_state(workspace["state"], workspace["backup"], workspace["mapping"]) is True

    # Create a second backup so previous.zip also exists.
    (workspace["state"] / "picture-only-posts.txt").write_text("# silent\nvid1\nvid2\n", encoding="utf-8")
    assert backup.backup_state(workspace["state"], workspace["backup"], workspace["mapping"]) is True

    target_state = workspace["tmp"] / "restored-state"
    target_mapping = workspace["tmp"] / "restored-drive" / "organize.toml"
    target_mapping.parent.mkdir()

    # 1. Dry-run verifies manifest and creates nothing.
    res_dry = subprocess.run(
        [
            RESTORE_SCRIPT, "backup", "--dry-run", "--no-launchagent",
            "--state", target_state,
            "--inbox", workspace["inbox"],
            "--mapping", target_mapping,
        ],
        env=python_env, capture_output=True, text=True,
    )
    assert res_dry.returncode == 0, res_dry.stdout + res_dry.stderr
    assert not target_state.exists()
    assert not target_mapping.exists()
    assert "Verified backup:" in res_dry.stdout
    assert "1 published" in res_dry.stdout

    # 2. Full restore into fresh target restores all files and regenerates media-metadata.jsonl.
    res_ok = subprocess.run(
        [
            RESTORE_SCRIPT, "backup", "--no-launchagent",
            "--state", target_state,
            "--inbox", workspace["inbox"],
            "--mapping", target_mapping,
        ],
        env=python_env, capture_output=True, text=True,
    )
    assert res_ok.returncode == 0, res_ok.stdout + res_ok.stderr
    assert (target_state / "archive.sqlite3").is_file()
    assert (target_state / "paths.json").is_file()
    assert (target_state / "picture-only-posts.txt").read_text(encoding="utf-8") == "# silent\nvid1\nvid2\n"
    assert (target_state / "queue-creation-dates-before-2026-12-24.json").is_file()
    assert (target_state / "media-metadata.jsonl").is_file()
    assert target_mapping.read_text(encoding="utf-8") == 'root = ""\n\n[subreddits]\norigami = ""\n'

    # 3. Re-running without --force refuses to overwrite existing files.
    res_noforce = subprocess.run(
        [
            RESTORE_SCRIPT, "backup", "--no-launchagent",
            "--state", target_state,
            "--inbox", workspace["inbox"],
            "--mapping", target_mapping,
        ],
        env=python_env, capture_output=True, text=True,
    )
    assert res_noforce.returncode == 1
    assert "Refusing to overwrite" in res_noforce.stderr

    # 4. --previous + --force + --skip-mapping restores older state while keeping newer organize.toml.
    target_mapping.write_text('root = "~/Custom"\n\n[subreddits]\norigami = "Art"\n', encoding="utf-8")
    res_prev = subprocess.run(
        [
            RESTORE_SCRIPT, "backup", "--previous", "--force", "--skip-mapping", "--no-launchagent",
            "--state", target_state,
            "--inbox", workspace["inbox"],
            "--mapping", target_mapping,
        ],
        env=python_env, capture_output=True, text=True,
    )
    assert res_prev.returncode == 0, res_prev.stdout + res_prev.stderr
    assert (target_state / "picture-only-posts.txt").read_text(encoding="utf-8") == "# silent\nvid1\n"
    assert 'origami = "Art"' in target_mapping.read_text(encoding="utf-8")

    # 5. Held run.lock exits 75 without modifying state.
    with (target_state / "run.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        res_busy = subprocess.run(
            [
                RESTORE_SCRIPT, "backup", "--force", "--no-launchagent",
                "--state", target_state,
                "--inbox", workspace["inbox"],
                "--mapping", target_mapping,
            ],
            env=python_env, capture_output=True, text=True,
        )
        assert res_busy.returncode == 75

    # 6. Tampered ZIP (corrupted bytes) and unexpected member name are rejected cleanly.
    bad_zip = workspace["tmp"] / "bad.zip"
    with zipfile.ZipFile(bad_zip, "w") as zf:
        db_bytes = (workspace["state"] / "archive.sqlite3").read_bytes()
        evil_bytes = b"evil"
        manifest = {
            "created_at": "2026-12-25T00:00:00+00:00",
            "files": {
                "archive.sqlite3": hashlib.sha256(db_bytes).hexdigest(),
                "../evil.txt": hashlib.sha256(evil_bytes).hexdigest(),
            },
        }
        zf.writestr("archive.sqlite3", db_bytes)
        zf.writestr("../evil.txt", evil_bytes)
        zf.writestr(backup.MANIFEST, json.dumps(manifest))

    res_evil = subprocess.run(
        [
            RESTORE_SCRIPT, "backup", "--force", "--no-launchagent",
            "--state", target_state, "--mapping", target_mapping, bad_zip,
        ],
        env=python_env, capture_output=True, text=True,
    )
    assert res_evil.returncode == 1
    assert "disallowed member name" in res_evil.stderr

    # Valid SHA-256 ZIP containing invalid TOML in organize.toml is rejected before touching targets.
    bad_toml_zip = workspace["tmp"] / "bad-toml.zip"
    with zipfile.ZipFile(bad_toml_zip, "w") as zf:
        db_bytes = (workspace["state"] / "archive.sqlite3").read_bytes()
        bad_toml = b'root = "unclosed\n'
        manifest = {
            "created_at": "2026-12-25T00:00:00+00:00",
            "files": {
                "archive.sqlite3": hashlib.sha256(db_bytes).hexdigest(),
                "organize.toml": hashlib.sha256(bad_toml).hexdigest(),
            },
        }
        zf.writestr("archive.sqlite3", db_bytes)
        zf.writestr("organize.toml", bad_toml)
        zf.writestr(backup.MANIFEST, json.dumps(manifest))

    res_toml = subprocess.run(
        [
            RESTORE_SCRIPT, "backup", "--force", "--no-launchagent",
            "--state", target_state, "--mapping", target_mapping, bad_toml_zip,
        ],
        env=python_env, capture_output=True, text=True,
    )
    assert res_toml.returncode == 1
    assert "Backup organize.toml is invalid" in res_toml.stderr

    # Structurally invalid organize.toml (relative root) is also rejected before modifying targets.
    rel_toml_zip = workspace["tmp"] / "rel-toml.zip"
    with zipfile.ZipFile(rel_toml_zip, "w") as zf:
        db_bytes = (workspace["state"] / "archive.sqlite3").read_bytes()
        rel_toml = b'root = "relative/path"\n[subreddits]\n'
        manifest = {
            "created_at": "2026-12-25T00:00:00+00:00",
            "files": {
                "archive.sqlite3": hashlib.sha256(db_bytes).hexdigest(),
                "organize.toml": hashlib.sha256(rel_toml).hexdigest(),
            },
        }
        zf.writestr("archive.sqlite3", db_bytes)
        zf.writestr("organize.toml", rel_toml)
        zf.writestr(backup.MANIFEST, json.dumps(manifest))

    res_rel_toml = subprocess.run(
        [
            RESTORE_SCRIPT, "backup", "--force", "--no-launchagent",
            "--state", target_state, "--mapping", target_mapping, rel_toml_zip,
        ],
        env=python_env, capture_output=True, text=True,
    )
    assert res_rel_toml.returncode == 1
    assert "must be absolute" in res_rel_toml.stderr

    # Duplicate destination paths and state lock files are rejected upfront.
    res_dup_dest = subprocess.run(
        [
            RESTORE_SCRIPT, "backup", "--force", "--no-launchagent",
            "--state", target_state, "--inbox", workspace["inbox"],
            "--mapping", target_state / "archive.sqlite3",
        ],
        env=python_env, capture_output=True, text=True,
    )
    assert res_dup_dest.returncode == 1
    assert "Duplicate restore destination" in res_dup_dest.stderr

    res_lock_dest = subprocess.run(
        [
            RESTORE_SCRIPT, "backup", "--force", "--no-launchagent",
            "--state", target_state, "--inbox", workspace["inbox"],
            "--mapping", target_state / "run.lock",
        ],
        env=python_env, capture_output=True, text=True,
    )
    assert res_lock_dest.returncode == 1
    assert "cannot overwrite state lock file" in res_lock_dest.stderr


def test_restore_launchagent_lifecycle_locks_before_bootout_and_requires_plist(tmp_path, monkeypatch):
    state = tmp_path / "state"
    state.mkdir()
    launchagents = tmp_path / "LaunchAgents"
    launchagents.mkdir()
    plist = launchagents / f"{restore_mod.LABEL}.plist"

    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(restore_mod.sys, "platform", "darwin")
    monkeypatch.setattr(restore_mod.subprocess, "run", fake_run)

    # 1. Busy run.lock exits 75 immediately WITHOUT calling launchctl print/bootout.
    with (state / "run.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        rc_busy = restore_mod._run_under_locks_and_launchagent(state, launchagents, True, lambda: 0)
    assert rc_busy == 75
    assert calls == []

    # 2. Loaded LaunchAgent whose plist is missing fails cleanly WITHOUT calling bootout.
    with pytest.raises(OSError, match="plist is missing"):
        restore_mod._run_under_locks_and_launchagent(state, launchagents, True, lambda: 0)
    assert [cmd[1] for cmd in calls] == ["print"]

    # 3. Corrupt plist aborts cleanly BEFORE calling bootout.
    calls.clear()
    plist.write_text("not a valid plist", encoding="utf-8")
    with pytest.raises(OSError, match="Could not read LaunchAgent plist"):
        restore_mod._run_under_locks_and_launchagent(state, launchagents, True, lambda: 0)
    assert [cmd[1] for cmd in calls] == ["print"]

    # 4. Loaded LaunchAgent managing a DIFFERENT --state (including --state=... syntax) is left untouched.
    calls.clear()
    other_state = tmp_path / "other-state"
    plist.write_bytes(plistlib.dumps({
        "Label": restore_mod.LABEL,
        "ProgramArguments": ["/bin/reddit-saved-schedule", f"--state={other_state}"],
    }))
    rc_other = restore_mod._run_under_locks_and_launchagent(state, launchagents, True, lambda: 0)
    assert rc_other == 0
    assert [cmd[1] for cmd in calls] == ["print"]

    # 4. With plist matching state, stops agent under locks, releases locks before bootstrap, and restarts even on error.
    calls.clear()
    plist.write_bytes(plistlib.dumps({
        "Label": restore_mod.LABEL,
        "ProgramArguments": ["/bin/reddit-saved-schedule", "--state", str(state)],
    }))
    lock_released_before_bootstrap = []

    def fake_run_check_lock(cmd, **kwargs):
        calls.append(cmd)
        if cmd[1] == "bootstrap":
            with (state / "run.lock").open("a") as probe:
                fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
                lock_released_before_bootstrap.append(True)
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(restore_mod.subprocess, "run", fake_run_check_lock)
    rc_err = restore_mod._run_under_locks_and_launchagent(state, launchagents, True, lambda: 1)
    assert rc_err == 1
    assert [cmd[1] for cmd in calls] == ["print", "bootout", "bootstrap"]
    assert lock_released_before_bootstrap == [True]

    # 5. If callback raises RollbackError, LaunchAgent is kept stopped (bootstrap is NOT called).
    calls.clear()

    def raise_rollback():
        raise restore_mod.RollbackError("simulated rollback failure")

    with pytest.raises(restore_mod.RollbackError, match="simulated rollback failure"):
        restore_mod._run_under_locks_and_launchagent(state, launchagents, True, raise_rollback)
    assert [cmd[1] for cmd in calls] == ["print", "bootout"]


def test_restore_preflight_schema_index_overwrite_rollback_and_path_rebasing(workspace, python_env, monkeypatch):
    _seed_archive_for_backup(workspace["state"], workspace["mapping"])
    config.save_configured_paths(workspace["state"], workspace["inbox"], workspace["queue"], workspace["mapping"])
    assert backup.backup_state(workspace["state"], workspace["backup"], workspace["mapping"]) is True

    # 1. Backup with incompatible media schema (missing filename column) fails in staging before touching targets.
    bad_schema_db = workspace["tmp"] / "bad-schema.sqlite3"
    with sqlite3.connect(bad_schema_db) as db:
        db.execute("CREATE TABLE media (post_id TEXT, item INTEGER, pending INTEGER)")
        db.execute("INSERT INTO media VALUES ('p1', 0, 0)")
    bad_schema_zip = workspace["tmp"] / "bad-schema.zip"
    db_bytes = bad_schema_db.read_bytes()
    with zipfile.ZipFile(bad_schema_zip, "w") as zf:
        zf.writestr("archive.sqlite3", db_bytes)
        zf.writestr(backup.MANIFEST, json.dumps({
            "created_at": "2026-12-25T00:00:00+00:00",
            "files": {"archive.sqlite3": hashlib.sha256(db_bytes).hexdigest()},
        }))
    fresh_state = workspace["tmp"] / "fresh-schema-state"
    res_bad_schema = subprocess.run(
        [RESTORE_SCRIPT, "backup", "--no-launchagent", "--state", fresh_state, bad_schema_zip],
        env=python_env, capture_output=True, text=True,
    )
    assert res_bad_schema.returncode == 1
    assert not fresh_state.exists()

    # 2. Surviving media-metadata.jsonl alone blocks restore without --force.
    index_only_state = workspace["tmp"] / "index-only-state"
    index_only_state.mkdir()
    (index_only_state / "media-metadata.jsonl").write_text('{"old": true}\n', encoding="utf-8")
    target_mapping = workspace["tmp"] / "other-drive" / "organize.toml"
    target_mapping.parent.mkdir()
    res_index_guard = subprocess.run(
        [
            RESTORE_SCRIPT, "backup", "--no-launchagent",
            "--state", index_only_state, "--inbox", workspace["inbox"], "--mapping", target_mapping,
        ],
        env=python_env, capture_output=True, text=True,
    )
    assert res_index_guard.returncode == 1
    assert "media-metadata.jsonl" in res_index_guard.stderr
    assert not (index_only_state / "archive.sqlite3").exists()

    # 3. Fresh restore from explicit ZIP in custom Backup/ uses sibling organize.toml and rebases paths.json.
    custom_root = workspace["tmp"] / "custom-drive"
    custom_backup = custom_root / "Backup"
    custom_backup.mkdir(parents=True)
    custom_zip = custom_backup / backup.LATEST
    custom_zip.write_bytes((workspace["backup"] / backup.LATEST).read_bytes())
    fresh_target_state = workspace["tmp"] / "zip-relative-state"
    res_zip_rel = subprocess.run(
        [RESTORE_SCRIPT, "backup", "--no-launchagent", "--state", fresh_target_state, custom_zip],
        env=python_env, capture_output=True, text=True,
    )
    assert res_zip_rel.returncode == 0, res_zip_rel.stdout + res_zip_rel.stderr
    assert (custom_root / "organize.toml").is_file()
    restored_paths = json.loads((fresh_target_state / "paths.json").read_text(encoding="utf-8"))
    assert restored_paths["mapping"] == str((custom_root / "organize.toml").absolute())

    # 4. Passing installed --inbox preserves custom configured mapping (and --skip-mapping keeps it in paths.json).
    installed_state = workspace["tmp"] / "installed-state"
    installed_state.mkdir()
    custom_mapping = workspace["tmp"] / "custom-config" / "organize.toml"
    custom_mapping.parent.mkdir()
    custom_mapping.write_text('root = "~/Keep"\n\n[subreddits]\norigami = "Art"\n', encoding="utf-8")
    config.save_configured_paths(installed_state, workspace["inbox"], workspace["queue"], custom_mapping)
    res_keep = subprocess.run(
        [
            RESTORE_SCRIPT, "backup", "--force", "--skip-mapping", "--no-launchagent",
            "--state", installed_state, "--inbox", workspace["inbox"],
        ],
        env=python_env, capture_output=True, text=True,
    )
    assert res_keep.returncode == 0, res_keep.stdout + res_keep.stderr
    assert 'root = "~/Keep"' in custom_mapping.read_text(encoding="utf-8")
    kept_paths = json.loads((installed_state / "paths.json").read_text(encoding="utf-8"))
    assert kept_paths["mapping"] == str(custom_mapping.absolute())

    # 5. Rollback restores original archive.sqlite3 AND its rollback journal if a later file replacement fails.
    rb_dir = workspace["tmp"] / "rollback-test"
    rb_dir.mkdir()
    src_a = rb_dir / "src_a"
    src_b = rb_dir / "src_b"
    src_a.write_bytes(b"new-archive")
    src_b.write_bytes(b"new-mapping")
    dst_a = rb_dir / "archive.sqlite3"
    dst_journal = rb_dir / "archive.sqlite3-journal"
    dst_b = rb_dir / "organize.toml"
    dst_a.write_bytes(b"old-archive")
    dst_journal.write_bytes(b"old-journal")
    dst_b.write_bytes(b"old-mapping")

    real_replace = Path.replace

    def fail_on_second_replace(self, target):
        if Path(target) == dst_b and not self.name.startswith(".organize.toml.bak-"):
            raise OSError("simulated mid-publish failure")
        return real_replace(self, target)

    monkeypatch.setattr(Path, "replace", fail_on_second_replace)
    with pytest.raises(OSError, match="simulated mid-publish failure"):
        restore_mod._publish_staged_files(
            [
                ("archive.sqlite3", src_a, dst_a, 0o600),
                ("organize.toml", src_b, dst_b, 0o600),
            ],
            force=True,
        )
    assert dst_a.read_bytes() == b"old-archive"
    assert dst_journal.read_bytes() == b"old-journal"
    assert dst_b.read_bytes() == b"old-mapping"

    # RollbackError is preserved even if staged-file cleanup unlink() also fails (e.g. read-only volume).
    real_unlink = Path.unlink

    def fail_publish_and_rollback(self, target):
        if Path(target) == dst_b and not self.name.startswith(".organize.toml.bak-"):
            raise OSError("simulated publish failure")
        if Path(target) == dst_a and self.name.startswith(".archive.sqlite3.bak-"):
            raise OSError("simulated rollback failure")
        return real_replace(self, target)

    def fail_staged_unlink(self, *args, **kwargs):
        if self.name.startswith(".organize.toml-") or self.name.startswith(".archive.sqlite3-"):
            raise OSError("simulated read-only unlink failure")
        return real_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "replace", fail_publish_and_rollback)
    monkeypatch.setattr(Path, "unlink", fail_staged_unlink)
    with pytest.raises(restore_mod.RollbackError, match="rollback failed"):
        restore_mod._publish_staged_files(
            [
                ("archive.sqlite3", src_a, dst_a, 0o600),
                ("organize.toml", src_b, dst_b, 0o600),
            ],
            force=True,
        )
    monkeypatch.setattr(Path, "replace", real_replace)
    monkeypatch.setattr(Path, "unlink", real_unlink)

    # 6. Backup omitting picture-only-posts.txt prints a clear notice when a local copy exists.
    no_pic_zip = workspace["tmp"] / "no-pic.zip"
    with zipfile.ZipFile(no_pic_zip, "w") as zf:
        db_bytes = (workspace["state"] / "archive.sqlite3").read_bytes()
        zf.writestr("archive.sqlite3", db_bytes)
        zf.writestr(backup.MANIFEST, json.dumps({
            "created_at": "2026-12-25T00:00:00+00:00",
            "files": {"archive.sqlite3": hashlib.sha256(db_bytes).hexdigest()},
        }))
    pic_state = workspace["tmp"] / "pic-notice-state"
    pic_state.mkdir()
    (pic_state / "picture-only-posts.txt").write_text("vid1\n", encoding="utf-8")
    res_pic_note = subprocess.run(
        [RESTORE_SCRIPT, "backup", "--dry-run", "--no-launchagent", "--state", pic_state, no_pic_zip],
        env=python_env, capture_output=True, text=True,
    )
    assert res_pic_note.returncode == 0, res_pic_note.stdout + res_pic_note.stderr
    assert "local picture-only-posts.txt is not in this backup" in res_pic_note.stdout


def test_rebuild_archive_from_filenames_and_captures_deduplicates_future_downloads(workspace, stub_tools):
    organized_root = workspace["tmp"] / "Media"
    art_dir = organized_root / "Art"
    art_dir.mkdir(parents=True)
    workspace["mapping"].write_text(f'root = "{organized_root}"\n\n[subreddits]\norigami = "Art"\n', encoding="utf-8")
    config.save_configured_paths(workspace["state"], workspace["inbox"], workspace["queue"], workspace["mapping"])

    f_img_name = "r_origami u_alice posted-2026-11-17 id-p1 single downloaded-2026-12-24 image-1x1 Crane.png"
    f_vid_name = "r_generative u_bob posted-2026-11-18 id-v1 single downloaded-2026-12-24 video-1280x720-5500ms-audio1 Loop.mp4"
    f_gal1_name = "r_origami u_alice posted-2026-11-19 id-g1 item-01of02 downloaded-2026-12-24 image-100x100 Slide.png"
    f_gal2_name = "r_origami u_alice posted-2026-11-19 id-g1 item-02of02 downloaded-2026-12-24 image-100x100 Slide.png"

    # Put p1 in BOTH queue and organized folder (rebuild should prefer the organized copy and report 1 duplicate).
    # Put g1 item 2 inside a hidden organized folder (.Private) to verify hidden directories are traversed.
    hidden_dir = organized_root / ".Private"
    hidden_dir.mkdir()
    (workspace["queue"] / f_img_name).write_bytes(PNG_1X1)
    (workspace["queue"] / f_vid_name).write_bytes(b"FAKE_MP4")
    (art_dir / f_img_name).write_bytes(PNG_1X1)
    (art_dir / f_gal1_name).write_bytes(PNG_1X1)
    (hidden_dir / f_gal2_name).write_bytes(PNG_1X1)
    (art_dir / "notes.txt").write_text("unrelated", encoding="utf-8")
    (art_dir / "link.png").symlink_to(art_dir / f_img_name)

    cap = workspace["inbox"] / "reddit-saved-2026-12-24T12-00-00-000Z.json"
    cap.write_text(
        make_capture_json([
            make_post_data("p1", feed_index=0, title="Crane", author="alice", posted_at="2026-11-17T08:45:12+00:00"),
            make_post_data("v1", feed_index=1, subreddit="generative", kind="video", title="Loop", author="bob"),
            make_post_data(
                "g1",
                feed_index=2,
                kind="gallery",
                gallery_size=2,
                title="Slide",
                sources=[
                    {"kind": "image", "index": 1, "url": "https://i.redd.it/g1a.png"},
                    {"kind": "image", "index": 2, "url": "https://i.redd.it/g1b.png"},
                ],
            ),
        ]),
        encoding="utf-8",
    )

    # 1. Dry-run scans default queue + organize.toml root without creating archive.sqlite3.
    res_dry = subprocess.run(
        [
            RESTORE_SCRIPT, "rebuild", "--dry-run", "--no-launchagent",
            "--state", workspace["state"],
            "--captures", cap,
        ],
        env=stub_tools["env"](), capture_output=True, text=True,
    )
    assert res_dry.returncode == 0, res_dry.stdout + res_dry.stderr
    assert not (workspace["state"] / "archive.sqlite3").exists()
    assert "4 (3 unique post(s), 3 organized)" in res_dry.stdout
    assert "Duplicates:    1" in res_dry.stdout
    assert "Skipped files: 2" in res_dry.stdout

    # 2. Rebuild archive and seed exact post_metadata + coverage_state from capture.
    res_build = subprocess.run(
        [
            RESTORE_SCRIPT, "rebuild", "--no-launchagent",
            "--state", workspace["state"],
            "--captures", cap,
        ],
        env=stub_tools["env"](), capture_output=True, text=True,
    )
    assert res_build.returncode == 0, res_build.stdout + res_build.stderr
    assert (workspace["state"] / "media-metadata.jsonl").is_file()

    with sqlite3.connect(workspace["state"] / "archive.sqlite3") as db:
        assert db.execute("SELECT post_id, item FROM media WHERE pending = 0 ORDER BY post_id, item").fetchall() == [
            ("g1", 1), ("g1", 2), ("p1", 0), ("v1", 0),
        ]
        # Organized copy was preferred over queue copy for p1.
        org_rows = db.execute("SELECT post_id, item, destination FROM organized_media ORDER BY post_id, item").fetchall()
        assert [(r[0], r[1]) for r in org_rows] == [("g1", 1), ("g1", 2), ("p1", 0)]
        assert str(art_dir / f_img_name) == org_rows[2][2]
        # Exact posted_at, captured_at, and coverage_state were seeded into post_metadata, media_metadata, and JSONL.
        assert db.execute("SELECT posted_at FROM post_metadata WHERE post_id = 'p1'").fetchone()[0] == "2026-11-17T08:45:12+00:00"
        p1_meta = json.loads(db.execute("SELECT details FROM media_metadata WHERE post_id = 'p1' AND item = 0").fetchone()[0])
        assert p1_meta["posted_at"] == "2026-11-17T08:45:12+00:00"
        assert p1_meta["captured_at"] == "2026-12-24T12:00:00+00:00"
        assert db.execute("SELECT latest_top_post_id FROM coverage_state WHERE id = 1").fetchone()[0] == "p1"
    exported_lines = [json.loads(line) for line in (workspace["state"] / "media-metadata.jsonl").read_text(encoding="utf-8").splitlines()]
    p1_exported = next(row for row in exported_lines if row["post_id"] == "p1")
    assert p1_exported["posted_at"] == "2026-11-17T08:45:12+00:00"
    assert p1_exported["captured_at"] == "2026-12-24T12:00:00+00:00"

    # 3. Refuses overwrite without --force.
    res_again = subprocess.run(
        [RESTORE_SCRIPT, "rebuild", "--no-launchagent", "--state", workspace["state"]],
        env=stub_tools["env"](), capture_output=True, text=True,
    )
    assert res_again.returncode == 1
    assert "Refusing to overwrite" in res_again.stderr

    # 4. Future downloader dry-run sees all 4 rebuilt items as already archived.
    res_dl = subprocess.run(
        [DOWNLOAD_SCRIPT, "--dry-run", "--state", workspace["state"], cap],
        env=stub_tools["env"](), capture_output=True, text=True,
    )
    assert res_dl.returncode == 0, res_dl.stdout + res_dl.stderr
    assert "0 new item(s) to download, 4 already archived" in res_dl.stdout

    # 5. Rebuild fails loud on corrupt paths.json, unavailable organized root, invalid organize.toml, and os.walk errors.
    bad_state = workspace["tmp"] / "rebuild-fail-state"
    bad_state.mkdir()
    (bad_state / "paths.json").write_text("{corrupt", encoding="utf-8")
    res_bad_paths = subprocess.run(
        [RESTORE_SCRIPT, "rebuild", "--dry-run", "--no-launchagent", "--state", bad_state],
        env=stub_tools["env"](), capture_output=True, text=True,
    )
    assert res_bad_paths.returncode == 1
    assert "Invalid installed path configuration" in res_bad_paths.stderr

    unmounted_mapping = workspace["tmp"] / "unmounted-organize.toml"
    unmounted_mapping.write_text(f'root = "{workspace["tmp"] / "missing-root"}"\n[subreddits]\n', encoding="utf-8")
    res_unmounted = subprocess.run(
        [
            RESTORE_SCRIPT, "rebuild", "--dry-run", "--no-launchagent",
            "--state", workspace["state"], "--queue", workspace["queue"], "--mapping", unmounted_mapping,
        ],
        env=stub_tools["env"](), capture_output=True, text=True,
    )
    assert res_unmounted.returncode == 1
    assert "Configured organized media root is unavailable" in res_unmounted.stderr

    # Missing default organize.toml or relative root in organize.toml also aborts default rebuild.
    res_missing_map = subprocess.run(
        [
            RESTORE_SCRIPT, "rebuild", "--dry-run", "--no-launchagent",
            "--state", workspace["state"], "--queue", workspace["queue"],
            "--mapping", workspace["tmp"] / "does-not-exist.toml",
        ],
        env=stub_tools["env"](), capture_output=True, text=True,
    )
    assert res_missing_map.returncode == 1
    assert "Configured organizer mapping is unavailable" in res_missing_map.stderr

    rel_mapping = workspace["tmp"] / "rel-organize.toml"
    rel_mapping.write_text('root = "relative/media"\n[subreddits]\n', encoding="utf-8")
    res_rel_map = subprocess.run(
        [
            RESTORE_SCRIPT, "rebuild", "--dry-run", "--no-launchagent",
            "--state", workspace["state"], "--queue", workspace["queue"], "--mapping", rel_mapping,
        ],
        env=stub_tools["env"](), capture_output=True, text=True,
    )
    assert res_rel_map.returncode == 1
    assert "must be absolute" in res_rel_map.stderr

    unreadable_dir = art_dir / "locked-sub"
    unreadable_dir.mkdir()
    unreadable_dir.chmod(0o000)
    try:
        res_walk = subprocess.run(
            [RESTORE_SCRIPT, "rebuild", "--dry-run", "--no-launchagent", "--state", workspace["state"], organized_root],
            env=stub_tools["env"](), capture_output=True, text=True,
        )
        assert res_walk.returncode == 1
        assert "Restore error:" in res_walk.stderr
    finally:
        unreadable_dir.chmod(0o700)
