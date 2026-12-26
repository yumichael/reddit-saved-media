# Architecture & Load-Bearing Design Decisions

This document explains what Reddit Saved Media must accomplish, how its components and state fit together, and why its load-bearing decisions exist. Operational instructions live in [README.md](README.md), and exact mechanics live in the code and tests.

**Maintenance scope rule:** Record decisions whose rationale, constraints, or consequences a developer needs to understand before changing the system—cross-component contracts, persistent-state semantics, externally imposed constraints, and deliberate tradeoffs. Leave locally self-explanatory implementation details to code comments, tests, and `README.md`; as a rule of thumb, if a point cannot be described without naming a specific internal function from this repository, it does not belong here.

## 1. Purpose, Desired Outcome, & Project Constraints

### The Problem

The user saves Reddit posts containing images, GIFs, multi-item galleries, videos, and crossposts over time and wants a lasting, original-quality, personally organized local media collection independent of Reddit's continued availability—protecting against posts later being deleted, removed, or buried in Reddit's Saved list.

### Why an Application Is Needed

- **Manual saving breaks down on real posts:** Saving media post-by-post is tedious and error-prone across multi-item galleries, crossposts, and videos whose video and audio streams are delivered separately.
- **Inconsistent naming and lost provenance:** Saving files by hand leads to inconsistent organization and cryptic filenames, stripping away the origin of each media piece—its subreddit, author, post title, source post, gallery position, and dates.
- **Easy to lose track of saved history:** Dynamic feeds interleave non-post items, making it easy to stop scrolling too early and leave unnoticed gaps, or lose track of which saved posts have already been archived.
- **Personal sorting conflicts with deduplication:** Once downloaded files are sorted into topic folders, renamed, or deleted locally, a naive workflow forgets what was already archived and downloads duplicates.
- **Real-world interruptions derail ad-hoc workflows:** Rate limits, temporary host failures, unavailable storage, and machine migrations easily cause missed items, broken state, or stalled progress without dedicated tracking and recovery.

### Desired Outcome

- **Minimal effort with confidence in completeness:** Archiving newly saved posts requires minimal recurring effort, makes it clear whether everything since the last archive was covered, and surfaces omissions or failures loudly rather than silently dropping items.
- **Consistent naming, preserved provenance, and faithful media:** Every archived item retains original quality (with video audio preserved when available and per-post silent overrides supported), uses a uniform naming scheme that preserves its Reddit origin and metadata, and reflects save order wherever possible.
- **Freedom to organize or delete:** The user can freely sort files into personal folders, move them back for re-sorting, or delete unwanted items without ever causing duplicate downloads or losing their personal organization preferences.
- **Quiet, inspectable operation:** Background work stays unobtrusive when idle or waiting, alerts the user concisely when work finishes or needs attention, and allows inspecting health or retrying failures at any time.
- **Recoverable, private, and single-user simple:** Both the media collection and its tracking history remain recoverable across interruptions and machine migrations, account credentials and personal data stay private, and the tool remains simple and focused on one user.

### Project Constraints

- **Single-user, no-legacy-compatibility policy:** This is a personal macOS tool for one user. Format or config transitions use one-time local migrations rather than carrying backward-compatibility shims for obsolete inputs; obsolete files warn or fail cleanly instead of triggering hidden fallback behavior.
- **Always safe to publish:** The repository may be switched between public and private on GitHub at any time. Personal captures, configs, archives, metadata exports, logs, state backups, personal macOS paths or emails, and real Reddit usernames, post IDs, or titles must never be committed.
- **Zero third-party package dependencies:** Runtime scripts rely only on Python 3.11+ standard library modules, standard external media CLIs (`gallery-dl`, `yt-dlp`, `ffmpeg`/`ffprobe`), and built-in macOS tools, with no third-party Python or JavaScript package dependencies or build step.

## 2. System Architecture & State Ownership

```mermaid
flowchart TD
    A["Reddit Saved (Chrome tab)"] --> B["Browser collector (reddit-saved-capture.js)"]
    B --> C["Capture JSON (Captures/)"]
    C --> D["Scheduled processor (reddit-saved-schedule)"]
    D --> E["Downloader (reddit-saved-download)"]
    E --> F["Local staging (state/staging/)"]
    F --> G["Media Queue"]
    G --> H["Personal media library"]
    I["Manual organizer (reddit-saved-organize)"] --> H
    G --> I

    D <--> J[("SQLite archive (archive.sqlite3)")]
    E <--> J
    I <--> J
    K["Status & maintenance (reddit-saved-status)"] <--> J
    J --> L["Backup ZIP (Backup/)"]
    L --> M["Backup restore (reddit-saved-restore backup)"]
    M --> J
    G --> N["Archive rebuild (reddit-saved-restore rebuild)"]
    H --> N
    C -. "optional" .-> N
    N --> J
```

### Execution Boundaries

- **Signed-in browser tab:** `reddit-saved-capture.js` runs directly in Tampermonkey/Userscripts or Chrome DevTools Snippets on Reddit's Saved page, captures virtualized cards, performs paced `/comments/<id>/` lookups for incomplete recoverable cards (`crosspost`, `multi_media`, `gallery`, `video`, `gif`), and exports Capture Contract v1 JSON.
- **Installed LaunchAgent runtime (`state/bin/`):** `./install` copies the scheduled runtime bundle (`SCRIPTS` in [install](install)) into the selected state directory's `bin/` subfolder (by default, `~/Library/Application Support/Reddit Saved Media/bin`), persists `state/paths.json`, and loads `local.reddit-saved-media`. The LaunchAgent runs `reddit-saved-schedule` hourly and on load, which drives `reddit-saved-download`, updates coverage, exports metadata, syncs `organize.toml`, updates backups, and sends macOS notifications.
- **Checkout-run manual CLIs:** `reddit-saved-organize`, `reddit-saved-status`, and `reddit-saved-restore` run directly from the repository checkout against the same `state/` directory and `paths.json`.

### State Ownership

| State                    | Location                            | Authority & Meaning                                                                                                                                                                                       |
| ------------------------ | ----------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Browser `localStorage`   | Chrome (`www.reddit.com`)           | Advisory scroll target (last clean capture's top post and 10-post anchor window) scoped per Reddit account.                                                                                               |
| Capture JSON             | `Captures/` & `Captures/Processed/` | Immutable point-in-time evidence of observed Saved posts, media sources, and feed continuity.                                                                                                             |
| SQLite archive           | `state/archive.sqlite3`             | Authoritative record of downloaded `(post_id, item)` keys, pending publishes, retries, unresolved posts, cached sources, organized paths, `coverage_state`, and `coverage_gaps`.                          |
| Local staging            | `state/staging/`                    | Transient holding area for completed downloads awaiting exclusive publication into `Media Queue`.                                                                                                         |
| Media Queue              | `Media Queue/`                      | Published media files awaiting manual sorting or `reddit-saved-organize`.                                                                                                                                 |
| `organize.toml`          | Media home                          | User-owned root directory and subreddit-to-folder mapping preferences.                                                                                                                                    |
| `paths.json`             | `state/`                            | Installed inbox, queue, and mapping locations shared across commands.                                                                                                                                     |
| `backoff-until`          | `state/`                            | Persistent download cooldown timestamp shared across invocations after rate limiting.                                                                                                                     |
| `picture-only-posts.txt` | `state/`                            | User-owned per-post list forcing video-only downloads even when audio exists.                                                                                                                             |
| `media-metadata.jsonl`   | `state/`                            | Regenerable JSONL export derived from `archive.sqlite3`.                                                                                                                                                  |
| Backup ZIPs              | `Backup/`                           | ZIP- and SHA-256-verified snapshots (`latest` and previous copy) of local state, including `organize.toml` when present; restore performs additional config-syntax and export validation before applying. |

These ownership boundaries explain several key behaviors directly:

- Deleting or moving a downloaded file in Finder does not trigger a re-download because download identity lives in `archive.sqlite3`, not the filesystem.
- Clicking **Clear target** in the browser HUD resets only Chrome's advisory reminder and never alters `coverage_state` or `coverage_gaps` in `archive.sqlite3`.
- Processing a capture cleanly does not by itself prove complete history; gaps remain tracked in `coverage_gaps` until contiguous evidence bridges them or the user dismisses them.
- Rebuilding `archive.sqlite3` from media filenames recovers identities for surviving files, but cannot reconstruct download history for files that were already deleted.

## 3. Design Decisions & Rationale

### Browser-Only Authentication and Interruptible Recovery

Only `reddit-saved-capture.js` runs in the signed-in browser tab and uses `credentials: "same-origin"` when fetching `/comments/<id>/` to recover missing metadata, pacing lookups with a 3–6 second randomized pause and stopping on HTTP `403`/`429` or network-security blocks. The Python downloader never reads or transmits Reddit cookies or OAuth tokens; it accepts only direct media source URLs (`i.redd.it`, `i.imgur.com`, `v.redd.it`), derives related video manifests, and delegates fetching to `gallery-dl` and `yt-dlp`. Keeping authentication strictly in the browser avoids storing long-lived Reddit credentials on disk and isolates login-gated lookups to explicit user-initiated captures.

Because paced per-post recovery can take a minute or more on large captures with many crossposts or lazy-loaded galleries, the HUD shows live captured and incomplete recoverable counts plus **Save now** (abort remaining lookups and export immediately with partial recoveries) and **Cancel** (abort without exporting or updating `localStorage`). Both controls abort in-flight fetches and pauses immediately while retaining already-recovered links in tab memory so a subsequent Save click skips completed lookups.

### Download Identity Survives Filesystem Changes

Downloaded media is keyed by `(post_id, item)` in `archive.sqlite3`, independent of where—or whether—the file still exists on disk.

Users routinely rename, sort, and delete files after downloading them; treating queue or library presence as download history would undo those decisions on later captures. Consequently, normal deduplication relies on keeping `archive.sqlite3` (and its automated backups) intact, while `reddit-saved-restore rebuild` serves as a fallback for surviving files.

### Download Ordering, Retries, and Rate-Limit Cooldown

`reddit-saved-schedule` processes pending `reddit-saved-*.json` captures oldest-first, and `reddit-saved-download` downloads posts within each capture oldest-saved to newest-saved while preserving `1..N` order for gallery and mixed-media items. Processing oldest-first makes Finder creation dates reflect save order for normal captures (later retries and historical backfills reflect their actual download time).

Transient download errors retry up to 3 attempts (`attempts < 3`) before becoming exhausted. While retryable failures remain, the capture returns `PENDING` and stays in `Captures/`, temporarily holding newer captures behind it; exhaustion at 3 attempts prevents a single broken host URL from indefinitely blocking newer captures from advancing to `Processed/`. Exhausted items remain visible in `reddit-saved-status` and can be re-queued via `reddit-saved-status retry-failures`, which `reddit-saved-schedule` executes via `reddit-saved-download --retry-failures` using cached `resolved_sources` without re-processing archived captures or altering `coverage_state`. A Reddit `429` or network-security response atomically writes a 2-hour `state/backoff-until` cooldown rather than hammering Reddit.

### Separate Browser Scroll Aid and Authoritative Coverage Ledger

Both `reddit_saved_capture.py` and `reddit-saved-capture.js` retain a 10-post anchor window and require at least two remembered anchors in recorded order to confirm overlap for multi-post baselines, preventing a single unsaved-and-re-saved post near the top from falsely confirming overlap. Captures that do not cover the top of Saved (slot `0`, whether a post or a confirmed non-post in `skipped_indices`), skip unaccounted slots, encounter unidentified cards, or have not confirmed overlap with the remembered target show prominent HUD warnings and require explicit confirmation before saving.

However, the browser `localStorage` target is strictly an advisory scroll aid, while `archive.sqlite3` is the sole authoritative ledger. Browser storage cannot observe discarded capture files, `dismiss-gap` commands, restores, or captures processed on another machine, so mirroring `coverage_gaps` in `localStorage` would inevitably drift.

The SQLite ledger also enforces stricter baseline advancement rules than the HUD: captures with `unidentified_count > 0` never advance `coverage_state` or close existing gaps, and historical captures (`captured_at < previous_captured_at`) never overwrite `latest_top_post_id` or open new gaps.

Singleton baselines highlight this distinction directly. The browser HUD treats a 1-post singleton target as reached whenever that post appears (still raising red coverage warnings if slot `0` or continuity is missing). In the SQLite ledger, when a singleton baseline is present in a subsequent qualifying capture, the ledger upgrades it only if the capture contains multiple posts and ends at that anchor; when the anchor is absent, the ledger advances while recording a gap back to it.

### SQLite `DELETE` Journal Mode for Read-Only Readers

Five read-only archive paths open `archive.sqlite3` with `?mode=ro`: four lock-free inspection paths (`reddit-saved-download --dry-run`, `reddit-saved-organize --dry-run`, `reddit-saved-status`, and `reddit-saved-schedule`'s retry check) plus `reddit_saved_backup.py`'s live snapshot (which runs while `reddit-saved-schedule` holds `run.lock`).

Under SQLite WAL mode, opening a database with `?mode=ro` can create `-wal`/`-shm` sidecars or fail on read-only directories. Archive creation, download setup (checking current `PRAGMA journal_mode` first to avoid unnecessary exclusive locks while self-healing externally WAL-flipped databases), and backup snapshots therefore enforce `PRAGMA journal_mode=DELETE`.

### Non-Blocking Lock Hierarchy and Lock-Free Inspection

Two `fcntl.flock(..., LOCK_EX | LOCK_NB)` locks in `state/` coordinate concurrency: `schedule.lock` serializes scheduled runs (contention exits `0` silently so overlapping `launchd` triggers are no-ops), and `run.lock` serializes archive, queue, config, and backup mutations during normal operations (contention exits `75` / `PENDING` or defers in runtime and restore commands, whereas `./install` exits `1` after creating missing directories and any absent initial mapping before acquiring either lock). Any command acquiring both locks (`install`, `reddit-saved-restore`, `reddit-saved-schedule`) must acquire `schedule.lock` before `run.lock` to prevent deadlocks, and `install` and `reddit-saved-restore` must hold both locks before calling `launchctl bootout`.

The four inspection paths above skip `run.lock` so inspection stays responsive during long downloads. Only the default `reddit-saved-status` report and `reddit-saved-download --dry-run` wrap their archive queries in a single read transaction for cross-table consistency. The organizer preview and scheduler retry check can observe a commit between queries.

### Durable Staging, Exclusive Publication, and Reconcile-on-Retry

SQLite transactions and the rollback journal protect updates to the live `archive.sqlite3`. For files such as `paths.json`, `picture-only-posts.txt`, `backoff-until`, and backup ZIPs, writers use `fsync` on a sibling temporary file before atomically replacing the destination. The metadata export and mapping sync also use sibling temporary files and replacement, without an explicit `fsync`.

A SQLite transaction cannot include a filesystem move. The downloader stages each completed file in `state/staging/`, commits `(post_id, item, filename, pending = 1)` in SQLite, and publishes the file to `Media Queue` via non-overwriting exclusive rename on the same volume, or a cross-volume copy with macOS creation-time preservation and atomic destination publication followed by source deletion. Queue publish failures abort the download batch immediately without incrementing `failures`, preventing a disconnected cloud drive from burning retry attempts.

On retry, interrupted `pending = 1` rows reconcile byte-identical files already present in `Media Queue` and mark `pending = 0`. If the staging file is already gone for a `pending = 1` row, publication assumes the move already succeeded—because Finder may have moved the published file out of `Media Queue` before SQLite committed. Similarly, `reddit-saved-organize` verifies `root` upfront and records pending moves in `organized_media` before moving so interrupted moves reconcile cleanly on the next run.

### Non-Destructive User Configs and Re-Organizable Queue

`organize.toml` and `picture-only-posts.txt` are hand-edited user files that are also updated by CLI tools. Mapping sync sorts `[subreddits]` alphabetically without regard to case and preserves existing assignments, comments, and formatting. It refuses to overwrite unsupported TOML or detected concurrent edits.

The downloader flags mapping sync errors as `NEEDS_REVIEW` once retryable work finishes. During post-run recovery, the scheduler logs sync errors without flagging the run for review and still attempts a backup. An otherwise idle run can therefore publish pending media, back up an invalid mapping, and exit successfully without notifying the user.

The status command's `picture-only-posts.txt` updates preserve standalone comment lines and untouched lines verbatim (removing the last post ID on a line drops that line and its inline comment) and refuse to modify files containing unrecognized tokens.

`reddit-saved-organize` moves only tracked files into existing subfolders under `root`, preserves Finder creation dates across volumes, never overwrites existing files, and allows previously organized files moved back into `Media Queue` to be re-organized under updated mappings.

### Recoverable Queue Filenames Within APFS Limits

Queue filenames pack seven space-free metadata fields (subreddit, author, post date, post ID, item index, download date, and media technical summary) before the title and lowercase extension, NFC-normalized and capped at 210 UTF-8 bytes on grapheme-cluster boundaries.

Staying well below APFS's 255-byte limit leaves headroom for temporary prefixes and cloud-sync suffixes without splitting Unicode clusters. Encoding identity directly in the filename also makes `reddit-saved-restore rebuild` possible if both local state and backups are lost—which creates a strict coupling between filename generation and restore parsing.

### Reddit Platform and Media-Host Constraints

- **Collision-free `u_` profile subreddits:** Reddit internally represents every user profile as a subreddit named `u_<username>` and reserves the `u_` prefix so regular subreddits cannot start with `u_`. Normalizing `u/` and `user/` to `u_` unifies Reddit's inconsistent HTML (`r/u_<username>` vs. `u/<username>`) without collision risk.
- **Zero-indexed feed & DOM virtualization:** Reddit's Saved feed starts at `feedindex="0"` (which may hold a post or a confirmed non-post recorded in `skipped_indices`) and dehydrates scrolled-off cards into empty skeletons. `reddit-saved-capture.js` treats slot `0` as the first feed position, records confirmed ads/promoted posts/saved comments in `skipped_indices`, never overwrites captured metadata with empty strings, and never reverts enriched `content-href` values back to stale DOM attributes.
- **DASH vs. HLS video streams & audio preservation:** Recovered HLS manifests can advertise SD-only streams, so the downloader probes DASH first. It derives both manifests from a bare Reddit video URL when no indexed sources are available, and can derive DASH from a standard HLS playlist URL. For ordinary videos, it probes available HLS candidates when DASH lacks audio. A DASH-only source list yields no HLS candidate, so even a video with audio available through HLS can be archived without audio.
- **Media selection and crossposts:** Complete `resolved_sources` cache entries take precedence over incomplete capture cards for crosspost resolution. The downloader checks `resolved_kind` before `kind` so crossposted videos follow the ordinary preference for audio with video-only fallback. Reddit GIFs prefer video-only streams with a fallback to other video formats. Overrides in `picture-only-posts.txt` require video-only streams.
- **Imgur tombstones & media inspection fallbacks:** Deleted Imgur images return a 503-byte `removed.png` placeholder rejected by filename or exact SHA-256 digest before archiving. Video inspection prefers `ffprobe` JSON (accounting for rotation matrices and ignoring `attached_pic` streams) with `ffmpeg` fallback; image inspection prefers `/usr/bin/sips` with `ffprobe` fallback.

### macOS LaunchAgent Lifecycle and Log Rotation

- **Isolated installed runtime:** `launchd` starts agents with a minimal `PATH`, so `./install` copies `SCRIPTS` to `state/bin/`, records the tool directories in shell search order (appending `/usr/bin:/bin:/usr/sbin:/sbin` for `osascript` and `sips`), and sets `umask 0o077` (plist `Umask` `63`). `launchctl bootstrap` retries with backoff after `bootout` to handle macOS teardown races.
- **Python interpreter selection:** Outside a virtual environment, the installer prefers a stable `PATH` directory whose `python3` resolves to the running interpreter. Inside a virtual environment, it retains that environment's interpreter directory in the agent's `PATH`. Removing the environment can cause the agent to run a different Python or fail to start.
- **Reinstallation:** Each install writes `paths.json` and the LaunchAgent plist from the current flags and defaults. Omitting custom paths can redirect the agent to a different archive, inbox, queue, mapping, or backup location. Omitting `--no-notify` re-enables notifications.
- **In-place log rotation:** Because `launchd` keeps `StandardOutPath`/`StandardErrorPath` open, `run.log` rotates to `run.log.1` above 5 MB by copying and truncating in place (`os.truncate`) rather than unlinking or renaming.

### Path Configuration and Recovery

Rejecting invalid installed paths prevents accidental writes to default locations. Downloader dry-runs and state-only status subcommands bypass the path loader because they need only the state directory and any explicit inputs. Backup restore can recover from malformed local `paths.json` using explicit or fallback targets. It still validates any `paths.json` in the backup. Rebuild loads installed paths only when it needs a queue or mapping location from configuration.

An explicit `--mapping` selects the mapping file whenever a command uses one. The configured mapping comes from local `paths.json` and defaults to `~/gdrive/Reddit Saved Media/organize.toml` when that configuration is absent.

| Command                                                              | Mapping selection without `--mapping`                                                                                                                                                                                                                                                            |
| -------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `install`                                                            | Use the selected inbox's parent on every install.                                                                                                                                                                                                                                                |
| `reddit-saved-schedule` and the default `reddit-saved-status` report | Use the configured mapping unless an explicit `--inbox` differs from the configured inbox. In that case, use the new inbox's parent.                                                                                                                                                             |
| `reddit-saved-download`                                              | Apply the same rule to `--queue` and the configured queue.                                                                                                                                                                                                                                       |
| `reddit-saved-organize`                                              | Keep the configured mapping even when the queue changes.                                                                                                                                                                                                                                         |
| `reddit-saved-restore backup`                                        | With an explicit inbox, keep the local mapping if the inbox matches valid local settings. Otherwise use that inbox's parent. Without an explicit inbox, prefer valid local settings, then the parent of a folder named `Backup` containing an explicitly supplied ZIP, then the default mapping. |
| `reddit-saved-restore rebuild`                                       | Use the configured mapping to locate the organized library. Explicit scan directories bypass mapping discovery.                                                                                                                                                                                  |

### Validated Backups and Rollback-Safe Restore

Backups defer while any `media.pending != 0` row exists, refuse to drop an unavailable `organize.toml` if the previous backup included it, snapshot SQLite online into a `DELETE`-mode copy checked with `PRAGMA quick_check`, verify ZIP readability and SHA-256 manifest digests, and stage and integrity-check `latest` locally before rotating it to `previous`.

Backup integrity verification does not validate configuration file syntax; `reddit-saved-restore` performs full restorability validation before touching live files—checking member allowlists, SHA-256 digests, `organize.toml` and `paths.json` syntax, SQLite `quick_check`, and staged `media-metadata.jsonl` generation. Restore refuses to overwrite existing targets without `--force`, stops and restarts the LaunchAgent only when its plist targets the restored `--state` (leaving an agent targeting a different state directory untouched while proceeding with the restore), stages all replacements beside their destinations with rollback on mid-publish failure, and intentionally leaves the LaunchAgent stopped if rollback fails so scheduled runs cannot touch half-restored state.

### Safe, Consolidated macOS Notifications

`reddit-saved-schedule` sends at most one Notification Center alert per notable run _after_ releasing `schedule.lock` (opt-out via `--no-notify` in `reddit-saved-schedule` and `./install`), passing title, subtitle, and message to `osascript -` via `on run argv` (never interpolating text into AppleScript) with a timeout and non-fatal error logging. Consolidating alerts and staying silent on idle runs, no-progress lock deferrals, and repeated cooldown ticks keeps hourly scheduling unobtrusive.

### Exit Code Semantics Between Downloader, Scheduler, and `launchd`

| Code | Constant       | Semantics                                                                                                                                                                                                                                                                                                            |
| ---- | -------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `0`  | —              | Completed cleanly. When a capture's downloader returns `NEEDS_REVIEW` (`3`), `reddit-saved-schedule` still moves the capture to `Processed/` and keeps exit status `0` so `launchd` does not treat completed captures with exhausted or unresolved items as a job failure (while still flagging the run for review). |
| `3`  | `NEEDS_REVIEW` | Retryable work finished, but unresolved posts, exhausted failures (`attempts >= 3`), invalid `organize.toml`, or invalid/duplicate captures need attention. Propagated by `reddit-saved-download`, skipped invalid/duplicate captures in `reddit-saved-schedule`, and `--retry-failures` runs.                       |
| `75` | `PENDING`      | Retryable deferral (`run.lock` busy, active `backoff-until`, `--batch-size` reached, newly triggered 429, or retryable failure) leaving captures in `Captures/` while still allowing post-run publishing and backup.                                                                                                 |
| `1`  | —              | Fatal operational error (invalid capture in standalone `reddit-saved-download`, invalid `paths.json`, unmounted `queue.parent`, queue publish failure, coverage/rename failure, unexpected `OSError`, or a backup failure when no nonzero status was already set).                                                   |

### Isolated, Interpreter-Aligned Test Suite

Subprocess tests run scripts with pytest's active interpreter so tests never silently execute under a different system `python3`, and changes are verified against both the active Python interpreter and the documented Python 3.11 minimum. [tests/conftest.py](tests/conftest.py) stubs `gallery-dl`, `yt-dlp`, `ffmpeg`, and `osascript` on `PATH` so test runs make no network requests and emit no live Notification Center banners. [tests/test_capture_js.py](tests/test_capture_js.py) tests `reddit-saved-capture.js` syntax, shared constants, and HUD flows via macOS JavaScriptCore (`jsc`) without introducing a Node/npm toolchain.

## 4. Cross-Component Contracts

| Contract                             | Source of Truth                                                           | Dependent Components                                                                                                                | What Must Stay Aligned                                                                                                                                                                                                                                                            |
| ------------------------------------ | ------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Installed LaunchAgent bundle         | [install](install) (`SCRIPTS`)                                            | `reddit-saved-download`, `reddit-saved-schedule`, `reddit_saved_*.py`                                                               | Any module imported by the downloader or scheduler must be listed in `SCRIPTS`, and changes to installed scripts require [reinstallation with the original settings](README.md#install-on-macos).                                                                                 |
| Capture Contract v1 schema           | `reddit_saved_capture.py`                                                 | `reddit-saved-capture.js`, `reddit-saved-download`, `reddit-saved-schedule`, `reddit-saved-restore`                                 | `schema_version: 1`, `source: "reddit-saved"`, 0-indexed `feed_index`, disjoint `skipped_indices`, `starts_at_top`, `unidentified_count`, `image`/`dash`/`hls` source kinds, `MAX_GALLERY_SIZE = 1000`, `u_` profile subreddits, whitespace-collapsed titles, UTC ISO timestamps. |
| Anchor window constant               | `reddit_saved_capture.py` (`ANCHOR_WINDOW_SIZE = 10`)                     | `reddit-saved-capture.js` (`TARGET_ANCHOR_WINDOW = 10`), `tests/test_capture_js.py`                                                 | Shared 10-post window size (asserted by test) and ordered two-anchor rule for multi-post overlap; see [Separate Browser Scroll Aid and Authoritative Coverage Ledger](#separate-browser-scroll-aid-and-authoritative-coverage-ledger).                                            |
| SQLite `DELETE` journal mode         | `reddit-saved-download`, `reddit-saved-restore`, `reddit_saved_backup.py` | All `?mode=ro` archive readers                                                                                                      | Keep `archive.sqlite3` in `DELETE` mode; see [SQLite `DELETE` Journal Mode for Read-Only Readers](#sqlite-delete-journal-mode-for-read-only-readers).                                                                                                                             |
| Queue filename layout                | `reddit_saved_metadata.py` (`MAX_FILENAME_BYTES = 210`)                   | `reddit-saved-restore`, `README.md`                                                                                                 | Seven space-free metadata fields plus title and lowercase extension; see [Recoverable Queue Filenames Within APFS Limits](#recoverable-queue-filenames-within-apfs-limits).                                                                                                       |
| Backup ZIP allowlist                 | `reddit_saved_backup.py`                                                  | `reddit-saved-restore`                                                                                                              | Required members: `manifest.json` and `archive.sqlite3`; optional members included when present: `paths.json`, `organize.toml`, `picture-only-posts.txt`, and `queue-creation-dates-before-*.json`. Any new backed-up file must be added to both backup and restore validation.   |
| Internal `--summary-json` contract   | `reddit-saved-download`                                                   | `reddit-saved-schedule`                                                                                                             | `attempts`, `downloaded`, `failed`, `exhausted`, `rate_limited`, `backoff_until`, and `publish_failed` share batch budget and distinguish newly triggered 429s from active cooldowns.                                                                                             |
| Installed path config (`paths.json`) | `reddit_saved_config.py`                                                  | `install`, `reddit-saved-download`, `reddit-saved-schedule`, `reddit-saved-organize`, `reddit-saved-status`, `reddit-saved-restore` | The shared path loader defaults to `~/gdrive/Reddit Saved Media` when `paths.json` is absent and rejects unreadable or malformed files. See [Path Configuration and Recovery](#path-configuration-and-recovery) for mapping selection and recovery exceptions.                    |
