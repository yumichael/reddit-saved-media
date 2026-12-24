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


def _format_subreddit_entry(name, destination=""):
    bare_key = name if re.fullmatch(r"[A-Za-z0-9_-]+", name) else json.dumps(name, ensure_ascii=False)
    return f'{bare_key} = {json.dumps(destination, ensure_ascii=False)}'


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
        '# New subreddits from successfully downloaded media are appended automatically.',
        '[subreddits]',
    ]
    for key, name in sorted(names.items()):
        lines.append(_format_subreddit_entry(name, destinations.get(key, "")))
    return "\n".join(lines) + "\n"


def _append_subreddits(original, additions):
    block = "\n".join(additions)
    header = re.search(r"(?m)^[ \t]*\[subreddits\][ \t]*(?:#.*)?$", original)
    if not header:
        sep = "" if not original or original.endswith("\n\n") else ("\n" if original.endswith("\n") else "\n\n")
        return f"{original}{sep}[subreddits]\n{block}\n"
    after_header = original[header.end():]
    next_table = re.search(r"(?m)^[ \t]*\[", after_header)
    if next_table:
        section_end = header.end() + next_table.start()
        prefix = original[:section_end]
        suffix = original[section_end:]
        stripped = prefix.rstrip("\n")
        trailing_newlines = prefix[len(stripped):] or "\n\n"
        return f"{stripped}\n{block}{trailing_newlines}{suffix}"
    stripped = original.rstrip("\n")
    return f"{stripped}\n{block}\n"


def create_mapping(path, subreddits=()):
    try:
        with path.open("x", encoding="utf-8") as file:
            file.write(mapping_text("", {}, subreddits))
    except FileExistsError:
        return False
    return True


def sync_mapping(path, db):
    names = {}
    for details, in db.execute(
        "SELECT d.details FROM media m JOIN media_metadata d USING (post_id, item) "
        "WHERE m.pending = 0 ORDER BY m.post_id, m.item"
    ):
        subreddit = json.loads(details).get("subreddit") or ""
        if subreddit:
            names.setdefault(subreddit.casefold(), subreddit)
    original = path.read_text(encoding="utf-8") if path.exists() else None
    if original is None:
        content = mapping_text("", {}, names.values())
    else:
        config = tomllib.loads(original)
        root, entries = config.get("root", ""), config.get("subreddits", {})
        if not isinstance(root, str) or not isinstance(entries, dict):
            raise ValueError("Invalid organizer mapping root or subreddit table.")
        existing = set()
        for name, value in entries.items():
            key = name.casefold()
            if not isinstance(value, str) or key in existing:
                raise ValueError(f"Invalid or duplicate organizer mapping for {name}.")
            existing.add(key)
        missing = [
            _format_subreddit_entry(name, "")
            for key, name in sorted(names.items())
            if key not in existing
        ]
        if not missing:
            return False
        content = _append_subreddits(original, missing)
        tomllib.loads(content)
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
