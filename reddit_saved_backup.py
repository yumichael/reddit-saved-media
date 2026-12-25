"""Create a consistent, restorable snapshot of personal downloader state."""

from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
import zipfile


LATEST = "reddit-saved-media-latest.zip"
PREVIOUS = "reddit-saved-media-previous.zip"
MANIFEST = "manifest.json"


def sha256(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def read_manifest(path):
    if not path.is_file():
        return None
    try:
        with zipfile.ZipFile(path) as archive:
            if archive.testzip() is not None:
                return None
            manifest = json.loads(archive.read(MANIFEST))
            files = manifest["files"]
            if not isinstance(files, dict) or set(archive.namelist()) != {MANIFEST, *files}:
                return None
            for name, digest in files.items():
                with archive.open(name) as file:
                    if hashlib.file_digest(file, "sha256").hexdigest() != digest:
                        return None
            return manifest
    except (OSError, ValueError, TypeError, KeyError, zipfile.BadZipFile):
        return None


def publish(source, destination):
    # The finished ZIP is staged on the destination filesystem and then renamed.
    with tempfile.NamedTemporaryFile(dir=destination.parent, prefix=f".{destination.name}-", delete=False) as output:
        temporary = Path(output.name)
        try:
            with source.open("rb") as file:
                shutil.copyfileobj(file, output)
            output.flush()
            os.fsync(output.fileno())
            output.close()
            if sha256(temporary) != sha256(source):
                raise OSError(f"Backup copy verification failed: {destination}")
            temporary.replace(destination)
        finally:
            temporary.unlink(missing_ok=True)


def snapshot_archive(source, destination):
    with closing(sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)) as live:
        with closing(sqlite3.connect(destination)) as snapshot:
            live.backup(snapshot)
            snapshot.execute("PRAGMA journal_mode=DELETE")
            if snapshot.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                raise sqlite3.DatabaseError("Backup database failed SQLite quick_check.")
            if snapshot.execute("SELECT 1 FROM media WHERE pending != 0 LIMIT 1").fetchone():
                raise sqlite3.DatabaseError("Backup deferred until pending media are published.")


def backup_state(state, backup, mapping):
    """Back up completed local state while the caller holds the downloader lock."""
    archive = state / "archive.sqlite3"
    cutoff = state / "cutoff.txt"
    if not archive.is_file() or not cutoff.is_file():
        return False

    backup.mkdir(exist_ok=True)
    latest, previous = backup / LATEST, backup / PREVIOUS
    with tempfile.TemporaryDirectory(prefix="reddit-state-backup-") as directory:
        work = Path(directory)
        staging = work / "files"
        staging.mkdir()
        staged_previous = work / "previous.zip"
        try:
            shutil.copyfile(latest, staged_previous)
        except OSError:
            staged_previous = None
        old_manifest = read_manifest(staged_previous) if staged_previous else None
        if old_manifest and "organize.toml" in old_manifest["files"] and not mapping.is_file():
            raise OSError(f"Backup deferred because organizer mapping is unavailable: {mapping}")

        snapshot_archive(archive, staging / archive.name)
        inputs = {"cutoff.txt": cutoff, "picture-only-posts.txt": state / "picture-only-posts.txt",
                  "organize.toml": mapping, "paths.json": state / "paths.json"}
        inputs.update((path.name, path) for path in state.glob("queue-creation-dates-before-*.json"))
        for name, source in inputs.items():
            if source.is_file():
                shutil.copyfile(source, staging / name)
        files = {path.name: sha256(path) for path in sorted(staging.iterdir())}
        if old_manifest and "organize.toml" in old_manifest["files"] and "organize.toml" not in files:
            raise OSError(f"Backup deferred because organizer mapping is unavailable: {mapping}")
        if old_manifest and old_manifest["files"] == files:
            return False

        manifest = {"created_at": datetime.now(timezone.utc).isoformat(), "files": files}
        bundle = work / LATEST
        with zipfile.ZipFile(bundle, "w", compression=zipfile.ZIP_DEFLATED) as output:
            for name in files:
                output.write(staging / name, name)
            output.writestr(MANIFEST, json.dumps(manifest, indent=2) + "\n")
        if read_manifest(bundle) != manifest:
            raise OSError("Could not verify the state backup ZIP.")
        if old_manifest:
            publish(staged_previous, previous)
        publish(bundle, latest)
        return True
