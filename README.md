# Reddit Saved Media

Capture the Reddit Saved posts you scroll through in Chrome and queue their source media in Finder. This is a macOS workflow for manually capturing the listing as validated Capture Contract v1 JSON and automatically processing the resulting local captures. The downloader reads source URLs from the capture without sending your Reddit login cookies or OAuth credentials. For internal invariants, cross-file couplings, and load-bearing design decisions, see [ARCHITECTURE.md](ARCHITECTURE.md).

## Install on macOS

Use Python 3.11 or newer, gallery-dl, yt-dlp, and FFmpeg. Homebrew can install the media tools.

```sh
brew install gallery-dl yt-dlp ffmpeg
```

The personal inbox, queue, and organizer mapping live under your existing `~/gdrive/Reddit Saved Media` folder. Run the installer directly from the checkout.

```sh
./install
```

The installer copies the runtime scripts to the `bin/` subfolder of the state directory, persists the configured paths in `paths.json`, renders the LaunchAgent template, and loads it for your macOS account. The state directory defaults to `~/Library/Application Support/Reddit Saved Media`. If you install with `--state PATH`, pass the same option to manual commands so they use the same archive. The job checks the inbox at :15 past each hour and on load. Use `./install --inbox PATH --queue PATH --mapping PATH` for different locations. Custom parent directories must exist. The installer creates a blank personal mapping if one is missing. The `--no-load` option installs the files without starting the agent, and `--no-notify` disables macOS Notification Center alerts from the scheduled agent.

**When updating the scripts, repeat your custom installation flags.** Each run of `./install` writes fresh settings. Repeat any custom `--state`, `--inbox`, `--queue`, and `--mapping` values to keep using the same archive and folders. Repeat `--no-notify` to keep alerts disabled. If you install from a Python virtual environment, keep it available or reinstall from a persistent Python installation before removing it.

## Capture your Saved list

1. Install [reddit-saved-capture.js](reddit-saved-capture.js) as a Tampermonkey/Userscripts userscript or run it once from **Chrome DevTools → Sources → Snippets** (`⌘Enter`) while logged into your Reddit Saved page.
2. Start at the top of Saved and scroll normally. Leave the list unchanged until the capture finishes, including in other tabs. The collector remembers posts as Reddit unloads them and accounts for ads and saved comments.
3. Watch the floating HUD in the bottom-right corner. It shows the captured post count alongside a live count of incomplete recoverable cards needing source recovery, and remembers the top post (plus its 10-post anchor window, matching the archive coverage ledger) from your last clean capture in `localStorage` for that Reddit account. Once you scroll past two remembered anchors in order (or the single post of a 1-post baseline), the HUD turns green (use **Clear target** to reset it anytime). If the capture does not start at slot `#0`, has internal feed gaps, encounters unidentified post cards, or has not confirmed overlap with your remembered target, the HUD warns you and saving asks for explicit confirmation.
4. Click **Save captured Reddit posts** and drop the resulting `reddit-saved-*.json` file into `~/gdrive/Reddit Saved Media/Captures`. If any captured cards (such as crossposts or galleries) are missing media URLs in the Saved feed, the script fetches those post pages one by one (with a 3–6 second pause between fetches to avoid rate limits) before downloading the JSON file. While those lookups are running, the HUD shows live progress plus **Save now** (stops remaining lookups and downloads the JSON immediately with whatever was already found) and **Cancel** (stops without downloading a file while keeping already-fetched links in memory so clicking Save again skips them).

If the HUD reports a **feed gap**, scroll back to the named post and let the cards below it load. You can confirm a partial save if the gap persists. If the HUD says **Waiting for Saved cards to load**, scroll back over the unfinished rows and let them load. If the warning persists, reload Saved and start again from the top. For **Unverified saved comment positions**, scroll back until the comments and the posts around them load together. If the feed was replaced or the HUD says **Saved order changed** or **Unexpected Saved layout**, reload Saved and start a fresh capture from the top. The collector stops that export and keeps your previous scroll target. If the layout warning repeats, report the exact message and what you were doing when it appeared.

The collector records post metadata, source links, capture time, and continuity metadata (`starts_at_top`, `skipped_indices`, `unidentified_count`). Any gallery slides or videos with missing source links are reported in the run log.

## Automatic processing and coverage tracking

The LaunchAgent processes pending `reddit-saved-*.json` files in `~/gdrive/Reddit Saved Media/Captures` in filename order. Keep the collector's original filenames to preserve oldest-first processing. Every post not already in `archive.sqlite3` is queued automatically, and completed captures are moved to `~/gdrive/Reddit Saved Media/Captures/Processed`.

To trigger a run immediately after dropping a capture into the inbox:

```sh
launchctl kickstart "gui/$(id -u)/local.reddit-saved-media"
```

The archive tracks `coverage_state` (the latest top-of-feed post ID and capture timestamp) and `coverage_gaps` (`(newer_post_id, older_post_id)` pairs). If a top-of-feed capture stops before overlapping the previous top post or contains an internal feed gap, the scheduler still archives every captured post, records the open gap in `archive.sqlite3`, and logs a prominent warning. Later captures (from the top or mid-feed) automatically shrink or close open gaps whenever contiguous runs bridge them.

To preview what a capture would download without modifying state or acquiring `run.lock`, run the downloader in dry-run mode. When `archive.sqlite3` exists, it opens the archive read-only and reports new items to download (including queued retries), already-archived items, exhausted failures, posts recovered from `resolved_sources`, and unresolved posts:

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

The first seven fields have no spaces. Use `filename.split(" ", 7)` in Python to get those fields and the remaining title. `u_[deleted]` and `u_[unknown]` distinguish a Reddit deleted-author marker from an absent author. Post and download dates are UTC. Filenames are capped at 210 UTF-8 bytes, with best-effort preservation of grapheme clusters during title truncation. The full title, permalink, sources, capture time, and available media properties are in the local `media-metadata.jsonl` export.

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

Run `./reddit-saved-status` from the checkout to inspect pipeline health without acquiring the exclusive run lock (so it is safe to run while a scheduled download or organize job is active). It reads `archive.sqlite3` in a single read-only SQLite transaction and reports LaunchAgent status, configured inbox/queue/mapping paths, pending captures, active throttle backoff, published/staged/organized counts, `coverage_state` (latest top post and anchor window size), open `coverage_gaps`, `unresolved_posts`, `failures`, `picture-only-posts.txt` status, and latest state backup validity. Post titles are loaded from cached archive metadata and fall back to JSON captures in `Captures` and `Captures/Processed` when a post was never resolved. Pass `--json` for machine-readable output.

```sh
./reddit-saved-status
./reddit-saved-status --json
```

All mutating subcommands acquire `run.lock` non-blocking (exiting with status `75` if a download or organize run is active), validate every requested target before writing anything (all-or-nothing), and accept bare post IDs (`abc123`), `t3_` fullnames (`t3_abc123`), or full Reddit post, gallery, or `redd.it` URLs. Because these subcommands operate only on `--state`, they remain usable even if `paths.json` is missing or invalid.

- **Retry failed downloads (`retry-failures`):** Each failed media item automatically retries up to 3 attempts across scheduled runs. Once an item reaches `3/3` (`EXHAUSTED`), its capture moves to `Captures/Processed` so one broken item does not block newer captures. Running `retry-failures` resets `attempts` to `0` while keeping the row visible in status as `queued for retry (0/3)`. The next scheduled run (or `./reddit-saved-download --retry-failures`) retries queued items directly from cached `resolved_sources` under the normal batch budget and backoff rules without re-processing archived captures or modifying `coverage_state`, and removes the failure row once the item downloads. Pass `--item N` with a single post ID to retry one specific gallery item.
- **Dismiss unresolved posts (`dismiss-unresolved`):** Removes rows from `unresolved_posts` when a post's source media can no longer be recovered (for example, deleted or private posts) so it stops appearing in status.
- **Dismiss coverage gaps (`dismiss-gap`):** Removes an open `(newer_post_id, older_post_id)` pair from `coverage_gaps` when you have verified nothing is missing or can no longer bridge the gap (for example, after permanently unsaving the anchor posts).
- **Manage silent/video-only overrides (`picture-only`):** Lists, adds, or removes post IDs in `picture-only-posts.txt`, which tells the downloader to save only the video stream without audio (`bv[acodec=none]`) for listed Reddit videos. Edits normalize newly added entries to lowercase post IDs, preserve existing standalone and inline `#` comments verbatim, leave the file untouched on a no-op `add`, and refuse to modify the file if it contains unrecognized tokens.

```sh
./reddit-saved-status retry-failures <post-id-or-url> [--item N]
./reddit-saved-status retry-failures --all
./reddit-saved-status dismiss-unresolved <post-id-or-url>
./reddit-saved-status dismiss-unresolved --all
./reddit-saved-status dismiss-gap <newer-id> <older-id>
./reddit-saved-status dismiss-gap --all
./reddit-saved-status picture-only add <post-id-or-url>
./reddit-saved-status picture-only remove <post-id-or-url>
./reddit-saved-status picture-only list
```

## Logs and local state

The LaunchAgent appends to `~/Library/Application Support/Reddit Saved Media/run.log` (rotated to `run.log.1` above 5 MB) and sends a consolidated macOS Notification Center alert via `osascript` when a run completes captures or retries, triggers a Reddit rate limit, leaves or opens coverage gaps, needs review, or encounters a run/backup failure (idle runs and repeated active-cooldown ticks stay silent). Pass `--no-notify` to `reddit-saved-schedule` (or `./install --no-notify`) to opt out. Each invocation attempts up to 100 source items, with a randomized three-to-nine-second interval by default. Posts are downloaded from oldest-saved to newest-saved, regardless of media type, with gallery and mixed-media items in their original order. A retryable interruption or a batch with more work exits with status 75. A Reddit throttle response starts a cooldown before the next request.

Keep capture JSON files, media, the personal organizer mapping, the SQLite archive, metadata index, logs, state backups, and any local per-post options out of Git.

After a successful scheduled run (including a completed partial batch), the scheduler backs up the local SQLite archive, `paths.json`, organizer mapping, per-post picture-only options, and any saved original queue creation-date records. It creates a consistent SQLite snapshot locally, verifies the ZIP, and publishes it to `~/gdrive/Reddit Saved Media/Backup/reddit-saved-media-latest.zip` (the capture inbox's parent `Backup` folder for custom paths). It validates a staged copy of the previous ZIP before rotating it to `reddit-saved-media-previous.zip` when the state changes. Idle successful runs also check for changes, and unchanged backups are left alone.

To restore local state on this or another Mac, use `./reddit-saved-restore backup`. It verifies the backup ZIP's SHA-256 manifest, member names, `organize.toml`/`paths.json` syntax, SQLite `quick_check`, and staged `media-metadata.jsonl` generation before touching live files; acquires `schedule.lock` and `run.lock` before stopping and restarting a loaded LaunchAgent; stages every replacement beside its target with rollback on failure; and rebases restored `paths.json` to match explicit path flags or `--skip-mapping`. Pass `--dry-run` to inspect a backup first, `--previous` to target `reddit-saved-media-previous.zip`, `--skip-mapping` to keep your current `organize.toml`, and `--force` when overwriting any existing output file (including `media-metadata.jsonl`). Keep the processed captures and media queue in Google Drive.

```sh
./reddit-saved-restore backup --dry-run
./reddit-saved-restore backup --force
./reddit-saved-restore backup --previous --force --skip-mapping
```

If both the local archive and ZIP backups are ever lost, `./reddit-saved-restore rebuild` reconstructs a deduplication-safe `archive.sqlite3` by scanning `Media Queue` and the `organize.toml` root (or explicit scan directories) for Reddit Saved Media filenames. Pass `--captures` (a capture JSON file or folder such as `Captures/Processed`) to also seed exact post timestamps and `coverage_state`.

```sh
./reddit-saved-restore rebuild --dry-run --captures ~/gdrive/Reddit\ Saved\ Media/Captures/Processed
./reddit-saved-restore rebuild --force --captures ~/gdrive/Reddit\ Saved\ Media/Captures/Processed
```
