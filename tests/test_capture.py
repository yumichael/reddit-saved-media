"""Tests for Capture Contract v1 validation and the SQLite coverage/gap ledger."""

import json
import sqlite3

import pytest

import reddit_saved_capture as capture_mod
from tests.helpers import make_capture_json, make_post_data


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
    unhashable_kind_payload = json.loads(make_capture_json([make_post_data("p0", feed_index=0)]))
    unhashable_kind_payload["posts"][0]["sources"] = [{"kind": ["image"], "index": 0, "url": "https://i.redd.it/p0.png"}]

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
        (
            "unhashable-source-kind",
            json.dumps(unhashable_kind_payload),
            "sources\\[0\\]\\.kind",
        ),
        (
            "huge-gallery-size",
            make_capture_json([make_post_data("p0", feed_index=0, kind="gallery", gallery_size=1_000_000_000)]),
            "gallery_size",
        ),
    ]
    for name, body, pattern in bad_cases:
        path = tmp_path / f"{name}.json"
        path.write_text(body, encoding="utf-8")
        with pytest.raises(capture_mod.CaptureError, match=pattern):
            capture_mod.load_capture(path)


def test_coverage_ledger_opens_and_closes_gaps_with_direct_evidence(tmp_path):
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

    # 1. Initial clean top capture stores anchor window [p5, p6].
    u1 = write_and_record(
        "c1.json",
        [make_post_data("p5", feed_index=0), make_post_data("p6", feed_index=1)],
        captured_at="2026-12-24T10:00:00Z",
    )
    assert u1.new_top == "p5"
    assert capture_mod.get_coverage_state(db)[2] == ("p5", "p6")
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

    # 3. Partial mid-feed capture [p0, p1, p5] without p2 does NOT close or invert (p2, p5).
    u3 = write_and_record(
        "c3.json",
        [
            make_post_data("p0", feed_index=2),
            make_post_data("p1", feed_index=3),
            make_post_data("p5", feed_index=4),
        ],
        captured_at="2026-12-24T12:00:00Z",
    )
    assert u3.closed_gaps == ()
    assert [(n, o) for n, o, *_ in u3.open_gaps] == [("p2", "p5")]

    # 4. Capture with unidentified_count > 0 must NOT close gaps or advance coverage_state.
    u4 = write_and_record(
        "c4.json",
        [
            make_post_data("px", feed_index=0),
            make_post_data("p2", feed_index=1),
            make_post_data("p4", feed_index=2),
            make_post_data("p5", feed_index=3),
        ],
        captured_at="2026-12-24T13:00:00Z",
        unidentified_count=1,
    )
    assert u4.closed_gaps == ()
    assert u4.advanced_top is False
    assert capture_mod.get_coverage_state(db)[0] == "p0"

    # 4b. A stale capture older than the gap's opened_at cannot close (p2, p5).
    u4b = write_and_record(
        "c4b.json",
        [
            make_post_data("p2", feed_index=2),
            make_post_data("p4", feed_index=3),
            make_post_data("p5", feed_index=4),
            make_post_data("p6", feed_index=5),
        ],
        captured_at="2026-12-24T10:30:00Z",
    )
    assert u4b.closed_gaps == ()
    assert [(n, o) for n, o, *_ in u4b.open_gaps] == [("p2", "p5")]

    # 5. Clean mid-feed capture bridging p2 -> p5 directly closes (p2, p5) even without p6.
    u5 = write_and_record(
        "c5.json",
        [
            make_post_data("p2", feed_index=2),
            make_post_data("p4", feed_index=3),
            make_post_data("p5", feed_index=4),
        ],
        captured_at="2026-12-24T14:00:00Z",
    )
    assert u5.closed_gaps == (("p2", "p5"),)
    assert u5.open_gaps == ()
    assert capture_mod.get_coverage_state(db)[0] == "p0"
    db.close()


def test_coverage_ledger_anchor_window_resaved_top_unsaved_top_and_historical_drops(tmp_path):
    db = sqlite3.connect(":memory:")

    def write_and_record(name, posts, *, captured_at):
        path = tmp_path / name
        path.write_text(make_capture_json(posts, captured_at=captured_at), encoding="utf-8")
        return capture_mod.record_capture_coverage(db, capture_mod.load_capture(path))

    # Establish anchor window [a, b, c] at T=10:00.
    write_and_record(
        "c1.json",
        [
            make_post_data("a", feed_index=0),
            make_post_data("b", feed_index=1),
            make_post_data("c", feed_index=2),
        ],
        captured_at="2026-12-24T10:00:00Z",
    )

    # Unsaving the previous top post (a) still confirms overlap via anchors (b, c) without opening a gap.
    u_unsaved_top = write_and_record(
        "c2.json",
        [
            make_post_data("n1", feed_index=0),
            make_post_data("b", feed_index=1),
            make_post_data("c", feed_index=2),
        ],
        captured_at="2026-12-24T11:00:00Z",
    )
    assert u_unsaved_top.opened_gaps == ()
    assert u_unsaved_top.new_top == "n1"
    assert capture_mod.get_coverage_state(db)[2] == ("n1", "b", "c")

    # Re-saving previous top n1 at slot 0 alone (or with a gap before b) does NOT spoof overlap.
    u_resaved = write_and_record(
        "c3.json",
        [
            make_post_data("n1", feed_index=0),
            make_post_data("n2", feed_index=2),  # internal gap + b,c absent
        ],
        captured_at="2026-12-24T12:00:00Z",
    )
    opened_pairs = [(n, o) for n, o, _ in u_resaved.opened_gaps]
    assert ("n1", "n2") in opened_pairs
    assert ("n2", "b") in opened_pairs

    # Dropping an older historical capture with an internal gap must NOT reopen or add new gaps.
    u_hist = write_and_record(
        "c_hist.json",
        [
            make_post_data("h1", feed_index=0),
            make_post_data("h3", feed_index=3),
        ],
        captured_at="2026-12-24T09:00:00Z",
    )
    assert u_hist.historical is True
    assert u_hist.opened_gaps == ()
    assert u_hist.advanced_top is False

    # Even if a re-saved anchor (b) appears in a later top capture [x, b, y] without n2,
    # it must NOT falsely close (n2, b).
    u_no_false_close = write_and_record(
        "c4.json",
        [
            make_post_data("x", feed_index=0),
            make_post_data("b", feed_index=1),
            make_post_data("y", feed_index=2),
        ],
        captured_at="2026-12-24T13:00:00Z",
    )
    assert ("n2", "b") not in u_no_false_close.closed_gaps
    assert any((n, o) == ("n2", "b") for n, o, *_ in u_no_false_close.open_gaps)
    db.close()


def test_coverage_ledger_surviving_anchors_singleton_baseline_and_internal_gaps_below_overlap(tmp_path):
    db = sqlite3.connect(":memory:")

    def write_and_record(name, posts, *, captured_at):
        path = tmp_path / name
        path.write_text(make_capture_json(posts, captured_at=captured_at), encoding="utf-8")
        return capture_mod.record_capture_coverage(db, capture_mod.load_capture(path))

    # Singleton baseline [s0] does NOT advance when re-capturing [s0] alone or [s0, s1] (no reversed gap).
    u1 = write_and_record("s1.json", [make_post_data("s0", feed_index=0)], captured_at="2026-12-24T08:00:00Z")
    assert u1.advanced_top is True
    u2 = write_and_record("s2.json", [make_post_data("s0", feed_index=0)], captured_at="2026-12-24T08:30:00Z")
    assert u2.advanced_top is False
    assert u2.opened_gaps == ()
    u2b = write_and_record(
        "s2b.json",
        [make_post_data("s0", feed_index=0), make_post_data("s1", feed_index=1)],
        captured_at="2026-12-24T08:45:00Z",
    )
    assert u2b.advanced_top is False
    assert u2b.opened_gaps == ()
    assert capture_mod.get_coverage_state(db)[1] == "2026-12-24T08:00:00+00:00"

    # Upgrading from singleton with [a@0, b@1, c@2] when s0 is absent opens (c, s0) and stores 3 anchors [a, b, c].
    u3 = write_and_record(
        "s3.json",
        [make_post_data("a", feed_index=0), make_post_data("b", feed_index=1), make_post_data("c", feed_index=2)],
        captured_at="2026-12-24T09:00:00Z",
    )
    assert capture_mod.get_coverage_state(db)[2] == ("a", "b", "c")

    # Unsave a, take a short capture [n1, n2] -> opens (n2, a) with older_anchors=[a, b, c].
    u4 = write_and_record(
        "s4.json",
        [make_post_data("n1", feed_index=0), make_post_data("n2", feed_index=1)],
        captured_at="2026-12-24T10:00:00Z",
    )
    assert [(n, o) for n, o, _ in u4.opened_gaps] == [("n2", "a")]

    # Later clean run [n0, n1, n2, n3, b, c] closes (n2, a) via surviving ordered anchors (b, c) even though a is gone!
    u5 = write_and_record(
        "s5.json",
        [
            make_post_data("n0", feed_index=0),
            make_post_data("n1", feed_index=1),
            make_post_data("n2", feed_index=2),
            make_post_data("n3", feed_index=3),
            make_post_data("b", feed_index=4),
            make_post_data("c", feed_index=5),
        ],
        captured_at="2026-12-24T11:00:00Z",
    )
    assert ("n2", "a") in u5.closed_gaps

    # Internal gap below matched top anchors (c@5 -> d@7) is still recorded because c..d was never proven covered.
    u6 = write_and_record(
        "s6.json",
        [
            make_post_data("top", feed_index=0),
            make_post_data("n0", feed_index=1),
            make_post_data("n1", feed_index=2),
            make_post_data("c", feed_index=3),
            make_post_data("d", feed_index=5),
        ],
        captured_at="2026-12-24T12:00:00Z",
    )
    assert [(n, o) for n, o, _ in u6.opened_gaps] == [("c", "d")]
    # Anchor window retains up to 10 posts from capture.posts even when an internal gap splits the capture.
    assert capture_mod.get_coverage_state(db)[2] == ("top", "n0", "n1", "c", "d")

    # Direct unit check: gap (b, a) with older_anchors=[a, b, c] closes when [n, b, c] includes b at newer_pos.
    assert capture_mod._gap_closed_by_run(("n", "b", "c"), "b", "a", ("a", "b", "c")) is True
    db.close()
