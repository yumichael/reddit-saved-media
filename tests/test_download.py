"""Tests for reddit-saved-download planning, archiving, retries, and backoff."""

from contextlib import closing
import fcntl
import hashlib
import json
import sqlite3
import subprocess
import time

import pytest

import reddit_saved_config as config
from tests.helpers import REPO_ROOT, load_script, make_capture_json, make_post_data


DOWNLOAD_SCRIPT = REPO_ROOT / "reddit-saved-download"
dl_mod = load_script("reddit-saved-download")


def _post(
    post_id,
    *,
    kind="image",
    content_url="",
    sources=None,
    gallery_size=0,
    no_media=False,
    resolved_kind="",
):
    return {
        "post_id": post_id,
        "subreddit": "origami",
        "title": f"Title {post_id}",
        "feed_index": 0,
        "kind": kind,
        "content_url": content_url,
        "gallery_size": gallery_size,
        "author": "alice",
        "posted_at": "2026-11-17T00:00:00+00:00",
        "captured_at": "2026-12-24T12:00:00+00:00",
        "permalink": f"https://www.reddit.com/comments/{post_id}/",
        "sources": sources or [],
        "no_media": no_media,
        "resolved_kind": resolved_kind,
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
    for removed_kind in ("gallery", "video", "gif"):
        assert dl_mod.media_for(_post(f"rem_{removed_kind}", kind=removed_kind, no_media=True)) == []

    # Crosspost resolved to an external non-media link returns empty only when no media was captured.
    xp_link = _post("xl1", kind="crosspost", resolved_kind="link", content_url="https://example.com/article")
    assert dl_mod.media_for(xp_link) == []
    xp_link_with_media = _post(
        "xl2",
        kind="crosspost",
        resolved_kind="link",
        content_url="https://example.com/article",
        gallery_size=2,
        sources=[{"kind": "image", "index": 1, "url": "https://i.redd.it/1.jpg"}],
    )
    with pytest.raises(ValueError, match="gallery or mixed-media"):
        dl_mod.media_for(xp_link_with_media)

    incomplete_gal = _post("g2", kind="gallery", gallery_size=2, sources=[{"kind": "image", "index": 1, "url": "https://i.redd.it/1.jpg"}])
    with pytest.raises(ValueError, match="gallery or mixed-media"):
        dl_mod.media_for(incomplete_gal)


def test_resolve_crosspost_from_capture():
    orig = _post("orig1", kind="image", content_url="https://i.redd.it/orig1.jpg")
    xp = _post("xp1", kind="crosspost", content_url="https://www.reddit.com/r/origami/comments/orig1/slug/")
    resolved = dl_mod.resolve_crosspost(xp, {"orig1": orig, "xp1": xp})
    assert resolved["content_url"] == "https://i.redd.it/orig1.jpg"
    assert dl_mod.media_for(resolved) == [(0, ["https://i.redd.it/orig1.jpg"])]

    # Crosspost pointing to an external-link original in the same capture resolves to link and clears cleanly.
    orig_link = _post("orig2", kind="link", content_url="https://example.com/story")
    xp_link = _post("xp2", kind="crosspost", content_url="https://www.reddit.com/r/origami/comments/orig2/story/")
    ready, unresolved, resolved_map = dl_mod.plan_items([xp_link, orig_link])
    assert ready == []
    assert unresolved == {}
    assert resolved_map["xp2"]["resolved_kind"] == "link"
    assert resolved_map["xp2"]["content_url"] == "https://example.com/story"

    # Positive media evidence on a crosspost is never overwritten by empty/external-link originals or caches.
    orig_empty = _post("orig3", kind="text", no_media=True)
    xp_partial_link = _post(
        "xp3",
        kind="crosspost",
        content_url="https://www.reddit.com/r/origami/comments/orig2/story/",
        gallery_size=2,
        sources=[{"kind": "image", "index": 1, "url": "https://i.redd.it/1.jpg"}],
    )
    xp_partial_empty = _post(
        "xp4",
        kind="crosspost",
        content_url="https://www.reddit.com/r/origami/comments/orig3/empty/",
        gallery_size=2,
        sources=[{"kind": "image", "index": 1, "url": "https://i.redd.it/1.jpg"}],
    )
    cached_link = {
        "xp3": _post("xp3", kind="crosspost", resolved_kind="link", content_url="https://example.com/story"),
    }
    _, unresolved2, resolved2 = dl_mod.plan_items([xp_partial_link, xp_partial_empty, orig_link, orig_empty], cached_link)
    assert set(unresolved2) == {"xp3", "xp4"}
    assert "xp3" not in resolved2 and "xp4" not in resolved2


def test_end_to_end_download_deduplication_and_mapping_sync(workspace, stub_tools):
    capture = workspace["inbox"] / "reddit-saved-2026-12-24T12-00-00-000Z.json"
    capture.write_text(
        make_capture_json([
            make_post_data("p2", feed_index=0, subreddit="generative", kind="video"),
            make_post_data("p1", feed_index=1, subreddit="origami", kind="image"),
        ]),
        encoding="utf-8",
    )

    cmd = [
        DOWNLOAD_SCRIPT, "--interval", "0",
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
    capture = workspace["inbox"] / "reddit-saved-2026-12-24T12-00-00-000Z.json"
    capture.write_text(
        make_capture_json([
            make_post_data("p2", feed_index=0),
            make_post_data("p1", feed_index=1),
        ]),
        encoding="utf-8",
    )
    cmd = [
        DOWNLOAD_SCRIPT, "--interval", "0", "--batch-size", "1",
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
    capture = workspace["inbox"] / "reddit-saved-2026-12-24T12-00-00-000Z.json"
    capture.write_text(make_capture_json([make_post_data("p1", feed_index=0)]), encoding="utf-8")
    cmd = [
        DOWNLOAD_SCRIPT, "--interval", "0",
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
    capture = workspace["inbox"] / "reddit-saved-2026-12-24T12-00-00-000Z.json"
    capture.write_text(make_capture_json([make_post_data("bad1", feed_index=0)]), encoding="utf-8")
    cmd = [
        DOWNLOAD_SCRIPT, "--interval", "0",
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
    cap1 = workspace["inbox"] / "reddit-saved-2026-12-24T12-00-00-000Z.json"
    cap1.write_text(
        make_capture_json([make_post_data("g1", feed_index=0, kind="gallery", gallery_size=2, sources=[])]),
        encoding="utf-8",
    )
    cmd_base = [
        DOWNLOAD_SCRIPT, "--interval", "0",
        "--state", workspace["state"], "--queue", workspace["queue"], "--mapping", workspace["mapping"],
    ]
    res1 = subprocess.run([*cmd_base, cap1], env=stub_tools["env"](), capture_output=True, text=True)
    assert res1.returncode == 3
    with sqlite3.connect(workspace["state"] / "archive.sqlite3") as db:
        assert db.execute("SELECT post_id FROM unresolved_posts").fetchall() == [("g1",)]

    cap2 = workspace["inbox"] / "reddit-saved-2026-12-24T13-00-00-000Z.json"
    cap2.write_text(
        make_capture_json([
            make_post_data("p2", feed_index=0),
            make_post_data(
                "g1",
                feed_index=1,
                kind="gallery",
                gallery_size=2,
                sources=[
                    {"kind": "image", "index": 1, "url": "https://i.redd.it/g1a.png"},
                    {"kind": "image", "index": 2, "url": "https://i.redd.it/g1b.png"},
                ],
            ),
        ]),
        encoding="utf-8",
    )
    res2 = subprocess.run([*cmd_base, cap2], env=stub_tools["env"](), capture_output=True, text=True)
    assert res2.returncode == 0
    with sqlite3.connect(workspace["state"] / "archive.sqlite3") as db:
        assert db.execute("SELECT post_id FROM unresolved_posts").fetchall() == []
        assert db.execute("SELECT COUNT(*) FROM media WHERE post_id = 'g1'").fetchone()[0] == 2

    # Unresolved crosspost later resolved to an external non-media link is cached and cleared from unresolved_posts.
    cap3 = workspace["inbox"] / "reddit-saved-2026-12-24T14-00-00-000Z.json"
    cap3.write_text(
        make_capture_json([make_post_data("xp1", feed_index=0, kind="crosspost", content_url="https://www.reddit.com/r/origami/comments/orig9/x/")]),
        encoding="utf-8",
    )
    assert subprocess.run([*cmd_base, cap3], env=stub_tools["env"](), capture_output=True).returncode == 3
    with sqlite3.connect(workspace["state"] / "archive.sqlite3") as db:
        assert db.execute("SELECT post_id FROM unresolved_posts").fetchall() == [("xp1",)]

    cap4 = workspace["inbox"] / "reddit-saved-2026-12-24T15-00-00-000Z.json"
    cap4.write_text(
        make_capture_json([
            make_post_data(
                "xp1",
                feed_index=0,
                kind="crosspost",
                resolved_kind="link",
                content_url="https://example.com/article",
            )
        ]),
        encoding="utf-8",
    )
    res4 = subprocess.run([*cmd_base, cap4], env=stub_tools["env"](), capture_output=True, text=True)
    assert res4.returncode == 0, res4.stdout + res4.stderr
    assert "1 external link post(s) skipped" in res4.stdout
    with sqlite3.connect(workspace["state"] / "archive.sqlite3") as db:
        assert db.execute("SELECT post_id FROM unresolved_posts").fetchall() == []
        assert db.execute("SELECT post_id FROM resolved_sources WHERE post_id = 'xp1'").fetchone() == ("xp1",)


def test_crosspost_and_multimedia_videos_preserve_audio_and_gif_uses_video_only(workspace, stub_tools):
    capture = workspace["inbox"] / "reddit-saved-2026-12-24T12-00-00-000Z.json"
    capture.write_text(
        make_capture_json([
            make_post_data("mm1", feed_index=0, kind="multi_media", content_url="https://v.redd.it/mm1"),
            make_post_data("gif1", feed_index=1, kind="gif", content_url="https://v.redd.it/gif1"),
            make_post_data("xp1", feed_index=2, kind="crosspost", content_url="https://v.redd.it/xp1", resolved_kind="video"),
            make_post_data("pic1", feed_index=3, kind="video", content_url="https://v.redd.it/pic1"),
        ]),
        encoding="utf-8",
    )
    (workspace["state"] / "picture-only-posts.txt").write_text(
        "# Use URL form and comment to verify picture-only normalization\n"
        "https://www.reddit.com/r/origami/comments/PIC1/silent_video/ # inline comment\n"
        "https://example.com/bad-entry\n",
        encoding="utf-8",
    )

    res = subprocess.run(
        [
            DOWNLOAD_SCRIPT, "--interval", "0",
            "--state", workspace["state"], "--queue", workspace["queue"], "--mapping", workspace["mapping"],
            capture,
        ],
        env=stub_tools["env"](), capture_output=True, text=True,
    )
    assert res.returncode == 0, res.stdout + res.stderr
    assert "Ignoring 1 unrecognized entry(s) in picture-only-posts.txt" in res.stdout

    queued = {p.name.split(" ", 7)[3]: p.name for p in workspace["queue"].iterdir()}
    assert "audio1" in queued["id-xp1"]
    assert "audio1" in queued["id-mm1"]
    assert "audio0" in queued["id-gif1"]
    assert "audio0" in queued["id-pic1"]

    # Verify yt-dlp uses --fragment-retries 2 and skips redundant HLS probe once DASH succeeds.
    yt_calls = [c["args"] for c in stub_tools["calls"]() if c["tool"] == "yt-dlp"]
    probe_urls = [args[-1] for args in yt_calls if "-J" in args]
    assert len(probe_urls) == 4
    assert all(url.endswith("/DASHPlaylist.mpd") for url in probe_urls)
    assert all("--fragment-retries" in args and args[args.index("--fragment-retries") + 1] == "2" for args in yt_calls)


def test_publish_error_aborts_batch_without_cascading_failures(workspace, stub_tools):
    capture = workspace["inbox"] / "reddit-saved-2026-12-24T12-00-00-000Z.json"
    capture.write_text(
        make_capture_json([
            make_post_data("p2", feed_index=0, title="Second"),
            make_post_data("p1", feed_index=1, title="First"),
        ]),
        encoding="utf-8",
    )
    # Pre-create the exact destination filename for p1 so publish_pending hits FileExistsError.
    from datetime import datetime, timezone
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    collision = workspace["queue"] / f"r_origami u_alice posted-2026-11-17 id-p1 single downloaded-{today} image-1x1 First.png"
    collision.write_bytes(b"preexisting")

    res = subprocess.run(
        [
            DOWNLOAD_SCRIPT, "--interval", "0",
            "--state", workspace["state"], "--queue", workspace["queue"], "--mapping", workspace["mapping"],
            capture,
        ],
        env=stub_tools["env"](), capture_output=True, text=True,
    )
    assert res.returncode == 1
    assert "Aborting batch after queue publish error" in res.stdout

    # Only p1 was attempted; p2 was never downloaded and neither item was blamed in failures.
    gdl_calls = [c["args"][-1] for c in stub_tools["calls"]() if c["tool"] == "gallery-dl"]
    assert gdl_calls == ["https://i.redd.it/p1.png"]
    with sqlite3.connect(workspace["state"] / "archive.sqlite3") as db:
        assert db.execute("SELECT * FROM failures").fetchall() == []
        assert db.execute("SELECT post_id, pending FROM media").fetchall() == [("p1", 1)]


def test_corrupted_backoff_file_is_ignored_and_cleaned(workspace, stub_tools):
    (workspace["state"] / "backoff-until").write_text("not-a-number\n", encoding="utf-8")
    capture = workspace["inbox"] / "reddit-saved-2026-12-24T12-00-00-000Z.json"
    capture.write_text(make_capture_json([make_post_data("p1", feed_index=0)]), encoding="utf-8")

    res = subprocess.run(
        [
            DOWNLOAD_SCRIPT, "--interval", "0",
            "--state", workspace["state"], "--queue", workspace["queue"], "--mapping", workspace["mapping"],
            capture,
        ],
        env=stub_tools["env"](), capture_output=True, text=True,
    )
    assert res.returncode == 0, res.stdout + res.stderr
    assert not (workspace["state"] / "backoff-until").exists()
    assert len(list(workspace["queue"].iterdir())) == 1


def test_incomplete_capture_does_not_shadow_known_source_for_crosspost():
    known = {
        "orig1": _post("orig1", kind="video", content_url="https://v.redd.it/orig1"),
    }
    incomplete_orig = _post("orig1", kind="video", content_url="")
    xp = _post("xp1", kind="crosspost", content_url="https://www.reddit.com/r/origami/comments/orig1/slug/")
    ready, unresolved, _ = dl_mod.plan_items([xp, incomplete_orig], known)
    assert unresolved == {}
    by_post = {post["post_id"]: post for post, _, _ in ready}
    assert by_post["xp1"]["content_url"] == "https://v.redd.it/orig1"
    assert by_post["xp1"]["resolved_kind"] == "video"


def test_invalid_organize_toml_returns_needs_review_not_fatal(workspace, stub_tools):
    workspace["mapping"].write_text('root = "unclosed\n[subreddits]\n', encoding="utf-8")
    capture = workspace["inbox"] / "reddit-saved-2026-12-24T12-00-00-000Z.json"
    capture.write_text(make_capture_json([make_post_data("p1", feed_index=0)]), encoding="utf-8")

    res = subprocess.run(
        [
            DOWNLOAD_SCRIPT, "--interval", "0",
            "--state", workspace["state"], "--queue", workspace["queue"], "--mapping", workspace["mapping"],
            capture,
        ],
        env=stub_tools["env"](), capture_output=True, text=True,
    )
    assert res.returncode == 3
    assert "Could not update organizer subreddit mapping" in res.stdout
    assert len(list(workspace["queue"].iterdir())) == 1


def test_video_probes_hls_when_dash_lacks_audio_and_uses_video_fallback(workspace, stub_tools):
    capture = workspace["inbox"] / "reddit-saved-2026-12-24T12-00-00-000Z.json"
    capture.write_text(
        make_capture_json([
            make_post_data("gif1", feed_index=0, kind="gif", content_url="https://v.redd.it/gif1"),
            make_post_data("vid1", feed_index=1, kind="video", content_url="https://v.redd.it/vid1"),
        ]),
        encoding="utf-8",
    )
    res = subprocess.run(
        [
            DOWNLOAD_SCRIPT, "--interval", "0",
            "--state", workspace["state"], "--queue", workspace["queue"], "--mapping", workspace["mapping"],
            capture,
        ],
        env=stub_tools["env"](STUB_DASH_VIDEO_ONLY="1"),
        capture_output=True, text=True,
    )
    assert res.returncode == 0, res.stdout + res.stderr

    yt_calls = [c["args"] for c in stub_tools["calls"]() if c["tool"] == "yt-dlp"]
    probe_urls = [args[-1] for args in yt_calls if "-J" in args]
    # vid1 probes both DASH and HLS because DASH lacked audio; gif1 stops after DASH.
    assert "https://v.redd.it/vid1/DASHPlaylist.mpd" in probe_urls
    assert "https://v.redd.it/vid1/HLSPlaylist.m3u8" in probe_urls
    assert "https://v.redd.it/gif1/DASHPlaylist.mpd" in probe_urls
    assert "https://v.redd.it/gif1/HLSPlaylist.m3u8" not in probe_urls

    dl_selectors = [args[args.index("-f") + 1] for args in yt_calls if "--load-info-json" in args]
    assert "bv*+ba/b/bv*" in dl_selectors
    assert "bv[acodec=none]/bv*" in dl_selectors


def test_rename_queued_returns_needs_review_on_invalid_mapping(workspace, stub_tools):
    capture = workspace["inbox"] / "reddit-saved-2026-12-24T12-00-00-000Z.json"
    capture.write_text(make_capture_json([make_post_data("p1", feed_index=0, author="")]), encoding="utf-8")
    cmd_base = [
        DOWNLOAD_SCRIPT, "--interval", "0",
        "--state", workspace["state"], "--queue", workspace["queue"], "--mapping", workspace["mapping"],
    ]
    assert subprocess.run([*cmd_base, capture], env=stub_tools["env"](), capture_output=True).returncode == 0

    # Corrupt organize.toml and run --rename-queued with updated author metadata.
    workspace["mapping"].write_text('root = "broken\n', encoding="utf-8")
    updated = workspace["inbox"] / "reddit-saved-2026-12-24T13-00-00-000Z.json"
    updated.write_text(make_capture_json([make_post_data("p1", feed_index=0, author="alice")]), encoding="utf-8")
    res = subprocess.run([*cmd_base, "--rename-queued", updated], env=stub_tools["env"](), capture_output=True, text=True)
    assert res.returncode == 3
    assert "Could not update organizer subreddit mapping" in res.stdout
    assert any("u_alice" in p.name for p in workspace["queue"].iterdir())


def test_imgur_removed_placeholder_is_rejected_and_external_links_reported(workspace, stub_tools, monkeypatch):
    # Unit checks: exact SHA-256 placeholder bytes are rejected, while a legitimate 503-byte 161x81 PNG is accepted.
    placeholder_bytes = b"\x89PNG\r\n\x1a\n" + b"P" * (503 - 8)
    legit_bytes = b"\x89PNG\r\n\x1a\n" + b"L" * (503 - 8)
    placeholder_path = workspace["tmp"] / "abc123.png"
    legit_path = workspace["tmp"] / "valid123.png"
    placeholder_path.write_bytes(placeholder_bytes)
    legit_path.write_bytes(legit_bytes)
    same_dims = {"byte_count": 503, "width": 161, "height": 81}
    monkeypatch.setattr(
        dl_mod,
        "IMGUR_REMOVED_SHA256S",
        frozenset({hashlib.sha256(placeholder_bytes).hexdigest()}),
    )
    assert dl_mod._is_imgur_removed_placeholder("https://i.imgur.com/abc123.png", placeholder_path, same_dims) is True
    assert dl_mod._is_imgur_removed_placeholder("https://i.imgur.com/valid123.png", legit_path, same_dims) is False

    capture = workspace["inbox"] / "reddit-saved-2026-12-24T12-00-00-000Z.json"
    capture.write_text(
        make_capture_json([
            make_post_data("lnk1", feed_index=0, kind="link", content_url="https://example.com/article"),
            make_post_data("img1", feed_index=1, kind="image", content_url="https://i.imgur.com/dead123.png"),
        ]),
        encoding="utf-8",
    )
    res = subprocess.run(
        [
            DOWNLOAD_SCRIPT, "--interval", "0",
            "--state", workspace["state"], "--queue", workspace["queue"], "--mapping", workspace["mapping"],
            capture,
        ],
        env=stub_tools["env"](STUB_IMGUR_REMOVED="1"),
        capture_output=True, text=True,
    )
    assert res.returncode == 75
    assert "1 external link post(s) skipped" in res.stdout
    assert "removed-image placeholder" in res.stdout
    assert list(workspace["queue"].iterdir()) == []


def test_download_uses_saved_paths_json_defaults(workspace, stub_tools):
    custom_mapping = workspace["tmp"] / "custom-config" / "organize.toml"
    custom_mapping.parent.mkdir()
    config.save_configured_paths(workspace["state"], workspace["inbox"], workspace["queue"], custom_mapping)
    capture = workspace["inbox"] / "reddit-saved-2026-12-24T12-00-00-000Z.json"
    capture.write_text(make_capture_json([make_post_data("p1", feed_index=0)]), encoding="utf-8")

    # Passing --queue matching the installed queue still uses the installed custom mapping.
    res = subprocess.run(
        [DOWNLOAD_SCRIPT, "--interval", "0", "--state", workspace["state"], "--queue", workspace["queue"], capture],
        env=stub_tools["env"](), capture_output=True, text=True,
    )
    assert res.returncode == 0, res.stdout + res.stderr
    assert len(list(workspace["queue"].iterdir())) == 1
    assert custom_mapping.is_file()
    assert not workspace["mapping"].exists()

    # Corrupted paths.json fails cleanly instead of silently falling back to defaults.
    (workspace["state"] / "paths.json").write_text("{broken json", encoding="utf-8")
    bad = subprocess.run(
        [DOWNLOAD_SCRIPT, "--interval", "0", "--state", workspace["state"], capture],
        env=stub_tools["env"](), capture_output=True, text=True,
    )
    assert bad.returncode == 1
    assert "Invalid installed path configuration" in bad.stdout


def test_download_does_not_create_shadow_parent_for_unmounted_paths_json_queue(workspace, stub_tools):
    unmounted_queue = workspace["tmp"] / "unmounted-cloud" / "Media Queue"
    config.save_configured_paths(workspace["state"], workspace["inbox"], unmounted_queue, workspace["mapping"])
    capture = workspace["inbox"] / "reddit-saved-2026-12-24T12-00-00-000Z.json"
    capture.write_text(make_capture_json([make_post_data("p1", feed_index=0)]), encoding="utf-8")

    for extra_args in ([], ["--queue", unmounted_queue]):
        res = subprocess.run(
            [DOWNLOAD_SCRIPT, "--interval", "0", "--state", workspace["state"], *extra_args, capture],
            env=stub_tools["env"](), capture_output=True, text=True,
        )
        assert res.returncode == 1
        assert "Queue is unavailable" in res.stdout
        assert not unmounted_queue.parent.exists()


def test_dry_run_is_archive_aware_read_only_and_lock_free(workspace, stub_tools):
    # 1. Nonexistent --state directory works without creating files or directories.
    fresh_state = workspace["tmp"] / "fresh-state"
    cap_fresh = workspace["inbox"] / "reddit-saved-2026-12-24T11-00-00-000Z.json"
    cap_fresh.write_text(
        make_capture_json([
            make_post_data("new1", feed_index=0),
            make_post_data("unres1", feed_index=1, kind="gallery", gallery_size=2, sources=[]),
        ]),
        encoding="utf-8",
    )
    res_fresh = subprocess.run(
        [DOWNLOAD_SCRIPT, "--dry-run", "--state", fresh_state, cap_fresh],
        env=stub_tools["env"](), capture_output=True, text=True,
    )
    assert res_fresh.returncode == 1
    assert not fresh_state.exists()
    assert (
        "Dry run (no archive yet): 1 new item(s) to download, 0 already archived, "
        "0 exhausted failure(s), 0 post(s) resolved from archive cache, 1 unresolved post(s)"
    ) in res_fresh.stdout

    # 2. Seed archive with archived media, retryable/exhausted failures, and resolved_sources cache entries.
    db_path = workspace["state"] / "archive.sqlite3"
    with sqlite3.connect(db_path) as db:
        db.execute(
            "CREATE TABLE media (post_id TEXT, item INTEGER, filename TEXT NOT NULL, pending INTEGER NOT NULL, "
            "PRIMARY KEY (post_id, item))"
        )
        db.execute(
            "CREATE TABLE failures (post_id TEXT, item INTEGER, attempts INTEGER NOT NULL, PRIMARY KEY (post_id, item))"
        )
        db.execute("CREATE TABLE resolved_sources (post_id TEXT PRIMARY KEY, details TEXT NOT NULL)")
        db.execute("INSERT INTO media VALUES ('arch1', 0, 'arch1.png', 0)")
        db.execute("INSERT INTO media VALUES ('cached1', 1, 'cached1_1.png', 0)")
        db.execute("INSERT INTO failures VALUES ('retry1', 0, 1)")
        db.execute("INSERT INTO failures VALUES ('exh1', 0, 3)")
        db.execute(
            "INSERT INTO resolved_sources VALUES ('cached1', ?)",
            (json.dumps(make_post_data(
                "cached1",
                kind="gallery",
                gallery_size=2,
                sources=[
                    {"kind": "image", "index": 1, "url": "https://i.redd.it/c1a.png"},
                    {"kind": "image", "index": 2, "url": "https://i.redd.it/c1b.png"},
                ],
            )),),
        )
        db.execute(
            "INSERT INTO resolved_sources VALUES ('origcached', ?)",
            (json.dumps(make_post_data("origcached", kind="image", content_url="https://i.redd.it/orig.png")),),
        )
        # Malformed cache entries (bad JSON or structurally invalid sources) are ignored without crashing dry-run.
        db.execute("INSERT INTO resolved_sources VALUES ('corruptcache', '{not-json')")
        db.execute(
            "INSERT INTO resolved_sources VALUES ('unres1', ?)",
            (json.dumps({
                "post_id": "unres1",
                "kind": "gallery",
                "content_url": "",
                "gallery_size": 2,
                "sources": [{}],
            }),),
        )
        db.execute(
            "INSERT INTO resolved_sources VALUES ('hugegal', ?)",
            (json.dumps({
                "post_id": "hugegal",
                "kind": "gallery",
                "content_url": "",
                "gallery_size": 10**9,
                "sources": [],
            }),),
        )

    _, loaded_known, _, _ = dl_mod._read_dry_run_archive(workspace["state"])
    assert "hugegal" not in loaded_known
    assert "unres1" not in loaded_known

    # Corrupt paths.json and held run.lock must not block read-only --dry-run.
    (workspace["state"] / "paths.json").write_text("{corrupt", encoding="utf-8")
    cap_mixed = workspace["inbox"] / "reddit-saved-2026-12-24T12-00-00-000Z.json"
    cap_mixed.write_text(
        make_capture_json([
            make_post_data("arch1", feed_index=0),
            make_post_data("retry1", feed_index=1),
            make_post_data("exh1", feed_index=2),
            make_post_data("cached1", feed_index=3, kind="gallery", gallery_size=2, sources=[]),
            make_post_data("xpcached", feed_index=4, kind="crosspost", content_url="https://www.reddit.com/r/origami/comments/origcached/orig/"),
            make_post_data("new1", feed_index=5),
            make_post_data("unres1", feed_index=6, kind="gallery", gallery_size=2, sources=[]),
        ]),
        encoding="utf-8",
    )

    with (workspace["state"] / "run.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        res_mixed = subprocess.run(
            [DOWNLOAD_SCRIPT, "--dry-run", "--state", workspace["state"], cap_mixed],
            env=stub_tools["env"](), capture_output=True, text=True,
        )
        assert res_mixed.returncode == 1
        assert (
            "Dry run (against archive): 4 new item(s) to download (1 retry), 2 already archived, "
            "1 exhausted failure(s), 2 post(s) resolved from archive cache, 1 unresolved post(s)"
        ) in res_mixed.stdout

        # When all incomplete capture cards are recovered from resolved_sources, dry-run exits 0.
        cap_clean = workspace["inbox"] / "reddit-saved-2026-12-24T13-00-00-000Z.json"
        cap_clean.write_text(
            make_capture_json([
                make_post_data("cached1", feed_index=0, kind="gallery", gallery_size=2, sources=[]),
                make_post_data("arch1", feed_index=1),
            ]),
            encoding="utf-8",
        )
        res_clean = subprocess.run(
            [DOWNLOAD_SCRIPT, "--dry-run", "--state", workspace["state"], cap_clean],
            env=stub_tools["env"](), capture_output=True, text=True,
        )
        assert res_clean.returncode == 0
        assert (
            "Dry run (against archive): 1 new item(s) to download, 2 already archived, "
            "0 exhausted failure(s), 1 post(s) resolved from archive cache, 0 unresolved post(s)"
        ) in res_clean.stdout

    assert stub_tools["calls"]() == []

    # 3. Corrupt archive fails cleanly, and --dry-run cannot be combined with --rename-queued.
    db_path.write_text("not a sqlite db", encoding="utf-8")
    res_bad_db = subprocess.run(
        [DOWNLOAD_SCRIPT, "--dry-run", "--state", workspace["state"], cap_clean],
        env=stub_tools["env"](), capture_output=True, text=True,
    )
    assert res_bad_db.returncode == 1
    assert "Could not read archive for dry-run" in res_bad_db.stdout

    res_bad_flags = subprocess.run(
        [DOWNLOAD_SCRIPT, "--dry-run", "--rename-queued", "--state", workspace["state"], cap_clean],
        env=stub_tools["env"](), capture_output=True, text=True,
    )
    assert res_bad_flags.returncode == 2

    # 4. Unreadable state directory reports an archive read error instead of "no archive yet".
    locked_state = workspace["tmp"] / "locked-state"
    locked_state.mkdir()
    locked_state.chmod(0o000)
    try:
        res_perm = subprocess.run(
            [DOWNLOAD_SCRIPT, "--dry-run", "--state", locked_state, cap_clean],
            env=stub_tools["env"](), capture_output=True, text=True,
        )
        assert res_perm.returncode == 1
        assert "Could not read archive for dry-run" in res_perm.stdout
    finally:
        locked_state.chmod(0o700)


def test_set_up_archive_enforces_delete_journal_mode_and_dry_run_creates_no_sidecars(workspace, stub_tools):
    db_path = workspace["state"] / "archive.sqlite3"
    # Simulate an external SQLite client flipping archive.sqlite3 to WAL mode.
    with closing(sqlite3.connect(db_path)) as conn:
        assert conn.execute("PRAGMA journal_mode=WAL").fetchone()[0].lower() == "wal"
        with conn:
            conn.execute("CREATE TABLE IF NOT EXISTS probe (id INTEGER PRIMARY KEY)")
            conn.execute("INSERT INTO probe VALUES (1)")
    with closing(sqlite3.connect(db_path)) as conn:
        assert conn.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"

    # set_up_archive() resets the database back to DELETE journal mode cleanly.
    with closing(dl_mod.set_up_archive(workspace["state"])) as conn:
        assert conn.execute("PRAGMA journal_mode").fetchone()[0].lower() == "delete"

    assert not (workspace["state"] / "archive.sqlite3-wal").exists()
    assert not (workspace["state"] / "archive.sqlite3-shm").exists()

    # Subsequent --dry-run leaves no -wal/-shm sidecars behind.
    cap = workspace["inbox"] / "reddit-saved-2026-12-24T12-00-00-000Z.json"
    cap.write_text(make_capture_json([make_post_data("p1", feed_index=0)]), encoding="utf-8")
    res = subprocess.run(
        [DOWNLOAD_SCRIPT, "--dry-run", "--state", workspace["state"], cap],
        env=stub_tools["env"](), capture_output=True, text=True,
    )
    assert res.returncode == 0, res.stdout + res.stderr
    assert not (workspace["state"] / "archive.sqlite3-wal").exists()
    assert not (workspace["state"] / "archive.sqlite3-shm").exists()
