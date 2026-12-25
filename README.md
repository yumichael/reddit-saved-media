# Reddit Saved Media

Capture the Reddit Saved posts you scroll through in Chrome and queue their source media in Finder. This is a macOS workflow for manually capturing the listing as validated Capture Contract v1 JSON and automatically processing the resulting local captures. The downloader reads source URLs from the capture without sending your Reddit login cookies or OAuth credentials.

## Install on macOS

Use Python 3.11 or newer, gallery-dl, yt-dlp, and FFmpeg. Homebrew can install the media tools.

```sh
brew install gallery-dl yt-dlp ffmpeg
```

The personal inbox, queue, and organizer mapping live under your existing `~/gdrive/Reddit Saved Media` folder. Run the installer directly from the checkout.

```sh
./install
```

The installer copies the runtime scripts to `~/Library/Application Support/Reddit Saved Media/bin`, persists the configured paths in `paths.json`, renders the LaunchAgent template, and loads it for your macOS account. The job checks the inbox at :15 past each hour and on load. Rerun the installer to update the scripts while preserving the download archive. Use `./install --inbox PATH --queue PATH --mapping PATH` for different locations. Custom parent directories must exist. The installer creates a blank personal mapping if one is missing. The `--no-load` option installs the files without starting the agent.

## Capture your Saved list

1. Install [reddit-saved-capture.js](reddit-saved-capture.js) as a Tampermonkey/Userscripts userscript or run it once from **Chrome DevTools → Sources → Snippets** (`⌘Enter`) while logged into your Reddit Saved page.
2. Start at the very top of your Saved page (`feedindex` `0`) and scroll normally. The collector retains cards as Reddit virtualizes the feed and records confirmed non-post slots (ads and saved comments).
3. Watch the floating HUD in the bottom-right corner. If the capture does not start at slot `#0`, has internal feed gaps, or encounters unidentified post cards, the HUD turns bright red with the exact warning, and saving asks for explicit confirmation.
4. Click **Save captured Reddit posts** and drop the resulting `reddit-saved-*.json` file into `~/gdrive/Reddit Saved Media/Captures`.

The collector records post metadata, source links, capture time, and continuity metadata (`starts_at_top`, `skipped_indices`, `unidentified_count`). Any gallery slides or videos with missing source links are reported in the run log.

## Automatic processing and coverage tracking

The LaunchAgent processes pending `reddit-saved-*.json` files in `~/gdrive/Reddit Saved Media/Captures` oldest-first. Every post not already in `archive.sqlite3` is queued automatically, and completed captures are moved to `~/gdrive/Reddit Saved Media/Captures/Processed`.

To trigger a run immediately after dropping a capture into the inbox:

```sh
launchctl kickstart "gui/$(id -u)/local.reddit-saved-media"
```

The archive tracks `coverage_state` (the latest top-of-feed post ID and capture timestamp) and `coverage_gaps` (`(newer_post_id, older_post_id)` pairs). If a top-of-feed capture stops before overlapping the previous top post or contains an internal feed gap, the scheduler still archives every captured post, records the open gap in `archive.sqlite3`, and logs a prominent warning. Later captures (from the top or mid-feed) automatically shrink or close open gaps whenever contiguous runs bridge them.

To check a capture without downloading, run the downloader in dry-run mode:

```sh
./reddit-saved-download --dry-run "/path/to/reddit-saved-capture.json"
```

## Automatic source recovery

The capture script collects original image and video sources from image, video, gif, gallery, crosspost, and mixed-media cards. When a recoverable card is incomplete, saving a capture requests the corresponding post page in the signed-in browser at a paced interval. Removed or verified text-only posts are recorded with `no_media: true`, and crossposts to external links are recorded with `resolved_kind: "link"`.

The archive records posts with missing source information in `unresolved_posts` and retries them when a later capture includes them. Successfully resolved sources are cached in `resolved_sources` so a later incomplete capture can still use the recovered media.

## Queue and filename format

The default queue is `~/gdrive/Reddit Saved Media/Media Queue`. Organize files with the manual script or move them out in Finder. The archive keys each file by Reddit post ID and gallery item, so moving it out of the queue does not result in a new download.

```text
r_origami u_example posted-2026-11-17 id-abc123 item-03of05 downloaded-2026-12-24 image-2424x2424 Folded vespa.jpg
```

The first seven fields have no spaces. Use `filename.split(" ", 7)` in Python to get those fields and the remaining title. `u_[deleted]` and `u_[unknown]` distinguish a Reddit deleted-author marker from an absent author. Post and download dates are UTC. Filenames are capped at 210 UTF-8 bytes on grapheme-cluster boundaries. The full title, permalink, sources, capture time, and available media properties are in the local `media-metadata.jsonl` export.

## Organize the queue manually

The organizer uses Python 3.11 or newer for its built-in TOML parser (`tomllib`). Edit your personal `~/gdrive/Reddit Saved Media/organize.toml` to set the root for organized files and map subreddits to relative destination folders.

```toml
root = "~/gdrive/Media"

[subreddits]
origami = "Art/Origami"
generative = "Art/Generative"
fractals = ""
```

After each download batch, `[subreddits]` is kept sorted case-insensitively alphabetically while preserving existing assignments, entries, and comments, and appending newly downloaded subreddits with empty destinations. Each destination must be an existing folder under the configured root. Blank, absent, invalid, or nonexistent destinations leave the corresponding files in the queue.

Run these commands from the checkout when you want to organize the queue. The first previews the moves without acquiring the exclusive lock. The second moves files into existing mapped folders (and re-organizes previously organized files moved back into `Media Queue`).

```sh
./reddit-saved-organize --dry-run
./reddit-saved-organize
```

The organizer keeps each queue filename and filesystem creation date when moving the file. Sort by Date Created in Finder to browse by creation order. It reports unmapped subreddits, invalid or unavailable destination folders, and destination conflicts, shares the downloader's lock, and records organized paths in the archive and metadata export. Files already moved through Finder remain in the download archive.

## Status, retries, and gap management

Inspect LaunchAgent health, pending captures, backoff cooldowns, coverage state, open coverage gaps, unresolved posts, exhausted download failures, picture-only entries, and state backups without acquiring the exclusive run lock:

```sh
./reddit-saved-status
./reddit-saved-status --json
```

Use subcommands to manage failures, unresolved posts, coverage gaps (for example, if an anchor post was permanently unsaved), and `picture-only-posts.txt`. `retry-failures` resets attempts to `0` so the next scheduled run automatically retries queued items from cached `resolved_sources` without re-processing archived captures. `picture-only` accepts bare post IDs, `t3_` fullnames, or Reddit post URLs while preserving `#` comments:

```sh
./reddit-saved-status retry-failures <post-id-or-url>
./reddit-saved-status retry-failures --all
./reddit-saved-status dismiss-unresolved <post-id-or-url>
./reddit-saved-status dismiss-gap <newer-id> <older-id>
./reddit-saved-status picture-only add <post-id-or-url>
./reddit-saved-status picture-only remove <post-id-or-url>
./reddit-saved-status picture-only list
```

## Logs and local state

The LaunchAgent appends to `~/Library/Application Support/Reddit Saved Media/run.log` (rotated to `run.log.1` above 5 MB). Each invocation attempts up to 100 source items, with a randomized three-to-nine-second interval by default. Posts are downloaded from oldest-saved to newest-saved, regardless of media type, with gallery and mixed-media items in their original order. A retryable interruption or a batch with more work exits with status 75. A Reddit throttle response starts a cooldown before the next request.

Keep capture JSON files, media, the personal organizer mapping, the SQLite archive, metadata index, logs, state backups, and any local per-post options out of Git.

After a successful scheduled run (including a completed partial batch), the scheduler backs up the local SQLite archive, `paths.json`, organizer mapping, per-post picture-only options, and any saved original queue creation-date records. It creates a consistent SQLite snapshot locally, verifies the ZIP, and publishes it to `~/gdrive/Reddit Saved Media/Backup/reddit-saved-media-latest.zip` (the capture inbox's parent `Backup` folder for custom paths). It validates a staged copy of the previous ZIP before rotating it to `reddit-saved-media-previous.zip` when the state changes. Idle successful runs also check for changes, and unchanged backups are left alone.

To restore on another Mac, stop the scheduled job and extract the ZIP into a temporary local folder. Restore `archive.sqlite3`, `paths.json`, `picture-only-posts.txt` if present, and any queue creation-date records into the User Library state directory. Restore `organize.toml` to the personal mapping location if needed. Keep the processed captures and media queue in Google Drive. The ZIP contains a manifest of the backup contents and their SHA-256 digests.

```sh
launchctl bootout "gui/$(id -u)/local.reddit-saved-media"
```
