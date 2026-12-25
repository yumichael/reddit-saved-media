"""Pure test helpers for loading scripts and constructing synthetic captures."""

import base64
from html import escape
import importlib.machinery
import importlib.util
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


def make_post_html(
    post_id,
    *,
    subreddit="origami",
    title="Sample post",
    feed_index=1,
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
    """Build a single <shreddit-post> card matching reddit-saved-capture.js output."""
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


def make_capture_html(cards, *, captured_at="2026-12-24T12:00:00.000Z", skipped_indices=()):
    """Wrap <shreddit-post> card strings in a captured HTML document."""
    attrs = []
    if captured_at:
        attrs.append(f'data-captured-at="{escape(captured_at, quote=True)}"')
    if skipped_indices:
        joined = ",".join(str(i) for i in skipped_indices)
        attrs.append(f'data-skipped-indices="{joined}"')
    attr = (" " + " ".join(attrs)) if attrs else ""
    body = "\n".join(cards)
    return (
        f"<!doctype html>\n<html{attr}><head><title>Captured Reddit Saved posts</title></head>"
        f"<body>\n{body}\n</body></html>\n"
    )
