"""Tests for reddit-saved-organize mapping, atomic moves, and crash recovery."""

import json
import sqlite3
import subprocess

import reddit_saved_config as config
import reddit_saved_metadata as metadata
from tests.helpers import PNG_1X1, REPO_ROOT, load_script


ORGANIZE_SCRIPT = REPO_ROOT / "reddit-saved-organize"
org_mod = load_script("reddit-saved-organize")


def _seed_archive_item(workspace, post_id, subreddit, filename, *, organized_dest=None, organized_at=None):
    db = sqlite3.connect(workspace["state"] / "archive.sqlite3")
    db.execute(
        "CREATE TABLE IF NOT EXISTS media "
        "(post_id TEXT, item INTEGER, filename TEXT NOT NULL, pending INTEGER NOT NULL, PRIMARY KEY (post_id, item))"
    )
    metadata.create_tables(db)
    details = {
        "post_id": post_id,
        "item": 0,
        "subreddit": subreddit,
        "title": "Sample",
        "permalink": f"https://www.reddit.com/comments/{post_id}/",
    }
    with db:
        db.execute("INSERT INTO media VALUES (?, 0, ?, 0)", (post_id, filename))
        metadata.write_metadata(db, details)
        if organized_dest is not None:
            db.execute("INSERT INTO organized_media VALUES (?, 0, ?, ?)", (post_id, str(organized_dest), organized_at))
    db.close()


def test_read_mapping_validation(tmp_path):
    toml = tmp_path / "organize.toml"
    toml.write_text(
        'root = "~/Media"\n\n[subreddits]\nOrigami = "Art/Origami"\nempty = ""\nescape = "../outside"\n',
        encoding="utf-8",
    )
    root, folders, invalid = org_mod.read_mapping(toml)
    assert root.is_absolute()
    assert folders["origami"].as_posix() == "Art/Origami"
    assert folders["empty"] is None
    assert "escape" in invalid


def test_organize_dry_run_and_move_preserves_birthtime(workspace, python_env):
    dest_dir = workspace["root"] / "Art" / "Origami"
    dest_dir.mkdir(parents=True)
    workspace["mapping"].write_text(
        f'root = {json.dumps(str(workspace["root"]))}\n\n[subreddits]\norigami = "Art/Origami"\nfractals = ""\n',
        encoding="utf-8",
    )
    f1 = "r_origami u_alice posted-2026-11-17 id-p1 single downloaded-2026-12-24 image-1x1 Fold.png"
    f2 = "r_fractals u_alice posted-2026-11-17 id-p2 single downloaded-2026-12-24 image-1x1 Tree.png"
    (workspace["queue"] / f1).write_bytes(PNG_1X1)
    (workspace["queue"] / f2).write_bytes(PNG_1X1)
    orig_birthtime = (workspace["queue"] / f1).stat().st_birthtime
    _seed_archive_item(workspace, "p1", "Origami", f1)
    _seed_archive_item(workspace, "p2", "fractals", f2)

    dry = subprocess.run(
        [ORGANIZE_SCRIPT, "--dry-run", "--state", workspace["state"], "--queue", workspace["queue"], "--mapping", workspace["mapping"]],
        env=python_env, capture_output=True, text=True, check=True,
    )
    assert "Would move:" in dry.stdout
    assert "Unmapped r/fractals: 1 file(s)" in dry.stdout
    assert (workspace["queue"] / f1).is_file()

    real = subprocess.run(
        [ORGANIZE_SCRIPT, "--state", workspace["state"], "--queue", workspace["queue"], "--mapping", workspace["mapping"]],
        env=python_env, capture_output=True, text=True, check=True,
    )
    assert "1 moved, 1 unmapped" in real.stdout
    moved_file = dest_dir / f1
    assert moved_file.is_file()
    assert not (workspace["queue"] / f1).exists()
    assert (workspace["queue"] / f2).is_file()
    assert moved_file.stat().st_birthtime == orig_birthtime

    with sqlite3.connect(workspace["state"] / "archive.sqlite3") as db:
        row = db.execute("SELECT destination, organized_at FROM organized_media WHERE post_id = 'p1'").fetchone()
    assert row[0] == str(moved_file)
    assert row[1] is not None


def test_recover_moves_reconciles_interrupted_copy(workspace, python_env):
    dest_dir = workspace["root"] / "Art"
    dest_dir.mkdir(parents=True)
    workspace["mapping"].write_text(
        f'root = {json.dumps(str(workspace["root"]))}\n\n[subreddits]\norigami = "Art"\n',
        encoding="utf-8",
    )
    fname = "r_origami u_alice posted-2026-11-17 id-p1 single downloaded-2026-12-24 image-1x1 Fold.png"
    src = workspace["queue"] / fname
    dst = dest_dir / fname
    src.write_bytes(PNG_1X1)
    dst.write_bytes(PNG_1X1)
    # Simulate crash after destination was published but before source was unlinked / organized_at set.
    _seed_archive_item(workspace, "p1", "origami", fname, organized_dest=dst, organized_at=None)

    res = subprocess.run(
        [ORGANIZE_SCRIPT, "--state", workspace["state"], "--queue", workspace["queue"], "--mapping", workspace["mapping"]],
        env=python_env, capture_output=True, text=True, check=True,
    )
    assert "Recovered move:" in res.stdout
    assert not src.exists()
    assert dst.is_file()
    with sqlite3.connect(workspace["state"] / "archive.sqlite3") as db:
        assert db.execute("SELECT organized_at FROM organized_media WHERE post_id = 'p1'").fetchone()[0] is not None


def test_create_mapping_does_not_overwrite_existing(tmp_path):
    mapping = tmp_path / "organize.toml"
    assert config.create_mapping(mapping) is True
    mapping.write_text('root = "/custom"\n[subreddits]\n', encoding="utf-8")
    assert config.create_mapping(mapping) is False
    assert "/custom" in mapping.read_text(encoding="utf-8")


def test_sync_mapping_sorts_alphabetically_and_preserves_entries_and_comments(workspace):
    initial = (
        '# My personal header\n'
        'root = "~/gdrive/Media"\n\n'
        '[subreddits]\n'
        '# Section-wide note\n\n'
        '# Keep attached to preconfigured\n'
        'preconfigured = "Art/Pre" # inline note\n\n'
        '# Detached middle note\n\n'
        'blank_kept = ""\n'
        'Origami = "Art/Origami"\n'
        '# Trailing note\n\n'
        '[extra]\n'
        'keep = true\n'
    )
    workspace["mapping"].write_text(initial, encoding="utf-8")
    _seed_archive_item(workspace, "p1", "origami", "f1.png")
    _seed_archive_item(workspace, "p2", "generative", "f2.png")
    _seed_archive_item(workspace, "p3", "3DPrinting", "f3.png")

    with sqlite3.connect(workspace["state"] / "archive.sqlite3") as db:
        assert config.sync_mapping(workspace["mapping"], db) is True
        # Second sync is idempotent.
        assert config.sync_mapping(workspace["mapping"], db) is False

    expected = (
        '# My personal header\n'
        'root = "~/gdrive/Media"\n\n'
        '[subreddits]\n'
        '# Section-wide note\n\n'
        '3DPrinting = ""\n'
        'blank_kept = ""\n'
        'generative = ""\n'
        'Origami = "Art/Origami"\n'
        '# Keep attached to preconfigured\n'
        'preconfigured = "Art/Pre" # inline note\n\n'
        '# Detached middle note\n\n'
        '# Trailing note\n\n'
        '[extra]\n'
        'keep = true\n'
    )
    assert workspace["mapping"].read_text(encoding="utf-8") == expected


def test_sync_mapping_resorts_out_of_order_entries_without_new_downloads(workspace):
    workspace["mapping"].write_text(
        'root = "~/gdrive/Media"\n\n[subreddits]\nzebra = "Animals/Zebra"\nApple = "Food/Apple"\n',
        encoding="utf-8",
    )
    _seed_archive_item(workspace, "p1", "apple", "f1.png")

    with sqlite3.connect(workspace["state"] / "archive.sqlite3") as db:
        assert config.sync_mapping(workspace["mapping"], db) is True
        assert config.sync_mapping(workspace["mapping"], db) is False

    assert workspace["mapping"].read_text(encoding="utf-8") == (
        'root = "~/gdrive/Media"\n\n[subreddits]\nApple = "Food/Apple"\nzebra = "Animals/Zebra"\n'
    )


def test_sync_mapping_preserves_comments_with_multiline_values(workspace):
    workspace["mapping"].write_text(
        'root = "~/gdrive/Media"\n\n'
        '[subreddits]\n'
        '# Top note\n\n'
        '# Keep with zebra\n'
        'zebra = """\nAnimals/Zebra"""\n\n'
        '# Trailing note\n',
        encoding="utf-8",
    )
    _seed_archive_item(workspace, "p1", "apple", "f1.png")

    with sqlite3.connect(workspace["state"] / "archive.sqlite3") as db:
        assert config.sync_mapping(workspace["mapping"], db) is True
        assert config.sync_mapping(workspace["mapping"], db) is False

    assert workspace["mapping"].read_text(encoding="utf-8") == (
        'root = "~/gdrive/Media"\n\n'
        '[subreddits]\n'
        '# Top note\n\n'
        'apple = ""\n'
        '# Keep with zebra\n'
        'zebra = """\nAnimals/Zebra"""\n\n'
        '# Trailing note\n'
    )


def test_sync_mapping_handles_quoted_or_spaced_headers_and_rejects_inline_table(workspace):
    import pytest

    for header in ("[ subreddits ]", '["subreddits"]', "['subreddits']"):
        workspace["mapping"].write_text(f'root = "~/gdrive/Media"\n\n{header}\nzebra = "Z"\n', encoding="utf-8")
        db_path = workspace["state"] / "archive.sqlite3"
        db_path.unlink(missing_ok=True)
        _seed_archive_item(workspace, "p1", "apple", "f1.png")
        with sqlite3.connect(db_path) as db:
            assert config.sync_mapping(workspace["mapping"], db) is True
        assert workspace["mapping"].read_text(encoding="utf-8") == (
            f'root = "~/gdrive/Media"\n\n{header}\napple = ""\nzebra = "Z"\n'
        )

    workspace["mapping"].write_text('root = "~/gdrive/Media"\nsubreddits = { zebra = "Z" }\n', encoding="utf-8")
    with sqlite3.connect(workspace["state"] / "archive.sqlite3") as db:
        with pytest.raises(ValueError, match="Unsupported subreddits table syntax"):
            config.sync_mapping(workspace["mapping"], db)


def test_sync_mapping_ignores_bracket_lines_inside_multiline_strings(workspace):
    workspace["mapping"].write_text(
        'root = """\n[subreddits]\n~/gdrive/Media"""\n\n'
        '[subreddits]\n'
        'zebra = """\n[Art]/Zebra"""\n\n'
        '[extra]\n'
        'keep = true\n',
        encoding="utf-8",
    )
    _seed_archive_item(workspace, "p1", "apple", "f1.png")

    with sqlite3.connect(workspace["state"] / "archive.sqlite3") as db:
        assert config.sync_mapping(workspace["mapping"], db) is True
        assert config.sync_mapping(workspace["mapping"], db) is False

    assert workspace["mapping"].read_text(encoding="utf-8") == (
        'root = """\n[subreddits]\n~/gdrive/Media"""\n\n'
        '[subreddits]\n'
        'apple = ""\n'
        'zebra = """\n[Art]/Zebra"""\n\n'
        '[extra]\n'
        'keep = true\n'
    )


def test_organize_reorganizes_file_moved_back_to_queue_and_dry_run_ignores_run_lock(workspace, python_env):
    import fcntl

    old_dir = workspace["root"] / "Old"
    new_dir = workspace["root"] / "New"
    old_dir.mkdir(parents=True)
    new_dir.mkdir(parents=True)
    workspace["mapping"].write_text(
        f'root = {json.dumps(str(workspace["root"]))}\n\n[subreddits]\norigami = "New"\n',
        encoding="utf-8",
    )
    fname = "r_origami u_alice posted-2026-11-17 id-p1 single downloaded-2026-12-24 image-1x1 Fold.png"
    (workspace["queue"] / fname).write_bytes(PNG_1X1)
    _seed_archive_item(
        workspace, "p1", "origami", fname,
        organized_dest=old_dir / fname,
        organized_at="2026-12-24T12:00:00+00:00",
    )

    # Dry-run succeeds even while another process holds run.lock exclusively.
    with (workspace["state"] / "run.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        dry = subprocess.run(
            [ORGANIZE_SCRIPT, "--dry-run", "--state", workspace["state"], "--queue", workspace["queue"], "--mapping", workspace["mapping"]],
            env=python_env, capture_output=True, text=True, check=True,
        )
        assert "Would re-organize:" in dry.stdout

    # Real run moves the file to the new folder and updates organized_media.
    config.save_configured_paths(workspace["state"], workspace["inbox"], workspace["queue"], workspace["mapping"])
    # Also exercise reading queue and mapping from state/paths.json when omitted on CLI.
    real = subprocess.run(
        [ORGANIZE_SCRIPT, "--state", workspace["state"]],
        env=python_env, capture_output=True, text=True, check=True,
    )
    assert "Re-organized:" in real.stdout
    assert (new_dir / fname).is_file()
    assert not (workspace["queue"] / fname).exists()
    with sqlite3.connect(workspace["state"] / "archive.sqlite3") as db:
        row = db.execute("SELECT destination, organized_at FROM organized_media WHERE post_id = 'p1'").fetchone()
    assert row[0] == str(new_dir / fname)
    assert row[1] is not None


def test_organize_reports_missing_root_once_upfront(workspace, python_env):
    missing_root = workspace["tmp"] / "unmounted-drive"
    workspace["mapping"].write_text(
        f'root = {json.dumps(str(missing_root))}\n\n[subreddits]\norigami = "Art"\ngenerative = "Gen"\n',
        encoding="utf-8",
    )
    for pid, sub in (("p1", "origami"), ("p2", "generative")):
        fname = f"r_{sub} u_alice posted-2026-11-17 id-{pid} single downloaded-2026-12-24 image-1x1 Title.png"
        (workspace["queue"] / fname).write_bytes(PNG_1X1)
        _seed_archive_item(workspace, pid, sub, fname)

    res = subprocess.run(
        [ORGANIZE_SCRIPT, "--dry-run", "--state", workspace["state"], "--queue", workspace["queue"], "--mapping", workspace["mapping"]],
        env=python_env, capture_output=True, text=True,
    )
    assert res.returncode == 1
    assert res.stderr.count("Configured root folder is missing or not mounted") == 1
    assert "Skipped r/" not in res.stdout


def test_organize_and_sync_treat_legacy_profile_and_u_underscore_keys_equivalently(workspace, python_env):
    dest_dir = workspace["root"] / "Creators"
    dest_dir.mkdir(parents=True)
    # Legacy mapping uses "u/creator"; newly stored archive metadata uses "u_creator".
    workspace["mapping"].write_text(
        f'root = {json.dumps(str(workspace["root"]))}\n\n[subreddits]\n"u/creator" = "Creators"\n',
        encoding="utf-8",
    )
    fname = "r_u_creator u_creator posted-2026-11-17 id-p1 single downloaded-2026-12-24 image-1x1 Art.png"
    (workspace["queue"] / fname).write_bytes(PNG_1X1)
    _seed_archive_item(workspace, "p1", "u_creator", fname)

    with sqlite3.connect(workspace["state"] / "archive.sqlite3") as db:
        # sync_mapping recognizes "u/creator" as already covering "u_creator" (no duplicate key added).
        assert config.sync_mapping(workspace["mapping"], db) is False

    res = subprocess.run(
        [ORGANIZE_SCRIPT, "--state", workspace["state"], "--queue", workspace["queue"], "--mapping", workspace["mapping"]],
        env=python_env, capture_output=True, text=True, check=True,
    )
    assert "1 moved" in res.stdout
    assert (dest_dir / fname).is_file()

