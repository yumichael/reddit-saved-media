"""Pure test helpers for loading scripts and constructing synthetic captures."""

import base64
from html import escape
import importlib.machinery
import importlib.util
import json
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parent.parent

# Minimal valid 1x1 PNG so macOS /usr/bin/sips reports real dimensions (1x1).
PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


def load_script(name, module_name=None):
    """Import an extensionless executable script from the repo root."""
    path = REPO_ROOT / name
    mod_name = module_name or name.replace("-", "_")
    loader = importlib.machinery.SourceFileLoader(mod_name, str(path))
    spec = importlib.util.spec_from_loader(mod_name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


def make_post_data(
    post_id,
    *,
    subreddit="origami",
    title="Sample post",
    feed_index=0,
    kind="image",
    content_url="",
    author="alice",
    posted_at="2026-11-17T12:00:00+00:00",
    gallery_size=0,
    sources=(),
    no_media=False,
    resolved_kind="",
):
    """Build a single Capture Contract v1 post dict."""
    if not content_url and kind == "image":
        content_url = f"https://i.redd.it/{post_id}.png"
    elif not content_url and kind == "video":
        content_url = f"https://v.redd.it/{post_id}"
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
        "sources": [
            {"kind": item["kind"], "index": item.get("index", 0), "url": item["url"]}
            for item in sources
        ],
        "no_media": no_media,
        "resolved_kind": resolved_kind,
    }


def make_capture_json(
    posts,
    *,
    captured_at="2026-12-24T12:00:00.000Z",
    skipped_indices=(),
    unidentified_count=0,
    starts_at_top=None,
    schema_version=1,
    source="reddit-saved",
):
    """Serialize a list of Capture Contract v1 post dicts to JSON text."""
    skipped = sorted(skipped_indices)
    if starts_at_top is None:
        if posts and posts[0]["feed_index"] is not None:
            skipped_set = set(skipped)
            starts_at_top = all(slot in skipped_set for slot in range(posts[0]["feed_index"]))
        else:
            starts_at_top = False
    payload = {
        "schema_version": schema_version,
        "captured_at": captured_at,
        "source": source,
        "starts_at_top": starts_at_top,
        "skipped_indices": skipped,
        "unidentified_count": unidentified_count,
        "posts": posts,
    }
    return json.dumps(payload, indent=2) + "\n"


def make_post_html(
    post_id,
    *,
    subreddit="origami",
    title="Sample post",
    feed_index=0,
    post_type="image",
    content_href="",
    author="alice",
    created_timestamp="2026-11-17T12:00:00+00:00",
    gallery_size=0,
    sources=(),
    no_media=False,
    is_promoted=False,
    permalink=None,
    extra_attrs=None,
):
    """Build a legacy <shreddit-post> HTML card for testing convert-legacy-captures."""
    if not content_href and post_type == "image":
        content_href = f"https://i.redd.it/{post_id}.png"
    elif not content_href and post_type == "video":
        content_href = f"https://v.redd.it/{post_id}"
    attrs = {
        "post-id": f"t3_{post_id}",
        "permalink": permalink or f"/r/{subreddit}/comments/{post_id}/sample/",
        "post-title": title,
        "subreddit-prefixed-name": f"r/{subreddit}" if subreddit and not subreddit.startswith(("r/", "u/")) else subreddit,
        "post-type": post_type,
        "content-href": content_href,
        "author": author,
        "created-timestamp": created_timestamp,
    }
    if feed_index is not None:
        attrs["feedindex"] = str(feed_index)
    if gallery_size:
        attrs["data-gallery-size"] = str(gallery_size)
    if no_media:
        attrs["data-no-media"] = "true"
    if is_promoted:
        attrs["is-promoted"] = "true"
    if extra_attrs:
        attrs.update(extra_attrs)

    attr_text = " ".join(f'{k}="{escape(str(v), quote=True)}"' for k, v in attrs.items() if v is not None)
    children = []
    for source in sources:
        kind = source["kind"]
        url = source["url"]
        index = source.get("index")
        idx_attr = f' data-gallery-index="{index}"' if index else ""
        children.append(
            f'<a data-reddit-media="{escape(kind, quote=True)}"{idx_attr} href="{escape(url, quote=True)}"></a>'
        )
    return f"<shreddit-post {attr_text}>{''.join(children)}</shreddit-post>"


def make_capture_html(cards, *, captured_at="2026-12-24T12:00:00.000Z"):
    """Wrap legacy <shreddit-post> card strings in an HTML document for converter tests."""
    attr = f' data-captured-at="{escape(captured_at, quote=True)}"' if captured_at else ""
    body = "\n".join(cards)
    return (
        f"<!doctype html>\n<html{attr}><head><title>Captured Reddit Saved posts</title></head>"
        f"<body>\n{body}\n</body></html>\n"
    )
