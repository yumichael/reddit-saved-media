# Reddit Saved Media

Capture the Reddit Saved posts you scroll through in Chrome and queue their source media in Finder. This is a macOS workflow for manually capturing the listing and automatically processing the resulting local HTML. The downloader reads source URLs from the capture without sending your Reddit login cookies or OAuth credentials.

## Install on macOS

Use Python 3.10 or newer, gallery-dl, yt-dlp, and FFmpeg. Homebrew can install the media tools.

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

The regular schedule works too. For future captures, include the first post from your previous processed capture so the scheduler can find the cutoff. A completed pass updates the cutoff and moves the input HTML into the local `processed` directory. The log records posts that need review.

To check a capture without downloading, run the downloader in dry-run mode.

```sh
./reddit-saved-download --dry-run --all "/path/to/reddit-saved-capture.html"
```

## Queue and filename format

The default queue is `~/gdrive/Reddit Saved Media/Media Queue`. Organize files with the manual script or move them out in Finder. The archive keys each file by Reddit post ID and gallery item, so moving it out of the queue does not result in a new download.

```text
r_origami u_example posted-2026-11-17 id-abc123 downloaded-2026-12-24 item-03of05 image-2424x2424 Folded vespa.jpg
```

The first seven fields have no spaces. Use `filename.split(" ", 7)` in Python to get those fields and the remaining title. `u_[deleted]` and `u_[unknown]` distinguish a Reddit deleted-author marker from an absent author. Post and download dates are UTC. The full title, permalink, sources, capture time, and available media properties are in the local `media-metadata.jsonl` export.

## Organize the queue manually

The organizer requires Python 3.11 or newer. Edit your personal `~/gdrive/Reddit Saved Media/organize.toml` to set the root for organized files and map subreddits to relative destination folders.

```toml
root = "~/gdrive/Media"

[subreddits]
origami = "Art/Origami"
generative = "Art/Generative"
fractals = ""
```

Subreddit names are matched case-insensitively. Blank or absent destinations leave files in the queue. Use nested relative paths to organize files under the configured root.

Run these commands from the checkout when you want to organize the queue. The first previews the moves. The second creates mapped folders and moves the files.

```sh
./reddit-saved-organize --dry-run
./reddit-saved-organize
```

Organized filenames begin with the download date and then the post date.

```text
2026-12-24 posted-2026-11-17 r_origami u_example id-abc123 item-03of05 image-2424x2424 Folded vespa.jpg
```

The organizer recovers the full post title from the local archive and truncates the complete filename to 255 UTF-8 bytes. It reports unmapped subreddits and destination conflicts, shares the downloader's lock, and records organized paths in the archive and metadata export. Files already moved through Finder remain in the download archive.

## Logs and local state

The LaunchAgent appends to `~/Library/Application Support/Reddit Saved Media/run.log`. Each invocation attempts up to 100 source items, with a randomized three-to-nine-second interval by default. A retryable interruption or a batch with more work can exit with status 75. A Reddit throttle response starts a cooldown before the next request.

Keep capture HTML, media, the personal organizer mapping, the SQLite archive, cutoff, metadata index, logs, and any local per-post options out of Git. Back up `archive.sqlite3` and `cutoff.txt` separately if you need the download history and checkpoint on another Mac. Stop the job before copying its state.

```sh
launchctl bootout "gui/$(id -u)/local.reddit-saved-media"
```
