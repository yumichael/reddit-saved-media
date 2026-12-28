# Architecture & Load-Bearing Design Decisions

This document explains what Reddit Saved Media must accomplish, how its components and state fit together, and why its load-bearing decisions exist. Operational instructions live in [README.md](README.md), and exact mechanics live in the code and tests.

**Maintenance scope rule:** Record decisions whose rationale, constraints, or consequences a developer needs to understand before changing the system—cross-component contracts, persistent-state semantics, externally imposed constraints, and deliberate tradeoffs. Leave locally self-explanatory implementation details to code comments, tests, and `README.md`. As a rule of thumb, if a point cannot be described without naming a specific internal function from this repository, it does not belong here. Explain why branches or exceptions matter and what could break if they change. Leave exhaustive decision procedures to code and tests unless independent components must implement the same rules.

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
- **Checkout-run manual CLIs:** `reddit-saved-organize`, `reddit-saved-status`, and `reddit-saved-restore` run directly from the repository checkout. They default to the standard state directory independently of the LaunchAgent. For a custom installation, pass the same `--state PATH` to target the installed archive and its `paths.json`.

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

Only `reddit-saved-capture.js` uses the signed-in browser session to recover missing metadata. The Python downloader works from captured or cached media sources without Reddit cookies or OAuth tokens. Keeping authentication strictly in the browser avoids storing long-lived Reddit credentials in application state and isolates login-gated lookups to explicit user-initiated captures.

Paced per-post recovery can take a minute or more on large captures. Both **Save now** and **Cancel** retain already-recovered links in tab memory so a subsequent save skips completed lookups. Only **Save now** exports a partial result.

Save freezes the post list and capture time before recovery. The collector rechecks the snapshot before export, including on **Save now**. Later rows can invalidate a snapshot but cannot extend its coverage. An increase in missing slots or unidentified cards requires another confirmation. If Reddit shows incompatible feed positions or identities, the collector stops the export and leaves the remembered target unchanged. Capture Contract v1 cannot represent conflicting assignments to the same slot.

### Download Identity Survives Filesystem Changes

Downloaded media is keyed by `(post_id, item)` in `archive.sqlite3`, independent of where—or whether—the file still exists on disk.

Users routinely rename, sort, and delete files after downloading them; treating queue or library presence as download history would undo those decisions on later captures. Consequently, normal deduplication relies on keeping `archive.sqlite3` (and its automated backups) intact, while `reddit-saved-restore rebuild` serves as a fallback for surviving files.

### Download Ordering, Retries, and Rate-Limit Cooldown

`reddit-saved-schedule` processes pending `reddit-saved-*.json` captures in lexicographic filename order. The browser collector embeds a UTC timestamp in each filename so captures sort oldest-first. Renaming captures can change that order.

`reddit-saved-download` downloads posts within each capture oldest-saved to newest-saved while preserving `1..N` order for gallery and mixed-media items. Processing oldest-first makes Finder creation dates reflect save order for normal captures (later retries and historical backfills reflect their actual download time).

Retryable failures temporarily hold newer captures behind the unfinished capture. The three-attempt limit prevents a broken URL from blocking the queue indefinitely. Exhausted items remain visible and can be retried from cached `resolved_sources` independently of the original capture and its coverage history. A shared two-hour cooldown prevents successive runs from repeating requests while Reddit is throttling downloads.

### Separate Browser Scroll Aid and Authoritative Coverage Ledger

Both `reddit_saved_capture.py` and `reddit-saved-capture.js` retain a 10-post anchor window and require at least two remembered anchors in recorded order to confirm overlap for multi-post baselines, preventing a single unsaved-and-re-saved post near the top from falsely confirming overlap. Captures that do not cover the top of Saved (slot `0`, whether a post or a confirmed non-post in `skipped_indices`), skip unaccounted slots, encounter unidentified cards, or have not confirmed overlap with the remembered target show prominent HUD warnings and require explicit confirmation before saving.

However, the browser `localStorage` target is strictly an advisory scroll aid, while `archive.sqlite3` is the sole authoritative ledger. Browser storage cannot observe discarded capture files, `dismiss-gap` commands, restores, or captures processed on another machine, so mirroring `coverage_gaps` in `localStorage` would inevitably drift.

The SQLite ledger also enforces stricter baseline advancement rules than the HUD: captures with `unidentified_count > 0` never advance `coverage_state` or close existing gaps, and historical captures (`captured_at < previous_captured_at`) never overwrite `latest_top_post_id` or open new gaps.

A singleton baseline illustrates the difference. Seeing the sole remembered post anywhere satisfies the browser target. To expand the baseline using that post, the ledger requires a qualifying multi-post capture ending at the remembered anchor. It can advance past a missing anchor while recording a gap back to it.

### SQLite `DELETE` Journal Mode for Read-Only Readers

Read-only inspection must work even when the archive directory is read-only. Under SQLite WAL mode, opening a database with `?mode=ro` can create `-wal`/`-shm` sidecars or fail without write access. Archive creation, download setup, and backup snapshots therefore enforce `PRAGMA journal_mode=DELETE`.

### Non-Blocking Lock Hierarchy and Lock-Free Inspection

Two non-blocking locks in `state/` coordinate concurrency. `schedule.lock` serializes scheduled runs so overlapping `launchd` triggers are harmless. `run.lock` serializes archive, queue, config, and backup mutations during normal operations. A backup needs this lock even though its SQLite connection is read-only, because the snapshot must stay consistent with companion files.

Any command acquiring both locks (`install`, `reddit-saved-restore`, `reddit-saved-schedule`) must acquire `schedule.lock` before `run.lock` to prevent deadlocks, and `install` and `reddit-saved-restore` must hold both locks before calling `launchctl bootout`.

Inspection skips `run.lock` so it stays responsive during long downloads. The default `reddit-saved-status` report and `reddit-saved-download --dry-run` also use a single read transaction for cross-table consistency.

### Durable Staging, Exclusive Publication, and Reconcile-on-Retry

SQLite transactions and the rollback journal protect updates to the live `archive.sqlite3`. Configuration updates, metadata exports, and backup ZIPs use atomic file replacement so readers see complete files.

A SQLite transaction cannot include a filesystem move. The downloader stages each completed file in `state/staging/`, commits `(post_id, item, filename, pending = 1)` in SQLite, and publishes the file to `Media Queue` via non-overwriting exclusive rename on the same volume, or a cross-volume copy with macOS creation-time preservation and atomic destination publication followed by source deletion. Queue publish failures abort the download batch immediately without incrementing `failures`, preventing a disconnected cloud drive from burning retry attempts.

On retry, interrupted `pending = 1` rows reconcile byte-identical files already present in `Media Queue` and mark `pending = 0`. If the staging file is already gone for a `pending = 1` row, publication assumes the move already succeeded—because Finder may have moved the published file out of `Media Queue` before SQLite committed. Similarly, `reddit-saved-organize` verifies `root` upfront and records pending moves in `organized_media` before moving so interrupted moves reconcile cleanly on the next run.

### Non-Destructive User Configs and Re-Organizable Queue

`organize.toml` and `picture-only-posts.txt` are hand-edited user files that are also updated by CLI tools. Mapping sync sorts `[subreddits]` alphabetically without regard to case and preserves existing assignments, comments, and formatting. It refuses to overwrite unsupported TOML or detected concurrent edits.

Mapping synchronization is independent of media publication. A failed mapping update leaves completed downloads intact and allows the scheduler to attempt a state backup.

The status command preserves unrelated entries and standalone comments in `picture-only-posts.txt` and refuses to edit files containing unrecognized tokens.

`reddit-saved-organize` moves only tracked files into existing subfolders under `root`, preserves Finder creation dates across volumes, never overwrites existing files, and allows previously organized files moved back into `Media Queue` to be re-organized under updated mappings.

### Recoverable Queue Filenames Within APFS Limits

Queue filenames pack seven space-free metadata fields (subreddit, author, post date, post ID, item index, download date, and media technical summary) before the title and lowercase extension, NFC-normalized and capped at 210 UTF-8 bytes, with best-effort preservation of grapheme clusters during title truncation.

Staying well below APFS's 255-byte limit leaves headroom for temporary prefixes and cloud-sync suffixes. Encoding identity directly in the filename also makes `reddit-saved-restore rebuild` possible if both local state and backups are lost—which creates a strict coupling between filename generation and restore parsing.

### Reddit Platform and Media-Host Constraints

**Design for changes in Reddit.** Base normal behavior on observations of the live site and its responses. Check assumptions wherever a frontend or API change could silently lose posts, reduce media quality, or falsely mark an archive complete. Preserve verified data, make uncertainty visible with an actionable warning, and stop operations that would record contradictory evidence. When an unfamiliar layout makes coverage ambiguous, stop and explain what could not be verified. Add support for new layouts after observing them and reproducing the failure in a focused test.

- **Collision-free `u_` profile subreddits:** Reddit internally represents every user profile as a subreddit named `u_<username>` and reserves the `u_` prefix so regular subreddits cannot start with `u_`. Normalizing `u/` and `user/` to `u_` unifies Reddit's inconsistent HTML (`r/u_<username>` vs. `u/<username>`) without collision risk.
- **Zero-indexed feed & DOM virtualization:** Reddit's Saved feed starts at `feedindex="0"` (which may hold a post or a confirmed non-post recorded in `skipped_indices`) and can replace off-screen rows or whole batches with empty spacers. `reddit-saved-capture.js` treats slot `0` as the first feed position, records confirmed ads/promoted posts/saved comments in `skipped_indices`, never overwrites captured metadata with empty strings, and never reverts enriched `content-href` values back to stale DOM attributes.
- **Saved feed loading assumptions:** As long as the user leaves Saved unchanged during capture, we assume each loaded item's identity, type (post or comment), and position remain stable. Cards may initially lack identifying information, both when first loaded and when brought back into view. We expect returning cards to represent the same items in the same positions. Media and presentation details may continue loading independently.
- **Evidence and limits:** In a brief December 2026 experiment, we sampled Saved 526 times across two scrolling round trips. All 208 observed rows were consistent with the final order, including 158 that disappeared and returned. Sampling could miss short-lived changes, and we encountered no promoted posts. Revisit these assumptions if live captures show different behavior.
- **Saved feed coverage:** Reddit counts saved comments in feed positions even when their cards omit `feedindex`. The collector assigns positions to unindexed comments only when distinct top-level saved comments observed together exactly fill the interval between verified positions or the prefix before the first verified position. A recognized comment remains a boundary when it reappears without an index. Incomplete views constrain where identified rows can fit. If those rows cannot occupy distinct available positions, the collector stops export even when the user would accept a different gap. Unfinished rows remain pending across unloading until the row or a matching replacement loads. The collector retains verified positions as Reddit unloads cards because the archive relies on `skipped_indices` to decide whether a capture bridges a coverage gap.
- **DASH vs. HLS video streams & audio preservation:** Recovered HLS manifests can advertise SD-only streams, so the downloader probes DASH first. For ordinary videos, available HLS candidates can supply audio missing from DASH. Audio recovery depends on which manifests the downloader can discover.
- **Media selection and crossposts:** Complete `resolved_sources` cache entries take precedence over incomplete capture cards for crosspost resolution. The downloader checks `resolved_kind` before `kind` so crossposted videos follow the ordinary preference for audio with video-only fallback. Reddit GIFs prefer video-only streams with a fallback to other video formats. Overrides in `picture-only-posts.txt` require video-only streams.
- **Imgur tombstones:** Imgur can return a valid image file for a deleted image. The downloader rejects known `removed.png` placeholders before archiving so a tombstone cannot count as a successful download.

### macOS LaunchAgent Lifecycle and Log Rotation

- **Isolated installed runtime:** `launchd` starts agents with a minimal `PATH`, so `./install` records the tool directories needed by the scheduled runtime. A restrictive `umask` limits access to newly created personal files. `launchctl bootstrap` retries with backoff after `bootout` to handle macOS teardown races.
- **Python interpreter selection:** Installing from a virtual environment retains its interpreter directory in the agent's `PATH`. Removing that environment can cause the agent to run a different Python or fail to start.
- **Reinstallation:** Each install writes `paths.json` and the LaunchAgent plist from the current flags and defaults. Omitting custom paths can redirect the agent to a different archive, inbox, queue, mapping, or backup location. Omitting `--no-notify` re-enables notifications.
- **In-place log rotation:** Because `launchd` keeps `StandardOutPath`/`StandardErrorPath` open, rotation copies `run.log` to `run.log.1` and truncates the original in place so the agent keeps writing to the active log.

### Path Configuration and Recovery

The installed `paths.json` establishes shared inbox, queue, and organizer mapping locations. Explicit path overrides let the user work with alternate storage or recover state on another machine.

The shared path loader uses standard defaults when configuration is absent and rejects invalid configuration to prevent accidental writes to default locations. State-only operations and backup restore can remain usable with damaged local settings. Restore still validates the configuration in the backup.

Mapping defaults depend on the command and supplied paths. The scheduler passes its resolved `--mapping` explicitly to the downloader so capture processing, retries, and backup use the same file.

### Validated Backups and Rollback-Safe Restore

Backups defer while any `media.pending != 0` row exists because the ZIP omits staged media. They also guard against dropping a previously backed-up `organize.toml` when the mapping becomes unavailable. Backup rotation checks the integrity of `latest` before promoting it to `previous`.

ZIP integrity and SHA-256 digests alone cannot establish that a backup is usable. Before applying a backup, `reddit-saved-restore` also validates the configuration, checks SQLite integrity, and verifies that it can regenerate the metadata export.

Restore stages replacements beside their destinations and rolls back on mid-publish failure. It manages only a LaunchAgent targeting the restored state directory. If rollback fails, an agent stopped for the restore stays stopped so scheduled runs cannot touch half-restored state.

### Safe, Consolidated macOS Notifications

`reddit-saved-schedule` sends at most one consolidated Notification Center alert per notable run. Releasing `schedule.lock` before delivery keeps slow notifications from blocking later runs. Delivery failures are non-fatal. Idle runs, no-progress lock deferrals, and repeated cooldown ticks stay silent so hourly scheduling remains unobtrusive.

### Exit Code Semantics Between Downloader, Scheduler, and `launchd`

| Code | Constant       | Semantics                                                                                                                                                                                                 |
| ---- | -------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `0`  | —              | Successful completion or no work required. A capture with downloader status `3` can still advance to `Processed/`. The scheduler flags it for review without treating that result alone as a job failure. |
| `3`  | `NEEDS_REVIEW` | Work needs user attention. The scheduler can return this status for skipped captures or a retry batch that needs review.                                                                                  |
| `75` | `PENDING`      | Retryable deferral. Unfinished captures stay in `Captures/` while committed progress remains eligible for publication and backup.                                                                         |
| `1`  | —              | An operational error prevented successful completion.                                                                                                                                                     |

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
| Installed path config (`paths.json`) | `reddit_saved_config.py`                                                  | `install`, `reddit-saved-download`, `reddit-saved-schedule`, `reddit-saved-organize`, `reddit-saved-status`, `reddit-saved-restore` | The shared path loader defaults to `~/gdrive/Reddit Saved Media` when `paths.json` is absent and rejects unreadable or malformed files. See [Path Configuration and Recovery](#path-configuration-and-recovery) for shared mapping and recovery constraints.                      |
