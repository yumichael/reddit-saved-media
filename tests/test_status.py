"""Tests for reddit-saved-status CLI inspection and failure/gap/picture-only management."""

import fcntl
import json
import sqlite3
import subprocess
import time

import reddit_saved_backup as backup
import reddit_saved_capture as capture_mod
import reddit_saved_config as config
import reddit_saved_metadata as metadata
from tests.helpers import PNG_1X1, REPO_ROOT, make_capture_json, make_post_data


STATUS_SCRIPT = REPO_ROOT / "reddit-saved-status"


def _seed_full_archive(workspace):
    db_path = workspace["state"] / "archive.sqlite3"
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

        db.execute("INSERT INTO media VALUES ('p1', 0, 'f1.png', 0)")
        db.execute("INSERT INTO media VALUES ('p2', 0, 'f2.png', 1)")
        db.execute("INSERT INTO organized_media VALUES ('p1', 0, '/tmp/Art/f1.png', '2026-12-24T12:00:00+00:00')")
        db.execute("INSERT INTO failures VALUES ('bad1', 0, 3)")
        db.execute("INSERT INTO failures VALUES ('bad1', 1, 2)")
        db.execute("INSERT INTO failures VALUES ('bad2', 0, 1)")
        db.execute("INSERT INTO unresolved_posts VALUES ('unres1', 'direct source is absent')")
        db.execute(
            "INSERT INTO resolved_sources VALUES ('top1', ?)",
            (json.dumps({"post_id": "top1", "title": "Top Crane"}),),
        )
        db.execute(
            "INSERT INTO resolved_sources VALUES ('gapnew', ?)",
            (json.dumps({"post_id": "gapnew", "title": "Newer Gap Post"}),),
        )
        db.execute(
            "INSERT INTO media_metadata VALUES ('gapold', 0, ?)",
            (json.dumps({"post_id": "gapold", "item": 0, "title": "Older Gap Post"}),),
        )
        db.execute(
            "INSERT INTO resolved_sources VALUES ('bad1', ?)",
            (json.dumps({"post_id": "bad1", "title": "Broken Video"}),),
        )
        capture_mod.set_coverage_state(db, "top1", "2026-12-24T12:00:00+00:00", anchor_ids=["top1", "gapnew", "gapold"])
        db.execute(
            "INSERT INTO coverage_gaps (newer_post_id, older_post_id, opened_at, source_capture, reason, older_anchors) "
            "VALUES ('gapnew', 'gapold', '2026-12-24T12:00:00+00:00', 'reddit-saved-test.json', 'short scroll', '[\"gapold\"]')"
        )
    return db_path


def test_parse_post_id_and_picture_only_normalization(tmp_path):
    assert capture_mod.parse_post_id("AbC123") == "abc123"
    assert capture_mod.parse_post_id("t3_XYZ9") == "xyz9"
    assert capture_mod.parse_post_id("https://www.reddit.com/r/origami/comments/abc123/folded_crane/") == "abc123"
    assert capture_mod.parse_post_id("https://old.reddit.com/u/alice-1/comments/def456/art/") == "def456"
    assert capture_mod.parse_post_id("https://www.reddit.com/gallery/gal789") == "gal789"
    assert capture_mod.parse_post_id("https://redd.it/short1") == "short1"
    assert capture_mod.parse_post_id("https://example.com/comments/abc123/") is None
    assert capture_mod.parse_post_id("https://i.redd.it/abc123.png") is None
    assert capture_mod.parse_post_id("ftp://www.reddit.com/comments/abc123/") is None
    assert capture_mod.parse_post_id("https://[reddit.com/") is None

    pic_file = tmp_path / "picture-only-posts.txt"
    pic_file.write_text(
        "# Comment line\n"
        "https://www.reddit.com/r/origami/comments/VID1/title/ # inline note\n"
        "t3_vid2  https://redd.it/vid3\n"
        "https://example.com/not-reddit\n"
        "https://[reddit.com/\n",
        encoding="utf-8",
    )
    ids, invalid = capture_mod.read_picture_only_ids(pic_file)
    assert ids == {"vid1", "vid2", "vid3"}
    assert invalid == ["https://example.com/not-reddit", "https://[reddit.com/"]


def test_status_reports_full_health_json_and_text_without_run_lock(workspace, python_env):
    _seed_full_archive(workspace)
    config.save_configured_paths(workspace["state"], workspace["inbox"], workspace["queue"], workspace["mapping"])
    workspace["mapping"].write_text('root = ""\n[subreddits]\n', encoding="utf-8")
    (workspace["queue"] / "f1.png").write_bytes(PNG_1X1)
    (workspace["inbox"] / "reddit-saved-2026-12-25T10-00-00-000Z.json").write_text(
        make_capture_json([
            make_post_data("p9", feed_index=0),
            make_post_data("unres1", feed_index=1, title="Unresolved Gallery Title"),
        ]),
        encoding="utf-8",
    )
    (workspace["state"] / "backoff-until").write_text(f"{int(time.time()) + 600}\n", encoding="utf-8")
    (workspace["state"] / "picture-only-posts.txt").write_text(
        "# keep silent\nhttps://www.reddit.com/comments/vid1/\n", encoding="utf-8"
    )

    # Create a valid backup (mark pending=0 temporarily or verify missing backup first).
    with sqlite3.connect(workspace["state"] / "archive.sqlite3") as db:
        db.execute("UPDATE media SET pending = 0")
    backup.backup_state(workspace["state"], workspace["backup"], workspace["mapping"])
    with sqlite3.connect(workspace["state"] / "archive.sqlite3") as db:
        db.execute("UPDATE media SET pending = 1 WHERE post_id = 'p2'")

    # Default read-only status succeeds even while run.lock is held exclusively!
    with (workspace["state"] / "run.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        res_json = subprocess.run(
            [STATUS_SCRIPT, "--state", workspace["state"], "--json"],
            env=python_env, capture_output=True, text=True, check=True,
        )
        res_text = subprocess.run(
            [STATUS_SCRIPT, "--state", workspace["state"]],
            env=python_env, capture_output=True, text=True, check=True,
        )

    data = json.loads(res_json.stdout)
    assert data["paths"]["pending_captures"] == ["reddit-saved-2026-12-25T10-00-00-000Z.json"]
    assert data["paths"]["queue_file_count"] == 1
    assert data["backoff"]["active"] is True
    assert data["archive"]["published_media"] == 1
    assert data["archive"]["pending_media"] == 1
    assert data["archive"]["organized_media"] == 1
    assert data["archive"]["coverage_state"]["latest_top_post_id"] == "top1"
    assert data["archive"]["coverage_state"]["title"] == "Top Crane"
    assert data["archive"]["coverage_state"]["anchor_count"] == 3
    assert len(data["archive"]["open_gaps"]) == 1
    assert data["archive"]["open_gaps"][0]["newer_title"] == "Newer Gap Post"
    assert len(data["archive"]["unresolved_posts"]) == 1
    assert data["archive"]["unresolved_posts"][0]["title"] == "Unresolved Gallery Title"
    assert len(data["archive"]["failures"]) == 3
    assert len(data["archive"]["exhausted_failures"]) == 1
    assert data["picture_only"]["post_ids"] == ["vid1"]
    assert data["backups"]["latest"]["valid"] is True

    assert "Top Crane" in res_text.stdout
    assert "Newer Gap Post" in res_text.stdout
    assert "Unresolved Gallery Title" in res_text.stdout
    assert "EXHAUSTED" in res_text.stdout
    assert "Broken Video" in res_text.stdout
    assert "valid (" in res_text.stdout

    # Out-of-range backoff timestamp (e.g. milliseconds) and empty anchor_ids='[]' are handled cleanly.
    (workspace["state"] / "backoff-until").write_text("999999999999999999\n", encoding="utf-8")
    with sqlite3.connect(workspace["state"] / "archive.sqlite3") as db:
        db.execute("UPDATE coverage_state SET anchor_ids = '[]' WHERE id = 1")
    res_edge = subprocess.run(
        [STATUS_SCRIPT, "--state", workspace["state"], "--json"],
        env=python_env, capture_output=True, text=True, check=True,
    )
    edge_data = json.loads(res_edge.stdout)
    assert edge_data["backoff"]["invalid"] is True
    assert edge_data["archive"]["coverage_state"]["anchor_count"] == 1


def test_status_mutating_subcommands_manage_failures_unresolved_gaps_and_picture_only(workspace, python_env):
    _seed_full_archive(workspace)
    config.save_configured_paths(workspace["state"], workspace["inbox"], workspace["queue"], workspace["mapping"])

    # Mutating commands respect run.lock and return 75 when busy.
    with (workspace["state"] / "run.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        busy = subprocess.run(
            [STATUS_SCRIPT, "--state", workspace["state"], "retry-failures", "--all"],
            env=python_env, capture_output=True, text=True,
        )
        assert busy.returncode == 75

    # retry-failures for a single item using a full Reddit URL.
    r1 = subprocess.run(
        [
            STATUS_SCRIPT, "retry-failures", "--state", workspace["state"],
            "--item", "0", "https://www.reddit.com/r/origami/comments/bad1/broken/",
        ],
        env=python_env, capture_output=True, text=True,
    )
    assert r1.returncode == 0, r1.stderr + r1.stdout
    with sqlite3.connect(workspace["state"] / "archive.sqlite3") as db:
        assert db.execute("SELECT post_id, item FROM failures ORDER BY post_id, item").fetchall() == [
            ("bad1", 1), ("bad2", 0),
        ]

    # Typo in explicit IDs fails cleanly without deleting valid sibling IDs (all-or-nothing).
    r_miss = subprocess.run(
        [STATUS_SCRIPT, "--state", workspace["state"], "retry-failures", "bad2", "nonexistent"],
        env=python_env, capture_output=True, text=True,
    )
    assert r_miss.returncode == 1
    with sqlite3.connect(workspace["state"] / "archive.sqlite3") as db:
        assert db.execute("SELECT COUNT(*) FROM failures").fetchone()[0] == 2

    # retry-failures --all clears remaining rows.
    r_all = subprocess.run(
        [STATUS_SCRIPT, "--state", workspace["state"], "retry-failures", "--all"],
        env=python_env, capture_output=True, text=True,
    )
    assert r_all.returncode == 0
    with sqlite3.connect(workspace["state"] / "archive.sqlite3") as db:
        assert db.execute("SELECT COUNT(*) FROM failures").fetchone()[0] == 0

    # dismiss-unresolved via t3_ fullname.
    u1 = subprocess.run(
        [STATUS_SCRIPT, "--state", workspace["state"], "dismiss-unresolved", "t3_unres1"],
        env=python_env, capture_output=True, text=True,
    )
    assert u1.returncode == 0
    with sqlite3.connect(workspace["state"] / "archive.sqlite3") as db:
        assert db.execute("SELECT COUNT(*) FROM unresolved_posts").fetchone()[0] == 0

    # dismiss-gap via URL + bare ID.
    g1 = subprocess.run(
        [
            STATUS_SCRIPT, "--state", workspace["state"], "dismiss-gap",
            "https://www.reddit.com/comments/gapnew/", "gapold",
        ],
        env=python_env, capture_output=True, text=True,
    )
    assert g1.returncode == 0, g1.stderr + g1.stdout
    with sqlite3.connect(workspace["state"] / "archive.sqlite3") as db:
        assert db.execute("SELECT COUNT(*) FROM coverage_gaps").fetchone()[0] == 0

    # picture-only add / list / remove normalizes URLs and fullnames.
    p_add = subprocess.run(
        [
            STATUS_SCRIPT, "--state", workspace["state"], "picture-only", "add",
            "https://www.reddit.com/r/origami/comments/VID2/slug/", "t3_vid1",
        ],
        env=python_env, capture_output=True, text=True,
    )
    assert p_add.returncode == 0, p_add.stderr + p_add.stdout
    assert (workspace["state"] / "picture-only-posts.txt").read_text(encoding="utf-8") == "vid1\nvid2\n"

    p_list = subprocess.run(
        [STATUS_SCRIPT, "--state", workspace["state"], "picture-only", "list"],
        env=python_env, capture_output=True, text=True, check=True,
    )
    assert p_list.stdout.splitlines() == ["vid1", "vid2"]

    p_rm = subprocess.run(
        [STATUS_SCRIPT, "--state", workspace["state"], "picture-only", "remove", "https://redd.it/vid1"],
        env=python_env, capture_output=True, text=True,
    )
    assert p_rm.returncode == 0
    assert (workspace["state"] / "picture-only-posts.txt").read_text(encoding="utf-8") == "vid2\n"
