# Reddit Saved Media

Capture the Reddit Saved posts you scroll through in Chrome and queue their source media in Finder. This is a macOS workflow for manually capturing the listing and automatically processing the resulting local HTML. The downloader reads source URLs from the capture without sending your Reddit login cookies or OAuth credentials.

## Install on macOS

Use Python 3.11 or newer, gallery-dl, yt-dlp, and FFmpeg. Homebrew can install the media tools.

```sh
brew install gallery-dl yt-dlp ffmpeg
```

The personal inbox, queue, and organizer mapping live under your existing `~/gdrive/Reddit Saved Media` folder. Run the installer directly from the checkout.

```sh
./install
```

The installer copies the runtime scripts to `~/Library/Application Support/Reddit Saved Media/bin`, renders the LaunchAgent template, and loads it for your macOS account. The job checks the inbox at :15 past each hour and on load. Rerun the installer to update the scripts while preserving the download archive and cutoff. Use `./install --inbox PATH --queue PATH --mapping PATH` for different locations. Custom parent directories must exist. The installer creates a blank personal mapping if one is missing. The `--no-load` option installs the files without starting the agent.

## Capture your Saved list

1. Open a fresh Reddit Saved page at the top in Chrome while logged in.
2. Open **DevTools → Sources → Snippets**. Create a snippet, paste the contents of [reddit-saved-capture.js](reddit-saved-capture.js), and run it with **⌘Enter**.
3. Scroll normally. The snippet retains cards as Reddit replaces them in the visible feed.
4. Click **Save captured Reddit posts**. Put the resulting `reddit-saved-*.html` file in `~/gdrive/Reddit Saved Media/Captures`.

The collector records the post metadata and source links that Reddit exposes in the rendered cards. It records the capture time. Gallery slides or videos with missing source links are reported in the run log.

## Start the first run

For an initial cutoff, write the URL or ID of the last previously downloaded post to the local `cutoff.txt` file. Use `all-captured-posts` as the value to backfill every captured post. The example below starts a backfill.

```sh
state="$HOME/Library/Application Support/Reddit Saved Media"
printf '%s\n' 'all-captured-posts' > "$state/cutoff.txt"
launchctl kickstart "gui/$(id -u)/local.reddit-saved-media"
```

The regular schedule works too. For future captures, include the first post from your previous processed capture so the scheduler can find the cutoff. A completed pass updates the cutoff and moves the input HTML into the `Processed` subfolder of the capture inbox (`~/gdrive/Reddit Saved Media/Captures/Processed` by default). Keep these HTML snapshots to reconstruct the Saved-post list over time. The log records posts that need review.

To check a capture without downloading, run the downloader in dry-run mode.

```sh
./reddit-saved-download --dry-run --all "/path/to/reddit-saved-capture.html"
```

## Automatic source recovery

The capture snippet collects original image and video sources from crossposts and mixed-media cards. When a card is incomplete, saving a capture also requests the corresponding post page in the signed-in browser at a paced interval. The source parser supports direct Imgur images and Reddit GIF video manifests. Newly recovered video items use video-only formats. Gallery and mixed-media items require a complete set of indexed sources.

The archive records posts with missing source information and retries them when a later Saved capture includes them. Successfully resolved sources are cached so a later incomplete capture can still use the recovered media. Text posts labelled `multi_media` by Reddit can be verified from their full post bodies and recorded as having no attached media.

## Queue and filename format

The default queue is `~/gdrive/Reddit Saved Media/Media Queue`. Organize files with the manual script or move them out in Finder. The archive keys each file by Reddit post ID and gallery item, so moving it out of the queue does not result in a new download.

```text
r_origami u_example posted-2026-11-17 id-abc123 item-03of05 downloaded-2026-12-24 image-2424x2424 Folded vespa.jpg
```

The first seven fields have no spaces. Use `filename.split(" ", 7)` in Python to get those fields and the remaining title. `u_[deleted]` and `u_[unknown]` distinguish a Reddit deleted-author marker from an absent author. Post and download dates are UTC. The full title, permalink, sources, capture time, and available media properties are in the local `media-metadata.jsonl` export.

## Organize the queue manually

The organizer uses Python 3.11 or newer for its built-in TOML parser (`tomllib`). It uses the `python3` on your `PATH`. Edit your personal `~/gdrive/Reddit Saved Media/organize.toml` to set the root for organized files and map subreddits to relative destination folders.

```toml
root = "~/gdrive/Media"

[subreddits]
origami = "Art/Origami"
generative = "Art/Generative"
fractals = ""
```

After each download batch, the mapping lists subreddits with successfully downloaded media in case-insensitive alphabetical order. Existing destination assignments and the root are preserved, newly downloaded subreddits receive empty destinations, and subreddits without downloaded media are removed. Subreddit names are matched case-insensitively. Each destination must be an existing folder under the configured root. Blank, absent, invalid, or nonexistent destinations leave the corresponding files in the queue.

Run these commands from the checkout when you want to organize the queue. The first previews the moves. The second moves files into existing mapped folders.

```sh
./reddit-saved-organize --dry-run
./reddit-saved-organize
```

The organizer keeps each queue filename and filesystem creation date when moving the file. Sort by Date Created in Finder to browse by creation order. It reports unmapped subreddits, invalid or unavailable destination folders, and destination conflicts, shares the downloader's lock, and records organized paths in the archive and metadata export. Files already moved through Finder remain in the download archive.

## Logs and local state

The LaunchAgent appends to `~/Library/Application Support/Reddit Saved Media/run.log`. Each invocation attempts up to 100 source items, with a randomized three-to-nine-second interval by default. Posts are downloaded from oldest-saved to newest-saved, regardless of media type, with gallery and mixed-media items in their original order. A retryable interruption or a batch with more work can exit with status 75. A Reddit throttle response starts a cooldown before the next request.

Keep capture HTML, media, the personal organizer mapping, the SQLite archive, cutoff, metadata index, logs, state backups, and any local per-post options out of Git.

After a successful scheduled run (including a completed partial batch), the scheduler backs up the local SQLite archive, cutoff, organizer mapping, per-post picture-only options, and any saved original queue creation-date records. It creates a consistent SQLite snapshot locally, verifies the ZIP, and publishes it to `~/gdrive/Reddit Saved Media/Backup/reddit-saved-media-latest.zip` (the capture inbox's parent `Backup` folder for custom paths). It retains the previous valid ZIP when the state changes. Idle successful runs also check for changes, and unchanged backups are left alone.

To restore on another Mac, stop the scheduled job and extract the ZIP into a temporary local folder. Restore `archive.sqlite3`, `cutoff.txt`, `picture-only-posts.txt` if present, and any queue creation-date records into the User Library state directory. Restore `organize.toml` to the personal mapping location if needed. Keep the processed captures and media queue in Google Drive. The ZIP contains a manifest of the backup contents and their SHA-256 digests.

```sh
launchctl bootout "gui/$(id -u)/local.reddit-saved-media"
```
