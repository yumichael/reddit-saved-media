"""Shared locations and initial personal mapping."""

import json
import re
import tempfile
import tomllib
from pathlib import Path

from reddit_saved_fs import atomic_write


DEFAULT_STATE = Path.home() / "Library/Application Support/Reddit Saved Media"
DEFAULT_MEDIA_HOME = Path.home() / "gdrive" / "Reddit Saved Media"
DEFAULT_INBOX = DEFAULT_MEDIA_HOME / "Captures"
DEFAULT_QUEUE = DEFAULT_MEDIA_HOME / "Media Queue"
DEFAULT_MAPPING = DEFAULT_MEDIA_HOME / "organize.toml"
PATHS_FILE = "paths.json"


def save_configured_paths(state, inbox, queue, mapping):
    """Persist installed inbox, queue, and mapping paths in state/paths.json."""
    payload = {
        "inbox": str(inbox),
        "queue": str(queue),
        "mapping": str(mapping),
    }
    atomic_write(Path(state) / PATHS_FILE, json.dumps(payload, indent=2) + "\n", 0o600)


def configured_paths(state=DEFAULT_STATE):
    """Return configured inbox, queue, and mapping paths, falling back to defaults."""
    defaults = {"inbox": DEFAULT_INBOX, "queue": DEFAULT_QUEUE, "mapping": DEFAULT_MAPPING}
    path = Path(state) / PATHS_FILE
    if not path.is_file():
        return defaults
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return defaults
    if not isinstance(raw, dict):
        return defaults
    result = dict(defaults)
    for key in defaults:
        value = raw.get(key)
        if isinstance(value, str) and value.strip():
            result[key] = Path(value).expanduser()
    return result


def subreddit_key(name):
    """Case-insensitive key treating r/<name> and legacy u/<name> equivalently to u_<name>."""
    cleaned = name or ""
    if cleaned.startswith("r/"):
        cleaned = cleaned[2:]
    elif cleaned.startswith("u/"):
        cleaned = f"u_{cleaned[2:]}"
    elif cleaned.startswith("user/"):
        cleaned = f"u_{cleaned[5:]}"
    return cleaned.casefold()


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
        '# New subreddits from successfully downloaded media are added automatically.',
        '[subreddits]',
    ]
    for key, name in sorted(names.items()):
        lines.append(_format_subreddit_entry(name, destinations.get(key, "")))
    return "\n".join(lines) + "\n"


SUBREDDITS_HEADER = re.compile(
    r"""^[ \t]*\[[ \t]*(?:subreddits|"subreddits"|'subreddits')[ \t]*\][ \t]*(?:#.*)?$"""
)


def _advance_toml_string_state(line, multiline_quote):
    i = 0
    length = len(line)
    while i < length:
        if multiline_quote is not None:
            if multiline_quote == '"""' and line[i] == "\\":
                i += 2
                continue
            if line.startswith(multiline_quote, i):
                quote_char = multiline_quote[0]
                run = 0
                while i + run < length and line[i + run] == quote_char:
                    run += 1
                i += run
                multiline_quote = None
                continue
            i += 1
            continue
        char = line[i]
        if char == "#":
            break
        if line.startswith('"""', i):
            multiline_quote = '"""'
            i += 3
        elif line.startswith("'''", i):
            multiline_quote = "'''"
            i += 3
        elif char == '"':
            i += 1
            while i < length and line[i] != '"':
                i += 2 if line[i] == "\\" else 1
            i += 1
        elif char == "'":
            i += 1
            while i < length and line[i] != "'":
                i += 1
            i += 1
        else:
            i += 1
    return multiline_quote


def _find_subreddits_section(original):
    multiline_quote = None
    offset = 0
    header_end = None
    section_start = None
    section_end = len(original)

    for line in original.splitlines(keepends=True):
        stripped = line.rstrip("\r\n")
        if multiline_quote is None:
            if header_end is None:
                if SUBREDDITS_HEADER.fullmatch(stripped):
                    header_end = offset + len(stripped)
                    section_start = offset + len(line)
            elif stripped.lstrip().startswith("["):
                section_end = offset
                break
        multiline_quote = _advance_toml_string_state(line, multiline_quote)
        offset += len(line)

    if header_end is None:
        return None
    return header_end, section_start, section_end


def _parse_subreddit_section(section_body, existing):
    top_blocks = []
    detached_blocks = []
    pending_comments = []
    parsed_entries = {}
    seen_entry = False
    entry_lines = []

    for line in section_body.splitlines():
        if entry_lines:
            entry_lines.append(line)
            block = "\n".join(entry_lines)
            try:
                parsed = tomllib.loads(block)
            except tomllib.TOMLDecodeError:
                continue
            if len(parsed) != 1:
                return None
            name, value = next(iter(parsed.items()))
            key = subreddit_key(name)
            if not isinstance(value, str) or key not in existing or key in parsed_entries:
                return None
            parsed_entries[key] = (pending_comments, block)
            pending_comments = []
            entry_lines = []
            seen_entry = True
            continue

        if not line.strip():
            if pending_comments:
                (detached_blocks if seen_entry else top_blocks).append(pending_comments)
                pending_comments = []
            continue
        if line.lstrip().startswith("#"):
            pending_comments.append(line)
            continue
        try:
            parsed = tomllib.loads(line)
        except tomllib.TOMLDecodeError:
            entry_lines = [line]
            continue
        if len(parsed) != 1:
            return None
        name, value = next(iter(parsed.items()))
        key = subreddit_key(name)
        if not isinstance(value, str) or key not in existing or key in parsed_entries:
            return None
        parsed_entries[key] = (pending_comments, line)
        pending_comments = []
        seen_entry = True

    if entry_lines:
        return None
    if pending_comments:
        (detached_blocks if seen_entry else top_blocks).append(pending_comments)
    if set(parsed_entries) != set(existing):
        return None
    return top_blocks, parsed_entries, detached_blocks


def _render_subreddit_section(top_blocks, entry_map, detached_blocks):
    parts = []
    for block in top_blocks:
        parts.append("\n".join(block))
    if entry_map:
        entry_lines = []
        for key in sorted(entry_map):
            comments, line = entry_map[key]
            entry_lines.extend(comments)
            entry_lines.append(line)
        parts.append("\n".join(entry_lines))
    for block in detached_blocks:
        parts.append("\n".join(block))
    return "\n\n".join(parts)


def _sync_subreddits(original, existing, missing, has_subreddits_key):
    bounds = _find_subreddits_section(original)
    if bounds is None:
        if has_subreddits_key:
            if not missing:
                return original
            raise ValueError(
                "Unsupported subreddits table syntax in organize.toml; use a standard [subreddits] section."
            )
        if not missing:
            return original
        additions = [_format_subreddit_entry(name, "") for _, name in sorted(missing.items())]
        sep = "" if not original or original.endswith("\n\n") else ("\n" if original.endswith("\n") else "\n\n")
        return f"{original}{sep}[subreddits]\n" + "\n".join(additions) + "\n"

    header_end, section_start, section_end = bounds
    section_body = original[section_start:section_end]
    after = original[section_end:]

    parsed = _parse_subreddit_section(section_body, existing)
    if parsed is None:
        if not missing:
            return original
        raise ValueError(
            "Unsupported entries inside [subreddits] in organize.toml; update manually to preserve annotations."
        )
    top_blocks, parsed_entries, detached_blocks = parsed
    if not missing and list(parsed_entries) == sorted(parsed_entries):
        return original
    for key, name in missing.items():
        parsed_entries[key] = ([], _format_subreddit_entry(name, ""))
    rendered = _render_subreddit_section(top_blocks, parsed_entries, detached_blocks)

    prefix = original[:header_end]
    if after:
        return f"{prefix}\n{rendered}\n\n{after}" if rendered else f"{prefix}\n\n{after}"
    return f"{prefix}\n{rendered}\n" if rendered else f"{prefix}\n"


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
            names.setdefault(subreddit_key(subreddit), subreddit)
    original = path.read_text(encoding="utf-8") if path.exists() else None
    if original is None:
        content = mapping_text("", {}, names.values())
    else:
        config = tomllib.loads(original)
        root, entries = config.get("root", ""), config.get("subreddits", {})
        if not isinstance(root, str) or not isinstance(entries, dict):
            raise ValueError("Invalid organizer mapping root or subreddit table.")
        existing = {}
        for name, value in entries.items():
            key = subreddit_key(name)
            if not isinstance(value, str) or key in existing:
                raise ValueError(f"Invalid or duplicate organizer mapping for {name}.")
            existing[key] = (name, value)
        missing = {key: name for key, name in names.items() if key not in existing}
        content = _sync_subreddits(original, existing, missing, "subreddits" in config)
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
