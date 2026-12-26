"""Tests for reddit-saved-schedule end-to-end orchestration and reddit_saved_backup."""

import json
import sqlite3
import subprocess
import zipfile

import pytest

import reddit_saved_backup as backup
import reddit_saved_capture as capture_mod
import reddit_saved_config as config
import reddit_saved_metadata as metadata
from tests.helpers import REPO_ROOT, load_script, make_capture_json, make_post_data


SCHEDULE_SCRIPT = REPO_ROOT / "reddit-saved-schedule"


def test_schedule_processes_oldest_first_tracks_coverage_and_rotates_backups(workspace, stub_tools):
    cap1 = workspace["inbox"] / "reddit-saved-2026-12-24T12-00-00-000Z.json"
    cap1.write_text(
        make_capture_json([make_post_data("p1", feed_index=0)], captured_at="2026-12-24T12:00:00Z"),
        encoding="utf-8",
    )

    cmd = [
        SCHEDULE_SCRIPT,
        "--interval", "0",
        "--inbox", workspace["inbox"],
        "--state", workspace["state"],
        "--queue", workspace["queue"],
        "--mapping", workspace["mapping"],
    ]
    res1 = subprocess.run(cmd, env=stub_tools["env"](), capture_output=True, text=True)
    assert res1.returncode == 0, res1.stdout + res1.stderr
    assert not cap1.exists()
    assert (workspace["inbox"] / "Processed" / cap1.name).is_file()
    with sqlite3.connect(workspace["state"] / "archive.sqlite3") as db:
        assert capture_mod.get_coverage_state(db)[0] == "p1"
        assert capture_mod.list_open_gaps(db) == []

    latest_zip = workspace["backup"] / backup.LATEST
    prev_zip = workspace["backup"] / backup.PREVIOUS
    assert latest_zip.is_file()
    assert not prev_zip.exists()
    manifest1 = backup.read_manifest(latest_zip)
    assert manifest1 is not None
    assert {"archive.sqlite3", "organize.toml"}.issubset(manifest1["files"])

    # Idle run with no state change leaves backup untouched.
    res_idle = subprocess.run(cmd, env=stub_tools["env"](), capture_output=True, text=True)
    assert res_idle.returncode == 0
    assert "Updated personal state backup" not in res_idle.stdout
    assert not prev_zip.exists()

    # Drop two new captures together: oldest (13:00) bridges p2->p1, newest (14:00) bridges p3->p2.
    cap2 = workspace["inbox"] / "reddit-saved-2026-12-24T13-00-00-000Z.json"
    cap2.write_text(
        make_capture_json(
            [make_post_data("p2", feed_index=0), make_post_data("p1", feed_index=1)],
            captured_at="2026-12-24T13:00:00Z",
        ),
        encoding="utf-8",
    )
    cap3 = workspace["inbox"] / "reddit-saved-2026-12-24T14-00-00-000Z.json"
    cap3.write_text(
        make_capture_json(
            [
                make_post_data("p3", feed_index=0),
                make_post_data("p2", feed_index=1),
                make_post_data("p1", feed_index=2),
            ],
            captured_at="2026-12-24T14:00:00Z",
        ),
        encoding="utf-8",
    )
    # With --batch-size 1, budget is shared across captures: cap2 completes, cap3 is deferred (75), and backup updates.
    res_limited = subprocess.run([*cmd, "--batch-size", "1"], env=stub_tools["env"](), capture_output=True, text=True)
    assert res_limited.returncode == 75, res_limited.stdout + res_limited.stderr
    assert "Batch limit reached" in res_limited.stdout
    assert (workspace["inbox"] / "Processed" / cap2.name).is_file()
    assert cap3.is_file()
    assert prev_zip.is_file()
    assert backup.read_manifest(prev_zip) == manifest1

    # Next run finishes cap3 cleanly.
    res2 = subprocess.run(cmd, env=stub_tools["env"](), capture_output=True, text=True)
    assert res2.returncode == 0, res2.stdout + res2.stderr
    assert (workspace["inbox"] / "Processed" / cap3.name).is_file()
    with sqlite3.connect(workspace["state"] / "archive.sqlite3") as db:
        assert capture_mod.get_coverage_state(db)[0] == "p3"
        assert capture_mod.list_open_gaps(db) == []
    assert backup.read_manifest(latest_zip)["files"] != manifest1["files"]


def test_schedule_records_and_later_closes_coverage_gap_without_blocking_downloads(workspace, stub_tools):
    cmd = [
        SCHEDULE_SCRIPT,
        "--interval", "0",
        "--inbox", workspace["inbox"],
        "--state", workspace["state"],
        "--queue", workspace["queue"],
        "--mapping", workspace["mapping"],
    ]
    cap1 = workspace["inbox"] / "reddit-saved-2026-12-24T12-00-00-000Z.json"
    cap1.write_text(
        make_capture_json([make_post_data("p5", feed_index=0)], captured_at="2026-12-24T12:00:00Z"),
        encoding="utf-8",
    )
    assert subprocess.run(cmd, env=stub_tools["env"](), capture_output=True).returncode == 0

    # Short scroll stops at p2 without overlapping p5: still downloads p0..p2 and records gap (p2 -> p5).
    cap2 = workspace["inbox"] / "reddit-saved-2026-12-24T13-00-00-000Z.json"
    cap2.write_text(
        make_capture_json(
            [make_post_data("p0", feed_index=0), make_post_data("p2", feed_index=1)],
            captured_at="2026-12-24T13:00:00Z",
        ),
        encoding="utf-8",
    )
    res2 = subprocess.run(cmd, env=stub_tools["env"](), capture_output=True, text=True)
    assert res2.returncode == 0, res2.stdout + res2.stderr
    assert "Opened coverage gap (p2 -> p5)" in res2.stdout
    assert (workspace["inbox"] / "Processed" / cap2.name).is_file()
    with sqlite3.connect(workspace["state"] / "archive.sqlite3") as db:
        assert capture_mod.get_coverage_state(db)[0] == "p0"
        assert [(n, o) for n, o, *_ in capture_mod.list_open_gaps(db)] == [("p2", "p5")]

    # Mid-feed capture bridging p2..p5 downloads p3/p4 and closes the gap automatically.
    cap3 = workspace["inbox"] / "reddit-saved-2026-12-24T14-00-00-000Z.json"
    cap3.write_text(
        make_capture_json(
            [
                make_post_data("p2", feed_index=1),
                make_post_data("p3", feed_index=2),
                make_post_data("p5", feed_index=3),
            ],
            captured_at="2026-12-24T14:00:00Z",
        ),
        encoding="utf-8",
    )
    res3 = subprocess.run(cmd, env=stub_tools["env"](), capture_output=True, text=True)
    assert res3.returncode == 0, res3.stdout + res3.stderr
    assert "Closed coverage gap (p2 -> p5)" in res3.stdout
    with sqlite3.connect(workspace["state"] / "archive.sqlite3") as db:
        assert capture_mod.get_coverage_state(db)[0] == "p0"
        assert capture_mod.list_open_gaps(db) == []


def test_backup_rejects_corrupt_zip_and_defers_pending_media(workspace):
    db_path = workspace["state"] / "archive.sqlite3"
    with sqlite3.connect(db_path) as db:
        db.execute("CREATE TABLE media (post_id TEXT, item INTEGER, filename TEXT NOT NULL, pending INTEGER NOT NULL, PRIMARY KEY (post_id, item))")
        db.execute("INSERT INTO media VALUES ('p1', 0, 'file.png', 1)")

    # Pending media prevents backup snapshot.
    with pytest.raises(sqlite3.DatabaseError, match="pending media"):
        backup.backup_state(workspace["state"], workspace["backup"], workspace["mapping"])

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
    staging = workspace["state"] / "staging"
    staging.mkdir()
    fname = "r_origami u_alice posted-2026-11-17 id-p1 single downloaded-2026-12-24 image-1x1 Fold.png"
    (staging / fname).write_bytes(b"staged-file")
    with sqlite3.connect(workspace["state"] / "archive.sqlite3") as db:
        db.execute("CREATE TABLE media (post_id TEXT, item INTEGER, filename TEXT NOT NULL, pending INTEGER NOT NULL, PRIMARY KEY (post_id, item))")
        metadata.create_tables(db)
        db.execute("INSERT INTO media VALUES ('p1', 0, ?, 1)", (fname,))
        metadata.write_metadata(db, {"post_id": "p1", "item": 0, "subreddit": "origami", "title": "Fold"})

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
    # Simulate a crash after the file was moved to queue (or renamed) but before SQLite committed.
    fname = "r_generative u_alice posted-2026-11-17 id-p2 single downloaded-2026-12-24 image-1x1 Wave.png"
    (workspace["queue"] / fname).write_bytes(b"already-in-queue")
    with sqlite3.connect(workspace["state"] / "archive.sqlite3") as db:
        db.execute("CREATE TABLE media (post_id TEXT, item INTEGER, filename TEXT NOT NULL, pending INTEGER NOT NULL, PRIMARY KEY (post_id, item))")
        metadata.create_tables(db)
        db.execute("INSERT INTO media VALUES ('p2', 0, ?, 1)", (fname,))
        metadata.write_metadata(db, {"post_id": "p2", "item": 0, "subreddit": "generative", "title": "Wave"})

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


def test_schedule_warns_on_legacy_html_and_rotates_large_log(workspace, stub_tools):
    sched_mod = load_script("reddit-saved-schedule")
    run_log = workspace["state"] / "run.log"
    run_log.write_bytes(b"x" * 200)
    assert sched_mod.rotate_log(run_log, max_bytes=100) is True
    assert run_log.stat().st_size == 0
    assert (workspace["state"] / "run.log.1").stat().st_size == 200

    legacy = workspace["inbox"] / "reddit-saved-2026-12-24T12-00-00-000Z.html"
    legacy.write_text("<html></html>", encoding="utf-8")
    bad_json = workspace["inbox"] / "reddit-saved-2026-12-24T12-00-00-000Z.json"
    bad_json.write_text("{not valid json", encoding="utf-8")
    good_json = workspace["inbox"] / "reddit-saved-2026-12-24T13-00-00-000Z.json"
    good_json.write_text(make_capture_json([make_post_data("p1", feed_index=0)]), encoding="utf-8")
    res = subprocess.run(
        [
            SCHEDULE_SCRIPT,
            "--interval", "0",
            "--inbox", workspace["inbox"],
            "--state", workspace["state"],
            "--queue", workspace["queue"],
            "--mapping", workspace["mapping"],
        ],
        env=stub_tools["env"](), capture_output=True, text=True,
    )
    assert res.returncode == 3
    assert "Ignoring 1 legacy HTML file(s)" in res.stdout
    assert "Skipping invalid capture" in res.stdout
    assert bad_json.is_file()
    assert (workspace["inbox"] / "Processed" / good_json.name).is_file()
    assert (workspace["backup"] / backup.LATEST).is_file()


def test_schedule_uses_paths_json_and_blocks_unmounted_queue_parent(workspace, stub_tools):
    cap = workspace["inbox"] / "reddit-saved-2026-12-24T12-00-00-000Z.json"
    cap.write_text(make_capture_json([make_post_data("p1", feed_index=0)]), encoding="utf-8")

    # Unmounted queue parent refuses to run instead of letting downloader create a shadow directory.
    unmounted_queue = workspace["tmp"] / "unmounted-drive" / "Media Queue"
    config.save_configured_paths(workspace["state"], workspace["inbox"], unmounted_queue, workspace["mapping"])
    blocked = subprocess.run(
        [SCHEDULE_SCRIPT, "--state", workspace["state"]],
        env=stub_tools["env"](), capture_output=True, text=True,
    )
    assert blocked.returncode == 1
    assert "Queue parent folder is unavailable" in blocked.stdout
    assert not unmounted_queue.parent.exists()

    # Mounted queue with custom mapping loaded via state/paths.json works even when --inbox matches installed inbox.
    custom_mapping = workspace["tmp"] / "custom-config" / "organize.toml"
    custom_mapping.parent.mkdir()
    config.save_configured_paths(workspace["state"], workspace["inbox"], workspace["queue"], custom_mapping)
    ok = subprocess.run(
        [SCHEDULE_SCRIPT, "--state", workspace["state"], "--inbox", workspace["inbox"]],
        env=stub_tools["env"](), capture_output=True, text=True,
    )
    assert ok.returncode == 0, ok.stdout + ok.stderr
    assert (workspace["inbox"] / "Processed" / cap.name).is_file()
    assert len(list(workspace["queue"].iterdir())) == 1
    assert custom_mapping.is_file()
    assert not workspace["mapping"].exists()

    # Corrupted paths.json fails cleanly instead of falling back to defaults.
    (workspace["state"] / "paths.json").write_text("not-json", encoding="utf-8")
    bad = subprocess.run(
        [SCHEDULE_SCRIPT, "--state", workspace["state"]],
        env=stub_tools["env"](), capture_output=True, text=True,
    )
    assert bad.returncode == 1
    assert "Invalid installed path configuration" in bad.stdout


def test_backup_refuses_to_drop_missing_organize_toml_and_rotates_validated_copy(workspace, monkeypatch):
    db_path = workspace["state"] / "archive.sqlite3"
    with sqlite3.connect(db_path) as db:
        db.execute("CREATE TABLE media (post_id TEXT, item INTEGER, filename TEXT NOT NULL, pending INTEGER NOT NULL, PRIMARY KEY (post_id, item))")
    workspace["mapping"].write_text('root = ""\n[subreddits]\n', encoding="utf-8")

    assert backup.backup_state(workspace["state"], workspace["backup"], workspace["mapping"]) is True
    first_manifest = backup.read_manifest(workspace["backup"] / backup.LATEST)
    assert first_manifest is not None

    workspace["mapping"].unlink()
    with pytest.raises(OSError, match="organizer mapping is unavailable"):
        backup.backup_state(workspace["state"], workspace["backup"], workspace["mapping"])

    # If cloud sync corrupts latest mid-snapshot, previous still receives the validated staged copy.
    workspace["mapping"].write_text('root = ""\n[subreddits]\norigami = "Art"\n', encoding="utf-8")
    real_snapshot = backup.snapshot_archive

    def corrupt_latest_during_snapshot(src, dst):
        (workspace["backup"] / backup.LATEST).write_bytes(b"corrupted-by-sync")
        return real_snapshot(src, dst)

    monkeypatch.setattr(backup, "snapshot_archive", corrupt_latest_during_snapshot)
    assert backup.backup_state(workspace["state"], workspace["backup"], workspace["mapping"]) is True
    assert backup.read_manifest(workspace["backup"] / backup.PREVIOUS) == first_manifest
    assert backup.read_manifest(workspace["backup"] / backup.LATEST) is not None


def _osascript_calls(stub_tools):
    return [c for c in stub_tools["calls"]() if c["tool"] == "osascript"]


def test_schedule_notifications_cover_completion_gaps_rate_limits_errors_and_opt_out(workspace, stub_tools):
    cmd = [
        SCHEDULE_SCRIPT,
        "--interval", "0",
        "--inbox", workspace["inbox"],
        "--state", workspace["state"],
        "--queue", workspace["queue"],
        "--mapping", workspace["mapping"],
    ]

    # 1. Capture completion sends one Notification Center alert via argv (not string interpolation).
    cap1 = workspace["inbox"] / "reddit-saved-2026-12-24T12-00-00-000Z.json"
    cap1.write_text(
        make_capture_json([make_post_data("p5", feed_index=0)], captured_at="2026-12-24T12:00:00Z"),
        encoding="utf-8",
    )
    res1 = subprocess.run(cmd, env=stub_tools["env"](), capture_output=True, text=True)
    assert res1.returncode == 0, res1.stdout + res1.stderr
    notices = _osascript_calls(stub_tools)
    assert len(notices) == 1
    assert notices[0]["args"] == ["-", "Reddit Saved Media", "Captures processed", "Processed 1 capture (1 queued)."]
    assert "on run argv" in notices[0]["script"]

    # 2. Idle runs stay silent.
    res_idle = subprocess.run(cmd, env=stub_tools["env"](), capture_output=True, text=True)
    assert res_idle.returncode == 0
    assert len(_osascript_calls(stub_tools)) == 1

    # 3. --no-notify suppresses notifications completely even when a capture runs.
    cap_quiet = workspace["inbox"] / "reddit-saved-2026-12-24T12-30-00-000Z.json"
    cap_quiet.write_text(
        make_capture_json(
            [make_post_data("p4", feed_index=0), make_post_data("p5", feed_index=1)],
            captured_at="2026-12-24T12:30:00Z",
        ),
        encoding="utf-8",
    )
    res_quiet = subprocess.run([*cmd, "--no-notify"], env=stub_tools["env"](), capture_output=True, text=True)
    assert res_quiet.returncode == 0, res_quiet.stdout + res_quiet.stderr
    assert len(_osascript_calls(stub_tools)) == 1

    # 4. Opening a coverage gap alerts prominently; closing it mentions the closed gap.
    cap_gap = workspace["inbox"] / "reddit-saved-2026-12-24T13-00-00-000Z.json"
    cap_gap.write_text(
        make_capture_json(
            [make_post_data("p0", feed_index=0), make_post_data("p2", feed_index=1)],
            captured_at="2026-12-24T13:00:00Z",
        ),
        encoding="utf-8",
    )
    res_gap = subprocess.run(cmd, env=stub_tools["env"](), capture_output=True, text=True)
    assert res_gap.returncode == 0, res_gap.stdout + res_gap.stderr
    notices = _osascript_calls(stub_tools)
    assert len(notices) == 2
    assert notices[-1]["args"][2] == "Coverage gap detected"
    assert "1 coverage gap open" in notices[-1]["args"][3]

    cap_bridge = workspace["inbox"] / "reddit-saved-2026-12-24T14-00-00-000Z.json"
    cap_bridge.write_text(
        make_capture_json(
            [
                make_post_data("p2", feed_index=1),
                make_post_data("p3", feed_index=2),
                make_post_data("p4", feed_index=3),
            ],
            captured_at="2026-12-24T14:00:00Z",
        ),
        encoding="utf-8",
    )
    res_bridge = subprocess.run(cmd, env=stub_tools["env"](), capture_output=True, text=True)
    assert res_bridge.returncode == 0, res_bridge.stdout + res_bridge.stderr
    notices = _osascript_calls(stub_tools)
    assert len(notices) == 3
    assert notices[-1]["args"][2] == "Captures processed"
    assert "Closed 1 coverage gap." in notices[-1]["args"][3]

    # 5. Rate limit notifies once when triggered, then stays silent while cooldown remains active.
    cap_429 = workspace["inbox"] / "reddit-saved-2026-12-24T15-00-00-000Z.json"
    cap_429.write_text(
        make_capture_json(
            [make_post_data("p9", feed_index=0), make_post_data("p0", feed_index=1)],
            captured_at="2026-12-24T15:00:00Z",
        ),
        encoding="utf-8",
    )
    env_429 = stub_tools["env"](STUB_429_URLS="https://i.redd.it/p9.png")
    res_429 = subprocess.run(cmd, env=env_429, capture_output=True, text=True)
    assert res_429.returncode == 75, res_429.stdout + res_429.stderr
    notices = _osascript_calls(stub_tools)
    assert len(notices) == 4
    assert notices[-1]["args"][2] == "Rate limited"
    assert "Paused downloads until" in notices[-1]["args"][3]

    # Next tick during active backoff stays silent.
    res_cooldown = subprocess.run(cmd, env=stub_tools["env"](), capture_output=True, text=True)
    assert res_cooldown.returncode == 75
    assert len(_osascript_calls(stub_tools)) == 4
    (workspace["state"] / "backoff-until").unlink()

    # 6. Notification tool failure is logged but never breaks the scheduler exit code.
    res_osascript_fail = subprocess.run(
        cmd,
        env=stub_tools["env"](STUB_OSASCRIPT_FAIL="1"),
        capture_output=True,
        text=True,
    )
    assert res_osascript_fail.returncode == 0, res_osascript_fail.stdout + res_osascript_fail.stderr
    assert "Could not send macOS notification: osascript: simulated notification failure" in res_osascript_fail.stdout
    assert len(_osascript_calls(stub_tools)) == 5

    # 7. Backup failure notifies with Backup failed.
    workspace["mapping"].unlink()
    res_backup_err = subprocess.run(cmd, env=stub_tools["env"](), capture_output=True, text=True)
    assert res_backup_err.returncode == 1
    notices = _osascript_calls(stub_tools)
    assert len(notices) == 6
    assert notices[-1]["args"][2] == "Backup failed"
    assert "State backup failed" in notices[-1]["args"][3]

    # 8. Unmounted queue parent notifies with Run failed.
    cap_err = workspace["inbox"] / "reddit-saved-2026-12-24T16-00-00-000Z.json"
    cap_err.write_text(make_capture_json([make_post_data("p10", feed_index=0)]), encoding="utf-8")
    unmounted_queue = workspace["tmp"] / "missing-mount" / "Media Queue"
    res_unmounted = subprocess.run(
        [
            SCHEDULE_SCRIPT,
            "--interval", "0",
            "--inbox", workspace["inbox"],
            "--state", workspace["state"],
            "--queue", unmounted_queue,
            "--mapping", workspace["mapping"],
        ],
        env=stub_tools["env"](),
        capture_output=True,
        text=True,
    )
    assert res_unmounted.returncode == 1
    notices = _osascript_calls(stub_tools)
    assert len(notices) == 7
    assert notices[-1]["args"][2] == "Run failed"
    assert "Queue parent folder is unavailable" in notices[-1]["args"][3]


def test_build_notification_unit_cases():
    sched_mod = load_script("reddit-saved-schedule")
    RunOutcome = sched_mod.RunOutcome

    assert sched_mod.build_notification(RunOutcome()) is None
    assert sched_mod.build_notification(RunOutcome(status=75)) is None

    assert sched_mod.build_notification(RunOutcome(processed_captures=2, downloaded=5, deferred_batch=True, status=75)) == (
        "Batch complete",
        "Processed 2 captures (5 queued); remaining work deferred to next run.",
    )
    assert sched_mod.build_notification(RunOutcome(processed_captures=1, downloaded=2, needs_review=True, status=3)) == (
        "Needs review",
        "Processed 1 capture (2 queued); some items need review. Check run.log or reddit-saved-status.",
    )
    assert sched_mod.build_notification(RunOutcome(downloaded=3, retried_downloads=3)) == (
        "Retries completed",
        "Queued 3 retried items.",
    )
    assert sched_mod.build_notification(RunOutcome(downloaded=2)) == (
        "Downloads queued",
        "Queued 2 items.",
    )
    # Earlier capture needing review is preserved when a later capture hits a rate limit.
    rl_sub, rl_msg = sched_mod.build_notification(
        RunOutcome(status=75, processed_captures=1, downloaded=2, needs_review=True, rate_limited=True, backoff_until=10**20)
    )
    assert rl_sub == "Rate limited"
    assert rl_msg == "Paused downloads for 2 hours (Processed 1 capture (2 queued)). Some items need review."
    # Gap opened by an earlier capture and closed by a later capture in the same run does not report an open gap.
    assert sched_mod.build_notification(
        RunOutcome(processed_captures=2, downloaded=4, opened_gaps=1, closed_gaps=1, open_gaps=0)
    ) == (
        "Captures processed",
        "Processed 2 captures (4 queued). Closed 1 coverage gap.",
    )
    # Overflowing backoff_until timestamp falls back cleanly to generic 2-hour wording.
    subtitle, message = sched_mod.build_notification(
        RunOutcome(status=75, rate_limited=True, backoff_until=10**20)
    )
    assert subtitle == "Rate limited"
    assert message == "Paused downloads for 2 hours."

    # Whitespace/newlines are flattened and long messages are truncated with an ellipsis.
    cleaned = sched_mod._clean_notification_text('Line 1\n"quoted"\t' + ("x" * 300), max_len=30)
    assert "\n" not in cleaned
    assert len(cleaned) <= 30
    assert cleaned.endswith("…")


def test_schedule_notifications_partial_retryable_failure_and_process_oserror(workspace, stub_tools, monkeypatch):
    # Partial progress followed by a retryable failure before exhausting batch budget alerts as Batch complete, not Retries completed.
    cap = workspace["inbox"] / "reddit-saved-2026-12-24T17-00-00-000Z.json"
    cap.write_text(
        make_capture_json([
            make_post_data("good1", feed_index=0),
            make_post_data("flaky1", feed_index=1),
        ]),
        encoding="utf-8",
    )
    res = subprocess.run(
        [
            SCHEDULE_SCRIPT,
            "--interval", "0",
            "--inbox", workspace["inbox"],
            "--state", workspace["state"],
            "--queue", workspace["queue"],
            "--mapping", workspace["mapping"],
        ],
        env=stub_tools["env"](STUB_FAIL_URLS="https://i.redd.it/flaky1.png"),
        capture_output=True,
        text=True,
    )
    assert res.returncode == 75, res.stdout + res.stderr
    notices = _osascript_calls(stub_tools)
    assert len(notices) == 1
    assert notices[0]["args"][2:] == ["Batch complete", "Queued 1 item; remaining work deferred to next run."]

    # Unhandled OSError from process() logs and still sends a Run failed notification.
    sched_mod = load_script("reddit-saved-schedule")
    sent = []

    def boom(*_args, **_kwargs):
        raise PermissionError("downloader not executable")

    monkeypatch.setattr(sched_mod, "process", boom)
    monkeypatch.setattr(sched_mod, "send_notification", lambda subtitle, message, **kw: sent.append((subtitle, message)) or True)
    monkeypatch.setattr(
        sched_mod.sys,
        "argv",
        [
            "reddit-saved-schedule",
            "--inbox", str(workspace["inbox"]),
            "--state", str(workspace["state"]),
            "--queue", str(workspace["queue"]),
            "--mapping", str(workspace["mapping"]),
        ],
    )
    assert sched_mod.main() == 1
    assert len(sent) == 1
    assert sent[0][0] == "Run failed"
    assert "downloader not executable" in sent[0][1]
