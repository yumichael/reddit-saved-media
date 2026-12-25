"""Capture Contract v1 (JSON) validation and archive coverage/gap ledger."""

from dataclasses import dataclass
from datetime import datetime, timezone
import json
from pathlib import Path
import re
from urllib.parse import urlsplit

from reddit_saved_fs import atomic_write


SCHEMA_VERSION = 1
CAPTURE_SOURCE = "reddit-saved"
ANCHOR_WINDOW_SIZE = 10
MAX_GALLERY_SIZE = 1000
POST_ID_RE = re.compile(r"^[a-z0-9]+$", re.ASCII)
POST_REF_RE = re.compile(r"^(?:t3_)?([a-z0-9]+)$", re.IGNORECASE | re.ASCII)
POST_PATH_RE = re.compile(
    r"^/(?:(?:r|u|user)/[A-Za-z0-9_-]+/)?(?:comments|gallery)/([a-z0-9]+)(?:/|$)",
    re.IGNORECASE | re.ASCII,
)
REDDIT_HOSTS = frozenset({"reddit.com", "www.reddit.com", "old.reddit.com", "new.reddit.com"})
AUTHOR_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
SOURCE_KINDS = frozenset({"image", "dash", "hls"})


def parse_post_id(value):
    """Extract a lowercase Reddit base-36 post ID from a bare ID, t3_ fullname, or Reddit URL."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    if match := POST_REF_RE.fullmatch(text):
        return match[1].lower()
    try:
        url = urlsplit(text)
        _ = url.port
    except ValueError:
        return None
    if url.scheme not in {"", "http", "https"} or url.username or url.password:
        return None
    host = (url.hostname or "").lower()
    if (url.scheme or text.startswith("//")) and not host:
        return None
    if host == "redd.it":
        if match := POST_REF_RE.fullmatch(url.path.strip("/")):
            return match[1].lower()
        return None
    if host and host not in REDDIT_HOSTS:
        return None
    if match := POST_PATH_RE.match(url.path):
        return match[1].lower()
    return None


def read_picture_only_ids(path):
    """Read picture-only-posts.txt, ignoring comments and normalizing IDs/URLs.

    Returns (valid_ids_set, invalid_tokens_list).
    """
    path = Path(path)
    if not path.is_file():
        return set(), []
    valid = set()
    invalid = []
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if not line:
            continue
        for token in line.split():
            post_id = parse_post_id(token)
            if post_id:
                valid.add(post_id)
            else:
                invalid.append(token)
    return valid, invalid


def write_picture_only_ids(path, post_ids):
    """Atomically write sorted unique lowercase post IDs to picture-only-posts.txt."""
    normalized = sorted({pid.lower() for pid in post_ids})
    content = ("\n".join(normalized) + "\n") if normalized else ""
    atomic_write(Path(path), content, 0o600)


def update_picture_only_file(path, *, add=(), remove=()):
    """Update picture-only-posts.txt while preserving existing lines and # comments.

    Returns (changed, final_ids_set). Assumes callers have already validated that the
    existing file has no unrecognized tokens.
    """
    path = Path(path)
    add_ids = {pid.lower() for pid in add}
    remove_ids = {pid.lower() for pid in remove}
    if not path.is_file():
        final_ids = add_ids - remove_ids
        if not final_ids:
            return False, set()
        write_picture_only_ids(path, final_ids)
        return True, final_ids

    original_text = path.read_text(encoding="utf-8")
    lines = original_text.splitlines()
    existing_ids = set()
    new_lines = []
    changed = False

    for raw_line in lines:
        code_part, sep, comment_part = raw_line.partition("#")
        stripped = code_part.strip()
        if not stripped:
            new_lines.append(raw_line)
            continue
        tokens = stripped.split()
        kept_tokens = []
        removed_any = False
        for token in tokens:
            pid = parse_post_id(token)
            if pid and pid in remove_ids:
                removed_any = True
                changed = True
            else:
                kept_tokens.append(token)
                if pid:
                    existing_ids.add(pid)
        if not removed_any:
            new_lines.append(raw_line)
        elif kept_tokens:
            suffix = f" #{comment_part}" if sep else ""
            new_lines.append(" ".join(kept_tokens) + suffix)

    to_append = sorted((add_ids - remove_ids) - existing_ids)
    if to_append:
        new_lines.extend(to_append)
        existing_ids.update(to_append)
        changed = True

    if changed:
        content = ("\n".join(new_lines) + "\n") if new_lines else ""
        atomic_write(path, content, 0o600)
    return changed, existing_ids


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
    if not _is_non_negative_int(gallery_size) or gallery_size > MAX_GALLERY_SIZE:
        raise CaptureError(f"posts[{index}].gallery_size must be an integer between 0 and {MAX_GALLERY_SIZE}")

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
        if not isinstance(src_kind, str) or src_kind not in SOURCE_KINDS:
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
            "captured_at TEXT NOT NULL, "
            "anchor_ids TEXT NOT NULL DEFAULT '[]')"
        )
        state_columns = {row[1] for row in db.execute("PRAGMA table_info(coverage_state)")}
        if "anchor_ids" not in state_columns:
            db.execute("ALTER TABLE coverage_state ADD COLUMN anchor_ids TEXT NOT NULL DEFAULT '[]'")
        db.execute(
            "CREATE TABLE IF NOT EXISTS coverage_gaps ("
            "newer_post_id TEXT NOT NULL, "
            "older_post_id TEXT NOT NULL, "
            "opened_at TEXT NOT NULL, "
            "source_capture TEXT NOT NULL, "
            "reason TEXT NOT NULL, "
            "older_anchors TEXT NOT NULL DEFAULT '[]', "
            "PRIMARY KEY (newer_post_id, older_post_id))"
        )
        gap_columns = {row[1] for row in db.execute("PRAGMA table_info(coverage_gaps)")}
        if "older_anchors" not in gap_columns:
            db.execute("ALTER TABLE coverage_gaps ADD COLUMN older_anchors TEXT NOT NULL DEFAULT '[]'")


def parse_anchor_list(raw, fallback_id):
    try:
        parsed = json.loads(raw) if raw else []
    except ValueError:
        parsed = []
    if not isinstance(parsed, list):
        parsed = []
    anchors = tuple(
        dict.fromkeys(a for a in parsed if isinstance(a, str) and POST_ID_RE.fullmatch(a))
    )
    if not anchors:
        return (fallback_id,)
    if fallback_id and fallback_id not in anchors:
        return (fallback_id, *anchors)
    return anchors


def get_coverage_state(db):
    create_coverage_tables(db)
    row = db.execute(
        "SELECT latest_top_post_id, captured_at, anchor_ids FROM coverage_state WHERE id = 1"
    ).fetchone()
    if not row:
        return None
    latest_top, captured_at, raw_anchors = row
    anchors = parse_anchor_list(raw_anchors, latest_top)
    if anchors[0] != latest_top:
        anchors = (latest_top, *(a for a in anchors if a != latest_top))
    return latest_top, captured_at, anchors


def set_coverage_state(db, post_id, captured_at, anchor_ids=None):
    create_coverage_tables(db)
    anchors = list(dict.fromkeys(anchor_ids)) if anchor_ids else [post_id]
    if anchors[0] != post_id:
        anchors = [post_id, *(a for a in anchors if a != post_id)]
    with db:
        db.execute(
            "INSERT OR REPLACE INTO coverage_state (id, latest_top_post_id, captured_at, anchor_ids) "
            "VALUES (1, ?, ?, ?)",
            (post_id, captured_at, json.dumps(anchors[:ANCHOR_WINDOW_SIZE])),
        )


def list_open_gaps(db):
    create_coverage_tables(db)
    return db.execute(
        "SELECT newer_post_id, older_post_id, opened_at, source_capture, reason "
        "FROM coverage_gaps ORDER BY opened_at, newer_post_id, older_post_id"
    ).fetchall()


def _find_overlap_index(post_positions, anchor_ids):
    """Return the confirming post index if at least two anchor_ids appear in recorded order, else None."""
    if len(anchor_ids) < 2:
        return None
    matched = [
        (anchor_idx, post_positions[aid])
        for anchor_idx, aid in enumerate(anchor_ids)
        if aid in post_positions
    ]
    best = None
    for i, (ai1, pos1) in enumerate(matched):
        for ai2, pos2 in matched[i + 1:]:
            if ai1 < ai2 and pos1 < pos2:
                if best is None or pos2 < best:
                    best = pos2
    return best


def _gap_closed_by_run(run, newer_id, older_id, older_anchors):
    """Return True if a contiguous run bridges newer_id to older_id or two surviving ordered anchors."""
    positions = {pid: idx for idx, pid in enumerate(run)}
    if newer_id not in positions:
        return False
    newer_pos = positions[newer_id]
    if older_id in positions and newer_pos < positions[older_id]:
        return True
    if len(older_anchors) >= 2:
        matched = [
            (anchor_idx, positions[aid])
            for anchor_idx, aid in enumerate(older_anchors)
            if aid in positions and positions[aid] >= newer_pos
        ]
        for i, (ai1, pos1) in enumerate(matched):
            for ai2, pos2 in matched[i + 1:]:
                if ai1 < ai2 and pos1 < pos2:
                    return True
    return False


@dataclass(frozen=True)
class CoverageUpdate:
    previous_top: str | None
    new_top: str | None
    advanced_top: bool
    historical: bool
    opened_gaps: tuple[tuple[str, str, str], ...]
    closed_gaps: tuple[tuple[str, str], ...]
    open_gaps: tuple[tuple[str, str, str, str, str], ...]


def record_capture_coverage(db, capture):
    """Update coverage_state and coverage_gaps in archive.sqlite3 from a processed Capture."""
    create_coverage_tables(db)
    prior_state = get_coverage_state(db)
    previous_top = prior_state[0] if prior_state else None
    previous_captured_at = prior_state[1] if prior_state else None
    previous_anchors = prior_state[2] if prior_state else ()
    historical = bool(previous_captured_at and capture.captured_at < previous_captured_at)

    existing_rows = db.execute(
        "SELECT newer_post_id, older_post_id, opened_at, source_capture, reason, older_anchors "
        "FROM coverage_gaps ORDER BY opened_at, newer_post_id, older_post_id"
    ).fetchall()
    closed_gaps = []
    surviving = {}

    post_ids = {post["post_id"] for post in capture.posts}
    post_positions = {post["post_id"]: idx for idx, post in enumerate(capture.posts)}

    # Close existing gaps only on direct contiguous-run evidence from a clean capture at least as recent as opened_at.
    for newer_id, older_id, opened_at, source_capture, reason, raw_older_anchors in existing_rows:
        older_anchors = parse_anchor_list(raw_older_anchors, older_id)
        resolved = False
        if capture.unidentified_count == 0 and capture.captured_at >= opened_at:
            for run in capture.contiguous_runs:
                if _gap_closed_by_run(run, newer_id, older_id, older_anchors):
                    resolved = True
                    break
        if resolved:
            closed_gaps.append((newer_id, older_id))
        else:
            surviving[(newer_id, older_id)] = (opened_at, source_capture, reason, older_anchors)

    opened_gaps = []
    source_name = capture.path.name
    overlap_index = None
    if capture.starts_at_top and not historical and previous_anchors:
        overlap_index = _find_overlap_index(post_positions, previous_anchors)

    # Record all internal gaps on non-historical captures (matching top anchors does not prove older history was covered).
    if not historical:
        for gap_newer, gap_older in capture.internal_gaps:
            if (gap_newer, gap_older) not in surviving:
                reason = f"internal feed gap between {gap_newer} and {gap_older}"
                surviving[(gap_newer, gap_older)] = (capture.captured_at, source_name, reason, (gap_older,))
                opened_gaps.append((gap_newer, gap_older, reason))

    advanced_top = False
    new_top = previous_top
    new_anchors = None
    # Keep the previous baseline when unidentified cards remain so coverage uncertainty is not lost.
    if capture.starts_at_top and not historical and capture.unidentified_count == 0:
        if previous_anchors and overlap_index is None:
            bottom_id = capture.posts[-1]["post_id"]
            # Only open an overlap gap toward an anchor absent from this capture (never a reversed gap).
            target_anchor = next((aid for aid in previous_anchors if aid not in post_ids), None)
            if target_anchor:
                if (bottom_id, target_anchor) not in surviving:
                    reason = f"capture did not confirm overlap with prior anchor {target_anchor}"
                    surviving[(bottom_id, target_anchor)] = (
                        capture.captured_at,
                        source_name,
                        reason,
                        tuple(previous_anchors),
                    )
                    opened_gaps.append((bottom_id, target_anchor, reason))
                new_top = capture.posts[0]["post_id"]
                new_anchors = [post["post_id"] for post in capture.posts[:ANCHOR_WINDOW_SIZE]]
                advanced_top = True
            elif len(previous_anchors) == 1 and len(capture.posts) >= 2 and bottom_id == previous_anchors[0]:
                # Singleton baseline upgraded by a multi-post capture ending at that anchor.
                new_top = capture.posts[0]["post_id"]
                new_anchors = [post["post_id"] for post in capture.posts[:ANCHOR_WINDOW_SIZE]]
                advanced_top = True
        else:
            new_top = capture.posts[0]["post_id"]
            new_anchors = [post["post_id"] for post in capture.posts[:ANCHOR_WINDOW_SIZE]]
            advanced_top = True

    with db:
        db.execute("DELETE FROM coverage_gaps")
        db.executemany(
            "INSERT INTO coverage_gaps (newer_post_id, older_post_id, opened_at, source_capture, reason, older_anchors) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            [
                (n_id, o_id, opened_at, src, rsn, json.dumps(list(anchors)))
                for (n_id, o_id), (opened_at, src, rsn, anchors) in sorted(surviving.items())
            ],
        )
        if advanced_top:
            db.execute(
                "INSERT OR REPLACE INTO coverage_state (id, latest_top_post_id, captured_at, anchor_ids) "
                "VALUES (1, ?, ?, ?)",
                (new_top, capture.captured_at, json.dumps(new_anchors)),
            )

    return CoverageUpdate(
        previous_top=previous_top,
        new_top=new_top,
        advanced_top=advanced_top,
        historical=historical,
        opened_gaps=tuple(opened_gaps),
        closed_gaps=tuple(closed_gaps),
        open_gaps=tuple(list_open_gaps(db)),
    )
