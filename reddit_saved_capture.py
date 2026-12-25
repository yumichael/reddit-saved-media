"""Capture Contract v1 (JSON) validation and archive coverage/gap ledger."""

from dataclasses import dataclass
from datetime import datetime, timezone
import json
from pathlib import Path
import re


SCHEMA_VERSION = 1
CAPTURE_SOURCE = "reddit-saved"
POST_ID_RE = re.compile(r"^[a-z0-9]+$")
AUTHOR_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
SOURCE_KINDS = frozenset({"image", "dash", "hls"})


class CaptureError(ValueError):
    """Raised when a capture file violates Capture Contract v1."""


def utc_timestamp(value):
    """Parse a timezone-aware ISO-8601 timestamp into a normalized UTC ISO string."""
    if not isinstance(value, str) or not value:
        return ""
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return ""
    return parsed.astimezone(timezone.utc).isoformat() if parsed.tzinfo else ""


def _is_non_negative_int(value):
    return type(value) is int and value >= 0


def _validate_post(raw, index, captured_at, seen_ids, skipped_set):
    if not isinstance(raw, dict):
        raise CaptureError(f"posts[{index}] must be an object")

    post_id = raw.get("post_id")
    if not isinstance(post_id, str) or not POST_ID_RE.fullmatch(post_id):
        raise CaptureError(f"posts[{index}].post_id must be a lowercase alphanumeric Reddit ID")
    if post_id in seen_ids:
        raise CaptureError(f"duplicate post_id {post_id!r} at posts[{index}]")
    seen_ids.add(post_id)

    subreddit = raw.get("subreddit")
    if not isinstance(subreddit, str):
        raise CaptureError(f"posts[{index}].subreddit must be a string")

    title = raw.get("title")
    if not isinstance(title, str):
        raise CaptureError(f"posts[{index}].title must be a string")
    title = " ".join(title.split())

    feed_index = raw.get("feed_index")
    if feed_index is not None:
        if not _is_non_negative_int(feed_index):
            raise CaptureError(f"posts[{index}].feed_index must be a non-negative integer or null")
        if feed_index in skipped_set:
            raise CaptureError(f"posts[{index}].feed_index {feed_index} collides with skipped_indices")

    kind = raw.get("kind")
    if not isinstance(kind, str):
        raise CaptureError(f"posts[{index}].kind must be a string")

    content_url = raw.get("content_url")
    if not isinstance(content_url, str):
        raise CaptureError(f"posts[{index}].content_url must be a string")

    gallery_size = raw.get("gallery_size")
    if not _is_non_negative_int(gallery_size):
        raise CaptureError(f"posts[{index}].gallery_size must be a non-negative integer")

    author = raw.get("author")
    if not isinstance(author, str):
        raise CaptureError(f"posts[{index}].author must be a string")
    if author and author != "[deleted]" and not AUTHOR_RE.fullmatch(author):
        raise CaptureError(f"posts[{index}].author has invalid value {author!r}")

    posted_at_raw = raw.get("posted_at")
    if not isinstance(posted_at_raw, str):
        raise CaptureError(f"posts[{index}].posted_at must be a string")
    if posted_at_raw:
        posted_at = utc_timestamp(posted_at_raw)
        if not posted_at:
            raise CaptureError(f"posts[{index}].posted_at must be a timezone-aware ISO-8601 timestamp")
    else:
        posted_at = ""

    raw_sources = raw.get("sources")
    if not isinstance(raw_sources, list):
        raise CaptureError(f"posts[{index}].sources must be a list")
    sources = []
    for src_index, item in enumerate(raw_sources):
        if not isinstance(item, dict):
            raise CaptureError(f"posts[{index}].sources[{src_index}] must be an object")
        src_kind = item.get("kind")
        src_pos = item.get("index")
        src_url = item.get("url")
        if src_kind not in SOURCE_KINDS:
            raise CaptureError(f"posts[{index}].sources[{src_index}].kind must be one of {sorted(SOURCE_KINDS)}")
        if not _is_non_negative_int(src_pos):
            raise CaptureError(f"posts[{index}].sources[{src_index}].index must be a non-negative integer")
        if not isinstance(src_url, str) or not src_url:
            raise CaptureError(f"posts[{index}].sources[{src_index}].url must be a non-empty string")
        sources.append({"kind": src_kind, "index": src_pos, "url": src_url})

    no_media = raw.get("no_media")
    if type(no_media) is not bool:
        raise CaptureError(f"posts[{index}].no_media must be a boolean")

    resolved_kind = raw.get("resolved_kind")
    if not isinstance(resolved_kind, str):
        raise CaptureError(f"posts[{index}].resolved_kind must be a string")

    return {
        "post_id": post_id,
        "subreddit": subreddit,
        "title": title,
        "feed_index": feed_index,
        "kind": kind,
        "content_url": content_url,
        "gallery_size": gallery_size,
        "author": author,
        "posted_at": posted_at,
        "captured_at": captured_at,
        "sources": sources,
        "no_media": no_media,
        "resolved_kind": resolved_kind,
        "permalink": f"https://www.reddit.com/comments/{post_id}/",
    }


@dataclass(frozen=True)
class Capture:
    path: Path
    captured_at: str
    starts_at_top: bool
    skipped_indices: tuple[int, ...]
    unidentified_count: int
    posts: list[dict]
    internal_gaps: tuple[tuple[str, str], ...]
    contiguous_runs: tuple[tuple[str, ...], ...]


def compute_continuity(posts, skipped_indices):
    """Split posts into maximal gap-free runs and return (internal_gaps, contiguous_runs)."""
    skipped_set = set(skipped_indices)
    internal_gaps = []
    runs = []
    current_run = [posts[0]["post_id"]]
    for prev, nxt in zip(posts, posts[1:]):
        prev_idx = prev["feed_index"]
        next_idx = nxt["feed_index"]
        contiguous = (
            prev_idx is not None
            and next_idx is not None
            and all(slot in skipped_set for slot in range(prev_idx + 1, next_idx))
        )
        if contiguous:
            current_run.append(nxt["post_id"])
        else:
            internal_gaps.append((prev["post_id"], nxt["post_id"]))
            runs.append(tuple(current_run))
            current_run = [nxt["post_id"]]
    runs.append(tuple(current_run))
    return tuple(internal_gaps), tuple(runs)


def load_capture(path):
    """Load and validate a Capture Contract v1 JSON file."""
    path = Path(path)
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as error:
        raise CaptureError(f"{path}: {error}") from error

    if not isinstance(raw, dict):
        raise CaptureError(f"{path}: capture root must be a JSON object")

    version = raw.get("schema_version")
    if type(version) is not int or version != SCHEMA_VERSION:
        raise CaptureError(f"{path}: unsupported schema_version {version!r} (expected {SCHEMA_VERSION})")

    if raw.get("source") != CAPTURE_SOURCE:
        raise CaptureError(f"{path}: unsupported source {raw.get('source')!r} (expected {CAPTURE_SOURCE!r})")

    captured_at = utc_timestamp(raw.get("captured_at"))
    if not captured_at:
        raise CaptureError(f"{path}: captured_at must be a timezone-aware ISO-8601 timestamp")

    starts_at_top = raw.get("starts_at_top")
    if type(starts_at_top) is not bool:
        raise CaptureError(f"{path}: starts_at_top must be a boolean")

    raw_skipped = raw.get("skipped_indices")
    if not isinstance(raw_skipped, list) or not all(_is_non_negative_int(item) for item in raw_skipped):
        raise CaptureError(f"{path}: skipped_indices must be a list of non-negative integers")
    if len(set(raw_skipped)) != len(raw_skipped):
        raise CaptureError(f"{path}: skipped_indices must not contain duplicates")
    skipped_indices = tuple(sorted(raw_skipped))
    skipped_set = set(skipped_indices)

    unidentified_count = raw.get("unidentified_count")
    if not _is_non_negative_int(unidentified_count):
        raise CaptureError(f"{path}: unidentified_count must be a non-negative integer")

    raw_posts = raw.get("posts")
    if not isinstance(raw_posts, list) or not raw_posts:
        raise CaptureError(f"{path}: posts must be a non-empty list")

    seen_ids = set()
    posts = []
    last_index = None
    seen_null_index = False
    for idx, entry in enumerate(raw_posts):
        try:
            post = _validate_post(entry, idx, captured_at, seen_ids, skipped_set)
        except CaptureError as error:
            raise CaptureError(f"{path}: {error}") from error
        feed_index = post["feed_index"]
        if feed_index is None:
            seen_null_index = True
        else:
            if seen_null_index:
                raise CaptureError(f"{path}: posts with null feed_index must appear after indexed posts")
            if last_index is not None and feed_index <= last_index:
                raise CaptureError(f"{path}: feed_index values must be strictly increasing (got {feed_index} after {last_index})")
            last_index = feed_index
        posts.append(post)

    first_index = posts[0]["feed_index"]
    expected_top = first_index is not None and all(slot in skipped_set for slot in range(first_index))
    if starts_at_top != expected_top:
        raise CaptureError(
            f"{path}: starts_at_top is {starts_at_top}, but first feed_index={first_index} "
            f"and skipped_indices imply {expected_top}"
        )

    internal_gaps, contiguous_runs = compute_continuity(posts, skipped_indices)
    return Capture(
        path=path,
        captured_at=captured_at,
        starts_at_top=starts_at_top,
        skipped_indices=skipped_indices,
        unidentified_count=unidentified_count,
        posts=posts,
        internal_gaps=internal_gaps,
        contiguous_runs=contiguous_runs,
    )


def load_captures(paths):
    """Load multiple Capture Contract v1 files and merge unique posts in order."""
    captures = [load_capture(path) for path in paths]
    merged = {}
    for capture in captures:
        for post in capture.posts:
            merged.setdefault(post["post_id"], post)
    return captures, list(merged.values())


def create_coverage_tables(db):
    """Create coverage_state and coverage_gaps tables if absent."""
    with db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS coverage_state ("
            "id INTEGER PRIMARY KEY CHECK (id = 1), "
            "latest_top_post_id TEXT NOT NULL, "
            "captured_at TEXT NOT NULL)"
        )
        db.execute(
            "CREATE TABLE IF NOT EXISTS coverage_gaps ("
            "newer_post_id TEXT NOT NULL, "
            "older_post_id TEXT NOT NULL, "
            "opened_at TEXT NOT NULL, "
            "source_capture TEXT NOT NULL, "
            "reason TEXT NOT NULL, "
            "PRIMARY KEY (newer_post_id, older_post_id))"
        )


def get_coverage_state(db):
    create_coverage_tables(db)
    row = db.execute("SELECT latest_top_post_id, captured_at FROM coverage_state WHERE id = 1").fetchone()
    return row if row else None


def set_coverage_state(db, post_id, captured_at):
    create_coverage_tables(db)
    with db:
        db.execute(
            "INSERT OR REPLACE INTO coverage_state (id, latest_top_post_id, captured_at) VALUES (1, ?, ?)",
            (post_id, captured_at),
        )


def list_open_gaps(db):
    create_coverage_tables(db)
    return db.execute(
        "SELECT newer_post_id, older_post_id, opened_at, source_capture, reason "
        "FROM coverage_gaps ORDER BY opened_at, newer_post_id, older_post_id"
    ).fetchall()


@dataclass(frozen=True)
class CoverageUpdate:
    previous_top: str | None
    new_top: str | None
    advanced_top: bool
    historical: bool
    opened_gaps: tuple[tuple[str, str, str], ...]
    closed_gaps: tuple[tuple[str, str], ...]
    shrunk_gaps: tuple[tuple[tuple[str, str], tuple[str, str]], ...]
    open_gaps: tuple[tuple[str, str, str, str, str], ...]


def record_capture_coverage(db, capture):
    """Update coverage_state and coverage_gaps in archive.sqlite3 from a processed Capture."""
    create_coverage_tables(db)
    prior_state = get_coverage_state(db)
    previous_top = prior_state[0] if prior_state else None
    previous_captured_at = prior_state[1] if prior_state else None
    historical = bool(previous_captured_at and capture.captured_at < previous_captured_at)

    existing_rows = list_open_gaps(db)
    closed_gaps = []
    shrunk_gaps = []
    surviving = {}

    post_ids = {post["post_id"] for post in capture.posts}
    post_positions = {post["post_id"]: idx for idx, post in enumerate(capture.posts)}

    for newer_id, older_id, opened_at, source_capture, reason in existing_rows:
        if capture.unidentified_count > 0:
            surviving[(newer_id, older_id)] = (opened_at, source_capture, reason)
            continue
        # Guard against an anchor post being unsaved and re-saved above the newer anchor.
        if newer_id in post_positions and older_id in post_positions and post_positions[newer_id] > post_positions[older_id]:
            surviving[(newer_id, older_id)] = (opened_at, source_capture, reason)
            continue

        cur_newer, cur_older = newer_id, older_id
        resolved = False
        for run_index, run in enumerate(capture.contiguous_runs):
            positions = {pid: idx for idx, pid in enumerate(run)}
            if cur_newer in positions and cur_older in positions and positions[cur_newer] < positions[cur_older]:
                resolved = True
                break
            # A top-of-feed contiguous run reaching older_id proves no saved posts are missing above older_id
            # (handles the case where cur_newer was unsaved between captures, while guarding against older_id
            # being re-saved at slot 0).
            if (
                capture.starts_at_top
                and not historical
                and run_index == 0
                and cur_older in positions
                and positions[cur_older] > 0
                and (cur_newer not in post_positions or post_positions[cur_newer] < post_positions[cur_older])
            ):
                resolved = True
                break
            if cur_newer in positions and positions[cur_newer] < len(run) - 1:
                cur_newer = run[-1]
            if cur_older in positions and positions[cur_older] > 0:
                cur_older = run[0]
            if cur_newer == cur_older:
                resolved = True
                break

        if resolved:
            closed_gaps.append((newer_id, older_id))
        else:
            if (cur_newer, cur_older) != (newer_id, older_id):
                shrunk_gaps.append(((newer_id, older_id), (cur_newer, cur_older)))
            surviving.setdefault((cur_newer, cur_older), (opened_at, source_capture, reason))

    opened_gaps = []
    source_name = capture.path.name

    # When advancing from a known previous top post that appears in this capture,
    # only internal gaps above that overlap point represent uncaptured new posts.
    overlap_index = None
    if capture.starts_at_top and not historical and previous_top in post_positions:
        overlap_index = post_positions[previous_top]

    for gap_newer, gap_older in capture.internal_gaps:
        if overlap_index is not None and post_positions[gap_newer] >= overlap_index:
            continue
        if (gap_newer, gap_older) not in surviving:
            reason = f"internal feed gap between {gap_newer} and {gap_older}"
            surviving[(gap_newer, gap_older)] = (capture.captured_at, source_name, reason)
            opened_gaps.append((gap_newer, gap_older, reason))

    advanced_top = False
    new_top = previous_top
    if capture.starts_at_top and not historical:
        if previous_top and previous_top not in post_ids:
            bottom_id = capture.posts[-1]["post_id"]
            if (bottom_id, previous_top) not in surviving:
                reason = f"capture did not overlap previous top post {previous_top}"
                surviving[(bottom_id, previous_top)] = (capture.captured_at, source_name, reason)
                opened_gaps.append((bottom_id, previous_top, reason))
        new_top = capture.posts[0]["post_id"]
        advanced_top = True

    with db:
        db.execute("DELETE FROM coverage_gaps")
        db.executemany(
            "INSERT INTO coverage_gaps (newer_post_id, older_post_id, opened_at, source_capture, reason) "
            "VALUES (?, ?, ?, ?, ?)",
            [
                (n_id, o_id, opened_at, src, rsn)
                for (n_id, o_id), (opened_at, src, rsn) in sorted(surviving.items())
            ],
        )
        if advanced_top:
            db.execute(
                "INSERT OR REPLACE INTO coverage_state (id, latest_top_post_id, captured_at) VALUES (1, ?, ?)",
                (new_top, capture.captured_at),
            )

    return CoverageUpdate(
        previous_top=previous_top,
        new_top=new_top,
        advanced_top=advanced_top,
        historical=historical,
        opened_gaps=tuple(opened_gaps),
        closed_gaps=tuple(closed_gaps),
        shrunk_gaps=tuple(shrunk_gaps),
        open_gaps=tuple(list_open_gaps(db)),
    )
