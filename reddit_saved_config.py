"""Shared locations and initial personal mapping."""

import json
import re
import tempfile
import tomllib
from pathlib import Path


DEFAULT_STATE = Path.home() / "Library/Application Support/Reddit Saved Media"
DEFAULT_MEDIA_HOME = Path.home() / "gdrive" / "Reddit Saved Media"
DEFAULT_INBOX = DEFAULT_MEDIA_HOME / "Captures"
DEFAULT_QUEUE = DEFAULT_MEDIA_HOME / "Media Queue"
DEFAULT_MAPPING = DEFAULT_MEDIA_HOME / "organize.toml"


def mapping_text(root, destinations, subreddits):
    names = {}
    for name in subreddits:
        if name:
            names.setdefault(name.casefold(), name)
    lines = [
        '# Set the root containing your organized folders.',
        '# An absolute path or a path beginning with ~/ is supported.',
        f'root = {json.dumps(root, ensure_ascii=False)}',
        '',
        '# Specify existing folders relative to root. Blank destinations leave files in the queue.',
        '# Updated automatically from successfully downloaded media.',
        '[subreddits]',
    ]
    for key, name in sorted(names.items()):
        bare_key = name if re.fullmatch(r"[A-Za-z0-9_-]+", name) else json.dumps(name, ensure_ascii=False)
        lines.append(f'{bare_key} = {json.dumps(destinations.get(key, ""), ensure_ascii=False)}')
    return "\n".join(lines) + "\n"


def create_mapping(path, subreddits=()):
    try:
        with path.open("x", encoding="utf-8") as file:
            file.write(mapping_text("", {}, subreddits))
    except FileExistsError:
        return False
    return True


def sync_mapping(path, db):
    names = [json.loads(details)["subreddit"] for details, in db.execute(
        "SELECT d.details FROM media m JOIN media_metadata d USING (post_id, item) "
        "WHERE m.pending = 0 ORDER BY m.post_id, m.item"
    )]
    original = path.read_text(encoding="utf-8") if path.exists() else None
    config = tomllib.loads(original) if original is not None else {}
    root, entries = config.get("root", ""), config.get("subreddits", {})
    if not isinstance(root, str) or not isinstance(entries, dict):
        raise ValueError("Invalid organizer mapping root or subreddit table.")
    destinations = {}
    for name, value in entries.items():
        key = name.casefold()
        if not isinstance(value, str) or key in destinations:
            raise ValueError(f"Invalid or duplicate organizer mapping for {name}.")
        destinations[key] = value
    content = mapping_text(root, destinations, names)
    if original == content:
        return False
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as file:
        pending = Path(file.name)
        file.write(content)
    try:
        if (path.read_text(encoding="utf-8") if path.exists() else None) != original:
            raise ValueError("Organizer mapping changed during synchronization; retry later.")
        pending.replace(path)
    finally:
        pending.unlink(missing_ok=True)
    return True
