"""Tests for reddit-saved-links HTML parsing and cutoff slicing."""

import json
import subprocess

from tests.helpers import REPO_ROOT, load_script, make_capture_html, make_post_html


LINKS_SCRIPT = REPO_ROOT / "reddit-saved-links"
links_mod = load_script("reddit-saved-links")


def test_post_reference_formats():
    assert links_mod.post_reference("abc123") == ("abc123", None)
    assert links_mod.post_reference("t3_ABC123") == ("abc123", None)
    assert links_mod.post_reference("https://redd.it/xyz987") == ("xyz987", None)
    assert links_mod.post_reference("https://www.reddit.com/r/origami/comments/p1/slug/") == ("p1", "origami")
    assert links_mod.post_reference("https://www.reddit.com/user/creator/comments/p2/slug/") == ("p2", "u_creator")
    assert links_mod.post_reference("/u/creator/comments/p3/") == ("p3", "u_creator")
    assert links_mod.post_reference("https://old.reddit.com/gallery/g42") == ("g42", None)
    assert links_mod.post_reference("https://example.com/comments/abc123/") == (None, None)


def test_media_plan_skips_promoted_and_extracts_sources(tmp_path, python_env):
    capture = tmp_path / "reddit-saved-2026-12-24T12-00-00-000Z.html"
    capture.write_text(
        make_capture_html([
            make_post_html("p1", feed_index=1, title="First  Post"),
            make_post_html("ad1", feed_index=2, is_promoted=True),
            make_post_html(
                "g1",
                feed_index=3,
                post_type="gallery",
                gallery_size=2,
                author="[deleted]",
                sources=[
                    {"kind": "image", "index": 1, "url": "https://i.redd.it/g1a.jpg"},
                    {"kind": "image", "index": 2, "url": "https://i.redd.it/g1b.png"},
                ],
            ),
        ]),
        encoding="utf-8",
    )

    result = subprocess.run([LINKS_SCRIPT, "--media-plan", capture], env=python_env, capture_output=True, text=True, check=True)
    posts = [json.loads(line) for line in result.stdout.splitlines()]
    assert [p["post_id"] for p in posts] == ["p1", "g1"]
    assert posts[0]["title"] == "First Post"
    assert posts[1]["author"] == "[deleted]"
    assert posts[1]["gallery_size"] == 2
    assert len(posts[1]["sources"]) == 2


def test_cutoff_slicing_and_start_index_validation(tmp_path, python_env):
    capture = tmp_path / "reddit-saved-2026-12-24T12-00-00-000Z.html"
    capture.write_text(
        make_capture_html([
            make_post_html("p1", feed_index=1),
            make_post_html("p2", feed_index=2),
            make_post_html("p3", feed_index=3),
        ]),
        encoding="utf-8",
    )

    result = subprocess.run(
        [LINKS_SCRIPT, "--cutoff", "p3", "--media-plan", capture],
        env=python_env, capture_output=True, text=True, check=True,
    )
    posts = [json.loads(line) for line in result.stdout.splitlines()]
    assert [p["post_id"] for p in posts] == ["p1", "p2"]

    # Missing cutoff errors out.
    missing = subprocess.run([LINKS_SCRIPT, "--cutoff", "nope", "--media-plan", capture], env=python_env, capture_output=True, text=True)
    assert missing.returncode != 0
    assert "cutoff post is absent" in missing.stderr

    # Capture starting below feed index 1 fails with --cutoff.
    mid = tmp_path / "mid.html"
    mid.write_text(make_capture_html([make_post_html("p2", feed_index=2), make_post_html("p3", feed_index=3)]), encoding="utf-8")
    late = subprocess.run([LINKS_SCRIPT, "--cutoff", "p3", "--media-plan", mid], env=python_env, capture_output=True, text=True)
    assert late.returncode != 0
    assert "start from the top" in late.stderr


def test_multi_file_stitching_and_filename_timestamp_fallback(tmp_path, python_env):
    newer = tmp_path / "reddit-saved-2026-12-24T13-00-00-500Z.html"
    older = tmp_path / "reddit-saved-2026-12-24T12-00-00-000Z.html"
    newer.write_text(
        make_capture_html([make_post_html("p1", feed_index=1), make_post_html("p2", feed_index=2)], captured_at=""),
        encoding="utf-8",
    )
    older.write_text(
        make_capture_html([make_post_html("p2", feed_index=1), make_post_html("p3", feed_index=2)]),
        encoding="utf-8",
    )

    result = subprocess.run(
        [LINKS_SCRIPT, "--cutoff", "p3", "--media-plan", newer, older],
        env=python_env, capture_output=True, text=True, check=True,
    )
    posts = [json.loads(line) for line in result.stdout.splitlines()]
    assert [p["post_id"] for p in posts] == ["p1", "p2"]
    assert posts[0]["captured_at"] == "2026-12-24T13:00:00.500000+00:00"


def test_user_profile_subreddit_and_skipped_top_indices(tmp_path, python_env):
    capture = tmp_path / "reddit-saved-2026-12-24T12-00-00-000Z.html"
    capture.write_text(
        make_capture_html(
            [
                make_post_html("p2", feed_index=2, subreddit="u/creator_one"),
                make_post_html("p4", feed_index=4, subreddit="origami"),
            ],
            skipped_indices=(1, 3),
        ),
        encoding="utf-8",
    )
    result = subprocess.run(
        [LINKS_SCRIPT, "--cutoff", "p4", "--media-plan", capture],
        env=python_env, capture_output=True, text=True, check=True,
    )
    posts = [json.loads(line) for line in result.stdout.splitlines()]
    assert [p["post_id"] for p in posts] == ["p2"]
    assert posts[0]["subreddit"] == "u_creator_one"
    assert "(0 gap(s))" in result.stderr
