"""Tests for reddit-saved-download planning, archiving, retries, and backoff."""

import json
import sqlite3
import subprocess
import time

import pytest

from tests.helpers import REPO_ROOT, load_script, make_capture_html, make_post_html


DOWNLOAD_SCRIPT = REPO_ROOT / "reddit-saved-download"
dl_mod = load_script("reddit-saved-download")


def _post(post_id, *, kind="image", content_url="", sources=None, gallery_size=0, no_media=False):
    return {
        "post_id": post_id,
        "subreddit": "origami",
        "title": f"Title {post_id}",
        "feed_index": 1,
        "kind": kind,
        "content_url": content_url,
        "gallery_size": gallery_size,
        "author": "alice",
        "posted_at": "2026-11-17T00:00:00+00:00",
        "captured_at": "2026-12-24T12:00:00+00:00",
        "permalink": f"https://www.reddit.com/comments/{post_id}/",
        "sources": sources or [],
        "no_media": no_media,
    }


def test_media_for_supported_kinds():
    img = _post("p1", kind="image", content_url="https://i.redd.it/p1.png")
    assert dl_mod.media_for(img) == [(0, ["https://i.redd.it/p1.png"])]

    vid = _post("v1", kind="video", content_url="https://v.redd.it/v1")
    assert dl_mod.media_for(vid) == [
        (0, ["https://v.redd.it/v1/DASHPlaylist.mpd", "https://v.redd.it/v1/HLSPlaylist.m3u8"])
    ]

    gal = _post(
        "g1",
        kind="gallery",
        gallery_size=2,
        sources=[
            {"kind": "image", "index": 2, "url": "https://i.redd.it/2.jpg"},
            {"kind": "image", "index": 1, "url": "https://i.redd.it/1.jpg"},
        ],
    )
    assert dl_mod.media_for(gal) == [(1, ["https://i.redd.it/1.jpg"]), (2, ["https://i.redd.it/2.jpg"])]

    empty = _post("t1", kind="multi_media", no_media=True)
    assert dl_mod.media_for(empty) == []

    incomplete_gal = _post("g2", kind="gallery", gallery_size=2, sources=[{"kind": "image", "index": 1, "url": "https://i.redd.it/1.jpg"}])
    with pytest.raises(ValueError, match="gallery or mixed-media"):
        dl_mod.media_for(incomplete_gal)


def test_resolve_crosspost_from_capture():
    orig = _post("orig1", kind="image", content_url="https://i.redd.it/orig1.jpg")
    xp = _post("xp1", kind="crosspost", content_url="https://www.reddit.com/r/origami/comments/orig1/slug/")
    resolved = dl_mod.resolve_crosspost(xp, {"orig1": orig, "xp1": xp})
    assert resolved["content_url"] == "https://i.redd.it/orig1.jpg"
    assert dl_mod.media_for(resolved) == [(0, ["https://i.redd.it/orig1.jpg"])]


def test_end_to_end_download_deduplication_and_mapping_sync(workspace, stub_tools):
    capture = workspace["inbox"] / "reddit-saved-2026-12-24T12-00-00-000Z.html"
    capture.write_text(
        make_capture_html([
            make_post_html("p2", feed_index=1, subreddit="generative", post_type="video"),
            make_post_html("p1", feed_index=2, subreddit="origami", post_type="image"),
        ]),
        encoding="utf-8",
    )

    cmd = [
        DOWNLOAD_SCRIPT, "--all", "--interval", "0",
        "--state", workspace["state"],
        "--queue", workspace["queue"],
        "--mapping", workspace["mapping"],
        capture,
    ]
    res1 = subprocess.run(cmd, env=stub_tools["env"](), capture_output=True, text=True)
    assert res1.returncode == 0, res1.stderr + res1.stdout

    queued = sorted(p.name for p in workspace["queue"].iterdir())
    assert len(queued) == 2
    assert any("id-p1" in name and "image-1x1" in name for name in queued)
    assert any("id-p2" in name and "video-1280x720-5500ms-audio1" in name for name in queued)
    assert workspace["mapping"].is_file()
    mapping_text = workspace["mapping"].read_text(encoding="utf-8")
    assert 'generative = ""' in mapping_text
    assert 'origami = ""' in mapping_text

    # Second run skips already-archived items even if files were moved out of Media Queue.
    for path in workspace["queue"].iterdir():
        path.unlink()
    calls_before = len(stub_tools["calls"]())
    res2 = subprocess.run(cmd, env=stub_tools["env"](), capture_output=True, text=True)
    assert res2.returncode == 0
    assert list(workspace["queue"].iterdir()) == []
    assert len(stub_tools["calls"]()) == calls_before


def test_batch_size_returns_pending_and_resumes(workspace, stub_tools):
    capture = workspace["inbox"] / "reddit-saved-2026-12-24T12-00-00-000Z.html"
    capture.write_text(
        make_capture_html([
            make_post_html("p2", feed_index=1),
            make_post_html("p1", feed_index=2),
        ]),
        encoding="utf-8",
    )
    cmd = [
        DOWNLOAD_SCRIPT, "--all", "--interval", "0", "--batch-size", "1",
        "--state", workspace["state"], "--queue", workspace["queue"], "--mapping", workspace["mapping"],
        capture,
    ]
    res1 = subprocess.run(cmd, env=stub_tools["env"](), capture_output=True, text=True)
    assert res1.returncode == 75
    assert len(list(workspace["queue"].iterdir())) == 1
    # Downloads oldest-saved first (p1 before p2).
    assert "id-p1" in next(workspace["queue"].iterdir()).name

    res2 = subprocess.run(cmd, env=stub_tools["env"](), capture_output=True, text=True)
    assert res2.returncode == 0
    assert len(list(workspace["queue"].iterdir())) == 2


def test_rate_limit_sets_backoff_and_defers(workspace, stub_tools):
    capture = workspace["inbox"] / "reddit-saved-2026-12-24T12-00-00-000Z.html"
    capture.write_text(make_capture_html([make_post_html("p1", feed_index=1)]), encoding="utf-8")
    cmd = [
        DOWNLOAD_SCRIPT, "--all", "--interval", "0",
        "--state", workspace["state"], "--queue", workspace["queue"], "--mapping", workspace["mapping"],
        capture,
    ]
    res = subprocess.run(
        cmd,
        env=stub_tools["env"](STUB_429_URLS="https://i.redd.it/p1.png"),
        capture_output=True, text=True,
    )
    assert res.returncode == 75
    backoff = workspace["state"] / "backoff-until"
    assert backoff.is_file()
    assert int(backoff.read_text(encoding="utf-8")) > int(time.time())

    # Subsequent run during cooldown exits 75 without invoking download tools.
    calls_before = len(stub_tools["calls"]())
    res2 = subprocess.run(cmd, env=stub_tools["env"](), capture_output=True, text=True)
    assert res2.returncode == 75
    assert len(stub_tools["calls"]()) == calls_before


def test_failures_retry_three_times_then_needs_review(workspace, stub_tools):
    capture = workspace["inbox"] / "reddit-saved-2026-12-24T12-00-00-000Z.html"
    capture.write_text(make_capture_html([make_post_html("bad1", feed_index=1)]), encoding="utf-8")
    cmd = [
        DOWNLOAD_SCRIPT, "--all", "--interval", "0",
        "--state", workspace["state"], "--queue", workspace["queue"], "--mapping", workspace["mapping"],
        capture,
    ]
    env = stub_tools["env"](STUB_FAIL_URLS="https://i.redd.it/bad1.png")
    assert subprocess.run(cmd, env=env, capture_output=True).returncode == 75
    assert subprocess.run(cmd, env=env, capture_output=True).returncode == 75
    assert subprocess.run(cmd, env=env, capture_output=True).returncode == 3

    with sqlite3.connect(workspace["state"] / "archive.sqlite3") as db:
        attempts = db.execute("SELECT attempts FROM failures WHERE post_id = 'bad1'").fetchone()[0]
    assert attempts == 3


def test_unresolved_post_retried_and_cleared_when_later_capture_resolves(workspace, stub_tools):
    cap1 = workspace["inbox"] / "reddit-saved-2026-12-24T12-00-00-000Z.html"
    cap1.write_text(
        make_capture_html([make_post_html("g1", feed_index=1, post_type="gallery", gallery_size=2, sources=[])]),
        encoding="utf-8",
    )
    cmd_base = [
        DOWNLOAD_SCRIPT, "--interval", "0",
        "--state", workspace["state"], "--queue", workspace["queue"], "--mapping", workspace["mapping"],
    ]
    res1 = subprocess.run([*cmd_base, "--all", cap1], env=stub_tools["env"](), capture_output=True, text=True)
    assert res1.returncode == 3
    with sqlite3.connect(workspace["state"] / "archive.sqlite3") as db:
        assert db.execute("SELECT post_id FROM unresolved_posts").fetchall() == [("g1",)]

    cap2 = workspace["inbox"] / "reddit-saved-2026-12-24T13-00-00-000Z.html"
    cap2.write_text(
        make_capture_html([
            make_post_html("p2", feed_index=1),
            make_post_html(
                "g1",
                feed_index=2,
                post_type="gallery",
                gallery_size=2,
                sources=[
                    {"kind": "image", "index": 1, "url": "https://i.redd.it/g1a.png"},
                    {"kind": "image", "index": 2, "url": "https://i.redd.it/g1b.png"},
                ],
            ),
        ]),
        encoding="utf-8",
    )
    res2 = subprocess.run([*cmd_base, "--cutoff", "g1", cap2], env=stub_tools["env"](), capture_output=True, text=True)
    assert res2.returncode == 0
    with sqlite3.connect(workspace["state"] / "archive.sqlite3") as db:
        assert db.execute("SELECT post_id FROM unresolved_posts").fetchall() == []
        assert db.execute("SELECT COUNT(*) FROM media WHERE post_id = 'g1'").fetchone()[0] == 2
