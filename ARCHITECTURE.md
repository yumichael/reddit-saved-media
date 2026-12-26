# Reddit Saved Media architecture

## Purpose and desired outcome

The user wants to keep and browse media from saved Reddit posts even after the originals disappear. Collecting it by hand makes it easy to miss posts, omit gallery items, or lose a video's audio. Repeating the work can undo decisions the user has already made about what to keep.

The goal is a lasting personal collection that takes little effort to maintain. The user should be able to find media in save order, keep the best available quality, spot omissions, and recover from interruptions or a change of computer. Moving, renaming, or deleting an item should remain the user's decision.

This document records decisions whose rationale or consequences matter when changing the system. Keep operating instructions in the [README](README.md) and local implementation details in code and tests.

## Behavioral requirements

- **Capture with visible uncertainty.** Show progress while the user scrolls Saved. Warn about incomplete coverage before export. Let the user stop source recovery and either export partial results or cancel while retaining recovered links in the tab.
- **Archive in the background.** After the user hands off a capture, queue available media in Finder without requiring Reddit credentials. Preserve gallery order and prefer video with audio unless the user requests video only.
- **Respect personal organization.** Remember downloads after files leave the queue. Move files only to existing mapped folders, preserve creation dates, and refuse to overwrite destination files.
- **Make recovery practical.** Let the user inspect progress during downloads, retry failed items, and resolve coverage gaps separately. Keep routine idle runs quiet and report work that needs attention.

## System architecture

The system serves one macOS user. A signed-in browser observes Saved, a scheduled local process archives media, and manual commands manage the collection. A capture file connects the browser and the background process so neither needs to stay open while the other runs.

```mermaid
flowchart TD
    Browser["Browser collector"] -->|Capture JSON| Inbox["Captures"]
    Inbox --> Scheduler["Scheduled processor"]
    Scheduler -->|Capture or retry| Downloader["Downloader"]
    Scheduler -->|Completed capture| Processed["Processed"]
    Downloader -->|Media files| Staging["Local staging"]
    Staging -->|Publish| Queue["Media Queue"]
    Queue -->|Finder or organizer| Library["Personal library"]
    Scheduler <-->|Coverage| Archive[("SQLite archive")]
    Downloader <-->|Items, sources and failures| Archive
    Manual["Status and organizer"] <-->|Inspect and update| Archive
    Archive -->|Snapshot| Backup["State backup"]
    Backup -->|Restore| Archive
```

The diagram shows the main data paths. The scheduler can also finish publishing staged files. The user can browse or move published media without running any application code.

### State ownership

| State                                        | What it establishes                                                                                                   |
| -------------------------------------------- | --------------------------------------------------------------------------------------------------------------------- |
| Browser `localStorage`                       | A per-account scroll target from a previous export. The browser cannot see which files reached the archive.           |
| Capture JSON                                 | What the browser observed at a particular time, including known omissions and available sources.                      |
| `archive.sqlite3`                            | Download identities, pending work, cached sources, failures, recorded organizer moves, and coverage history.          |
| Staging and Media Queue                      | Files awaiting publication and files available to the user. Finder can change the queue independently of the archive. |
| `paths.json`                                 | Installed locations for the inbox, queue, and mapping.                                                                |
| `organize.toml` and `picture-only-posts.txt` | User choices about destinations and video-only downloads.                                                             |
| `media-metadata.jsonl`                       | A regenerable export of archive metadata.                                                                             |
| Backup ZIP                                   | A snapshot of local application state. Media and captures need separate retention.                                    |

### Execution and privacy boundaries

Only the browser uses the signed-in session to recover post pages. The downloader uses captured or cached sources, derives related video manifest URLs, and lets media tools fetch the referenced streams. Background processing requires no Reddit cookies or OAuth credentials.

The browser script runs directly without a build. The installed Python runtime uses the Python 3.11+ standard library and external media tools. Because `launchd` supplies a limited environment, [install](install) records tool search paths and copies the scheduler, downloader, and their modules into the local state's `bin/` directory. Status, organization, and restore run from the checkout. Rerun the installer to deploy runtime changes.

Keep the repository safe to publish. Use synthetic examples and fixtures. Keep personal captures, media, configuration, logs, state, backups, local paths, email addresses, and real Reddit identities and post data out of version control. For this single-user workflow, prefer explicit one-time migrations when formats change. The scheduler warns about obsolete HTML captures and processes version 1 JSON.

## Design decisions and rationale

### Coverage and download success are independent

Reddit can replace scrolled-off cards with empty placeholders. The collector retains earlier observations as cards change and distinguishes confirmed non-post slots from unknown positions. A capture with posts at slots 0 and 2 is valid. If slot 1 is a confirmed skip, the posts are contiguous. Otherwise the archive records an internal gap for a current capture. Duplicate feed positions block browser export.

The browser and archive each remember up to ten leading post IDs as anchors. Two anchors in their previous order provide evidence of overlap even if some posts were unsaved. This keeps one re-saved post from confirming a multi-post target on its own.

The archive can advance its baseline only for a capture that starts at the top, is at least as recent as the baseline, and has no unidentified cards. Advancing can leave gaps open or create a new one.

A single remembered anchor illustrates why the browser and archive can disagree. Suppose the previous capture contained only A. The browser marks its target reached anywhere it sees A. For captures eligible to advance the baseline, the archive handles three cases.

- With A followed by B, the archive keeps its previous baseline.
- With B followed by A, the archive upgrades the baseline because a multi-post capture ends at A.
- With B and C but no A, the archive advances and records a gap from C back to A.

A capture older than the baseline cannot open gaps. To close a gap automatically, a capture at least as recent as the gap must have no unidentified cards and show a contiguous run bridging the newer endpoint to the older endpoint or two surviving ordered anchors. A mid-feed capture can supply that evidence.

Consequently, reaching the browser target, completing a capture, and closing all recorded gaps answer three different questions. Clearing the browser target leaves the archive unchanged.

### Source selection and ordering

The scheduler sorts capture filenames. Within each capture the downloader reverses the feed order and keeps items within each post in their original order. Finder creation dates reflect when the files were created during download. Retries and later captures of older posts can put files out of global save order.

Incomplete cards may be resolved by a later capture or a validated cached source. Crossposts use the resolved media kind when available. For video, DASH is preferred because HLS can expose only lower resolutions. When DASH lacks audio, ordinary video downloads also probe available HLS sources. Video-only fallback is allowed. Reddit GIFs prefer silent video, while an explicit picture-only override requires a video-only stream. Known Imgur removed-image placeholders are rejected.

### Download identity survives filesystem changes

The archive identifies an item by Reddit post ID and item index. Checking for a filename in the queue would cause a user's filing or deletion decisions to trigger repeat downloads.

SQLite and the filesystem cannot commit a move together. The downloader stages a completed file locally, commits its metadata and a `pending=1` row, publishes the file without overwriting a destination, then clears the flag. A publication error stops the batch without charging the item a download failure.

After interruption, a staged file and an identical destination can be reconciled. Different contents cause a conflict. If the staged file is gone, recovery assumes publication succeeded and clears the flag even if the queue file is also gone. Finder may already have moved it. This preserves deduplication at the cost of being unable to detect a lost staging file in that case.

The organizer records a pending move before moving a tracked file and reconciles interrupted moves on the next run. Across volumes, the filesystem helper copies the file, preserves and verifies its creation time, and publishes it with an exclusive rename.

### Retry and completion semantics

Missing source information goes to `unresolved_posts`. Download failures are tracked per item and exhaust after three failed attempts. A manual retry resets the attempt count and uses cached sources without replaying coverage. Throttling starts a two-hour cooldown shared across downloader runs.

The scheduler interprets the downloader's result in the context of the work it requested.

| Event                                                        | Scheduler behavior                                                                                                                               |
| ------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------ |
| Capture download completes with `0` or needs review with `3` | Record coverage, then move the capture to `Processed/`. A review result raises a notification flag and by itself leaves scheduler status at `0`. |
| Invalid capture or existing processed filename               | Leave the input in place, skip it, and flag the run for review (`3`).                                                                            |
| Standalone retry batch needs review                          | Flag the run for review (`3`).                                                                                                                   |
| Work deferred (`75`)                                         | Leave unfinished captures in the inbox. Committed items count toward progress on the next run.                                                   |
| Publication, coverage update, or processed-file move fails   | Stop processing and report an operational error (`1`).                                                                                           |

After processing returns `0`, `3`, or `75`, the scheduler still attempts publication and backup under the run lock. Lock contention changes a successful status to `75`, and backup failure changes it to `1`. An existing nonzero status survives either outcome.

### Scheduled reporting

The scheduler releases its own lock before sending at most one consolidated notification so a slow notification cannot block the next run. Idle runs and repeated cooldown checks stay quiet. Notification text reaches AppleScript as arguments to keep user data separate from executable code.

Because `launchd` keeps the log file open, rotation copies the log and truncates the original in place. Replacing the file would leave the agent writing to the old file descriptor.

### Concurrency and inspection

`schedule.lock` serializes scheduled runs. A second scheduler exits quietly with `0`. `run.lock` protects archive mutations, media operations, and state backups. Commands needing both acquire the schedule lock first. Acquisition is nonblocking. Busy workers and restore can defer with `75`, while installation reports lock contention as an error (`1`).

Status inspection, downloader and organizer previews, and the scheduler's retry check read SQLite without taking `run.lock`. Status and downloader previews use a single read transaction for consistent multi-table results. The archive uses SQLite's `DELETE` journal mode so read-only clients can operate without WAL sidecar files. Backup takes the run lock even though its SQLite source connection is read-only, because the snapshot must be coordinated with companion files.

### Personal configuration

Mapping synchronization adds newly published subreddits with empty destinations and sorts entries case-insensitively. It preserves supported annotations and checks for concurrent edits before replacement. A mapping error can require review while allowing capture processing to finish.

The status command checks for unrecognized picture-only tokens under the run lock before editing. Removing IDs can reformat the affected line. Removing its last ID also removes its inline comment.

### Recovery limits

Backup verifies a local SQLite snapshot, defers while media are pending, and checks the ZIP against its SHA-256 manifest. A valid prior backup that includes the mapping protects against silently dropping it when unavailable. Unchanged state leaves the backup alone. A validated prior version can rotate to `previous` when the state changes.

Restore validates the bundle and stages replacements beside their destinations. Installation and restore acquire both locks before stopping a managed LaunchAgent. Restore leaves an agent configured for a different state directory alone. If publishing fails, restore attempts rollback. If rollback fails, an agent stopped for the restore stays stopped to protect partial state.

Filename-based rebuild recovers identities from surviving recognizable files. Captures can supply timestamps and coverage information. Neither source can establish which missing files the user previously downloaded and deleted.

## Cross-component contracts

Use this table to identify what must change together. The linked files define the detailed formats and validation rules.

| Contract            | Where to check when changing it                                                                                                                                                                                                                                                                                                                           |
| ------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Installed runtime   | Keep `SCRIPTS` in [install](install) complete for every import used by the [scheduler](reddit-saved-schedule) and [downloader](reddit-saved-download).                                                                                                                                                                                                    |
| Capture Contract v1 | Keep the [browser exporter](reddit-saved-capture.js) compatible with the [Python validator](reddit_saved_capture.py). Both must agree on feed positions, source kinds, and normalization of profile names such as `u/name` to `u_name` so mappings use one key.                                                                                           |
| Coverage            | Coordinate anchor window changes across the [browser](reddit-saved-capture.js) and [ledger](reddit_saved_capture.py). Check both [HUD tests](tests/test_capture_js.py) and [ledger tests](tests/test_capture.py) for their distinct decisions.                                                                                                            |
| Batch budget        | The [downloader](reddit-saved-download) reports attempts, outcomes, throttle state, and publication failures through `--summary-json`. The [scheduler](reddit-saved-schedule) budgets attempts across captures and retries, including unsuccessful requests.                                                                                              |
| Installed paths     | [Configuration](reddit_saved_config.py) supplies defaults when `paths.json` is absent and rejects invalid installed settings. Without an explicit mapping, a changed inbox determines the scheduler's mapping directory, a changed queue determines the standalone downloader's, and the [organizer](reddit-saved-organize) keeps the configured mapping. |
| Archive format      | Coordinate [download setup](reddit-saved-download), [backup snapshots](reddit_saved_backup.py), and [rebuild](reddit-saved-restore) so each produces an archive compatible with read-only inspection.                                                                                                                                                     |
| Queue filenames     | [Metadata generation](reddit_saved_metadata.py) and [rebuild](reddit-saved-restore) share the [seven-field prefix](README.md#queue-and-filename-format). Preserve recoverable identity when changing title truncation or field layout.                                                                                                                    |
| Backup members      | [Backup](reddit_saved_backup.py) writes a manifest and archive plus available path settings, mapping, picture-only options, and queue creation-date records. Keep the [restore allowlist and validation](reddit-saved-restore) in sync with optional and required members.                                                                                |
