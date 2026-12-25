"""Tests for Capture Contract v1 validation, coverage gap ledger, and legacy HTML converter."""

import json
import sqlite3
import subprocess

import pytest

import reddit_saved_capture as capture_mod
from tests.helpers import REPO_ROOT, make_capture_html, make_capture_json, make_post_data, make_post_html


CONVERTER_SCRIPT = REPO_ROOT / "convert-legacy-captures"


def test_load_capture_validates_contract_and_zero_indexed_top(tmp_path):
    # Valid capture starting at slot 0 with a skipped slot at 1 (e.g., saved comment).
    valid = tmp_path / "reddit-saved-2026-12-24T12-00-00-000Z.json"
    valid.write_text(
        make_capture_json(
            [
                make_post_data("p0", feed_index=0),
                make_post_data("p2", feed_index=2),
            ],
            skipped_indices=[1],
        ),
        encoding="utf-8",
    )
    cap = capture_mod.load_capture(valid)
    assert cap.starts_at_top is True
    assert cap.internal_gaps == ()
    assert cap.contiguous_runs == (("p0", "p2"),)
    assert cap.posts[0]["permalink"] == "https://www.reddit.com/comments/p0/"

    # Slot 0 skipped by a confirmed non-post item still starts at top.
    skipped_zero = tmp_path / "skipped-zero.json"
    skipped_zero.write_text(
        make_capture_json([make_post_data("p1", feed_index=1)], skipped_indices=[0]),
        encoding="utf-8",
    )
    assert capture_mod.load_capture(skipped_zero).starts_at_top is True

    # Starting at slot 1 without slot 0 in skipped_indices cannot claim starts_at_top=True.
    lying_top = tmp_path / "lying-top.json"
    lying_top.write_text(
        make_capture_json([make_post_data("p1", feed_index=1)], starts_at_top=True),
        encoding="utf-8",
    )
    with pytest.raises(capture_mod.CaptureError, match="starts_at_top"):
        capture_mod.load_capture(lying_top)

    # Starting at slot 1 with starts_at_top=False is valid as a mid-feed capture.
    mid_feed = tmp_path / "mid-feed.json"
    mid_feed.write_text(
        make_capture_json([make_post_data("p1", feed_index=1)], starts_at_top=False),
        encoding="utf-8",
    )
    assert capture_mod.load_capture(mid_feed).starts_at_top is False


def test_load_capture_rejects_schema_and_ordering_violations(tmp_path):
    bad_cases = [
        ("wrong-version", make_capture_json([make_post_data("p0", feed_index=0)], schema_version=2), "schema_version"),
        ("wrong-source", make_capture_json([make_post_data("p0", feed_index=0)], source="other"), "source"),
        ("empty-posts", make_capture_json([], starts_at_top=False), "non-empty list"),
        (
            "dup-post-id",
            make_capture_json([make_post_data("p0", feed_index=0), make_post_data("p0", feed_index=1)]),
            "duplicate post_id",
        ),
        (
            "dup-feed-index",
            make_capture_json([make_post_data("p0", feed_index=0), make_post_data("p1", feed_index=0)]),
            "strictly increasing",
        ),
        (
            "skipped-collision",
            make_capture_json([make_post_data("p0", feed_index=0)], skipped_indices=[0]),
            "collides with skipped_indices",
        ),
        (
            "null-before-indexed",
            make_capture_json(
                [make_post_data("p0", feed_index=None), make_post_data("p1", feed_index=1)],
                starts_at_top=False,
            ),
            "null feed_index",
        ),
    ]
    for name, body, pattern in bad_cases:
        path = tmp_path / f"{name}.json"
        path.write_text(body, encoding="utf-8")
        with pytest.raises(capture_mod.CaptureError, match=pattern):
            capture_mod.load_capture(path)


def test_coverage_ledger_opens_shrinks_and_closes_gaps(tmp_path):
    db = sqlite3.connect(":memory:")

    def write_and_record(name, posts, *, captured_at, skipped_indices=(), unidentified_count=0):
        path = tmp_path / name
        path.write_text(
            make_capture_json(
                posts,
                captured_at=captured_at,
                skipped_indices=skipped_indices,
                unidentified_count=unidentified_count,
            ),
            encoding="utf-8",
        )
        return capture_mod.record_capture_coverage(db, capture_mod.load_capture(path))

    # 1. Initial clean top capture sets latest_top_post_id = p5.
    u1 = write_and_record(
        "c1.json",
        [make_post_data("p5", feed_index=0), make_post_data("p6", feed_index=1)],
        captured_at="2026-12-24T10:00:00Z",
    )
    assert u1.new_top == "p5"
    assert u1.open_gaps == ()

    # 2. User saves p0..p4, forgets to scroll down to p5 -> stops at p2 -> opens gap (p2, p5).
    u2 = write_and_record(
        "c2.json",
        [
            make_post_data("p0", feed_index=0),
            make_post_data("p1", feed_index=1),
            make_post_data("p2", feed_index=2),
        ],
        captured_at="2026-12-24T11:00:00Z",
    )
    assert u2.new_top == "p0"
    assert [(n, o) for n, o, _ in u2.opened_gaps] == [("p2", "p5")]
    assert [(n, o) for n, o, *_ in u2.open_gaps] == [("p2", "p5")]

    # 3. Partial mid-feed capture [p2, p3] shrinks (p2, p5) -> (p3, p5) without changing latest_top.
    u3 = write_and_record(
        "c3.json",
        [make_post_data("p2", feed_index=2), make_post_data("p3", feed_index=3)],
        captured_at="2026-12-24T12:00:00Z",
    )
    assert u3.advanced_top is False
    assert u3.new_top == "p0"
    assert u3.shrunk_gaps == ((("p2", "p5"), ("p3", "p5")),)
    assert [(n, o) for n, o, *_ in u3.open_gaps] == [("p3", "p5")]

    # 4. Capture with unidentified_count > 0 must NOT close the open gap.
    u4 = write_and_record(
        "c4.json",
        [
            make_post_data("p3", feed_index=3),
            make_post_data("p4", feed_index=4),
            make_post_data("p5", feed_index=5),
        ],
        captured_at="2026-12-24T13:00:00Z",
        unidentified_count=1,
    )
    assert u4.closed_gaps == ()
    assert [(n, o) for n, o, *_ in u4.open_gaps] == [("p3", "p5")]

    # 5. Clean mid-feed capture bridging p3 -> p5 closes the gap!
    u5 = write_and_record(
        "c5.json",
        [
            make_post_data("p3", feed_index=3),
            make_post_data("p4", feed_index=4),
            make_post_data("p5", feed_index=5),
        ],
        captured_at="2026-12-24T14:00:00Z",
    )
    assert u5.closed_gaps == (("p3", "p5"),)
    assert u5.open_gaps == ()
    assert capture_mod.get_coverage_state(db)[0] == "p0"
    db.close()


def test_coverage_ledger_handles_unsaved_anchor_resaved_anchor_and_historical_drops(tmp_path):
    db = sqlite3.connect(":memory:")

    def write_and_record(name, posts, *, captured_at):
        path = tmp_path / name
        path.write_text(make_capture_json(posts, captured_at=captured_at), encoding="utf-8")
        return capture_mod.record_capture_coverage(db, capture_mod.load_capture(path))

    # Establish top at p5, then short scroll to p2 opens (p2, p5) with top=p0 at T=12:00.
    write_and_record("c1.json", [make_post_data("p5", feed_index=0)], captured_at="2026-12-24T10:00:00Z")
    write_and_record(
        "c2.json",
        [make_post_data("p0", feed_index=0), make_post_data("p2", feed_index=1)],
        captured_at="2026-12-24T12:00:00Z",
    )

    # Dropping an older historical top capture (T=11:00 < T=12:00) shrinks (p2, p5) -> (p2, p4)
    # without rewinding latest_top_post_id or opening an overlap gap against p0.
    u_hist = write_and_record(
        "c_hist.json",
        [make_post_data("p4", feed_index=0), make_post_data("p5", feed_index=1)],
        captured_at="2026-12-24T11:00:00Z",
    )
    assert u_hist.historical is True
    assert u_hist.advanced_top is False
    assert u_hist.new_top == "p0"
    assert u_hist.opened_gaps == ()
    assert u_hist.shrunk_gaps == ((("p2", "p5"), ("p2", "p4")),)

    # If p4 was re-saved at slot 0 above p2, it must NOT falsely close (p2, p4).
    u_resaved = write_and_record(
        "c_resaved.json",
        [
            make_post_data("p4", feed_index=0),
            make_post_data("p0", feed_index=1),
            make_post_data("p2", feed_index=2),
        ],
        captured_at="2026-12-24T13:00:00Z",
    )
    assert u_resaved.closed_gaps == ()
    assert [(n, o) for n, o, *_ in u_resaved.open_gaps] == [("p2", "p4")]

    # A clean top-of-feed capture reaching p4 when p2 was unsaved closes (p2, p4).
    u_unsaved = write_and_record(
        "c_unsaved.json",
        [
            make_post_data("p9", feed_index=0),
            make_post_data("p0", feed_index=1),
            make_post_data("p4", feed_index=2),
        ],
        captured_at="2026-12-24T14:00:00Z",
    )
    assert u_unsaved.closed_gaps == (("p2", "p4"),)
    assert u_unsaved.open_gaps == ()

    # Internal gap below previous_top (p9) does not open a false new gap.
    u_below = write_and_record(
        "c_below.json",
        [
            make_post_data("p10", feed_index=0),
            make_post_data("p9", feed_index=1),
            make_post_data("p4", feed_index=4),
        ],
        captured_at="2026-12-24T15:00:00Z",
    )
    assert u_below.opened_gaps == ()
    assert u_below.open_gaps == ()
    db.close()


def test_convert_legacy_captures_roundtrips_and_seeds_state(workspace, python_env):
    legacy = workspace["inbox"] / "Processed" / "reddit-saved-2026-12-24T04-29-16-670Z.html"
    legacy.parent.mkdir(parents=True, exist_ok=True)
    legacy.write_text(
        make_capture_html(
            [
                make_post_html("p1", feed_index=0, subreddit="origami", title="First"),
                make_post_html("ad1", feed_index=1, is_promoted=True),
                make_post_html(
                    "p2",
                    feed_index=2,
                    subreddit="u/creator",
                    permalink="/u/creator/comments/p2/art/",
                    post_type="gallery",
                    gallery_size=2,
                    sources=[
                        {"kind": "image", "index": 2, "url": "https://i.redd.it/b.png"},
                        {"kind": "image", "index": 1, "url": "https://i.redd.it/a.png"},
                    ],
                ),
            ],
            captured_at="2026-12-24T04:29:16.670Z",
        ),
        encoding="utf-8",
    )
    with sqlite3.connect(workspace["state"] / "archive.sqlite3") as db:
        db.execute("CREATE TABLE media (post_id TEXT, item INTEGER, filename TEXT NOT NULL, pending INTEGER NOT NULL, PRIMARY KEY (post_id, item))")
    (workspace["state"] / "cutoff.txt").write_text("p1\n", encoding="utf-8")

    res = subprocess.run(
        [CONVERTER_SCRIPT, "--seed-state", workspace["state"], legacy],
        env=python_env, capture_output=True, text=True,
    )
    assert res.returncode == 0, res.stderr + res.stdout
    dest = legacy.with_suffix(".json")
    assert dest.is_file()
    assert legacy.is_file()  # Kept by default unless --delete-html is passed.

    loaded = capture_mod.load_capture(dest)
    assert loaded.starts_at_top is True
    assert [p["post_id"] for p in loaded.posts] == ["p1", "p2"]
    assert loaded.posts[1]["subreddit"] == "u_creator"
    assert [s["index"] for s in loaded.posts[1]["sources"]] == [1, 2]

    with sqlite3.connect(workspace["state"] / "archive.sqlite3") as db:
        assert capture_mod.get_coverage_state(db) == ("p1", "2026-12-24T04:29:16.670000+00:00")
