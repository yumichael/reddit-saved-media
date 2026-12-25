"""Parse locally saved Reddit HTML captures in listing order."""

from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
import re
from urllib.parse import urlsplit


POST_ID = re.compile(r"(?:t3_)?([a-z0-9]+)", re.IGNORECASE)
POST_PATH = re.compile(
    r"^/(?:(r|u|user)/([a-zA-Z0-9_]+)/)?(?:comments|gallery)/([a-z0-9]+)(?:/|$)",
    re.IGNORECASE,
)
REDDIT_HOSTS = {"reddit.com", "www.reddit.com", "old.reddit.com", "new.reddit.com"}
CAPTURE_NAME = re.compile(r"reddit-saved-(\d{4}-\d\d-\d\d)T(\d\d)-(\d\d)-(\d\d)-(\d+)Z\.html")
IMAGE_EXT = re.compile(r"\.(?:jpe?g|png|gif|webp|avif)$", re.IGNORECASE)


def utc_timestamp(value):
    try:
        date = datetime.fromisoformat(value or "")
    except ValueError:
        return ""
    return date.astimezone(timezone.utc).isoformat() if date.tzinfo else ""


def post_reference(value):
    if match := POST_ID.fullmatch(value):
        return match[1].lower(), None
    url = urlsplit(value)
    if url.hostname == "redd.it" and (match := POST_ID.fullmatch(url.path.strip("/"))):
        return match[1].lower(), None
    if url.hostname and url.hostname not in REDDIT_HOSTS:
        return None, None
    if match := POST_PATH.match(url.path):
        prefix, owner, post_id = match.groups()
        if owner and prefix and prefix.lower() in {"u", "user"}:
            return post_id.lower(), f"u_{owner}"
        return post_id.lower(), owner
    return None, None


def normalize_subreddit(raw, fallback=""):
    name = raw or fallback or ""
    if name.startswith("r/"):
        return name[2:]
    if name.startswith("u/"):
        return f"u_{name[2:]}"
    if name.startswith("user/"):
        return f"u_{name[5:]}"
    return name


def _has_direct_media_url(url):
    parts = urlsplit(url or "")
    if parts.scheme != "https" or parts.fragment:
        return False
    if parts.netloc in {"i.redd.it", "i.imgur.com"} and not parts.query and IMAGE_EXT.search(parts.path):
        return True
    if parts.netloc == "v.redd.it":
        if re.fullmatch(r"/[A-Za-z0-9]+/?", parts.path) and not parts.query:
            return True
        if parts.path.endswith((".mpd", ".m3u8")):
            return True
    return False


def _media_completeness(post):
    if post.no_media and not post.sources and not post.gallery_size and not _has_direct_media_url(post.content_url):
        return 2
    if post.gallery_size > 0:
        positions = {item["index"] for item in post.sources if item.get("index")}
        if positions == set(range(1, post.gallery_size + 1)):
            return 2
        return 1 if positions else 0
    if post.sources or _has_direct_media_url(post.content_url):
        return 2
    return 0


def merge_post_media(primary, fallback):
    """Keep primary's listing metadata while backfilling richer media or post fields from fallback."""
    updates = {}
    if not primary.author and fallback.author:
        updates["author"] = fallback.author
    if not primary.posted_at and fallback.posted_at:
        updates["posted_at"] = fallback.posted_at
    if not primary.subreddit and fallback.subreddit:
        updates["subreddit"] = fallback.subreddit
    if not primary.title and fallback.title:
        updates["title"] = fallback.title
    if _media_completeness(fallback) > _media_completeness(primary):
        updates.update(
            content_url=fallback.content_url,
            sources=[dict(item) for item in fallback.sources],
            gallery_size=fallback.gallery_size,
            resolved_kind=fallback.resolved_kind or primary.resolved_kind,
            no_media=fallback.no_media,
        )
        if not primary.kind and fallback.kind:
            updates["kind"] = fallback.kind
    return replace(primary, **updates) if updates else primary


@dataclass
class Post:
    post_id: str
    subreddit: str
    title: str
    feed_index: int | None
    kind: str
    content_url: str
    gallery_size: int
    author: str
    posted_at: str
    captured_at: str
    sources: list[dict] = field(default_factory=list)
    no_media: bool = False
    resolved_kind: str = ""

    @property
    def permalink(self):
        return f"https://www.reddit.com/comments/{self.post_id}/"

    def to_plan_dict(self):
        return asdict(self) | {"permalink": self.permalink}


@dataclass
class Capture:
    path: Path
    posts: list[Post]
    skipped_indices: frozenset[int]

    def by_id(self):
        result = {}
        for post in self.posts:
            result.setdefault(post.post_id, post)
        return result


@dataclass
class StitchedPlan:
    chain: list[Capture]
    extra_captures: list[Capture]
    superseded: list[Capture]
    selected: list[Post]
    complete_capture: list[Post]


class SavedPage(HTMLParser):
    def __init__(self):
        super().__init__()
        self.posts = []
        self.unidentified = 0
        self.card = None
        self.captured_at = ""
        self.skipped_indices = set()

    def handle_starttag(self, tag, attrs):
        fields = dict(attrs)
        if tag == "html":
            self.captured_at = utc_timestamp(fields.get("data-captured-at"))
            raw_skipped = fields.get("data-skipped-indices") or ""
            for token in raw_skipped.split(","):
                token = token.strip()
                if token.isdecimal():
                    self.skipped_indices.add(int(token))
        if tag == "a" and self.card and (media := fields.get("data-reddit-media")):
            index = fields.get("data-gallery-index") or "0"
            if index.isdecimal() and fields.get("href"):
                self.card.sources.append({"kind": media, "index": int(index), "url": fields["href"]})
            return
        classes = (fields.get("class") or "").split()
        modern = tag == "shreddit-post"
        old = tag == "div" and {"thing", "link"}.issubset(classes)
        if not (modern or old):
            return
        self.card = None
        if fields.get("is-promoted") not in (None, "false") or any(
            css_class in classes for css_class in ("promoted", "promotedlink")
        ):
            idx = fields.get("feedindex") or ""
            if idx.isdecimal():
                self.skipped_indices.add(int(idx))
            return

        post_id, _ = post_reference(fields.get("post-id") or fields.get("data-fullname") or "")
        link_id, link_subreddit = post_reference(
            fields.get("permalink") or fields.get("data-permalink") or ""
        )
        if (not post_id and not link_id) or (post_id and link_id and post_id != link_id):
            self.unidentified += 1
            return
        subreddit = normalize_subreddit(
            fields.get("subreddit-prefixed-name") or fields.get("data-subreddit") or "",
            link_subreddit or "",
        )
        title = " ".join((fields.get("post-title") or fields.get("data-title") or "").split())
        index = fields.get("feedindex") or ""
        size = fields.get("data-gallery-size") or ""
        author = (fields.get("author") or fields.get("data-author") or "").removeprefix("u/")
        if author != "[deleted]" and not re.fullmatch(r"[A-Za-z0-9_-]{1,32}", author):
            author = ""
        post = Post(
            post_id or link_id, subreddit, title, int(index) if index.isdecimal() else None,
            fields.get("post-type") or "", fields.get("content-href") or "",
            int(size) if size.isdecimal() else 0,
            author, utc_timestamp(fields.get("created-timestamp")), self.captured_at,
            no_media=fields.get("data-no-media") == "true",
            resolved_kind=fields.get("data-resolved-post-type") or "",
        )
        self.posts.append(post)
        if modern:
            self.card = post

    def handle_endtag(self, tag):
        if tag == "shreddit-post":
            self.card = None


def read_capture(path):
    """Parse one HTML capture file and return a validated Capture object."""
    path = Path(path)
    page = SavedPage()
    page.feed(path.read_text(encoding="utf-8-sig"))
    page.close()
    if page.unidentified:
        raise ValueError(f"{path}: couldn't identify {page.unidentified} post card(s)")
    if not page.posts:
        raise ValueError(f"{path}: no Reddit post cards found")
    captured_at = ""
    if match := CAPTURE_NAME.fullmatch(path.name):
        day, hour, minute, second, millis = match.groups()
        captured_at = utc_timestamp(f"{day}T{hour}:{minute}:{second}.{millis}Z")
    deduped = []
    seen = set()
    for post in page.posts:
        post.captured_at = post.captured_at or captured_at
        if post.post_id not in seen:
            seen.add(post.post_id)
            deduped.append(post)
    return Capture(path=path, posts=deduped, skipped_indices=frozenset(page.skipped_indices))


def starts_at_top(capture):
    """Return True if the capture begins at feed position 1 (allowing skipped top slots)."""
    if not capture.posts:
        return False
    first_index = capture.posts[0].feed_index
    if first_index is None or first_index <= 1:
        return True
    return all(i in capture.skipped_indices for i in range(1, first_index))


def has_unexplained_gaps(posts, skipped_indices=frozenset()):
    """Return True if integer feed indices in posts have gaps not explained by skipped_indices."""
    indices = [post.feed_index for post in posts]
    if not indices or not all(isinstance(index, int) for index in indices):
        return False
    if any(b <= a for a, b in zip(indices, indices[1:])):
        return True
    present = set(indices) | set(skipped_indices)
    return any(i not in present for i in range(indices[0], indices[-1] + 1))


def merge_captures(captures):
    """Merge posts across captures (newest first), preserving newest order and best media metadata."""
    merged = {}
    for capture in captures:
        for post in capture.posts:
            if post.post_id not in merged:
                merged[post.post_id] = post
            else:
                merged[post.post_id] = merge_post_media(merged[post.post_id], post)
    return merged


def stitch_captures(ordered_captures, cutoff, *, validate_gaps=False):
    """Build a continuous newest-first capture chain to cutoff, preserving extra posts and media metadata."""
    if not ordered_captures:
        raise ValueError("no captures provided")
    cutoff_id, _ = post_reference(cutoff)
    if not cutoff_id:
        raise ValueError(f"invalid cutoff reference: {cutoff}")

    newest = ordered_captures[0]
    if not starts_at_top(newest):
        first_index = newest.posts[0].feed_index
        raise ValueError(
            f"{newest.path.name} starts at feed position {first_index}; start from the top of Saved."
        )

    gap_error = None

    def search(order_idx, start_pos, seen_ids):
        nonlocal gap_error
        current = ordered_captures[order_idx]
        ids = [post.post_id for post in current.posts]
        tail_ids = ids[start_pos:]
        if cutoff_id in tail_ids:
            cutoff_pos = ids.index(cutoff_id, start_pos)
            segment = current.posts[start_pos:cutoff_pos + 1]
            if validate_gaps and has_unexplained_gaps(segment, current.skipped_indices):
                gap_error = f"{current.path.name} has gaps before the cutoff. Kept the existing cutoff."
                return None
            return [(current, segment)]

        tail_set = set(tail_ids)
        expanded_seen = seen_ids | tail_set
        for cand_idx in range(order_idx + 1, len(ordered_captures)):
            candidate = ordered_captures[cand_idx]
            cand_ids = [post.post_id for post in candidate.posts]
            overlap_idx = next((i for i, pid in enumerate(cand_ids) if pid in tail_set), None)
            if overlap_idx is None:
                continue
            cand_after = cand_ids[overlap_idx + 1:]
            # Skip candidates whose remaining tail adds no unseen posts and does not reach cutoff.
            if not cand_after or (cutoff_id not in cand_after and all(pid in expanded_seen for pid in cand_after)):
                continue
            overlap_id = cand_ids[overlap_idx]
            overlap_pos = ids.index(overlap_id, start_pos)
            segment = current.posts[start_pos:overlap_pos + 1]
            if validate_gaps and has_unexplained_gaps(segment, current.skipped_indices):
                gap_error = f"{current.path.name} has gaps before the cutoff. Kept the existing cutoff."
                continue
            rest = search(cand_idx, overlap_idx, seen_ids | {p.post_id for p in segment})
            if rest is not None:
                return [(current, segment), *rest]
        return None

    segments = search(0, 0, set())
    if segments is None:
        if gap_error:
            raise ValueError(gap_error)
        raise ValueError(
            f"Cutoff post {cutoff_id} is absent or pending captures do not overlap continuously."
        )

    merged_all = merge_captures(ordered_captures)
    chain = [cap for cap, _ in segments]
    chain_paths = {cap.path for cap in chain}

    selected_ids = []
    seen_selected = set()
    covered_ids = set()
    for _, seg in segments:
        for post in seg:
            covered_ids.add(post.post_id)
            if post.post_id == cutoff_id:
                break
            if post.post_id not in seen_selected:
                seen_selected.add(post.post_id)
                selected_ids.append(post.post_id)

    extra_captures = []
    superseded = []
    for cap in ordered_captures:
        if cap.path in chain_paths:
            continue
        cap_ids = [post.post_id for post in cap.posts]
        relevant = cap_ids[:cap_ids.index(cutoff_id)] if cutoff_id in cap_ids else cap_ids
        uncovered = [pid for pid in relevant if pid not in covered_ids and pid not in seen_selected]
        if uncovered:
            extra_captures.append(cap)
            for pid in uncovered:
                seen_selected.add(pid)
                selected_ids.append(pid)
        else:
            superseded.append(cap)

    selected = [merged_all[pid] for pid in selected_ids]
    complete_capture = list(merged_all.values())
    return StitchedPlan(
        chain=chain,
        extra_captures=extra_captures,
        superseded=superseded,
        selected=selected,
        complete_capture=complete_capture,
    )


def read_media_plan(paths, cutoff=None, *, report=None):
    """Parse one or more HTML captures (newest first) into plan dicts, optionally stitched to cutoff."""
    captures = [read_capture(path) for path in paths]
    if report is not None:
        for capture in captures:
            indices = sorted({post.feed_index for post in capture.posts if post.feed_index is not None})
            coverage = ""
            if indices:
                covered = set(indices) | set(capture.skipped_indices)
                gaps = sum(1 for i in range(indices[0], indices[-1] + 1) if i not in covered)
                coverage = f", feed positions {indices[0]}–{indices[-1]} ({gaps} gap(s))"
            report(f"{capture.path}: {len(capture.posts)} post(s){coverage}")

    if cutoff:
        plan = stitch_captures(captures, cutoff, validate_gaps=False)
        return [post.to_plan_dict() for post in plan.selected]
    merged = merge_captures(captures)
    return [post.to_plan_dict() for post in merged.values()]
