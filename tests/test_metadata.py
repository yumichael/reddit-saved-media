"""Tests for reddit_saved_metadata inspection, filenames, and rename recovery."""

from datetime import datetime, timezone
import json
import sqlite3

import reddit_saved_metadata as metadata
from tests.helpers import PNG_1X1


def test_inspect_image_and_video(tmp_path, stub_tools):
    img = tmp_path / "sample.png"
    img.write_bytes(PNG_1X1)
    image_info = metadata.inspect_file(img, "image", str(stub_tools["bin_dir"] / "ffmpeg"))
    assert image_info["media_type"] == "image"
    assert image_info["width"] == 1
    assert image_info["height"] == 1
    assert image_info["byte_count"] == len(PNG_1X1)

    vid = tmp_path / "clip.mp4"
    vid.write_bytes(b"FAKE_MP4_DATA:bv*+ba/b")
    video_info = metadata.inspect_file(vid, "video", str(stub_tools["bin_dir"] / "ffmpeg"))
    assert video_info["media_type"] == "video"
    assert video_info["width"] == 1280
    assert video_info["height"] == 720
    assert video_info["has_audio"] is True
    assert video_info["duration_ms"] == 5500


def test_filename_for_format_and_truncation():
    details = {
        "post_id": "abc123",
        "item": 3,
        "gallery_size": 5,
        "subreddit": "origami",
        "author": "alice",
        "title": 'Folded: <vespa>? / "test" ' + "x" * 300,
        "posted_at": "2026-11-17T12:00:00+00:00",
        "downloaded_at": "2026-12-24T13:00:00+00:00",
        "media_type": "image",
        "width": 2424,
        "height": 2424,
    }
    name = metadata.filename_for(details, ".jpg")
    assert len(name.encode("utf-8")) <= 255
    fields = name.split(" ", 7)
    assert fields[:7] == [
        "r_origami",
        "u_alice",
        "posted-2026-11-17",
        "id-abc123",
        "item-03of05",
        "downloaded-2026-12-24",
        "image-2424x2424",
    ]
    assert fields[7].startswith("Folded vespa test ")
    assert name.endswith(".jpg")


def test_filename_for_unknown_and_deleted_authors_and_video():
    base = {
        "post_id": "vid1",
        "item": 0,
        "gallery_size": None,
        "subreddit": "generative",
        "author": None,
        "title": "...",
        "posted_at": None,
        "downloaded_at": "2026-12-24T13:00:00+00:00",
        "media_type": "video",
        "width": 1280,
        "height": 720,
        "duration_ms": 5500,
        "has_audio": False,
    }
    name = metadata.filename_for(base, ".mp4")
    fields = name.split(" ", 7)
    assert fields[1] == "u_[unknown]"
    assert fields[2] == "posted-unknown"
    assert fields[4] == "single"
    assert fields[6] == "video-1280x720-5500ms-audio0"
    assert fields[7] == "Untitled.mp4"

    deleted = metadata.filename_for(base | {"author": "[deleted]"}, ".mp4")
    assert deleted.split(" ", 7)[1] == "u_[deleted]"


def test_rename_queued_and_export_index(tmp_path, stub_tools):
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE media (post_id TEXT, item INTEGER, filename TEXT NOT NULL, pending INTEGER NOT NULL, PRIMARY KEY (post_id, item))")
    metadata.create_tables(db)

    queue = tmp_path / "queue"
    state = tmp_path / "state"
    queue.mkdir()
    state.mkdir()

    old_name = "r_origami u_[unknown] posted-unknown id-p1 single downloaded-2026-12-24 image-1x1 Bird.png"
    (queue / old_name).write_bytes(PNG_1X1)
    initial_details = {
        "post_id": "p1",
        "item": 0,
        "gallery_size": None,
        "subreddit": "origami",
        "author": None,
        "title": "Bird",
        "permalink": "https://www.reddit.com/comments/p1/",
        "posted_at": None,
        "captured_at": "2026-12-24T12:00:00+00:00",
        "downloaded_at": datetime(2026, 12, 24, tzinfo=timezone.utc).isoformat(),
        "source_urls": ["https://i.redd.it/p1.png"],
        "post_type": "image",
        "media_type": "image",
        "width": 1,
        "height": 1,
        "byte_count": len(PNG_1X1),
    }
    with db:
        db.execute("INSERT INTO media VALUES ('p1', 0, ?, 0)", (old_name,))
        metadata.write_metadata(db, initial_details)

    ready = [(
        {"post_id": "p1", "subreddit": "origami", "title": "Bird", "author": "alice", "posted_at": "2026-11-17T00:00:00+00:00",
         "captured_at": "2026-12-24T12:00:00+00:00", "permalink": "https://www.reddit.com/comments/p1/", "kind": "image", "gallery_size": 0},
        0,
        ["https://i.redd.it/p1.png"],
    )]
    count = metadata.rename_queued(db, queue, ready, str(stub_tools["bin_dir"] / "ffmpeg"))
    assert count == 1
    expected_name = "r_origami u_alice posted-2026-11-17 id-p1 single downloaded-2026-12-24 image-1x1 Bird.png"
    assert not (queue / old_name).exists()
    assert (queue / expected_name).is_file()

    metadata.export_index(db, state)
    records = [json.loads(line) for line in (state / "media-metadata.jsonl").read_text(encoding="utf-8").splitlines()]
    assert len(records) == 1
    assert records[0]["filename"] == expected_name
    assert records[0]["author"] == "alice"
    db.close()


def test_publish_pending_reconciles_identical_file_and_rejects_different_file(tmp_path):
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE media (post_id TEXT, item INTEGER, filename TEXT NOT NULL, pending INTEGER NOT NULL, PRIMARY KEY (post_id, item))")
    staging = tmp_path / "staging"
    queue = tmp_path / "queue"
    staging.mkdir()
    queue.mkdir()

    # Identical files left behind by an interrupted EXDEV move reconcile cleanly.
    same = "same.png"
    (staging / same).write_bytes(PNG_1X1)
    (queue / same).write_bytes(PNG_1X1)
    with db:
        db.execute("INSERT INTO media VALUES ('p1', 0, ?, 1)", (same,))
    assert metadata.publish_pending(db, staging, queue) == 1
    assert not (staging / same).exists()
    assert (queue / same).read_bytes() == PNG_1X1
    assert db.execute("SELECT pending FROM media WHERE post_id = 'p1'").fetchone() == (0,)

    # Different existing file in queue still raises PublishError and keeps pending = 1.
    conflict = "conflict.png"
    (staging / conflict).write_bytes(PNG_1X1)
    (queue / conflict).write_bytes(b"different-content")
    with db:
        db.execute("INSERT INTO media VALUES ('p2', 0, ?, 1)", (conflict,))
    import pytest
    with pytest.raises(metadata.PublishError, match="already exists"):
        metadata.publish_pending(db, staging, queue)
    assert (staging / conflict).is_file()
    assert db.execute("SELECT pending FROM media WHERE post_id = 'p2'").fetchone() == (1,)
    db.close()
