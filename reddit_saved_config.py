"""Shared locations and initial personal mapping."""

import json
from pathlib import Path


DEFAULT_STATE = Path.home() / "Library/Application Support/Reddit Saved Media"
DEFAULT_MEDIA_HOME = Path.home() / "gdrive" / "Reddit Saved Media"
DEFAULT_INBOX = DEFAULT_MEDIA_HOME / "Captures"
DEFAULT_QUEUE = DEFAULT_MEDIA_HOME / "Media Queue"
DEFAULT_MAPPING = DEFAULT_MEDIA_HOME / "organize.toml"


def create_mapping(path, subreddits=()):
    names = {}
    for name in subreddits:
        if name:
            names.setdefault(name.casefold(), name)
    try:
        with path.open("x", encoding="utf-8") as file:
            file.write(
                '# Set the root containing your organized folders.\n'
                '# An absolute path or a path beginning with ~/ is supported.\n'
                'root = ""\n\n'
                '# Specify existing folders relative to root. Blank destinations leave files in the queue.\n'
                '[subreddits]\n'
            )
            for name in sorted(names.values(), key=str.casefold):
                file.write(f'{json.dumps(name, ensure_ascii=False)} = ""\n')
    except FileExistsError:
        return False
    return True
