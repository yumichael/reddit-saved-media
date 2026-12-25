"""Tests for reddit-saved-schedule end-to-end orchestration and reddit_saved_backup."""

import sqlite3
import subprocess
import zipfile

import reddit_saved_backup as backup
from tests.helpers import REPO_ROOT, make_capture_html, make_post_html


SCHEDULE_SCRIPT = REPO_ROOT / "reddit-saved-schedule"


def test_schedule_backfill_incremental_and_backup_rotation(workspace, stub_tools):
    (workspace["state"] / "cutoff.txt").write_text("all-captured-posts\n", encoding="utf-8")
    cap1 = workspace["inbox"] / "reddit-saved-2026-12-24T12-00-00-000Z.html"
    cap1.write_text(
        make_capture_html([
            make_post_html("p1", feed_index=1),
        ]),
        encoding="utf-8",
    )

    cmd = [
        SCHEDULE_SCRIPT,
        "--inbox", workspace["inbox"],
        "--state", workspace["state"],
        "--queue", workspace["queue"],
        "--mapping", workspace["mapping"],
    ]
    res1 = subprocess.run(cmd, env=stub_tools["env"](), capture_output=True, text=True)
    assert res1.returncode == 0, res1.stdout + res1.stderr
    assert (workspace["state"] / "cutoff.txt").read_text(encoding="utf-8").strip() == "p1"
    assert not cap1.exists()
    assert (workspace["inbox"] / "Processed" / cap1.name).is_file()

    latest_zip = workspace["backup"] / backup.LATEST
    prev_zip = workspace["backup"] / backup.PREVIOUS
    assert latest_zip.is_file()
    assert not prev_zip.exists()
    manifest1 = backup.read_manifest(latest_zip)
    assert manifest1 is not None
    assert {"archive.sqlite3", "cutoff.txt", "organize.toml"}.issubset(manifest1["files"])

    # Idle run with no state change leaves backup untouched.
    res_idle = subprocess.run(cmd, env=stub_tools["env"](), capture_output=True, text=True)
    assert res_idle.returncode == 0
    assert "Updated personal state backup" not in res_idle.stdout
    assert not prev_zip.exists()

    # Incremental capture with new post p2 rotates latest -> previous.
    cap2 = workspace["inbox"] / "reddit-saved-2026-12-24T13-00-00-000Z.html"
    cap2.write_text(
        make_capture_html([
            make_post_html("p2", feed_index=1),
            make_post_html("p1", feed_index=2),
        ]),
        encoding="utf-8",
    )
    res2 = subprocess.run(cmd, env=stub_tools["env"](), capture_output=True, text=True)
    assert res2.returncode == 0, res2.stdout + res2.stderr
    assert (workspace["state"] / "cutoff.txt").read_text(encoding="utf-8").strip() == "p2"
    assert (workspace["inbox"] / "Processed" / cap2.name).is_file()
    assert prev_zip.is_file()
    assert backup.read_manifest(prev_zip) == manifest1
    assert backup.read_manifest(latest_zip)["files"] != manifest1["files"]


def test_schedule_rejects_incremental_gap_before_cutoff(workspace, stub_tools):
    (workspace["state"] / "cutoff.txt").write_text("p3\n", encoding="utf-8")
    cap = workspace["inbox"] / "reddit-saved-2026-12-24T12-00-00-000Z.html"
    cap.write_text(
        make_capture_html([
            make_post_html("p1", feed_index=1),
            # Gap at feed_index=2
            make_post_html("p3", feed_index=3),
        ]),
        encoding="utf-8",
    )
    res = subprocess.run(
        [
            SCHEDULE_SCRIPT,
            "--inbox", workspace["inbox"],
            "--state", workspace["state"],
            "--queue", workspace["queue"],
            "--mapping", workspace["mapping"],
        ],
        env=stub_tools["env"](), capture_output=True, text=True,
    )
    assert res.returncode == 1
    assert "has gaps before the cutoff" in res.stdout
    assert (workspace["state"] / "cutoff.txt").read_text(encoding="utf-8").strip() == "p3"
    assert cap.is_file()


def test_backup_rejects_corrupt_zip_and_defers_pending_media(workspace):
    db_path = workspace["state"] / "archive.sqlite3"
    with sqlite3.connect(db_path) as db:
        db.execute("CREATE TABLE media (post_id TEXT, item INTEGER, filename TEXT NOT NULL, pending INTEGER NOT NULL, PRIMARY KEY (post_id, item))")
        db.execute("INSERT INTO media VALUES ('p1', 0, 'file.png', 1)")
    (workspace["state"] / "cutoff.txt").write_text("p1\n", encoding="utf-8")

    # Pending media prevents backup snapshot.
    try:
        backup.backup_state(workspace["state"], workspace["backup"], workspace["mapping"])
        assert False, "Expected backup_state to defer when pending != 0"
    except sqlite3.DatabaseError as error:
        assert "pending media" in str(error)

    # Mark published and verify corrupt latest.zip is detected and replaced cleanly.
    with sqlite3.connect(db_path) as db:
        db.execute("UPDATE media SET pending = 0")
    workspace["backup"].mkdir(parents=True, exist_ok=True)
    bad_zip = workspace["backup"] / backup.LATEST
    with zipfile.ZipFile(bad_zip, "w") as zf:
        zf.writestr("manifest.json", "{not valid json")
    assert backup.read_manifest(bad_zip) is None
    assert backup.backup_state(workspace["state"], workspace["backup"], workspace["mapping"]) is True
    assert backup.read_manifest(bad_zip) is not None


def test_schedule_idle_run_drains_pending_staging_and_refreshes_exports_before_backup(workspace, stub_tools):
    import json
    import reddit_saved_metadata as metadata

    staging = workspace["state"] / "staging"
    staging.mkdir()
    fname = "r_origami u_alice posted-2026-11-17 id-p1 single downloaded-2026-12-24 image-1x1 Fold.png"
    (staging / fname).write_bytes(b"staged-file")
    with sqlite3.connect(workspace["state"] / "archive.sqlite3") as db:
        db.execute("CREATE TABLE media (post_id TEXT, item INTEGER, filename TEXT NOT NULL, pending INTEGER NOT NULL, PRIMARY KEY (post_id, item))")
        metadata.create_tables(db)
        db.execute("INSERT INTO media VALUES ('p1', 0, ?, 1)", (fname,))
        metadata.write_metadata(db, {"post_id": "p1", "item": 0, "subreddit": "origami", "title": "Fold"})
    (workspace["state"] / "cutoff.txt").write_text("p1\n", encoding="utf-8")

    res = subprocess.run(
        [
            SCHEDULE_SCRIPT,
            "--inbox", workspace["inbox"],
            "--state", workspace["state"],
            "--queue", workspace["queue"],
            "--mapping", workspace["mapping"],
        ],
        env=stub_tools["env"](), capture_output=True, text=True,
    )
    assert res.returncode == 0, res.stdout + res.stderr
    assert (workspace["queue"] / fname).is_file()
    assert not (staging / fname).exists()

    # Metadata index and organize.toml were refreshed before taking the backup.
    index_lines = [
        json.loads(line)
        for line in (workspace["state"] / "media-metadata.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert [r["filename"] for r in index_lines] == [fname]
    assert 'origami = ""' in workspace["mapping"].read_text(encoding="utf-8")

    latest_zip = workspace["backup"] / backup.LATEST
    assert latest_zip.is_file()
    with zipfile.ZipFile(latest_zip) as zf:
        assert 'origami = ""' in zf.read("organize.toml").decode("utf-8")


def test_schedule_idle_run_refreshes_exports_when_db_only_recovery_finalizes_rows(workspace, stub_tools):
    import json
    import reddit_saved_metadata as metadata

    # Simulate a crash after the file was moved to queue (or renamed) but before SQLite committed.
    fname = "r_generative u_alice posted-2026-11-17 id-p2 single downloaded-2026-12-24 image-1x1 Wave.png"
    (workspace["queue"] / fname).write_bytes(b"already-in-queue")
    with sqlite3.connect(workspace["state"] / "archive.sqlite3") as db:
        db.execute("CREATE TABLE media (post_id TEXT, item INTEGER, filename TEXT NOT NULL, pending INTEGER NOT NULL, PRIMARY KEY (post_id, item))")
        metadata.create_tables(db)
        db.execute("INSERT INTO media VALUES ('p2', 0, ?, 1)", (fname,))
        metadata.write_metadata(db, {"post_id": "p2", "item": 0, "subreddit": "generative", "title": "Wave"})
    (workspace["state"] / "cutoff.txt").write_text("p2\n", encoding="utf-8")

    res = subprocess.run(
        [
            SCHEDULE_SCRIPT,
            "--inbox", workspace["inbox"],
            "--state", workspace["state"],
            "--queue", workspace["queue"],
            "--mapping", workspace["mapping"],
        ],
        env=stub_tools["env"](), capture_output=True, text=True,
    )
    assert res.returncode == 0, res.stdout + res.stderr
    index_lines = [
        json.loads(line)
        for line in (workspace["state"] / "media-metadata.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert [r["filename"] for r in index_lines] == [fname]
    assert 'generative = ""' in workspace["mapping"].read_text(encoding="utf-8")
    with zipfile.ZipFile(workspace["backup"] / backup.LATEST) as zf:
        assert 'generative = ""' in zf.read("organize.toml").decode("utf-8")


def test_schedule_chains_multi_range_captures_and_archives_superseded(workspace, stub_tools):
    (workspace["state"] / "cutoff.txt").write_text("p3\n", encoding="utf-8")
    # Older capture covers p2..p3; newer capture covers p1..p2 (overlapping at p2).
    cap_old = workspace["inbox"] / "reddit-saved-2026-12-24T12-00-00-000Z.html"
    cap_new = workspace["inbox"] / "reddit-saved-2026-12-24T13-00-00-000Z.html"
    cap_old.write_text(
        make_capture_html([make_post_html("p2", feed_index=1), make_post_html("p3", feed_index=2)]),
        encoding="utf-8",
    )
    cap_new.write_text(
        make_capture_html([make_post_html("p1", feed_index=1), make_post_html("p2", feed_index=2)]),
        encoding="utf-8",
    )

    cmd = [
        SCHEDULE_SCRIPT,
        "--inbox", workspace["inbox"],
        "--state", workspace["state"],
        "--queue", workspace["queue"],
        "--mapping", workspace["mapping"],
    ]
    res = subprocess.run(cmd, env=stub_tools["env"](), capture_output=True, text=True)
    assert res.returncode == 0, res.stdout + res.stderr
    assert (workspace["state"] / "cutoff.txt").read_text(encoding="utf-8").strip() == "p1"
    assert (workspace["inbox"] / "Processed" / cap_old.name).is_file()
    assert (workspace["inbox"] / "Processed" / cap_new.name).is_file()
    queued = [p.name for p in workspace["queue"].iterdir()]
    assert any("id-p1" in n for n in queued) and any("id-p2" in n for n in queued)

    # Now drop a redundant older capture + a newer complete capture covering p0..p1.
    cap_sup = workspace["inbox"] / "reddit-saved-2026-12-24T14-00-00-000Z.html"
    cap_full = workspace["inbox"] / "reddit-saved-2026-12-24T15-00-00-000Z.html"
    cap_sup.write_text(make_capture_html([make_post_html("p1", feed_index=1)]), encoding="utf-8")
    cap_full.write_text(
        make_capture_html([make_post_html("p0", feed_index=1), make_post_html("p1", feed_index=2)]),
        encoding="utf-8",
    )
    res2 = subprocess.run(cmd, env=stub_tools["env"](), capture_output=True, text=True)
    assert res2.returncode == 0, res2.stdout + res2.stderr
    assert (workspace["state"] / "cutoff.txt").read_text(encoding="utf-8").strip() == "p0"
    assert (workspace["inbox"] / "Processed" / cap_full.name).is_file()
    assert (workspace["inbox"] / "Processed" / "Superseded" / cap_sup.name).is_file()


def test_schedule_allows_skipped_indices_and_rejects_disjoint_chain(workspace, stub_tools):
    (workspace["state"] / "cutoff.txt").write_text("p3\n", encoding="utf-8")
    # Post at index 1 and 3 with index 2 explicitly recorded as skipped (e.g. saved comment / ad).
    cap = workspace["inbox"] / "reddit-saved-2026-12-24T12-00-00-000Z.html"
    cap.write_text(
        make_capture_html(
            [make_post_html("p1", feed_index=1), make_post_html("p3", feed_index=3)],
            skipped_indices=(2,),
        ),
        encoding="utf-8",
    )
    cmd = [
        SCHEDULE_SCRIPT,
        "--inbox", workspace["inbox"],
        "--state", workspace["state"],
        "--queue", workspace["queue"],
        "--mapping", workspace["mapping"],
    ]
    res = subprocess.run(cmd, env=stub_tools["env"](), capture_output=True, text=True)
    assert res.returncode == 0, res.stdout + res.stderr
    assert (workspace["state"] / "cutoff.txt").read_text(encoding="utf-8").strip() == "p1"

    # Disjoint captures (no overlap between cap_a and cap_b) fail without changing cutoff.
    cap_a = workspace["inbox"] / "reddit-saved-2026-12-24T13-00-00-000Z.html"
    cap_b = workspace["inbox"] / "reddit-saved-2026-12-24T14-00-00-000Z.html"
    cap_a.write_text(make_capture_html([make_post_html("p0b", feed_index=1), make_post_html("p1", feed_index=2)]), encoding="utf-8")
    cap_b.write_text(make_capture_html([make_post_html("p0a", feed_index=1)]), encoding="utf-8")
    res2 = subprocess.run(cmd, env=stub_tools["env"](), capture_output=True, text=True)
    assert res2.returncode == 1
    assert "do not overlap continuously" in res2.stdout
    assert (workspace["state"] / "cutoff.txt").read_text(encoding="utf-8").strip() == "p1"


def test_schedule_historical_backfill_folder_preserves_cutoff(workspace, stub_tools):
    (workspace["state"] / "cutoff.txt").write_text("top1\n", encoding="utf-8")
    backfill_dir = workspace["inbox"] / "Backfill"
    backfill_dir.mkdir()
    old_capture = backfill_dir / "reddit-saved-2026-12-24T18-00-00-000Z.html"
    # Starts at feed position 500 and does not contain top1.
    old_capture.write_text(
        make_capture_html([make_post_html("hist500", feed_index=500)]),
        encoding="utf-8",
    )
    res = subprocess.run(
        [
            SCHEDULE_SCRIPT,
            "--inbox", workspace["inbox"],
            "--state", workspace["state"],
            "--queue", workspace["queue"],
            "--mapping", workspace["mapping"],
        ],
        env=stub_tools["env"](), capture_output=True, text=True,
    )
    assert res.returncode == 0, res.stdout + res.stderr
    assert (workspace["state"] / "cutoff.txt").read_text(encoding="utf-8").strip() == "top1"
    assert (backfill_dir / "Processed" / old_capture.name).is_file()
    assert not (workspace["inbox"] / "Processed" / old_capture.name).exists()
    assert any("id-hist500" in p.name for p in workspace["queue"].iterdir())


def test_schedule_logs_when_cutoff_unset_and_rotates_large_log(workspace, stub_tools):
    from tests.helpers import load_script

    sched_mod = load_script("reddit-saved-schedule")
    run_log = workspace["state"] / "run.log"
    run_log.write_bytes(b"x" * 200)
    assert sched_mod.rotate_log(run_log, max_bytes=100) is True
    assert run_log.stat().st_size == 0
    assert (workspace["state"] / "run.log.1").stat().st_size == 200

    cap = workspace["inbox"] / "reddit-saved-2026-12-24T12-00-00-000Z.html"
    cap.write_text(make_capture_html([make_post_html("p1", feed_index=1)]), encoding="utf-8")
    res = subprocess.run(
        [
            SCHEDULE_SCRIPT,
            "--inbox", workspace["inbox"],
            "--state", workspace["state"],
            "--queue", workspace["queue"],
            "--mapping", workspace["mapping"],
        ],
        env=stub_tools["env"](), capture_output=True, text=True,
    )
    assert res.returncode == 0
    assert "Waiting for initial cutoff" in res.stdout


def test_backup_refuses_to_drop_missing_organize_toml(workspace):
    import pytest

    db_path = workspace["state"] / "archive.sqlite3"
    with sqlite3.connect(db_path) as db:
        db.execute("CREATE TABLE media (post_id TEXT, item INTEGER, filename TEXT NOT NULL, pending INTEGER NOT NULL, PRIMARY KEY (post_id, item))")
    (workspace["state"] / "cutoff.txt").write_text("p1\n", encoding="utf-8")
    workspace["mapping"].write_text('root = ""\n[subreddits]\n', encoding="utf-8")

    assert backup.backup_state(workspace["state"], workspace["backup"], workspace["mapping"]) is True
    workspace["mapping"].unlink()
    with pytest.raises(OSError, match="organizer mapping is unavailable"):
        backup.backup_state(workspace["state"], workspace["backup"], workspace["mapping"])


def test_schedule_stitching_skips_dead_end_retains_unsaved_and_merges_older_media(workspace, stub_tools):
    import reddit_saved_config as config

    (workspace["state"] / "cutoff.txt").write_text("p3\n", encoding="utf-8")
    # cap1 (oldest): complete media for p2 + cutoff p3, plus p_unsaved that disappeared later.
    cap1 = workspace["inbox"] / "reddit-saved-2026-12-24T11-00-00-000Z.html"
    # cap2 (middle): short capture containing only [p1] (adds no posts past overlap, must not dead-end chain).
    cap2 = workspace["inbox"] / "reddit-saved-2026-12-24T12-00-00-000Z.html"
    # cap3 (newest): [p1@1, p2@2 (incomplete gallery!), p4@4 (below cutoff p3 + gap at 3)].
    cap3 = workspace["inbox"] / "reddit-saved-2026-12-24T13-00-00-000Z.html"

    cap1.write_text(
        make_capture_html([
            make_post_html(
                "p2", feed_index=1, post_type="gallery", gallery_size=1,
                sources=[{"kind": "image", "index": 1, "url": "https://i.redd.it/p2a.png"}],
            ),
            make_post_html("p3", feed_index=2),
            make_post_html("p4", feed_index=3),
        ]),
        encoding="utf-8",
    )
    cap2.write_text(make_capture_html([make_post_html("p1", feed_index=1)]), encoding="utf-8")
    cap3.write_text(
        make_capture_html([
            make_post_html("p1", feed_index=1),
            make_post_html("p2", feed_index=2, post_type="gallery", gallery_size=1, sources=[]),
            make_post_html("p4", feed_index=4),
        ]),
        encoding="utf-8",
    )

    # Also verify scheduler loads inbox/queue/mapping from state/paths.json when omitted on CLI.
    config.save_configured_paths(workspace["state"], workspace["inbox"], workspace["queue"], workspace["mapping"])
    res = subprocess.run(
        [SCHEDULE_SCRIPT, "--state", workspace["state"]],
        env=stub_tools["env"](), capture_output=True, text=True,
    )
    assert res.returncode == 0, res.stdout + res.stderr
    assert (workspace["state"] / "cutoff.txt").read_text(encoding="utf-8").strip() == "p1"
    queued = [p.name for p in workspace["queue"].iterdir()]
    assert any("id-p1" in n for n in queued)
    # p2 recovered its gallery source from older cap1!
    assert any("id-p2" in n for n in queued)
    # p4 (below cutoff p3 in cap3) was NOT downloaded!
    assert not any("id-p4" in n for n in queued)
    assert (workspace["inbox"] / "Processed" / cap1.name).is_file()
    assert (workspace["inbox"] / "Processed" / cap3.name).is_file()
    assert (workspace["inbox"] / "Processed" / "Superseded" / cap2.name).is_file()


def test_schedule_retains_unsaved_post_from_older_unused_capture(workspace, stub_tools):
    (workspace["state"] / "cutoff.txt").write_text("p3\n", encoding="utf-8")
    # Older capture has p2 (unsaved before cap_new) + cutoff p3; newer capture has p1 + cutoff p3.
    cap_old = workspace["inbox"] / "reddit-saved-2026-12-24T12-00-00-000Z.html"
    cap_new = workspace["inbox"] / "reddit-saved-2026-12-24T13-00-00-000Z.html"
    cap_old.write_text(
        make_capture_html([make_post_html("p2", feed_index=1), make_post_html("p3", feed_index=2)]),
        encoding="utf-8",
    )
    cap_new.write_text(
        make_capture_html([make_post_html("p1", feed_index=1), make_post_html("p3", feed_index=2)]),
        encoding="utf-8",
    )

    res = subprocess.run(
        [
            SCHEDULE_SCRIPT,
            "--inbox", workspace["inbox"],
            "--state", workspace["state"],
            "--queue", workspace["queue"],
            "--mapping", workspace["mapping"],
        ],
        env=stub_tools["env"](), capture_output=True, text=True,
    )
    assert res.returncode == 0, res.stdout + res.stderr
    queued = [p.name for p in workspace["queue"].iterdir()]
    assert any("id-p1" in n for n in queued)
    assert any("id-p2" in n for n in queued)
    assert (workspace["inbox"] / "Processed" / cap_old.name).is_file()
    assert (workspace["inbox"] / "Processed" / cap_new.name).is_file()
    assert not (workspace["inbox"] / "Processed" / "Superseded").exists()

