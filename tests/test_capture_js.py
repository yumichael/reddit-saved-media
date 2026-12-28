"""Tests for reddit-saved-capture.js syntax and browser HUD behavior via JavaScriptCore."""

from contextlib import closing
import json
from pathlib import Path
import sqlite3
import subprocess

import pytest

import reddit_saved_capture as capture_mod
from tests.helpers import REPO_ROOT


JSC = Path("/System/Library/Frameworks/JavaScriptCore.framework/Versions/Current/Helpers/jsc")
CAPTURE_JS = REPO_ROOT / "reddit-saved-capture.js"


pytestmark = pytest.mark.skipif(not JSC.is_file(), reason="macOS JavaScriptCore (jsc) is unavailable")


def test_capture_js_syntax_and_shared_constants():
    res = subprocess.run(
        [JSC, "-e", f"checkSyntax({json.dumps(str(CAPTURE_JS))}); print('ok')"],
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0, res.stdout + res.stderr
    assert res.stdout.strip() == "ok"

    # Ensure browser HUD anchor window stays aligned with reddit_saved_capture.ANCHOR_WINDOW_SIZE.
    js_text = CAPTURE_JS.read_text(encoding="utf-8")
    assert f"const TARGET_ANCHOR_WINDOW = {capture_mod.ANCHOR_WINDOW_SIZE};" in js_text


HARNESS_JS = r"""
const scriptPath = arguments[0];
const savedLogs = [];
const exportedBlobs = [];
const confirms = [];
const alerts = [];
const storageMap = new Map();
const fetchLog = [];
let confirmResult = true;
let nextTimerId = 1;
const timers = new Map();

function setTimeout(fn, ms) {
  const id = nextTimerId++;
  timers.set(id, {fn, ms: ms || 0});
  return id;
}
function clearTimeout(id) {
  timers.delete(id);
}
function runAllTimers() {
  let guard = 0;
  while (timers.size && guard < 200) {
    guard += 1;
    const [[id, entry]] = timers.entries();
    timers.delete(id);
    entry.fn();
  }
}

class FakeAbortSignal {
  constructor() {
    this.aborted = false;
    this._listeners = [];
  }
  addEventListener(type, fn, opts) {
    if (type !== "abort") return;
    this._listeners.push({fn, once: Boolean(opts && opts.once)});
  }
  removeEventListener(type, fn) {
    if (type !== "abort") return;
    this._listeners = this._listeners.filter(item => item.fn !== fn);
  }
  _trigger() {
    if (this.aborted) return;
    this.aborted = true;
    const list = [...this._listeners];
    this._listeners = [];
    for (const item of list) item.fn();
  }
}
class FakeAbortController {
  constructor() { this.signal = new FakeAbortSignal(); }
  abort() { this.signal._trigger(); }
}
globalThis.AbortController = FakeAbortController;

class FakeURL {
  constructor(raw, base) {
    let href = String(raw || "");
    if (base && href.startsWith("/")) href = String(base).replace(/\/$/, "") + href;
    const m = /^(https?):\/\/([^/?#]+)(\/[^?#]*)?(\?[^#]*)?(#.*)?$/i.exec(href);
    if (!m) throw new TypeError("Invalid URL: " + raw);
    this.protocol = m[1].toLowerCase() + ":";
    this.hostname = m[2].toLowerCase();
    this.pathname = m[3] || "/";
    this.search = m[4] || "";
    this.hash = m[5] || "";
    this.username = "";
    this.password = "";
    this.href = this.protocol + "//" + this.hostname + this.pathname + this.search + this.hash;
  }
}
FakeURL.createObjectURL = (blob) => {
  exportedBlobs.push(blob.parts.join(""));
  return "blob:fake-" + exportedBlobs.length;
};
FakeURL.revokeObjectURL = () => {};
globalThis.URL = FakeURL;

class FakeBlob {
  constructor(parts, opts) { this.parts = parts; this.opts = opts; }
}
globalThis.Blob = FakeBlob;

globalThis.Node = {ELEMENT_NODE: 1};

class FakeElement {
  constructor(tag, attrs = {}) {
    this.tagName = tag.toUpperCase();
    this.nodeType = 1;
    this.attrs = new Map(Object.entries(attrs));
    this.children = [];
    this.parentElement = null;
    this.textContent = "";
    this.style = {
      _cssText: "",
      display: "",
      get cssText() { return this._cssText; },
      set cssText(v) { this._cssText = String(v); },
    };
    this.disabled = false;
    this._listeners = new Map();
  }
  get id() { return this.attrs.get("id") || ""; }
  set id(v) { this.attrs.set("id", String(v)); }
  get attributes() {
    return [...this.attrs.entries()].map(([name, value]) => ({name, value}));
  }
  setAttribute(name, value) { this.attrs.set(name, String(value)); }
  getAttribute(name) { return this.attrs.has(name) ? this.attrs.get(name) : null; }
  hasAttribute(name) { return this.attrs.has(name); }
  append(...nodes) {
    for (const node of nodes) {
      node.parentElement = this;
      this.children.push(node);
    }
  }
  addEventListener(type, fn) {
    if (!this._listeners.has(type)) this._listeners.set(type, []);
    this._listeners.get(type).push(fn);
  }
  click() {
    if (this.disabled) return;
    for (const fn of (this._listeners.get("click") || [])) fn();
  }
  matches(selector) {
    return selector.split(",").map(s => s.trim()).some(part => {
      if (part === this.tagName.toLowerCase()) return true;
      const attr = part.match(/^([a-z-]*)\[([a-z-]+)\]$/);
      if (attr) return (!attr[1] || attr[1] === this.tagName.toLowerCase()) && this.hasAttribute(attr[2]);
      return false;
    });
  }
  contains(node) {
    for (; node; node = node.parentElement) if (node === this) return true;
    return false;
  }
  closest(selector) {
    let cur = this;
    while (cur) {
      if (cur.matches(selector)) return cur;
      cur = cur.parentElement;
    }
    return null;
  }
  querySelectorAll(selector) {
    const out = [];
    const visit = (node) => {
      for (const child of node.children) {
        if (child.matches(selector)) out.push(child);
        visit(child);
      }
    };
    visit(this);
    return out;
  }
  querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }
}

const body = new FakeElement("body");
const feed = new FakeElement("shreddit-feed");
body.append(feed);

let activeObserverCb = null;
let activeObserverOpts = null;
class FakeMutationObserver {
  constructor(cb) { this.cb = cb; }
  observe(_target, opts) { activeObserverCb = this.cb; activeObserverOpts = opts; }
  disconnect() {}
}
globalThis.MutationObserver = FakeMutationObserver;

globalThis.location = {
  hostname: "www.reddit.com",
  pathname: "/user/TestUser/saved/",
  origin: "https://www.reddit.com",
};
globalThis.localStorage = {
  getItem: (k) => (storageMap.has(k) ? storageMap.get(k) : null),
  setItem: (k, v) => storageMap.set(k, String(v)),
  removeItem: (k) => storageMap.delete(k),
};
globalThis.window = {
  localStorage: globalThis.localStorage,
  alert: (msg) => alerts.push(msg),
  confirm: (msg) => { confirms.push(msg); return confirmResult; },
};
globalThis.console = {
  warn: (...args) => savedLogs.push(args.join(" ")),
  log: (...args) => savedLogs.push(args.join(" ")),
};

function makePostCard(attrs) {
  return new FakeElement("shreddit-post", attrs);
}

const targetKey = "local.reddit-saved-media.last-saved-top:v1:testuser";
"""

RECOVERY_FEED_JS = r"""
// Seed initial remembered target in localStorage before loading the script.
storageMap.set(targetKey, JSON.stringify({
  postId: "oldtop",
  anchorIds: ["oldtop", "anchor2", "anchor3"],
  title: "Old Top Post",
  savedAt: "2026-12-20T00:00:00.000Z",
}));

// Seed three initial posts: slot 0 complete image, slots 1-2 incomplete crossposts.
feed.append(makePostCard({
  "post-id": "t3_newtop",
  "permalink": "/r/origami/comments/newtop/new_top/",
  "post-title": "New Top Post",
  "subreddit-prefixed-name": "r/origami",
  "post-type": "image",
  "content-href": "https://i.redd.it/newtop.png",
  "feedindex": "0",
  "author": "alice",
  "created-timestamp": "2026-12-25T10:00:00Z",
}));
feed.append(makePostCard({
  "post-id": "t3_xpost1",
  "permalink": "/r/origami/comments/xpost1/crosspost_one/",
  "post-title": "Crosspost One",
  "subreddit-prefixed-name": "r/origami",
  "post-type": "crosspost",
  "content-href": "/r/art/comments/orig1/original_one/",
  "feedindex": "1",
  "author": "bob",
  "created-timestamp": "2026-12-25T09:00:00Z",
}));
feed.append(makePostCard({
  "post-id": "t3_xpost2",
  "permalink": "/r/origami/comments/xpost2/crosspost_two/",
  "post-title": "Crosspost Two",
  "subreddit-prefixed-name": "r/origami",
  "post-type": "crosspost",
  "content-href": "/r/art/comments/orig2/original_two/",
  "feedindex": "2",
  "author": "carol",
  "created-timestamp": "2026-12-25T08:00:00Z",
}));

"""

MOUNT_JS = r"""
// Support inertHTML(<template>) parsing for recovered shreddit-post cards in fetch responses.
globalThis.document = {
  body,
  documentElement: body,
  getElementById(id) {
    const visit = (n) => {
      if (n.id === id) return n;
      for (const c of n.children) {
        const hit = visit(c);
        if (hit) return hit;
      }
      return null;
    };
    return visit(body);
  },
  querySelector(sel) { return body.querySelector(sel); },
  createElement(tag) {
    if (tag === "template") {
      return {
        _html: "",
        set innerHTML(v) { this._html = v; },
        get content() {
          const frag = new FakeElement("fragment");
          const m = /data-test-post="([^"]+)" data-href="([^"]+)"/.exec(this._html);
          if (m) {
            frag.append(makePostCard({
              "post-id": "t3_" + m[1],
              "permalink": "/r/art/comments/" + m[1] + "/recovered/",
              "post-type": "image",
              "content-href": m[2],
            }));
          }
          return frag;
        },
      };
    }
    return new FakeElement(tag);
  },
};

let pendingFetchResolvers = [];
globalThis.fetch = (url, opts) => {
  fetchLog.push(url);
  return new Promise((resolve, reject) => {
    const onAbort = () => reject(new Error("AbortError"));
    opts.signal.addEventListener("abort", onAbort, {once: true});
    if (url.includes("/comments/orig1/")) {
      resolve({
        ok: true,
        status: 200,
        text: () => Promise.resolve('<shreddit-post data-test-post="orig1" data-href="https://i.redd.it/orig1.png"></shreddit-post>'),
      });
    } else {
      // Hold orig2 open until test triggers Cancel or Save now.
      pendingFetchResolvers.push({resolve, reject, signal: opts.signal});
    }
  });
};

load(scriptPath);

const control = document.getElementById("local-saved-post-capture");
const statusEl = control.querySelectorAll("span")[0];
const targetEl = control.querySelectorAll("span")[1];
const buttons = control.querySelectorAll("button");
const saveBtn = buttons.find(b => b.textContent.includes("Save captured"));
const saveNowBtn = buttons.find(b => b.textContent === "Save now");
const cancelBtn = buttons.find(b => b.textContent === "Cancel");
const clearTargetBtn = buttons.find(b => b.textContent === "Clear target");

function assert(cond, msg) {
  if (!cond) throw new Error("ASSERTION FAILED: " + msg);
}

"""

RECOVERY_CHECKS_JS = r"""
// 1. Live incomplete count, observer attribute filter, & unreached scroll target.
assert(activeObserverOpts.attributeFilter.includes("content-href"), "observer tracks content-href");
assert(activeObserverOpts.attributeFilter.includes("post-type"), "observer tracks post-type");
assert(statusEl.textContent.includes("3 posts captured"), "initial post count: " + statusEl.textContent);
assert(statusEl.textContent.includes("2 need source recovery"), "initial incomplete count: " + statusEl.textContent);
assert(targetEl.textContent.includes("Last capture top: oldtop"), "unreached target text: " + targetEl.textContent);
assert(control.style.cssText.includes("#172122"), "normal style before overlap");

// 2. Clicking Save before overlapping target triggers window.confirm; declining aborts cleanly.
confirmResult = false;
saveBtn.click();
assert(confirms.length === 1 && confirms[0].includes("oldtop"), "confirm warned about unreached target");
assert(fetchLog.length === 0, "no fetch when confirm declined");

// 3. A single surviving anchor (e.g. re-saved post) does NOT confirm overlap; two ordered anchors DO.
const anchor2Card = makePostCard({
  "post-id": "t3_anchor2",
  "permalink": "/r/origami/comments/anchor2/anchor_two/",
  "post-title": "Anchor Two",
  "subreddit-prefixed-name": "r/origami",
  "post-type": "image",
  "content-href": "https://i.redd.it/anchor2.png",
  "feedindex": "3",
  "author": "dave",
  "created-timestamp": "2026-12-25T07:00:00Z",
});
feed.append(anchor2Card);
activeObserverCb([{type: "childList", target: feed, addedNodes: [anchor2Card], removedNodes: []}]);
assert(control.style.cssText.includes("#172122"), "single anchor must not turn HUD green");
assert(targetEl.textContent.includes("scroll further to overlap"), "single anchor still unreached: " + targetEl.textContent);

const anchor3Card = makePostCard({
  "post-id": "t3_anchor3",
  "permalink": "/r/origami/comments/anchor3/anchor_three/",
  "post-title": "Anchor Three",
  "subreddit-prefixed-name": "r/origami",
  "post-type": "video",
  "content-href": "",
  "feedindex": "4",
  "author": "erin",
  "created-timestamp": "2026-12-25T06:00:00Z",
});
feed.append(anchor3Card);
activeObserverCb([{type: "childList", target: feed, addedNodes: [anchor3Card], removedNodes: []}]);
assert(targetEl.textContent.includes("Reached last capture via anchor anchor2"), "two-anchor overlap text: " + targetEl.textContent);
assert(control.style.cssText.includes("#14532d"), "green style after two ordered anchors");
assert(statusEl.textContent.includes("3 need source recovery"), "incomplete video counted: " + statusEl.textContent);

// Hydrating anchor3's content-href in place updates the live incomplete count immediately.
anchor3Card.setAttribute("content-href", "https://v.redd.it/abc123");
activeObserverCb([{type: "attributes", target: anchor3Card, attributeName: "content-href"}]);
assert(statusEl.textContent.includes("2 need source recovery"), "hydrated content-href reduced count: " + statusEl.textContent);

// 4. Start Save -> orig1 recovers -> live progress refreshes BEFORE sleep -> Cancel aborts sleep/orig2.
async function runAsyncChecks() {
  confirmResult = true;
  saveBtn.click();
  // Drain microtasks so orig1 resolves and enters sleepAbortable before orig2.
  for (let i = 0; i < 10; i++) await Promise.resolve();
  assert(saveNowBtn.style.display === "", "Save now visible during enrichment");
  assert(cancelBtn.style.display === "", "Cancel visible during enrichment");
  assert(fetchLog.length === 1 && fetchLog[0] === "/comments/orig1/", "fetched orig1: " + JSON.stringify(fetchLog));
  assert(
    statusEl.textContent.includes("Pausing before 2/2 (1 recovered, 0 empty, 1 incomplete)"),
    "progress refreshed before sleep: " + statusEl.textContent
  );

  cancelBtn.click();
  for (let i = 0; i < 15; i++) await Promise.resolve();
  assert(exportedBlobs.length === 0, "Cancel must not export");
  assert(statusEl.textContent.includes("Recovery cancelled (1 recovered"), "Cancel status: " + statusEl.textContent);
  assert(saveNowBtn.style.display === "none" && cancelBtn.style.display === "none", "buttons hidden after Cancel");
  assert(JSON.parse(storageMap.get(targetKey)).postId === "oldtop", "Cancel must not overwrite localStorage target");

  // 5. Clicking Save again skips already-recovered orig1, fetches only orig2, and Save now exports immediately.
  fetchLog.length = 0;
  saveBtn.click();
  for (let i = 0; i < 10; i++) await Promise.resolve();
  assert(fetchLog.length === 1 && fetchLog[0] === "/comments/orig2/", "orig1 kept in memory, only fetched orig2: " + JSON.stringify(fetchLog));
  assert(pendingFetchResolvers.length === 1, "orig2 fetch in flight");

  saveNowBtn.click();
  for (let i = 0; i < 15; i++) await Promise.resolve();
  assert(pendingFetchResolvers[0].signal.aborted === true, "Save now aborted in-flight fetch");
  assert(exportedBlobs.length === 1, "Save now exported 1 capture");
  assert(statusEl.textContent.includes("Saved early: 5 posts saved"), "Save now status: " + statusEl.textContent);
  const newTarget = JSON.parse(storageMap.get(targetKey));
  assert(newTarget.postId === "newtop", "localStorage updated to newtop: " + JSON.stringify(newTarget));
  assert(newTarget.anchorIds.join(",") === "newtop,xpost1,xpost2,anchor2,anchor3", "anchor window saved: " + JSON.stringify(newTarget.anchorIds));

  // 6. Clear target button removes localStorage entry and hides the target row.
  clearTargetBtn.click();
  assert(!storageMap.has(targetKey), "Clear target removed localStorage key");
  assert(control.style.cssText.includes("#172122"), "style returned to normal after clearing target");
}
"""

RUN_JS = r"""
runAsyncChecks().then(() => {
  if (expectBlocked) {
    assert(!exportedBlobs.length, "conflicting feed was exported");
    assert(!storageMap.has(targetKey), "conflicting feed advanced the target");
    assert(alerts.length === 1 && /reload/i.test(alerts[0]), "expected reload instruction: " + alerts);
    assert(/reload/i.test(statusEl.textContent), "HUD missing reload instruction: " + statusEl.textContent);
  } else {
    assert(exportedBlobs.length === 1, "expected one exported capture");
    print("EXPORTED_JSON:" + exportedBlobs[0]);
  }
  print("ALL_JS_CHECKS_PASSED");
}).catch(err => {
  print("JS_TEST_ERROR:" + err.message + "\n" + (err.stack || ""));
  throw err;
});
"""


def run_capture(tmp_path, feed_js, checks_js, *, blocked=False):
    harness = tmp_path / "harness.js"
    options = f"const expectBlocked = {json.dumps(blocked)};\n"
    harness.write_text(HARNESS_JS + options + feed_js + MOUNT_JS + checks_js + RUN_JS, encoding="utf-8")
    res = subprocess.run(
        [JSC, str(harness), "--", str(CAPTURE_JS)],
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0, res.stdout + res.stderr
    assert "ALL_JS_CHECKS_PASSED" in res.stdout, res.stdout + res.stderr

    if blocked:
        return

    # Verify the exported JSON passes Capture Contract v1 validation in Python!
    marker = "EXPORTED_JSON:"
    start = res.stdout.index(marker) + len(marker)
    end = res.stdout.index("\nALL_JS_CHECKS_PASSED")
    exported_json = res.stdout[start:end]
    cap_path = tmp_path / "reddit-saved-2026-12-25T10-00-00-000Z.json"
    cap_path.write_text(exported_json, encoding="utf-8")

    return capture_mod.load_capture(cap_path)


def test_capture_js_hud_scroll_target_incomplete_counts_and_cancel_save_now(tmp_path):
    loaded = run_capture(tmp_path, RECOVERY_FEED_JS, RECOVERY_CHECKS_JS)
    assert loaded.starts_at_top is True
    assert [p["post_id"] for p in loaded.posts] == ["newtop", "xpost1", "xpost2", "anchor2", "anchor3"]
    # xpost1 kept its recovered image URL from before Cancel!
    by_id = {p["post_id"]: p for p in loaded.posts}
    assert by_id["xpost1"]["content_url"] == "https://i.redd.it/orig1.png"
    assert by_id["xpost1"]["resolved_kind"] == "image"


COMMENT_FEED_JS = r"""
function post(index) {
  return makePostCard({
    "post-id": "t3_post" + index, "feedindex": String(index),
    "post-title": "Example", "subreddit-prefixed-name": "r/example",
    "post-type": "image", "content-href": "https://i.redd.it/example.png",
  });
}

function comment(id) {
  const article = new FakeElement("article", {"data-feed-element-id": "t1_" + id});
  article.append(new FakeElement("shreddit-profile-comment", {
    "comment-id": "t1_" + id, "data-feed-element-id": "t1_" + id,
  }));
  return article;
}

function appendRows(...rows) {
  feed.append(...rows);
  activeObserverCb([{type: "childList", target: feed, addedNodes: rows, removedNodes: []}]);
}

function replaceRows(start, count, ...addedNodes) {
  const removedNodes = feed.children.splice(start, count, ...addedNodes);
  for (const row of removedNodes) row.parentElement = null;
  for (const row of addedNodes) row.parentElement = feed;
  activeObserverCb([{type: "childList", target: feed, addedNodes, removedNodes}]);
}

function indexedComment(id, index) {
  const article = comment(id);
  article.setAttribute("feedindex", String(index));
  return article;
}

function postWithComment(index) {
  const card = post(index);
  card.append(comment("nested"));
  return card;
}
"""


def test_saved_comment_runs_survive_virtualization_and_reach_ledger(tmp_path):
    loaded = run_capture(tmp_path, COMMENT_FEED_JS + """
feed.append(comment("first"), post(1), comment("second"), post(3));
""", """
async function runAsyncChecks() {
  assert(statusEl.textContent.includes("contiguous from top"), statusEl.textContent);
  const batch = new FakeElement("faceplate-batch");
  const wrapper = new FakeElement("shreddit-feed-load-more-observer", {"data-feed-element-id": "t1_last"});
  wrapper.append(comment("last"));
  batch.append(comment("third"), wrapper);
  appendRows(batch);
  appendRows(post(6));
  assert(statusEl.textContent.includes("3 posts captured (contiguous"), statusEl.textContent);

  const removed = feed.children.splice(0, 5);
  for (const node of removed) node.parentElement = null;
  activeObserverCb([{type: "childList", target: feed, addedNodes: [], removedNodes: removed}]);
  saveBtn.click();
  await Promise.resolve();
  assert(!confirms.length, "unexpected warning: " + confirms);
  assert(JSON.parse(storageMap.get(targetKey)).postId === "post1", "clean capture sets target");
}
""")
    assert loaded.starts_at_top
    assert loaded.skipped_indices == (0, 2, 4, 5)
    assert loaded.contiguous_runs == (("post1", "post3", "post6"),)
    with closing(sqlite3.connect(":memory:")) as db:
        update = capture_mod.record_capture_coverage(db, loaded)
        assert update.advanced_top and not update.open_gaps


@pytest.mark.parametrize("rows", [
    'post(0), post(3)',  # No evidence for either missing slot.
    'post(0), comment("one"), post(3)',  # One comment cannot explain two slots.
    'postWithComment(0), comment("one"), post(3)',
    'post(0), new FakeElement("div"), comment("one"), post(3)',
])
def test_genuine_gap_stays_open_in_hud_export_and_archive(tmp_path, rows):
    loaded = run_capture(tmp_path, COMMENT_FEED_JS + f"feed.append({rows});", """
async function runAsyncChecks() {
  appendRows(comment("next"), post(5));
  assert(statusEl.textContent.includes("1 internal feed gap"), statusEl.textContent);
  saveBtn.click();
  await Promise.resolve();
  assert(confirms.length === 1 && confirms[0].includes("internal feed gap"), "expected confirmation");
  assert(!storageMap.has(targetKey), "a gap must not advance the browser target");
}
""")
    assert loaded.internal_gaps == (("post0", "post3"),)
    assert loaded.contiguous_runs == (("post0",), ("post3", "post5"))
    with closing(sqlite3.connect(":memory:")) as db:
        update = capture_mod.record_capture_coverage(db, loaded)
        assert [row[:2] for row in update.open_gaps] == [("post0", "post3")]


def test_incomplete_prefix_requires_confirmation(tmp_path):
    loaded = run_capture(tmp_path, COMMENT_FEED_JS + """
feed.append(comment("prefix"), post(2), comment("same"), post(4));
""", """
async function runAsyncChecks() {
  assert(statusEl.textContent.includes("missing top"), statusEl.textContent);
  saveBtn.click();
  await Promise.resolve();
  assert(confirms[0].includes("missing top"), "expected missing top confirmation");
  assert(!storageMap.has(targetKey), "mid-feed capture must not set target");
}
""")
    assert not loaded.starts_at_top
    assert loaded.skipped_indices == (3,)


def test_comment_hydration_and_indexed_non_posts(tmp_path):
    loaded = run_capture(tmp_path, COMMENT_FEED_JS + """
const article = comment("before");
const row = article.children[0];
row.setAttribute("comment-id", "t1_mismatch");
const ad = new FakeElement("shreddit-ad-post", {feedindex: "2"});
const indexed = comment("indexed");
indexed.setAttribute("feedindex", "3");
feed.append(post(0), article, ad, indexed, comment("after"), post(5));
""", """
async function runAsyncChecks() {
  assert(statusEl.textContent.includes("Waiting"), statusEl.textContent);
  assert(activeObserverOpts.attributeFilter.includes("comment-id"), "watch comment hydration");
  row.setAttribute("comment-id", "t1_before");
  activeObserverCb([{type: "attributes", target: row, attributeName: "comment-id"}]);
  assert(statusEl.textContent.includes("contiguous from top"), statusEl.textContent);
  saveBtn.click();
  await Promise.resolve();
  assert(!confirms.length, "unexpected confirmation");
}
""")
    assert loaded.skipped_indices == (1, 2, 3, 4)
    assert loaded.contiguous_runs == (("post0", "post5"),)


@pytest.mark.parametrize("index_on_article", [True, False])
def test_indexed_comment_waits_for_matching_identity(tmp_path, index_on_article):
    run_capture(tmp_path, COMMENT_FEED_JS + f"""
const indexOnArticle = {json.dumps(index_on_article)};
feed.append(post(0), comment("a"), post(2), comment("b"), post(4));
""", """
async function runAsyncChecks() {
  const indexed = comment("b");
  const row = indexed.children[0];
  (indexOnArticle ? indexed : row).setAttribute("feedindex", "5");
  const target = indexOnArticle ? row : indexed;
  const attributeName = indexOnArticle ? "comment-id" : "data-feed-element-id";
  target.setAttribute(attributeName, "t1_a");
  appendRows(indexed, post(6));
  assert(statusEl.textContent.includes("Waiting"), "wait for identity reconciliation");
  target.setAttribute(attributeName, "t1_b");
  activeObserverCb([{type: "attributes", target, attributeName}]);
  assert(statusEl.textContent.includes("Saved order changed"), statusEl.textContent);
  saveBtn.click();
}
""", blocked=True)


@pytest.mark.parametrize("setup", [
    'feed.append(post(0), new FakeElement("shreddit-comment"), comment("a"), post(2));',
    'feed.append(post(0), comment("a"), new FakeElement("shreddit-feed-ad"), post(2));',
    'feed.append(post(0), comment("a"), post(3), comment("a"), comment("b"), post(6));',
    'feed.append(post(0), comment("a"), comment("b"), post(3), comment("a"), post(6));',
    'feed.append(post(0), comment("a"), comment("a"), post(3));',
    'feed.append(post(0), comment("a"), comment("b"), comment("c"), post(3));',
    'feed.append(comment("a"), comment("b"), post(0), post(3));',
    'feed.append(post(0), comment("a"), post(1));',
    'feed.append(post(0), indexedComment("a", 1), post(2), indexedComment("a", 3), post(4));',
    'feed.append(post(0), comment("a"), new FakeElement("article", {"data-feed-element-id":"t3_x"}), comment("b"), post(3));',
])
def test_incompatible_rows_block_export(tmp_path, setup):
    run_capture(tmp_path, COMMENT_FEED_JS + setup, """
async function runAsyncChecks() {
  saveBtn.click();
}
""", blocked=True)


def test_nested_reply_cannot_fill_a_gap(tmp_path):
    loaded = run_capture(tmp_path, COMMENT_FEED_JS + """
const a = comment("a");
a.append(comment("reply"));
feed.append(post(0), a, post(3));
""", """
async function runAsyncChecks() {
  saveBtn.click();
  assert(confirms[0].includes("internal feed gap"), "expected warning");
}
""")
    assert loaded.skipped_indices == ()
    assert loaded.internal_gaps == (("post0", "post3"),)


@pytest.mark.parametrize("extra", ["a", "extra"])
def test_later_duplicate_or_overfull_interval_revokes_prior_evidence(tmp_path, extra):
    run_capture(tmp_path, COMMENT_FEED_JS + f"""
const extra = comment("{extra}");
feed.append(post(0), comment("a"), comment("b"), post(3));
""", """
async function runAsyncChecks() {
  assert(statusEl.textContent.includes("contiguous from top"), statusEl.textContent);
  const [b] = feed.children.splice(2, 1);
  b.parentElement = null;
  activeObserverCb([{type: "childList", target: feed, addedNodes: [], removedNodes: [b]}]);
  assert(statusEl.textContent.includes("contiguous from top"), "removal alone preserves evidence");
  const added = extra.getAttribute("data-feed-element-id") === "t1_a" ? [extra] : [b, extra];
  for (const node of added) node.parentElement = feed;
  feed.children.splice(2, 0, ...added);
  activeObserverCb([{type: "childList", target: feed, addedNodes: added, removedNodes: []}]);
  saveBtn.click();
}
""", blocked=True)


RECOVERY_START_JS = """
const first = post(0);
first.setAttribute("post-type", "crosspost");
first.setAttribute("content-href", "/r/art/comments/orig2/example/");
"""


@pytest.mark.parametrize("finish", ["recover", "save-now"])
@pytest.mark.parametrize("change", [
    'appendRows(indexedComment("a", 4), post(5));',
    'replaceRows(1, 1); appendRows(indexedComment("a", 4), post(5));',
    'const p = post(9); p.attrs.delete("feedindex"); replaceRows(1, 1, p);',
    'const p = post(9); p.attrs.delete("feedindex"); const w = new FakeElement("article", {feedindex: "1"}); w.append(p); replaceRows(1, 1, w);',
    'const p = post(9); p.setAttribute("feedindex", "2"); replaceRows(2, 1, p);',
    'replaceRows(3, 0, comment("extra"));',
    '''const row = feed.children[1], sibling = post(1);
    row.append(sibling);
    activeObserverCb([{type:"childList", target:row, addedNodes:[sibling], removedNodes:[]}]);''',
])
def test_contradiction_during_recovery_stops_export(tmp_path, finish, change):
    run_capture(tmp_path, COMMENT_FEED_JS + RECOVERY_START_JS + """
feed.append(first, comment("a"), post(2), post(3));
""", """
async function runAsyncChecks() {
  saveBtn.click();
  assert(pendingFetchResolvers.length === 1 && !confirms.length, "clean snapshot started recovery");
""" + change + f"""
  const finish = "{finish}";
""" + """
  if (finish === "save-now") saveNowBtn.click();
  else pendingFetchResolvers[0].resolve({
    ok: true, status: 200,
    text: () => Promise.resolve('<shreddit-post data-test-post="orig2" data-href="https://i.redd.it/example.png"></shreddit-post>'),
  });
  for (let i = 0; i < 20; i++) await Promise.resolve();
}
""", blocked=True)


def test_declining_new_uncertainty_keeps_recovered_media_for_retry(tmp_path):
    loaded = run_capture(tmp_path, COMMENT_FEED_JS + RECOVERY_START_JS + """
feed.append(first, comment("a"), post(2));
""", """
async function runAsyncChecks() {
  saveBtn.click();
  confirmResult = false;
  appendRows(makePostCard({feedindex: "3"}));
  pendingFetchResolvers[0].resolve({
    ok: true, status: 200,
    text: () => Promise.resolve('<shreddit-post data-test-post="orig2" data-href="https://i.redd.it/example.png"></shreddit-post>'),
  });
  for (let i = 0; i < 20; i++) await Promise.resolve();
  assert(confirms.length === 1 && confirms[0].includes("unidentified"), "expected renewed confirmation");
  assert(!storageMap.has(targetKey) && !exportedBlobs.length && !saveBtn.disabled, "decline preserved capture");
  confirmResult = true;
  saveBtn.click();
  await Promise.resolve();
  assert(fetchLog.length === 1, "recovered media kept on retry");
}
""")
    assert loaded.unidentified_count == 1
    assert loaded.skipped_indices == (1,)


def test_matching_explicit_index_preserves_virtualized_neighbors(tmp_path):
    loaded = run_capture(tmp_path, COMMENT_FEED_JS + """
const first = comment("first");
feed.append(post(0), first, comment("second"), post(3));
""", """
async function runAsyncChecks() {
  const [second] = feed.children.splice(2, 1);
  second.parentElement = null;
  first.setAttribute("feedindex", "1");
  activeObserverCb([
    {type: "childList", target: feed, addedNodes: [], removedNodes: [second]},
    {type: "attributes", target: first, attributeName: "feedindex"},
  ]);
  assert(statusEl.textContent.includes("contiguous from top"), statusEl.textContent);
  saveBtn.click();
  assert(!confirms.length, "matching index should preserve continuity");
}
""")
    assert loaded.skipped_indices == (1, 2)
    assert loaded.internal_gaps == ()


def test_shorter_run_preserves_virtualized_tail_after_middle_index_hydrates(tmp_path):
    loaded = run_capture(tmp_path, COMMENT_FEED_JS + """
const middle = comment("b");
feed.append(post(0), comment("a"), middle, comment("c"), post(4));
""", """
async function runAsyncChecks() {
  const [removed] = feed.children.splice(3, 1);
  removed.parentElement = null;
  activeObserverCb([{type: "childList", target: feed, addedNodes: [], removedNodes: [removed]}]);
  assert(statusEl.textContent.includes("contiguous from top"), "removal lost coverage");
  middle.setAttribute("feedindex", "2");
  activeObserverCb([{type: "attributes", target: middle, attributeName: "feedindex"}]);
  assert(statusEl.textContent.includes("contiguous from top"), statusEl.textContent);
  saveBtn.click();
  assert(!confirms.length, "matching middle index triggered a false warning");
}
""")
    assert loaded.skipped_indices == (1, 2, 3)
    with closing(sqlite3.connect(":memory:")) as db:
        assert not capture_mod.record_capture_coverage(db, loaded).open_gaps


def test_existing_barrier_widens_on_removal_but_moves_when_reordered(tmp_path):
    run_capture(tmp_path, COMMENT_FEED_JS + """
const barrier = new FakeElement("shreddit-comment");
feed.append(post(0), comment("a"), post(2), barrier, post(4));
""", """
async function runAsyncChecks() {
  const removed = feed.children.splice(1, 2);
  for (const row of removed) row.parentElement = null;
  activeObserverCb([{type: "childList", target: feed, addedNodes: [], removedNodes: removed}]);
  assert(statusEl.textContent.includes("Waiting"), "unindexed row needs verification");
  barrier.setAttribute("feedindex", "3");
  activeObserverCb([{type:"attributes", target:barrier, attributeName:"feedindex"}]);
  assert(statusEl.textContent.includes("Waiting"), "an index alone cannot identify a comment");
  barrier.setAttribute("comment-id", "t1_barrier");
  activeObserverCb([{type:"attributes", target:barrier, attributeName:"comment-id"}]);
  assert(statusEl.textContent.includes("contiguous from top"), "removal must preserve slot 1");
  const middle = removed[1];
  middle.parentElement = feed;
  feed.children.splice(2, 0, middle);
  activeObserverCb([{type: "childList", target: feed, addedNodes: [middle], removedNodes: []}]);
  saveBtn.click();
}
""", blocked=True)


@pytest.mark.parametrize("change", [
    'replaceRows(1, 2); replaceRows(1, 0, comment("c"));',
    'replaceRows(1, 2, indexedComment("c", 1));',
    'replaceRows(1, 2, new FakeElement("shreddit-ad-post", {feedindex: "1"}));',
    'replaceRows(0, 5, b, a);',  # Both still fit individually before #5, but in reverse order.
    'replaceRows(1, 2, indexedComment("a", 2));',
    'replaceRows(1, 2, comment("c"), comment("d"));',
    'replaceRows(1, 2, new FakeElement("article", {"data-feed-element-id": "t3_unknown"}));',
    'replaceRows(1, 2, comment("c"), new FakeElement("article", {"data-feed-element-id": "t3_unknown"}));',
])
def test_retained_slots_reject_incompatible_rows(tmp_path, change):
    run_capture(tmp_path, COMMENT_FEED_JS + """
const a = comment("a"), b = comment("b");
feed.append(post(0), a, b, post(3), post(4), post(5));
""", """
async function runAsyncChecks() {
  assert(statusEl.textContent.includes("contiguous from top"), statusEl.textContent);
""" + change + """
  saveBtn.click();
}
""", blocked=True)


def test_comment_dehydration_and_rehydration(tmp_path):
    loaded = run_capture(tmp_path, COMMENT_FEED_JS + """
const a = comment("a"), inner = a.children[0];
feed.append(post(0), a, comment("b"), post(3));
""", """
async function runAsyncChecks() {
  function setIds(outerId, innerId) {
    a.setAttribute("data-feed-element-id", outerId);
    inner.setAttribute("comment-id", innerId);
    activeObserverCb([
      {type: "attributes", target: a, attributeName: "data-feed-element-id"},
      {type: "attributes", target: inner, attributeName: "comment-id"},
    ]);
  }
  setIds("", "");
  assert(statusEl.textContent.includes("Waiting"), "blank row must not borrow a cached ID");
  saveBtn.click();
  assert(!exportedBlobs.length && !storageMap.has(targetKey), "blank row advanced coverage");
  setIds("t1_a", "t1_other");
  assert(statusEl.textContent.includes("Waiting"), "mismatched row must not certify continuity");
  setIds("t1_a", "t1_a");
  assert(statusEl.textContent.includes("contiguous from top"), "matching identity restored");
  saveBtn.click();
  assert(!confirms.length, "unnecessary confirmation");
}
""")
    assert loaded.skipped_indices == (1, 2)


def test_unhydrated_article_then_wrapper_index(tmp_path):
    loaded = run_capture(tmp_path, COMMENT_FEED_JS + """
const article = new FakeElement("article", {"data-post-id": "t3_post2"});
feed.append(post(0), comment("a"), article, comment("b"), post(4));
""", """
async function runAsyncChecks() {
  assert(statusEl.textContent.includes("Waiting"), "empty wrapper must finish loading");
  const card = post(2);
  card.attrs.delete("feedindex");
  article.append(card);
  activeObserverCb([{type: "childList", target: article, addedNodes: [card], removedNodes: []}]);
  article.setAttribute("feedindex", "2");
  activeObserverCb([{type: "attributes", target: article, attributeName: "feedindex"}]);
  assert(statusEl.textContent.includes("contiguous from top"), statusEl.textContent);
  saveBtn.click();
}
""")
    assert [(p["post_id"], p["feed_index"]) for p in loaded.posts] == [("post0", 0), ("post2", 2), ("post4", 4)]
    assert loaded.skipped_indices == (1, 3)


@pytest.mark.parametrize("mask", range(8))
def test_stable_feed_survives_every_visible_subset(tmp_path, mask):
    # Every arrangement of posts and comments between two posts, then all 32
    # subsets of visible rows in feed order, with and without explicit indices.
    loaded = run_capture(tmp_path, COMMENT_FEED_JS + f"""
const mask = {mask};
""" + """
function row(i, indexed) {
  if (i > 0 && i < 4 && (mask & (1 << (i-1)))) {
    return indexed ? indexedComment("c"+i, i) : comment("c"+i);
  }
  return post(i);
}
feed.append(...[0,1,2,3,4].map(i => row(i, false)));
""", """
async function runAsyncChecks() {
  for (const indexed of [false, true]) {
    for (let visible = 0; visible < 32; visible++) {
      const subset = [0,1,2,3,4].filter(i => visible & (1 << i)).map(i => row(i, indexed));
      replaceRows(0, feed.children.length, ...subset);
      assert(statusEl.textContent.includes("contiguous from top"), visible + " " + statusEl.textContent);
    }
  }
  saveBtn.click();
  assert(!confirms.length, "stable order needs no confirmation");
}
""")
    assert loaded.skipped_indices == tuple(i + 1 for i in range(3) if mask & (1 << i))
    assert loaded.starts_at_top and not loaded.internal_gaps


@pytest.mark.parametrize("mask", [0, 1, 2, 3, 4, 5, 6])
def test_missing_post_stays_a_gap_until_it_is_observed(tmp_path, mask):
    loaded = run_capture(tmp_path, COMMENT_FEED_JS + f"""
const mask = {mask};
""" + """
const rows = [0,1,2,3,4].map(i => i > 0 && i < 4 && (mask & (1 << (i-1))) ? comment("c"+i) : post(i));
const hole = [1,2,3].find(i => !(mask & (1 << (i-1))));
feed.append(...rows.filter((_, i) => i !== hole));
""", """
async function runAsyncChecks() {
  assert(statusEl.textContent.includes("internal feed gap"), statusEl.textContent);
  confirmResult = false;
  saveBtn.click();
  assert(confirms.length === 1 && confirms[0].includes("Example"), "expected a title to scroll back to");
  assert(!exportedBlobs.length && !storageMap.has(targetKey), "gap advanced capture");
  replaceRows(hole, 0, rows[hole]);
  assert(statusEl.textContent.includes("contiguous from top"), statusEl.textContent);
  saveBtn.click();
  assert(confirms.length === 1, "filled gap still triggered confirmation");
}
""")
    assert loaded.skipped_indices == tuple(i + 1 for i in range(3) if mask & (1 << i))
    assert not loaded.internal_gaps


def test_article_wrapped_posts_and_comments_in_batches(tmp_path):
    loaded = run_capture(tmp_path, COMMENT_FEED_JS + """
function savedArticle(i) {
  const article = new FakeElement("article", {"data-post-id": "t3_post" + i});
  const card = post(i);
  card.attrs.delete("post-id");
  card.setAttribute("permalink", "/r/example/comments/post" + i + "/title/");
  article.append(card);
  return article;
}
feed.append(savedArticle(0), comment("first"), savedArticle(2));
""", """
async function runAsyncChecks() {
  const batch = new FakeElement("faceplate-batch");
  for (const id of ["second", "third"]) {
    const wrapper = new FakeElement("shreddit-feed-load-more-observer", {"data-feed-element-id": "t1_" + id});
    wrapper.append(comment(id));
    batch.append(wrapper);
  }
  batch.append(savedArticle(5));
  appendRows(batch);
  assert(statusEl.textContent.includes("3 posts captured (contiguous"), statusEl.textContent);
  saveBtn.click();
  assert(!confirms.length, "unexpected confirmation");
}
""")
    assert loaded.contiguous_runs == (("post0", "post2", "post5"),)
    assert loaded.skipped_indices == (1, 3, 4)


@pytest.mark.parametrize("change", [
    'replaceRows(1, 1, indexedComment("a", 1));',
    'replaceRows(1, 1, new FakeElement("shreddit-feed-ad", {feedindex:"1"}));',
    '''skeleton.setAttribute("is-promoted", "true");
    activeObserverCb([{type:"attributes", target:skeleton, attributeName:"is-promoted"}]);''',
])
def test_identified_non_post_clears_skeleton_warning(tmp_path, change):
    loaded = run_capture(tmp_path, COMMENT_FEED_JS + """
const skeleton = makePostCard({feedindex:"1"});
feed.append(post(0), skeleton, post(2));
""", """
async function runAsyncChecks() {
  assert(statusEl.textContent.includes("unidentified"), "expected skeleton");
""" + change + """
  saveBtn.click();
  await Promise.resolve();
  assert(!confirms.length && storageMap.has(targetKey), "verified skip should be clean");
}
""")
    assert loaded.skipped_indices == (1,)
    assert loaded.unidentified_count == 0 and not loaded.internal_gaps


@pytest.mark.parametrize("setup", [
    'feed.append(post(0), new FakeElement("div", {feedindex:"1"}));',
    '''const w = new FakeElement("shreddit-feed-load-more-observer", {feedindex:"4"});
    w.append(indexedComment("a", 1)); feed.append(post(0), w, post(2));''',
])
def test_incomplete_or_contradictory_wrappers_stop_save(tmp_path, setup):
    run_capture(tmp_path, COMMENT_FEED_JS + setup, """
async function runAsyncChecks() { saveBtn.click(); }
""", blocked=True)


@pytest.mark.parametrize("kind", ["comment", "post", "permalink"])
def test_mismatched_wrapper_or_card_waits_then_recovers(tmp_path, kind):
    loaded = run_capture(tmp_path, COMMENT_FEED_JS + f'const kind = "{kind}";' + """
const outer = new FakeElement("shreddit-feed-load-more-observer");
const article = new FakeElement("article", {"data-post-id":"t3_post1"});
const card = post(1);
article.append(card);
if (kind === "comment") {
  outer.setAttribute("data-feed-element-id", "t1_wrong");
  outer.append(comment("a"));
} else {
  outer.setAttribute("feedindex", "1");
  card.setAttribute("post-id", "t3_wrong");
  if (kind === "permalink") card.setAttribute("permalink", "/comments/post1/");
  outer.append(article);
}
feed.append(post(0), outer, post(2));
""", """
async function runAsyncChecks() {
  saveBtn.click();
  assert(alerts[0]?.includes("Waiting") && !exportedBlobs.length, "must wait for consistent identity");
  const target = kind === "comment" ? outer : card;
  const attributeName = kind === "comment" ? "data-feed-element-id" : "post-id";
  target.setAttribute(attributeName, kind === "comment" ? "t1_a" : "t3_post1");
  activeObserverCb([{type:"attributes", target, attributeName}]);
  assert(statusEl.textContent.includes("contiguous from top"), statusEl.textContent);
  saveBtn.click();
  assert(!confirms.length, "temporary mismatch must not poison coverage");
}
""")
    assert loaded.skipped_indices == ((1,) if kind == "comment" else ())
    assert [p["post_id"] for p in loaded.posts] == (["post0", "post2"] if kind == "comment" else ["post0", "post1", "post2"])


@pytest.mark.parametrize("views", [["ab", "ba"], ["ab", "bc", "ca"]])
def test_conflicting_partial_views_leave_the_gap_open(tmp_path, views):
    loaded = run_capture(tmp_path, COMMENT_FEED_JS + f"const views = {json.dumps(views)};" + """
feed.append(post(0), post(4));
""", """
async function runAsyncChecks() {
  for (const view of views) replaceRows(1, feed.children.length - 2, ...[...view].map(comment));
  assert(statusEl.textContent.includes("internal feed gap"), statusEl.textContent);
  saveBtn.click();
  await Promise.resolve();
  assert(confirms.length === 1 && !storageMap.has(targetKey), "partial views certified coverage");
}
""")
    assert loaded.internal_gaps == (("post0", "post4"),)
    assert loaded.skipped_indices == ()


def test_growing_comment_tail_needs_an_indexed_boundary(tmp_path):
    loaded = run_capture(tmp_path, COMMENT_FEED_JS + "feed.append(post(0));", """
async function runAsyncChecks() {
  for (let i = 1; i <= 200; i++) appendRows(comment("c"+i));
  replaceRows(1, 100);
  appendRows(post(201));
  assert(statusEl.textContent.includes("internal feed gap"), "partial order alone certified skips");
  replaceRows(1, 0, ...Array.from({length:100}, (_, i) => comment("c"+(i+1))));
  saveBtn.click();
  assert(!confirms.length, "matching prefixes should stay consistent");
}
""")
    assert loaded.skipped_indices == tuple(range(1, 201))


def test_promoted_identity_must_match_before_skipping(tmp_path):
    loaded = run_capture(tmp_path, COMMENT_FEED_JS + """
const article = new FakeElement("article", {"data-post-id":"t3_real"});
const ad = post(1);
ad.setAttribute("is-promoted", "true");
article.append(ad);
feed.append(post(0), article, post(2));
""", """
async function runAsyncChecks() {
  saveBtn.click();
  assert(alerts[0]?.includes("Waiting") && !exportedBlobs.length && !storageMap.has(targetKey), "wrong skip");
  article.setAttribute("data-post-id", "t3_post1");
  activeObserverCb([{type:"attributes", target:article, attributeName:"data-post-id"}]);
  saveBtn.click();
  assert(!confirms.length, "matching promoted row should be skipped");
}
""")
    assert loaded.skipped_indices == (1,)


def test_detached_mismatched_post_cannot_claim_slot(tmp_path):
    loaded = run_capture(tmp_path, COMMENT_FEED_JS + """
const article = new FakeElement("article", {"data-post-id":"t3_post1"});
const stale = post(9);
stale.setAttribute("feedindex", "1");
article.append(stale);
feed.append(post(0), article, post(2));
""", """
async function runAsyncChecks() {
  article.children.pop();
  stale.parentElement = null;
  const current = post(1);
  article.append(current);
  activeObserverCb([
    {type:"attributes", target:stale, attributeName:"post-id"},
    {type:"childList", target:article, removedNodes:[stale], addedNodes:[current]},
  ]);
  saveBtn.click();
  assert(!confirms.length, "detached card interfered with replacement");
}
""")
    assert loaded.contiguous_runs == (("post0", "post1", "post2"),)


@pytest.mark.parametrize("as_comment", [False, True])
def test_reused_blank_row_waits_for_its_new_identity(tmp_path, as_comment):
    loaded = run_capture(tmp_path, COMMENT_FEED_JS + f"const asComment = {json.dumps(as_comment)};" + """
const row = asComment ? indexedComment("a", 1) : post(1);
feed.append(post(0), row);
""", """
async function runAsyncChecks() {
  replaceRows(1, 1);
  row.setAttribute("feedindex", "2");
  row.attrs.delete("post-id");
  row.attrs.delete("data-feed-element-id");
  if (asComment) {
    row.children[0].attrs.delete("comment-id");
    row.children[0].attrs.delete("data-feed-element-id");
  }
  appendRows(row, post(3));
  saveBtn.click();
  assert(alerts[0]?.includes("Waiting") && !exportedBlobs.length, "cached ID reused");
  if (asComment) {
    row.children[0].setAttribute("comment-id", "t1_b");
    row.setAttribute("data-feed-element-id", "t1_b");
  } else row.setAttribute("post-id", "t3_post2");
  activeObserverCb([{type:"attributes", target:row, attributeName:asComment?"data-feed-element-id":"post-id"}]);
  saveBtn.click();
  assert(!confirms.length, "hydration should recover");
}
""")
    assert loaded.skipped_indices == ((1, 2) if as_comment else ())
    assert not loaded.internal_gaps


def test_separate_partial_views_cannot_certify_a_trailing_interval(tmp_path):
    run_capture(tmp_path, COMMENT_FEED_JS + """
feed.append(post(0), comment("a"), new FakeElement("shreddit-ad-post", {feedindex:"3"}));
""", """
async function runAsyncChecks() {
  replaceRows(1, 1, comment("b"));
  replaceRows(1, 1, new FakeElement("shreddit-ad-post", {feedindex:"1"}));
  assert(statusEl.textContent.includes("Saved order changed"), "two comments cannot share one remaining slot");
  saveBtn.click();
}
""", blocked=True)


def test_feed_replaced_before_save(tmp_path):
    run_capture(tmp_path, COMMENT_FEED_JS + "feed.append(post(0), post(1));", """
async function runAsyncChecks() {
  body.children.splice(body.children.indexOf(feed), 1, new FakeElement("shreddit-feed"));
  saveBtn.click();
  assert(alerts[0]?.includes("Saved feed replaced"), "saved a stale feed");
}
""", blocked=True)


@pytest.mark.parametrize("omit", [None, 81])
def test_saved_scroll_with_spacers_and_comments_across_batches(tmp_path, omit):
    # Observed row types and batch sizes, with synthetic identities and media.
    loaded = run_capture(tmp_path, COMMENT_FEED_JS + f"const omit = {json.dumps(omit)};" + """
const comments = new Set([11, 82, 83, 84, 109, 112]);
function batch(start) {
  const group = new FakeElement("faceplate-batch");
  for (let i = start; i < start + 25; i++) {
    if (i !== omit) group.append(comments.has(i) ? comment("c"+i) : post(i));
  }
  return group;
}
feed.append(...Array.from({length:8}, (_, i) => post(i)));
""", """
async function runAsyncChecks() {
  for (let i = 8; i < 158; i += 25) {
    appendRows(batch(i));
    if (i > 8) replaceRows(feed.children.length - 2, 1, new FakeElement("div"));
  }
  assert(statusEl.textContent.includes(omit === null ? "152 posts captured (contiguous" : "internal feed gap"),
         statusEl.textContent);
  for (let i = 108; i >= 8; i -= 25) replaceRows(8 + (i-8)/25, 1, batch(i));
  saveBtn.click();
  await Promise.resolve();
  assert(confirms.length === Number(omit !== null), "unexpected confirmation count");
  assert(storageMap.has(targetKey) === (omit === null), "wrong scroll target state");
}
""")
    if omit is None:
        assert loaded.skipped_indices == (11, 82, 83, 84, 109, 112)
        assert not loaded.internal_gaps
    else:
        assert loaded.skipped_indices == (11, 109, 112)
        assert loaded.internal_gaps == (("post80", "post85"),)


def test_unfinished_row_cannot_hide_comment_between_consecutive_posts(tmp_path):
    run_capture(tmp_path, COMMENT_FEED_JS + """
const unfinished = new FakeElement("article", {"data-feed-element-id":"t3_pending"});
feed.append(post(0), comment("a"), unfinished, post(1));
""", """
async function runAsyncChecks() {
  assert(statusEl.textContent.includes("Saved order changed"), statusEl.textContent);
  replaceRows(1, 2);
  assert(statusEl.textContent.includes("Saved order changed"), statusEl.textContent);
  saveBtn.click();
}
""", blocked=True)


def test_unloading_unfinished_interval_keeps_identified_comment_unverified(tmp_path):
    run_capture(tmp_path, COMMENT_FEED_JS + """
// Resolve the ad separately so the comment remains the only blocker.
const ad = new FakeElement("shreddit-feed-ad");
feed.append(post(0), comment("a"), ad, new FakeElement("shreddit-ad-post", {feedindex:"2"}));
""", """
async function runAsyncChecks() {
  assert(statusEl.textContent.includes("Waiting"), statusEl.textContent);
  replaceRows(1, 2);
  assert(statusEl.textContent.includes("Waiting"), "unloaded ad must remain pending");
  ad.setAttribute("feedindex", "3");
  appendRows(ad);
  assert(statusEl.textContent.includes("Unverified saved comment positions"), statusEl.textContent);
  saveBtn.click();
}
""", blocked=True)


@pytest.mark.parametrize("finish", ["recover", "save-now"])
@pytest.mark.parametrize(("change", "reason"), [
    ('body.children.splice(body.children.indexOf(feed), 1, new FakeElement("shreddit-feed"));',
     "Saved feed replaced"),
    ('appendRows(comment("a"), new FakeElement("shreddit-ad-post", {feedindex:"4"}));',
     "Unverified saved comment positions"),
])
def test_blocked_recovery_restores_panel(tmp_path, finish, change, reason):
    run_capture(tmp_path, COMMENT_FEED_JS + RECOVERY_START_JS + "feed.append(first, post(1));", """
async function runAsyncChecks() {
  saveBtn.click();
  assert(pendingFetchResolvers.length === 1 && saveBtn.disabled, "expected recovery");
""" + change + f"""
  const reason = "{reason}";
  const finish = "{finish}";
""" + """
  if (finish === "save-now") saveNowBtn.click();
  else pendingFetchResolvers[0].resolve({ok:true, status:200, text:()=>Promise.resolve("")});
  for (let i = 0; i < 20; i++) await Promise.resolve();
  assert(alerts[0]?.includes(reason), "missing blocker alert");
  assert(!saveBtn.disabled && statusEl.textContent.includes(reason), statusEl.textContent);
}
""", blocked=True)


def test_unfinished_row_cannot_mask_confirmed_reordering(tmp_path):
    run_capture(tmp_path, COMMENT_FEED_JS + """
feed.append(post(0), post(1), post(2), comment("a"), post(4));
""", """
async function runAsyncChecks() {
  const blank = new FakeElement("article", {"data-post-id":"t3_pending"});
  replaceRows(2, 2, comment("a"), blank, post(2));
  assert(statusEl.textContent.includes("Saved order changed"), statusEl.textContent);
  replaceRows(2, 2);
  assert(statusEl.textContent.includes("Saved order changed"), statusEl.textContent);
  saveBtn.click();
}
""", blocked=True)


@pytest.mark.parametrize("setup", [
    'const row = new FakeElement("article", {"data-post-id":"t3_wrong"}); row.append(post(2));',
    'const row = new FakeElement("article", {"data-post-id":"t3_post2"});',
    'const row = new FakeElement("article", {"data-feed-element-id":"t3_post2"});',
    'const row = new FakeElement("div", {feedindex:"2"});',
])
def test_unfinished_row_survives_unload_until_verified(tmp_path, setup):
    loaded = run_capture(tmp_path, COMMENT_FEED_JS + setup + """
feed.append(post(0), post(1), row);
""", """
async function runAsyncChecks() {
  assert(statusEl.textContent.includes("Waiting"), statusEl.textContent);
  replaceRows(2, 1, new FakeElement("div"));
  saveBtn.click();
  await Promise.resolve();
  assert(alerts.length === 1 && !exportedBlobs.length && !storageMap.has(targetKey), "lost unfinished row");
  replaceRows(2, 1, post(2));
  assert(statusEl.textContent.includes("contiguous from top"), statusEl.textContent);
  saveBtn.click();
  await Promise.resolve();
  assert(!confirms.length && storageMap.has(targetKey), "verified replacement should clear the warning");
}
""")
    assert loaded.contiguous_runs == (("post0", "post1", "post2"),)


def test_unfinished_comment_needs_matching_identity_after_unload(tmp_path):
    loaded = run_capture(tmp_path, COMMENT_FEED_JS + """
feed.append(post(0), new FakeElement("article", {"data-feed-element-id":"t1_saved"}));
""", """
async function runAsyncChecks() {
  replaceRows(1, 1, post(1));
  assert(statusEl.textContent.includes("Waiting"), "unrelated post cleared the pending comment");
  appendRows(comment("saved"), post(3));
  assert(statusEl.textContent.includes("contiguous from top"), statusEl.textContent);
  saveBtn.click();
  assert(!confirms.length, "verified comment still pending");
}
""")
    assert loaded.skipped_indices == (2,)


@pytest.mark.parametrize("kind", ["wrapper", "article", "ad"])
def test_unfinished_rows_do_not_disappear_with_spacers(tmp_path, kind):
    run_capture(tmp_path, COMMENT_FEED_JS + f'const kind = "{kind}";' + """
const pending = kind === "wrapper"
  ? new FakeElement("shreddit-feed-load-more-observer", {"data-feed-element-id":"t1_a"})
  : new FakeElement(kind === "article" ? "article" : "shreddit-feed-ad");
if (kind === "wrapper") feed.append(post(0), post(1), pending);
else feed.append(post(0), comment("a"), pending, post(2));
""", """
async function runAsyncChecks() {
  assert(statusEl.textContent.includes("Waiting"), statusEl.textContent);
  replaceRows(2, 1, new FakeElement("div"));
  saveBtn.click();
}
""", blocked=True)


@pytest.mark.parametrize("right", [2, 3])
def test_corrected_comment_identity_retires_old_pending_key(tmp_path, right):
    loaded = run_capture(tmp_path, COMMENT_FEED_JS + f"const right = {right};" + """
const row = comment("a");
row.setAttribute("data-feed-element-id", "t1_wrong");
feed.append(post(0), row, post(right));
""", """
async function runAsyncChecks() {
  assert(statusEl.textContent.includes("Waiting"), statusEl.textContent);
  row.setAttribute("data-feed-element-id", "t1_a");
  activeObserverCb([{type:"attributes", target:row, attributeName:"data-feed-element-id"}]);
  saveBtn.click();
  await Promise.resolve();
  assert(!alerts.length && confirms.length === Number(right === 3), statusEl.textContent);
  assert(storageMap.has(targetKey) === (right === 2), "incorrect target update");
}
""")
    assert loaded.skipped_indices == ((1,) if right == 2 else ())
    assert bool(loaded.internal_gaps) == (right == 3)


@pytest.mark.parametrize("change", [
    'replaceRows(1, 1, new FakeElement("shreddit-feed-ad", {feedindex:"1"}), post(2));',
    'replaceRows(1, 1); replaceRows(2, 0, indexedComment("a", 4));',
    'replaceRows(1, 1); replaceRows(2, 0, comment("a"));',
])
def test_unrelated_gap_cannot_hide_impossible_comment_position(tmp_path, change):
    run_capture(tmp_path, COMMENT_FEED_JS + 'feed.append(post(0), comment("a"), post(3), post(5));', """
async function runAsyncChecks() {
""" + change + """
  saveBtn.click();
  assert(!confirms.length, "a contradiction cannot be accepted as a partial capture");
}
""", blocked=True)


def test_trailing_comment_cannot_move_before_its_last_anchor(tmp_path):
    run_capture(tmp_path, COMMENT_FEED_JS + 'feed.append(post(0), post(2), comment("a"));', """
async function runAsyncChecks() {
  replaceRows(2, 1);
  replaceRows(1, 0, comment("a"));
  saveBtn.click();
}
""", blocked=True)


@pytest.mark.parametrize("kind", ["wrapper", "article", "ad", "post", "comment"])
@pytest.mark.parametrize("transition", ["hydrate", "unload", "replace", "replace-twice"])
@pytest.mark.parametrize("gap", [False, True])
def test_saved_row_transitions(tmp_path, kind, transition, gap):
    # Each sequence starts in a fresh collector. The unrelated gap must
    # survive every transition without itself clearing an unfinished row.
    options = json.dumps([kind, transition, gap])
    loaded = run_capture(tmp_path, COMMENT_FEED_JS + f"const [kind, transition, gap] = {options};" + """
function pending() {
  if (kind === "wrapper") return new FakeElement("shreddit-feed-load-more-observer", {"data-feed-element-id":"t1_a"});
  if (kind === "ad") return new FakeElement("shreddit-feed-ad");
  if (kind === "post") return new FakeElement("article", {"data-post-id":"t3_post1"});
  if (kind === "comment") return new FakeElement("article", {"data-feed-element-id":"t1_a"});
  return new FakeElement("article");
}
const row = pending();
feed.append(post(0), row, post(2), post(gap ? 4 : 3));
""", """
async function runAsyncChecks() {
  function waiting() {
    assert(statusEl.textContent.includes("Waiting"), statusEl.textContent);
    saveBtn.click();
    assert(!confirms.length && !exportedBlobs.length && !storageMap.has(targetKey), "unfinished export");
  }
  waiting();
  if (transition !== "hydrate") {
    replaceRows(1, 1, new FakeElement("div"));
    waiting();
  }
  // Give anonymous rows a stable key before replacing their DOM nodes.
  if (transition.startsWith("replace")) {
    if (kind === "ad" || kind === "article") {
      row.setAttribute("data-feed-element-id", kind === "ad" ? "ad_1" : "t3_post1");
      replaceRows(1, 1, row);
      waiting();
    }
    if (transition === "replace-twice") {
      const next = pending();
      if (kind === "ad" || kind === "article") next.setAttribute("data-feed-element-id", row.getAttribute("data-feed-element-id"));
      replaceRows(1, 1, next);
      waiting();
    }
  }
  const ready = transition.startsWith("replace") ? pending() : row;
  if (kind === "ad") {
    ready.setAttribute("data-feed-element-id", "ad_1");
    ready.setAttribute("feedindex", "1");
  } else if (kind === "wrapper") ready.append(comment("a"));
  else if (kind === "comment") ready.append(comment("a").children[0]);
  else ready.append(post(1));
  if (transition === "hydrate") {
    activeObserverCb([{type:"childList", target:ready, addedNodes:ready.children, removedNodes:[]}]);
  } else replaceRows(1, 1, ready);
  assert(statusEl.textContent.includes(gap ? "internal feed gap" : "contiguous from top"), statusEl.textContent);
  saveBtn.click();
  await Promise.resolve();
  assert(confirms.length === Number(gap) && storageMap.has(targetKey) === !gap, "incorrect save state");
}
""")
    assert loaded.internal_gaps == ((("post2", "post4"),) if gap else ())
    assert loaded.skipped_indices == (() if kind in ("post", "article") else (1,))


def test_partial_export_only_closes_a_gap_with_verified_evidence(tmp_path):
    setup = COMMENT_FEED_JS + 'feed.append(post(0), comment("a"), post(3), post(5));'
    with closing(sqlite3.connect(":memory:")) as db:
        first = run_capture(tmp_path, setup, "async function runAsyncChecks() { saveBtn.click(); }")
        initial = capture_mod.record_capture_coverage(db, first)
        assert [row[:2] for row in initial.open_gaps] == [("post0", "post3"), ("post3", "post5")]

        # Removing the comment and occupying both candidate slots must not
        # produce an importable file, even if the user would accept the other gap.
        run_capture(tmp_path, setup, """
async function runAsyncChecks() {
  replaceRows(1, 1, new FakeElement("shreddit-feed-ad", {feedindex:"1"}), post(2));
  saveBtn.click();
}
""", blocked=True)

        verified = run_capture(tmp_path, setup, """
async function runAsyncChecks() {
  replaceRows(1, 1, comment("a"), post(2));
  saveBtn.click();
  assert(confirms.length === 1, "remaining gap needs confirmation");
}
""")
        update = capture_mod.record_capture_coverage(db, verified)
        assert update.closed_gaps == (("post0", "post3"),)
        assert [row[:2] for row in update.open_gaps] == [("post3", "post5")]


def test_unindexed_comment_unloading_cannot_turn_a_gap_into_clean_coverage(tmp_path):
    run_capture(tmp_path, COMMENT_FEED_JS + """
feed.append(post(0), new FakeElement("shreddit-comment"), comment("one"), post(3));
""", """
async function runAsyncChecks() {
  replaceRows(1, 1);
  assert(statusEl.textContent.includes("Waiting"), statusEl.textContent);
  saveBtn.click();
}
""", blocked=True)


@pytest.mark.parametrize("replacement", [
    'post(1)',
    'new FakeElement("shreddit-feed-ad", {feedindex:"1"})',
    'new FakeElement("shreddit-ad-post", {feedindex:"1", "data-feed-element-id":"ad_other"})',
    'indexedComment("other", 1)',
])
def test_indexed_unfinished_identity_rejects_unrelated_replacement(tmp_path, replacement):
    run_capture(tmp_path, COMMENT_FEED_JS + """
feed.append(post(0), new FakeElement("article", {feedindex:"1", "data-post-id":"t3_missing"}), post(2));
""", """
async function runAsyncChecks() {
  replaceRows(1, 1, new FakeElement("div"));
""" + f"  replaceRows(1, 1, {replacement});" + """
  saveBtn.click();
  assert(!confirms.length, "an unrelated replacement cannot verify a pending post");
}
""", blocked=True)


@pytest.mark.parametrize("slot", [1, 3])
def test_replacement_must_match_both_slot_and_identity(tmp_path, slot):
    loaded = run_capture(tmp_path, COMMENT_FEED_JS + f"const slot = {slot};" + """
feed.append(post(0), new FakeElement("article", {feedindex:"1", "data-feed-element-id":"t3_post1"}), post(2));
""", """
async function runAsyncChecks() {
  if (slot === 1) replaceRows(1, 1, post(1));
  else {
    const other = post(9); other.setAttribute("feedindex", "1"); replaceRows(1, 1, other);
    const moved = post(1);
    moved.setAttribute("feedindex", "3");
    appendRows(moved);
  }
  saveBtn.click();
}
""", blocked=slot != 1)
    if slot == 1:
        assert loaded.contiguous_runs == (("post0", "post1", "post2"),)


@pytest.mark.parametrize("tag", ["shreddit-feed-ad", "shreddit-ad-post", "shreddit-dynamic-ad-link"])
def test_ad_must_agree_with_enclosing_identities(tmp_path, tag):
    loaded = run_capture(tmp_path, COMMENT_FEED_JS + f'const tag = "{tag}";' + """
const outer = new FakeElement("shreddit-feed-load-more-observer", {"data-feed-element-id":"ad_a"});
const article = new FakeElement("article", {"data-feed-element-id":"ad_b"});
const ad = new FakeElement(tag, {feedindex:"1", "data-feed-element-id":"ad_a"});
article.append(ad);
outer.append(article);
feed.append(post(0), outer, post(2));
""", """
async function runAsyncChecks() {
  saveBtn.click();
  assert(alerts[0]?.includes("Waiting") && !exportedBlobs.length && !storageMap.has(targetKey), "unsafe ad skip");
  article.setAttribute("data-feed-element-id", "ad_a");
  activeObserverCb([{type:"attributes", target:article, attributeName:"data-feed-element-id"}]);
  saveBtn.click();
  assert(!confirms.length, "matching ad should verify");
}
""")
    assert loaded.skipped_indices == (1,)


@pytest.mark.parametrize("sibling", [False, True])
def test_new_wrapper_resolves_only_the_verified_card_path(tmp_path, sibling):
    loaded = run_capture(tmp_path, COMMENT_FEED_JS + f"const sibling = {json.dumps(sibling)};" + """
const wrapper = new FakeElement("shreddit-feed-load-more-observer");
const article = new FakeElement("article");
wrapper.append(article);
if (sibling) wrapper.append(new FakeElement("article", {"data-post-id":"t3_missing"}));
feed.append(post(0), wrapper, post(2));
""", """
async function runAsyncChecks() {
  assert(statusEl.textContent.includes("Waiting"), "article initially unfinished");
  wrapper.setAttribute("data-feed-element-id", "t1_a");
  activeObserverCb([{type:"attributes", target:wrapper, attributeName:"data-feed-element-id"}]);
  article.setAttribute("data-feed-element-id", "t1_a");
  article.append(comment("a").children[0]);
  activeObserverCb([{type:"childList", target:article, addedNodes:article.children, removedNodes:[]}]);
  saveBtn.click();
}
""", blocked=sibling)
    if not sibling:
        assert loaded.skipped_indices == (1,)


def test_bounded_comment_allocator_avoids_repeated_slot_scans(tmp_path):
    loaded = run_capture(tmp_path, COMMENT_FEED_JS + """
const n = 500;
feed.append(post(0), ...Array.from({length:n}, (_, i)=>comment("c"+i)), post(n+2));
""", """
async function runAsyncChecks() {
  // Count numeric membership checks during a rescan instead of timing the machine.
  let probes = 0;
  const original = Map.prototype.has;
  Map.prototype.has = function(key) {
    if (typeof key === "number") probes++;
    return original.call(this, key);
  };
  try { appendRows(new FakeElement("div")); }
  finally { Map.prototype.has = original; }
  assert(probes < 12*n, "excessive slot checks: " + probes);
  assert(statusEl.textContent.includes("internal feed gap"), "provisional positions leaked");
  replaceRows(n+1, 0, post(n+1));
  saveBtn.click();
  assert(!confirms.length, "verified run should save");
}
""")
    assert loaded.skipped_indices == tuple(range(1, 501))


@pytest.mark.parametrize("identity", ["a", "other"])
def test_inferred_comment_must_resolve_pending_identity_at_its_slot(tmp_path, identity):
    loaded = run_capture(tmp_path, COMMENT_FEED_JS + f'const identity = "{identity}";' + """
const pending = new FakeElement("article", {"data-feed-element-id":"t1_a", feedindex:"1"});
feed.append(post(0), pending, post(2));
""", """
async function runAsyncChecks() {
  replaceRows(1, 1, comment(identity));
  saveBtn.click();
}
""", blocked=identity != "a")
    if identity == "a":
        assert loaded.skipped_indices == (1,)


@pytest.mark.parametrize("setup,change", [
    ('feed.append(post(0),post(1),post(2));', """
      replaceRows(1, 1, makePostCard({feedindex:"1"}));
      replaceRows(1, 1, new FakeElement("div"));
    """),
    ("""
      const row = new FakeElement("article", {"data-feed-element-id":"t3_missing"});
      row.append(new FakeElement("shreddit-comment", {"comment-id":"t1_other", feedindex:"1"}));
      feed.append(post(0), row, post(2));
    """, ""),
    ("""
      const wrapper = new FakeElement("shreddit-feed-load-more-observer", {"data-feed-element-id":"t1_a"});
      wrapper.append(comment("a"), new FakeElement("article", {"data-post-id":"t3_missing"}));
      feed.append(post(0), wrapper, post(2));
    """, 'replaceRows(1, 1, comment("a"));'),
    ("""
      const wrapper = new FakeElement("div", {feedindex:"1"});
      wrapper.append(new FakeElement("article", {"data-post-id":"t3_missing"}));
      feed.append(post(0), wrapper, post(2));
    """, "replaceRows(1, 1, post(1));"),
    ("""
      const row = new FakeElement("article", {feedindex:"1", "data-feed-element-id":"t1_a"});
      feed.append(post(0), row, post(2));
    """, """
      row.setAttribute("data-feed-element-id", "t1_b");
      row.append(comment("b").children[0]);
      activeObserverCb([{type:"childList", target:row, addedNodes:row.children, removedNodes:[]}]);
    """),
    ("""
      const row = new FakeElement("article", {feedindex:"1"});
      row.append(new FakeElement("article", {"data-post-id":"t3_missing"}));
      feed.append(post(0), row, post(2));
    """, 'replaceRows(1, 1, comment("other"));'),
    ("""
      feed.append(post(0), post(1), post(2), post(3));
    """, """
      const blank = new FakeElement("shreddit-comment", {feedindex:"1"});
      replaceRows(1, 2, blank);
      blank.setAttribute("feedindex", "2");
      activeObserverCb([{type:"attributes", target:blank, attributeName:"feedindex"}]);
      replaceRows(1, 1, post(1));
    """),
    ("""
      const card = post(1);
      card.attrs.delete("feedindex");
      feed.append(post(0), card, post(3));
    """, 'replaceRows(1, 1, comment("a"), comment("b"));'),
    ("""
      const row = new FakeElement("article", {"data-post-id":"t3_post3"});
      feed.append(post(0), row, post(2));
    """, 'replaceRows(1, 1, comment("a")); appendRows(post(3));'),
], ids=["blank-unloaded", "wrong-comment", "sibling", "nested-identity", "reused-article",
        "nested-post", "two-unfinished-slots", "unindexed-post", "outside-original-interval"])
def test_unverified_row_cannot_certify_coverage(tmp_path, setup, change):
    run_capture(tmp_path, COMMENT_FEED_JS + setup, """
async function runAsyncChecks() {
""" + change + """
  saveBtn.click();
  assert(!confirms.length, "a conflicting row cannot be accepted as a partial save");
}
""", blocked=True)


@pytest.mark.parametrize("change", [
    'replaceRows(1, 3, comment("a"), comment("b"));',
    'replaceRows(1, 3, comment("b"), comment("c")); replaceRows(1, 2, indexedComment("c", 1));',
    'replaceRows(1, 3, comment("c"), comment("b")); replaceRows(1, 2, indexedComment("c", 7));',
], ids=["prior-range", "after-known", "before-known"])
def test_verified_comment_is_a_boundary_without_its_index(tmp_path, change):
    run_capture(tmp_path, COMMENT_FEED_JS + """
feed.append(post(0), indexedComment("b", 5), post(8), comment("a"), post(11));
""", """
async function runAsyncChecks() {
""" + change + """
  saveBtn.click();
  assert(!confirms.length && alerts[0]?.includes("Saved order changed"), statusEl.textContent);
}
""", blocked=True)


def test_blank_replacement_can_return_with_the_verified_identity(tmp_path):
    loaded = run_capture(tmp_path, COMMENT_FEED_JS + "feed.append(post(0), post(1), post(2));", """
async function runAsyncChecks() {
  replaceRows(1, 1, makePostCard({feedindex:"1"}));
  replaceRows(1, 1, new FakeElement("div"));
  assert(statusEl.textContent.includes("Waiting"), statusEl.textContent);
  replaceRows(1, 1, post(1));
  saveBtn.click();
  assert(!confirms.length, "the original row resolved the warning");
}
""")
    assert loaded.contiguous_runs == (("post0", "post1", "post2"),)


def test_verified_comment_anchors_a_later_complete_run(tmp_path):
    loaded = run_capture(tmp_path, COMMENT_FEED_JS + """
feed.append(post(0), post(1), indexedComment("a", 2), post(4));
""", """
async function runAsyncChecks() {
  replaceRows(1, 2, comment("a"), comment("b"));
  saveBtn.click();
  assert(!confirms.length, "verified position should bound the second comment");
}
""")
    assert loaded.skipped_indices == (2, 3)
    assert loaded.contiguous_runs == (("post0", "post1", "post4"),)


def test_gap_counts_exclude_only_verified_skips_in_each_interval(tmp_path):
    loaded = run_capture(tmp_path, COMMENT_FEED_JS + """
feed.append(indexedComment("first", 0), post(2), indexedComment("middle", 4),
            post(6), comment("complete"), post(8), post(1000000), indexedComment("last", 1000001));
""", """
async function runAsyncChecks() {
  saveBtn.click();
  assert(confirms[0].includes("1 unaccounted slot(s) above"), confirms[0]);
  assert(confirms[0].includes("2 internal feed gap(s) (999993 missing slot(s))"), confirms[0]);
}
""")
    assert not loaded.starts_at_top
    assert loaded.skipped_indices == (0, 4, 7, 1000001)
    assert loaded.internal_gaps == (("post2", "post6"), ("post8", "post1000000"))


@pytest.mark.parametrize("sibling", ['post(1)', 'comment("b").children[0]'])
@pytest.mark.parametrize("first", [False, True])
@pytest.mark.parametrize("wrapped", [False, True])
def test_independent_article_cards_block_export(tmp_path, sibling, first, wrapped):
    setup = f"""
const row = comment("a"), original = row.children.pop();
const sibling = {sibling}, branch = new FakeElement("div");
branch.append(sibling);
const other = {json.dumps(wrapped)} ? branch : sibling;
row.append(...({json.dumps(first)} ? [other, original] : [original, other]));
feed.append(post(0), row, post(2));
"""
    run_capture(tmp_path, COMMENT_FEED_JS + setup, """
async function runAsyncChecks() {
  assert(statusEl.textContent.includes("Unexpected Saved layout"), statusEl.textContent);
  replaceRows(1, 1, comment("a"));
  saveBtn.click();
  assert(alerts[0]?.includes("Unexpected Saved layout"), "unloading hid an ambiguous row");
}
""", blocked=True)


def test_nested_replies_are_not_independent_article_cards(tmp_path):
    loaded = run_capture(tmp_path, COMMENT_FEED_JS + """
const row = comment("saved"), card = row.children.pop();
card.append(new FakeElement("shreddit-comment", {"comment-id":"t1_nested"}));
row.append(comment("reply"), card);
feed.append(post(0), row, post(2));
""", """
async function runAsyncChecks() {
  saveBtn.click();
  assert(!confirms.length && !alerts.length, statusEl.textContent);
}
""")
    assert loaded.skipped_indices == (1,)
    assert loaded.contiguous_runs == (("post0", "post2"),)


@pytest.mark.parametrize("attribute", ["data-feed-element-id", "data-post-id"])
@pytest.mark.parametrize("matching", [False, True])
def test_unfinished_row_preserves_intermediate_wrapper_identity(tmp_path, attribute, matching):
    loaded = run_capture(tmp_path, COMMENT_FEED_JS + f"""
const wrapper = new FakeElement("shreddit-feed-load-more-observer", {{"{attribute}":"t3_post1"}});
const matching = {json.dumps(matching)};
""" + """
const root = new FakeElement("div", {feedindex:"1"});
wrapper.append(new FakeElement("article"));
root.append(wrapper);
feed.append(post(0), root, post(2));
""", """
async function runAsyncChecks() {
  assert(statusEl.textContent.includes("Waiting"), statusEl.textContent);
  replaceRows(1, 1, new FakeElement("div"));
  replaceRows(1, 1, matching ? post(1) : comment("other"));
  saveBtn.click();
  assert(!confirms.length, "unresolved identity must block even a partial save");
}
""", blocked=not matching)
    if matching:
        assert loaded.skipped_indices == ()
        assert loaded.contiguous_runs == (("post0", "post1", "post2"),)


@pytest.mark.parametrize("identity_on_wrapper", [False, True])
def test_only_distinct_indexed_comments_can_close_archive_gap(tmp_path, identity_on_wrapper):
    setup = COMMENT_FEED_JS + f"const onWrapper = {json.dumps(identity_on_wrapper)};" + """
function item(id, index) {
  const card = new FakeElement("shreddit-comment", {feedindex:String(index)});
  if (!onWrapper) {
    card.setAttribute("comment-id", "t1_" + id);
    return card;
  }
  const article = new FakeElement("article", {"data-feed-element-id":"t1_" + id});
  article.append(card);
  return article;
}
feed.append(post(0), item("a", 1), post(3));
"""
    with closing(sqlite3.connect(":memory:")) as db:
        initial = run_capture(tmp_path, setup, "async function runAsyncChecks() { saveBtn.click(); }")
        update = capture_mod.record_capture_coverage(db, initial)
        assert [gap[:2] for gap in update.open_gaps] == [("post0", "post3")]

        run_capture(tmp_path, setup, """
async function runAsyncChecks() {
  replaceRows(1, 1, item("a", 2));
  saveBtn.click();
  assert(alerts[0]?.includes("Saved order changed"), statusEl.textContent);
}
""", blocked=True)

        verified = run_capture(tmp_path, setup, """
async function runAsyncChecks() {
  replaceRows(1, 1, item("b", 2));
  saveBtn.click();
  assert(!confirms.length, "two distinct comments should cover both slots");
}
""")
        assert verified.skipped_indices == (1, 2)
        assert capture_mod.record_capture_coverage(db, verified).closed_gaps == (("post0", "post3"),)


@pytest.mark.parametrize("attribute", ["data-feed-element-id", "data-post-id"])
@pytest.mark.parametrize("tag", ["article", "shreddit-feed-load-more-observer"])
def test_unfinished_post_beside_comment_blocks_skip(tmp_path, attribute, tag):
    run_capture(tmp_path, COMMENT_FEED_JS + f'const attr = "{attribute}", tag = "{tag}";' + """
const row = comment("a");
row.append(new FakeElement(tag, {[attr]:"t3_missing"}));
feed.append(post(0), row, post(2));
""", """
async function runAsyncChecks() {
  saveBtn.click();
  assert(alerts[0]?.includes("Unexpected Saved layout"), statusEl.textContent);
}
""", blocked=True)


def test_moving_blank_comment_cannot_fill_two_slots(tmp_path):
    run_capture(tmp_path, COMMENT_FEED_JS + """
const card = new FakeElement("shreddit-comment", {feedindex:"1"});
feed.append(post(0), card, post(3));
""", """
async function runAsyncChecks() {
  card.setAttribute("feedindex", "2");
  activeObserverCb([{type:"attributes", target:card, attributeName:"feedindex"}]);
  saveBtn.click();
  assert(alerts[0]?.includes("Waiting"), statusEl.textContent);
}
""", blocked=True)


@pytest.mark.parametrize("initial", ["", "invalid"])
def test_indexed_comment_waits_for_valid_id_then_recovers(tmp_path, initial):
    loaded = run_capture(tmp_path, COMMENT_FEED_JS + f'const initial = "{initial}";' + """
const card = new FakeElement("shreddit-comment", {feedindex:"1", "comment-id":initial});
feed.append(post(0), card, post(2));
""", """
async function runAsyncChecks() {
  saveBtn.click();
  assert(alerts[0]?.includes("Waiting") && !exportedBlobs.length && !storageMap.has(targetKey), "premature save");
  card.setAttribute("comment-id", "t1_ready");
  activeObserverCb([{type:"attributes", target:card, attributeName:"comment-id"}]);
  saveBtn.click();
  assert(!confirms.length, "verified comment should resolve the gap");
}
""")
    assert loaded.skipped_indices == (1,)
    assert not loaded.internal_gaps


@pytest.mark.parametrize("matching", [True, False])
def test_permalink_only_post_waits_for_matching_wrapper(tmp_path, matching):
    loaded = run_capture(tmp_path, COMMENT_FEED_JS + f'const matching = {json.dumps(matching)};' + """
const article = new FakeElement("article", {"data-post-id":"t3_wrong"});
const card = post(1);
card.attrs.delete("post-id");
card.setAttribute("permalink", "/r/example/comments/post1/title/");
article.append(card);
feed.append(post(0), article, post(2));
""", """
async function runAsyncChecks() {
  assert(statusEl.textContent.includes("Waiting"), statusEl.textContent);
  if (matching) {
    article.setAttribute("data-post-id", "t3_post1");
    activeObserverCb([{type:"attributes", target:article, attributeName:"data-post-id"}]);
  } else replaceRows(1, 1, comment("other"));
  saveBtn.click();
  assert(!confirms.length, "unexpected partial save");
}
""", blocked=not matching)
    if matching:
        assert loaded.contiguous_runs == (("post0", "post1", "post2"),)
