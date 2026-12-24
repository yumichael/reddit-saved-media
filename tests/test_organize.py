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


def test_organize_dry_run_and_move_preserves_birthtime(workspace):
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
        capture_output=True, text=True, check=True,
    )
    assert "Would move:" in dry.stdout
    assert "Unmapped r/fractals: 1 file(s)" in dry.stdout
    assert (workspace["queue"] / f1).is_file()

    real = subprocess.run(
        [ORGANIZE_SCRIPT, "--state", workspace["state"], "--queue", workspace["queue"], "--mapping", workspace["mapping"]],
        capture_output=True, text=True, check=True,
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


def test_recover_moves_reconciles_interrupted_copy(workspace):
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
        capture_output=True, text=True, check=True,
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


def test_sync_mapping_preserves_comments_and_preconfigured_entries(workspace):
    initial = (
        '# My personal header\n'
        'root = "~/gdrive/Media"\n\n'
        '[subreddits]\n'
        '# Art group\n'
        'preconfigured = "Art/Pre"\n'
        'blank_kept = ""\n'
        'Origami = "Art/Origami"\n'
    )
    workspace["mapping"].write_text(initial, encoding="utf-8")
    _seed_archive_item(workspace, "p1", "origami", "f1.png")
    _seed_archive_item(workspace, "p2", "generative", "f2.png")
    _seed_archive_item(workspace, "p3", "3DPrinting", "f3.png")

    with sqlite3.connect(workspace["state"] / "archive.sqlite3") as db:
        changed = config.sync_mapping(workspace["mapping"], db)
        assert changed is True
        # Second sync is a no-op.
        assert config.sync_mapping(workspace["mapping"], db) is False

    updated = workspace["mapping"].read_text(encoding="utf-8")
    assert "# My personal header" in updated
    assert "# Art group" in updated
    assert 'preconfigured = "Art/Pre"' in updated
    assert 'blank_kept = ""' in updated
    assert 'Origami = "Art/Origami"' in updated
    assert '3DPrinting = ""' in updated
    assert 'generative = ""' in updated
    # Origami was already mapped case-insensitively, so no duplicate origami entry was appended.
    assert updated.lower().count("origami =") == 1

