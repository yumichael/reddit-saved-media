"""Inspect downloaded files and keep their names and metadata in the archive."""

import filecmp
import json
import re
import shutil
import subprocess
import tempfile
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

from reddit_saved_fs import move_exclusive, preserve_creation_time


MAX_FILENAME_BYTES = 210


class PublishError(OSError):
    """Raised when a staged media file cannot be published into the queue."""


def _find_ffprobe(ffmpeg):
    ffmpeg_path = Path(ffmpeg)
    if ffmpeg_path.parent != Path("."):
        sibling = ffmpeg_path.with_name("ffprobe")
        if sibling.is_file():
            return str(sibling)
    return shutil.which("ffprobe")


def _stream_rotation(stream):
    for side_data in stream.get("side_data_list") or ():
        if "rotation" in side_data:
            try:
                return int(round(float(side_data["rotation"])))
            except (TypeError, ValueError):
                pass
    rotate_tag = (stream.get("tags") or {}).get("rotate")
    if rotate_tag is not None:
        try:
            return int(round(float(rotate_tag)))
        except (TypeError, ValueError):
            pass
    return 0


def _inspect_with_ffprobe(path, ffprobe, is_video):
    try:
        result = subprocess.run(
            [ffprobe, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", path],
            capture_output=True, text=True, timeout=15,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0:
        return None
    try:
        payload = json.loads(result.stdout)
    except ValueError:
        return None
    streams = payload.get("streams") or []
    video_streams = [s for s in streams if s.get("codec_type") == "video"]
    primary = next(
        (s for s in video_streams if not (s.get("disposition") or {}).get("attached_pic")),
        None if is_video else (video_streams[0] if video_streams else None),
    )
    info = {}
    if primary:
        width, height = primary.get("width"), primary.get("height")
        if isinstance(width, int) and isinstance(height, int) and width > 0 and height > 0:
            if abs(_stream_rotation(primary)) % 180 == 90:
                width, height = height, width
            info["width"], info["height"] = width, height
    if is_video:
        has_audio = any(s.get("codec_type") == "audio" for s in streams)
        if primary or has_audio:
            info["has_audio"] = has_audio
        duration_raw = (payload.get("format") or {}).get("duration") or (primary.get("duration") if primary else None)
        if duration_raw is not None:
            try:
                info["duration_ms"] = round(1000 * float(duration_raw))
            except (TypeError, ValueError):
                pass
    return info


def inspect_file(path, post_kind, ffmpeg):
    kind = "gif" if path.suffix.lower() == ".gif" else "image"
    technical = {"media_type": kind, "byte_count": path.stat().st_size}
    ffprobe = _find_ffprobe(ffmpeg)
    if post_kind == "video" or path.suffix.lower() in {".mp4", ".mkv", ".webm", ".mov"}:
        technical["media_type"] = "video"
        if ffprobe:
            probed = _inspect_with_ffprobe(path, ffprobe, is_video=True)
            if probed:
                technical.update(probed)
                return technical
        try:
            result = subprocess.run(
                [ffmpeg, "-hide_banner", "-nostdin", "-i", path],
                capture_output=True, text=True, timeout=15,
            )
        except (OSError, subprocess.TimeoutExpired):
            return technical
        streams = [line for line in result.stderr.splitlines() if re.match(r"\s*Stream #", line)]
        video = next((line for line in streams if "Video:" in line), "")
        if size := re.search(r", (\d+)x(\d+)(?=[ ,\[])", video):
            technical["width"], technical["height"] = map(int, size.groups())
        if video:
            technical["has_audio"] = any("Audio:" in line for line in streams)
        if duration := re.search(r"Duration: (\d+):(\d+):([\d.]+)", result.stderr):
            hours, minutes, seconds = duration.groups()
            technical["duration_ms"] = round(1000 * (3600 * int(hours) + 60 * int(minutes) + float(seconds)))
    else:
        try:
            result = subprocess.run(
                ["/usr/bin/sips", "-g", "pixelWidth", "-g", "pixelHeight", path],
                capture_output=True, text=True, timeout=15,
            )
            for key, label in (("width", "pixelWidth"), ("height", "pixelHeight")):
                if match := re.search(rf"(?m)^\s*{label}: (\d+)\s*$", result.stdout):
                    technical[key] = int(match[1])
        except (OSError, subprocess.TimeoutExpired):
            pass
        if ("width" not in technical or "height" not in technical) and ffprobe:
            probed = _inspect_with_ffprobe(path, ffprobe, is_video=False)
            if probed:
                technical.update(probed)
    return technical


def describe_file(post, index, sources, path, ffmpeg, downloaded_at):
    technical = inspect_file(path, post["kind"], ffmpeg)
    return {
        "post_id": post["post_id"],
        "item": index,
        "gallery_size": post["gallery_size"] or None,
        "subreddit": post["subreddit"],
        "author": post["author"] or None,
        "title": post["title"],
        "permalink": post["permalink"],
        "posted_at": post["posted_at"] or None,
        "captured_at": post["captured_at"] or None,
        "downloaded_at": downloaded_at.astimezone(timezone.utc).isoformat(),
        "source_urls": sources,
        "post_type": post["kind"],
        **technical,
    }


def _grapheme_clusters(text):
    """Split NFC text into grapheme clusters (combining marks, variation selectors, skin tones, ZWJ, flags)."""
    clusters = []
    i = 0
    length = len(text)
    while i < length:
        start = i
        code = ord(text[i])
        if 0x1F1E6 <= code <= 0x1F1FF and i + 1 < length and 0x1F1E6 <= ord(text[i + 1]) <= 0x1F1FF:
            i += 2
        else:
            i += 1
        while i < length:
            ch = text[i]
            c = ord(ch)
            if (
                unicodedata.category(ch).startswith("M")
                or ch in {"\ufe0e", "\ufe0f"}
                or 0x1F3FB <= c <= 0x1F3FF
                or 0xE0020 <= c <= 0xE007F
            ):
                # Indic virama (canonical combining class 9) joins the following consonant into one conjunct.
                # Leave a following ZWJ for the joiner branch so virama+ZWJ+consonant stays one cluster.
                if unicodedata.combining(ch) == 9 and i + 1 < length and text[i + 1] != "\u200d":
                    i += 2
                    continue
                i += 1
                continue
            if ch == "\u200d" and i + 1 < length:
                i += 2
                continue
            break
        clusters.append(text[start:i])
    return clusters


def _truncate_title(title, max_bytes):
    if len(title.encode("utf-8")) <= max_bytes:
        return title.rstrip(". ")
    kept = []
    used = 0
    for cluster in _grapheme_clusters(title):
        size = len(cluster.encode("utf-8"))
        if used + size > max_bytes:
            break
        kept.append(cluster)
        used += size
    return "".join(kept).rstrip(". ")


def filename_for(details, suffix):
    subreddit = re.sub(r"[^A-Za-z0-9_]", "_", details["subreddit"])[:32] or "reddit"
    author = details["author"] or "[unknown]"
    if author not in {"[unknown]", "[deleted]"}:
        author = re.sub(r"[^A-Za-z0-9_-]", "_", author)[:32]
    title = unicodedata.normalize("NFC", details["title"])
    title = re.sub(r'[\x00-\x1f\x7f<>:"/\\|?*]', " ", title)
    title = " ".join(title.split()).strip(". ")
    item = details["item"]
    count = details["gallery_size"]
    position = "single" if item == 0 else f"item-{item:02d}of{f'{count:02d}' if count else 'unknown'}"
    width, height = details.get("width"), details.get("height")
    resolution = f"{width}x{height}" if width and height else "unknown"
    media = f"{details['media_type']}-{resolution}"
    if details["media_type"] == "video":
        duration = details.get("duration_ms")
        audio = details.get("has_audio")
        media += f"-{f'{duration}ms' if duration is not None else 'durationunknown'}"
        media += f"-audio{int(audio) if audio is not None else 'unknown'}"
    subreddit_field, author_field = f"r_{subreddit}", f"u_{author}"
    posted_field = f"posted-{(details['posted_at'] or 'unknown')[:10]}"
    post_id = f"id-{details['post_id']}"
    downloaded = details["downloaded_at"][:10]
    fields = (subreddit_field, author_field, posted_field, post_id, position, f"downloaded-{downloaded}", media)
    # The seven metadata fields are space-free. Everything after them is title.
    prefix = " ".join(fields) + " "
    room = max(0, MAX_FILENAME_BYTES - len((prefix + suffix).encode("utf-8")))
    title = _truncate_title(title, room) or "Untitled"
    return f"{prefix}{title}{suffix}"


def create_tables(db):
    db.executescript(
        """
        CREATE TABLE IF NOT EXISTS post_metadata (
            post_id TEXT PRIMARY KEY, author TEXT NOT NULL, posted_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS media_metadata (
            post_id TEXT, item INTEGER, details TEXT NOT NULL, PRIMARY KEY (post_id, item)
        );
        CREATE TABLE IF NOT EXISTS queue_renames (
            post_id TEXT, item INTEGER, destination TEXT NOT NULL, PRIMARY KEY (post_id, item)
        );
        CREATE TABLE IF NOT EXISTS organized_media (
            post_id TEXT, item INTEGER, destination TEXT NOT NULL, organized_at TEXT,
            PRIMARY KEY (post_id, item)
        );
        """
    )


def remember_posts(db, posts):
    with db:
        db.executemany(
            """
            INSERT INTO post_metadata VALUES (?, ?, ?)
            ON CONFLICT(post_id) DO UPDATE SET
                author = COALESCE(NULLIF(excluded.author, ''), author),
                posted_at = COALESCE(NULLIF(excluded.posted_at, ''), posted_at)
            """,
            ((post["post_id"], post["author"], post["posted_at"])
             for post in posts if post["author"] or post["posted_at"]),
        )


def add_post_metadata(db, post):
    known = db.execute("SELECT author, posted_at FROM post_metadata WHERE post_id = ?", (post["post_id"],)).fetchone()
    if known:
        return post | {"author": post["author"] or known[0], "posted_at": post["posted_at"] or known[1]}
    return post


def write_metadata(db, details):
    db.execute(
        "INSERT OR REPLACE INTO media_metadata VALUES (?, ?, ?)",
        (details["post_id"], details["item"], json.dumps(details, ensure_ascii=False)),
    )


def publish_pending(db, staging, queue):
    """Move any staged media rows (pending = 1) into the queue without overwriting."""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'media'").fetchone():
        return 0
    count = 0
    for post_id, index, filename in db.execute(
        "SELECT post_id, item, filename FROM media WHERE pending = 1"
    ).fetchall():
        pending = staging / filename
        if pending.exists():
            destination = queue / filename
            try:
                move_exclusive(pending, destination)
            except FileExistsError as error:
                try:
                    if (
                        not destination.is_symlink()
                        and destination.is_file()
                        and not pending.is_symlink()
                        and pending.is_file()
                        and filecmp.cmp(pending, destination, shallow=False)
                    ):
                        preserve_creation_time(pending, destination)
                        pending.unlink()
                    else:
                        raise PublishError(f"Queue filename already exists: {filename}") from error
                except PublishError:
                    raise
                except OSError as inner_error:
                    raise PublishError(f"Could not reconcile {filename} in queue: {inner_error}") from inner_error
            except OSError as error:
                raise PublishError(f"Could not publish {filename} to queue: {error}") from error
            count += 1
        # A missing staging file means the move already ran. Finder may have
        # moved the completed file again before SQLite was updated.
        with db:
            db.execute("UPDATE media SET pending = 0 WHERE post_id = ? AND item = ?", (post_id, index))
    return count


def publish_renames(db, queue):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'queue_renames'").fetchone():
        return 0
    count = 0
    for post_id, index, origin, destination in db.execute(
        "SELECT m.post_id, m.item, m.filename, r.destination "
        "FROM media m JOIN queue_renames r USING (post_id, item)"
    ).fetchall():
        old, new = queue / origin, queue / destination
        if old.exists():
            if new.exists():
                raise FileExistsError(f"Cannot rename queue entry because {new.name} exists.")
            old.rename(new)
            count += 1
            completed = True
        else:
            completed = new.exists()
        with db:
            if completed:
                db.execute("UPDATE media SET filename = ? WHERE post_id = ? AND item = ?", (destination, post_id, index))
            db.execute("DELETE FROM queue_renames WHERE post_id = ? AND item = ?", (post_id, index))
    return count


def rename_queued(db, queue, ready, ffmpeg):
    count = publish_renames(db, queue)
    by_item = {(post["post_id"], index): (post, urls) for post, index, urls in ready}
    for post_id, index, filename in db.execute("SELECT post_id, item, filename FROM media WHERE pending = 0"):
        key = post_id, index
        if key not in by_item or not (path := queue / filename).is_file():
            continue
        post, urls = by_item[key]
        previous = db.execute("SELECT details FROM media_metadata WHERE post_id = ? AND item = ?", key).fetchone()
        details = json.loads(previous[0]) if previous else None
        if details:
            details["author"] = post["author"] or details["author"]
            details["posted_at"] = post["posted_at"] or details["posted_at"]
        else:
            downloaded_at = datetime.fromtimestamp(path.stat().st_birthtime, tz=timezone.utc)
            details = describe_file(post, index, urls, path, ffmpeg, downloaded_at)
        renamed = filename_for(details, path.suffix.lower())
        with db:
            if renamed != filename:
                db.execute("INSERT INTO queue_renames VALUES (?, ?, ?)", (*key, renamed))
            write_metadata(db, details)
    return count + publish_renames(db, queue)


def export_index(db, state):
    with tempfile.NamedTemporaryFile(mode="w", dir=state, encoding="utf-8", delete=False) as output:
        pending = Path(output.name)
        try:
            for post_id, item, filename, details, destination, organized_at in db.execute(
                "SELECT m.post_id, m.item, m.filename, d.details, o.destination, o.organized_at "
                "FROM media m LEFT JOIN media_metadata d USING (post_id, item) "
                "LEFT JOIN organized_media o USING (post_id, item) "
                "WHERE m.pending = 0 ORDER BY m.post_id, m.item"
            ):
                record = json.loads(details) if details else {"post_id": post_id, "item": item}
                record["filename"] = filename
                if organized_at:
                    record.update(organized_path=destination, organized_at=organized_at)
                print(json.dumps(record, ensure_ascii=False), file=output)
            output.flush()
            pending.replace(state / "media-metadata.jsonl")
        finally:
            pending.unlink(missing_ok=True)
