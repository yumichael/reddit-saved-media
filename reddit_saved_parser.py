"""Parse locally saved Reddit HTML captures in listing order."""

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
import re
from urllib.parse import urlsplit


POST_ID = re.compile(r"(?:t3_)?([a-z0-9]+)", re.IGNORECASE)
POST_PATH = re.compile(
    r"^/(?:(?:r|u|user)/([a-zA-Z0-9_]+)/)?(?:comments|gallery)/([a-z0-9]+)(?:/|$)",
    re.IGNORECASE,
)
REDDIT_HOSTS = {"reddit.com", "www.reddit.com", "old.reddit.com", "new.reddit.com"}
CAPTURE_NAME = re.compile(r"reddit-saved-(\d{4}-\d\d-\d\d)T(\d\d)-(\d\d)-(\d\d)-(\d+)Z\.html")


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
        return match[2].lower(), match[1]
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
    # Feed positions must increase monotonically and cover every slot not in skipped_indices.
    if any(b <= a for a, b in zip(indices, indices[1:])):
        return True
    present = set(indices) | set(skipped_indices)
    return any(i not in present for i in range(indices[0], indices[-1] + 1))


def read_media_plan(paths, cutoff=None, *, report=None):
    """Parse one or more HTML captures (newest first) into plan dicts, optionally sliced by cutoff."""
    captures = [read_capture(path) for path in paths]
    posts = {}
    for capture in captures:
        if report is not None:
            indices = sorted({post.feed_index for post in capture.posts if post.feed_index is not None})
            coverage = ""
            if indices:
                covered = set(indices) | set(capture.skipped_indices)
                gaps = sum(1 for i in range(indices[0], indices[-1] + 1) if i not in covered)
                coverage = f", feed positions {indices[0]}–{indices[-1]} ({gaps} gap(s))"
            report(f"{capture.path}: {len(capture.posts)} post(s){coverage}")
        for post in capture.posts:
            posts.setdefault(post.post_id, post)

    cutoff_id = None
    if cutoff:
        cutoff_id, _ = post_reference(cutoff)
        if cutoff_id not in posts:
            raise ValueError("cutoff post is absent from the capture")
        if not starts_at_top(captures[0]):
            first_index = captures[0].posts[0].feed_index
            raise ValueError(f"capture starts at feed position {first_index}; start from the top of Saved")

    selected = []
    for post in posts.values():
        if post.post_id == cutoff_id:
            break
        selected.append(post.to_plan_dict())
    return selected
