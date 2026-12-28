// ==UserScript==
// @name         Reddit Saved Media Capture
// @namespace    local.reddit-saved-media
// @version      1.1.12
// @description  Capture Reddit Saved posts and source media metadata as Capture Contract v1 JSON
// @match        https://www.reddit.com/user/*/saved*
// @match        https://www.reddit.com/u/*/saved*
// @match        https://reddit.com/user/*/saved*
// @match        https://reddit.com/u/*/saved*
// @run-at       document-idle
// @grant        none
// ==/UserScript==

// Works as a Tampermonkey/Userscripts userscript or a Chrome DevTools Sources > Snippets script.
(() => {
  "use strict";

  const isReddit = ["www.reddit.com", "reddit.com"].includes(location.hostname);
  const savedMatch = /^\/(?:user|u)\/([^/]+)\/saved\/?$/.exec(location.pathname);
  if (!isReddit || !savedMatch) {
    window.alert("Open your Reddit Saved page first.");
    return;
  }
  const savedUser = savedMatch[1].toLowerCase();
  const TARGET_STORAGE_KEY = `local.reddit-saved-media.last-saved-top:v1:${savedUser}`;
  const TARGET_ANCHOR_WINDOW = 10;
  const RECOVERABLE_KINDS = new Set(["crosspost", "multi_media", "gallery", "video", "gif"]);

  const controlId = "local-saved-post-capture";
  if (document.getElementById(controlId)) return;

  const COMMENT_ID = /^t1_[a-z0-9]+$/;
  const NON_POST_SELECTOR = [
    "shreddit-ad-post",
    "shreddit-dynamic-ad-link",
    "shreddit-feed-ad",
    "shreddit-profile-comment",
    "shreddit-comment",
  ].join(", ");
  const CARD_SELECTOR = `shreddit-post, ${NON_POST_SELECTOR}`;
  const FEED_ROW_SELECTOR = [
    "article", "[feedindex]", CARD_SELECTOR,
    "shreddit-feed-load-more-observer[data-feed-element-id]",
    "shreddit-feed-load-more-observer[data-post-id]",
  ].join(", ");

  const POST_ATTRIBUTES = [
    "permalink", "post-title", "subreddit-prefixed-name", "post-type", "content-href", "feedindex",
    "author", "created-timestamp",
  ];

  const NORMAL_STYLE = [
    "position:fixed", "right:16px", "bottom:16px", "z-index:2147483647",
    "background:#172122", "color:#ffffff", "border:2px solid #2d3f42",
    "display:flex", "flex-direction:column", "gap:6px", "padding:12px 16px",
    "border-radius:8px", "font:14px/1.35 system-ui", "max-width:min(720px, calc(100vw - 32px))",
    "box-shadow:0 6px 20px rgba(0,0,0,0.35)",
  ].join(";");

  const REACHED_STYLE = [
    "position:fixed", "right:16px", "bottom:16px", "z-index:2147483647",
    "background:#14532d", "color:#ffffff", "border:2px solid #86efac",
    "display:flex", "flex-direction:column", "gap:6px", "padding:12px 16px",
    "border-radius:8px", "font:14px/1.35 system-ui", "max-width:min(720px, calc(100vw - 32px))",
    "box-shadow:0 6px 20px rgba(20,83,45,0.45)",
  ].join(";");

  const ALERT_STYLE = [
    "position:fixed", "right:16px", "bottom:16px", "z-index:2147483647",
    "background:#b91c1c", "color:#ffffff", "border:3px solid #fecaca",
    "display:flex", "flex-direction:column", "gap:6px", "padding:14px 18px",
    "border-radius:8px", "font:600 14px/1.35 system-ui", "max-width:min(740px, calc(100vw - 32px))",
    "box-shadow:0 8px 28px rgba(185,28,28,0.65)",
  ].join(";");

  const PRIMARY_BUTTON_STYLE = [
    "color:#172122", "background:#ffffff", "border:none",
    "padding:6px 10px", "border-radius:4px", "font-weight:600", "cursor:pointer", "flex-shrink:0",
  ].join(";");

  const SECONDARY_BUTTON_STYLE = [
    "color:#ffffff", "background:rgba(255,255,255,0.14)", "border:1px solid rgba(255,255,255,0.45)",
    "padding:6px 10px", "border-radius:4px", "font-weight:600", "cursor:pointer", "flex-shrink:0",
  ].join(";");

  const SUBTLE_BUTTON_STYLE = [
    "color:rgba(255,255,255,0.9)", "background:transparent", "border:1px solid rgba(255,255,255,0.35)",
    "padding:2px 7px", "border-radius:4px", "font:12px/1.2 system-ui", "cursor:pointer", "flex-shrink:0",
  ].join(";");

  function readSavedTarget() {
    try {
      const raw = window.localStorage.getItem(TARGET_STORAGE_KEY);
      if (!raw) return null;
      const parsed = JSON.parse(raw);
      if (!parsed || typeof parsed !== "object") return null;
      const postId = typeof parsed.postId === "string" && /^[a-z0-9]+$/.test(parsed.postId)
        ? parsed.postId : "";
      if (!postId) return null;
      const rawAnchors = Array.isArray(parsed.anchorIds) ? parsed.anchorIds : [];
      const anchorIds = [postId];
      for (const candidate of rawAnchors) {
        if (typeof candidate === "string" && /^[a-z0-9]+$/.test(candidate) && !anchorIds.includes(candidate)) {
          anchorIds.push(candidate);
          if (anchorIds.length >= TARGET_ANCHOR_WINDOW) break;
        }
      }
      const title = typeof parsed.title === "string" ? parsed.title.replace(/\s+/g, " ").trim().slice(0, 80) : "";
      const savedAt = typeof parsed.savedAt === "string" ? parsed.savedAt : "";
      return {postId, anchorIds, title, savedAt};
    } catch {
      return null;
    }
  }

  function writeSavedTarget(target) {
    try {
      window.localStorage.setItem(TARGET_STORAGE_KEY, JSON.stringify(target));
      return true;
    } catch {
      return false;
    }
  }

  function clearSavedTarget() {
    try {
      window.localStorage.removeItem(TARGET_STORAGE_KEY);
    } catch { /* ignore storage errors */ }
  }

  function shortLabel(text, maxLen = 48) {
    const cleaned = (text || "").replace(/\s+/g, " ").trim();
    if (cleaned.length <= maxLen) return cleaned;
    return `${cleaned.slice(0, maxLen - 1).trimEnd()}…`;
  }

  function sleepAbortable(ms, signal) {
    if (signal?.aborted) return Promise.resolve();
    return new Promise(resolve => {
      const onAbort = () => {
        clearTimeout(timer);
        resolve();
      };
      const timer = setTimeout(() => {
        signal?.removeEventListener("abort", onAbort);
        resolve();
      }, ms);
      signal?.addEventListener("abort", onAbort, {once: true});
    });
  }

  async function fetchTextWithAbort(url, parentSignal, timeoutMs) {
    const controller = new AbortController();
    const onParentAbort = () => controller.abort();
    if (parentSignal) {
      if (parentSignal.aborted) {
        controller.abort();
      } else {
        parentSignal.addEventListener("abort", onParentAbort, {once: true});
      }
    }
    const timer = setTimeout(() => controller.abort(), timeoutMs);
    try {
      const response = await fetch(url, {credentials: "same-origin", signal: controller.signal});
      if (!response.ok || [403, 429].includes(response.status)) {
        return {ok: response.ok, status: response.status, text: ""};
      }
      const text = await response.text();
      return {ok: response.ok, status: response.status, text};
    } finally {
      clearTimeout(timer);
      parentSignal?.removeEventListener("abort", onParentAbort);
    }
  }

  function mount(feed) {
    if (document.getElementById(controlId) || !document.body) return;

    const cards = new Map();
    // A capture describes one stable feed. Keep one owner per position and
    // one position per identity, regardless of how Reddit rendered the row.
    const owners = new Map();
    const positions = new Map();
    const unplacedComments = new Map();
    let unexpectedLayout = false;
    const unfinishedRows = new Map();
    const knownComments = new WeakMap();
    let orderChanged = false;
    let waitingForRows = false;
    const unidentifiedSlots = new Set();
    const unidentifiedNoIndex = new Set();
    const knownPosts = new WeakSet();

    let rememberedTarget = readSavedTarget();
    let enrichController = null;
    let enrichAction = null;

    const control = document.createElement("div");
    control.id = controlId;
    control.style.cssText = NORMAL_STYLE;

    const mainRow = document.createElement("div");
    mainRow.style.cssText = "display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;";
    const status = document.createElement("span");
    status.setAttribute("role", "status");
    const actions = document.createElement("div");
    actions.style.cssText = "display:flex;align-items:center;gap:8px;flex-shrink:0;";

    const save = document.createElement("button");
    save.type = "button";
    save.textContent = "Save captured Reddit posts";
    save.style.cssText = PRIMARY_BUTTON_STYLE;

    const saveNowBtn = document.createElement("button");
    saveNowBtn.type = "button";
    saveNowBtn.textContent = "Save now";
    saveNowBtn.style.cssText = PRIMARY_BUTTON_STYLE;
    saveNowBtn.style.display = "none";

    const cancelBtn = document.createElement("button");
    cancelBtn.type = "button";
    cancelBtn.textContent = "Cancel";
    cancelBtn.style.cssText = SECONDARY_BUTTON_STYLE;
    cancelBtn.style.display = "none";

    actions.append(save, saveNowBtn, cancelBtn);
    mainRow.append(status, actions);

    const targetRow = document.createElement("div");
    targetRow.style.cssText = [
      "display:none", "align-items:center", "justify-content:space-between", "gap:10px",
      "font:12px/1.3 system-ui", "opacity:0.95", "padding-top:4px",
      "border-top:1px solid rgba(255,255,255,0.2)",
    ].join(";");
    const targetText = document.createElement("span");
    const clearTargetBtn = document.createElement("button");
    clearTargetBtn.type = "button";
    clearTargetBtn.textContent = "Clear target";
    clearTargetBtn.style.cssText = SUBTLE_BUTTON_STYLE;
    targetRow.append(targetText, clearTargetBtn);

    control.append(mainRow, targetRow);
    document.body.append(control);

    function setEnrichButtonsVisible(visible) {
      saveNowBtn.style.display = visible ? "" : "none";
      cancelBtn.style.display = visible ? "" : "none";
      saveNowBtn.disabled = !visible;
      cancelBtn.disabled = !visible;
    }

    function requestEnrichAction(action) {
      if (!busy || !enrichController || enrichAction) return;
      enrichAction = action;
      saveNowBtn.disabled = true;
      cancelBtn.disabled = true;
      status.textContent = action === "save-now"
        ? "Stopping recovery and saving captured posts…"
        : "Cancelling source recovery…";
      enrichController.abort();
    }

    saveNowBtn.addEventListener("click", () => requestEnrichAction("save-now"));
    cancelBtn.addEventListener("click", () => requestEnrichAction("cancel"));
    clearTargetBtn.addEventListener("click", () => {
      if (busy) return;
      clearSavedTarget();
      rememberedTarget = null;
      updateStatus();
    });

    function directUrl(value, host) {
      try {
        const url = new URL(value);
        return url.protocol === "https:" && url.hostname === host && !url.username && !url.password
          ? url.href : undefined;
      } catch {
        return undefined;
      }
    }

    function usableVideoUrl(value) {
      try {
        const url = new URL(value);
        if (url.protocol !== "https:" || url.hostname !== "v.redd.it" || url.username || url.password || url.hash) {
          return undefined;
        }
        if (/^\/[A-Za-z0-9]+\/?$/.test(url.pathname) && !url.search) return url.href;
        if (url.pathname.endsWith(".mpd") || url.pathname.endsWith(".m3u8")) return url.href;
      } catch { /* no usable video URL */ }
      return undefined;
    }

    function imageOriginal(value) {
      try {
        const url = new URL(value);
        if (url.protocol !== "https:" || url.username || url.password || url.hash) return;
        if (["i.redd.it", "i.imgur.com"].includes(url.hostname) && !url.search &&
            /\.(?:jpe?g|png|gif|webp|avif)$/i.test(url.pathname)) return url.href;
        // Reddit preview URLs include the underlying media ID. Only queue the
        // original CDN URL, which the downloader must actually retrieve.
        if (url.hostname === "preview.redd.it") {
          const match = /(?:^\/|(?:-v[0-9]+-))([a-z0-9]+\.(?:jpe?g|png|gif|webp|avif))$/i.exec(url.pathname);
          if (match) return `https://i.redd.it/${match[1]}`;
        }
      } catch { /* no usable original URL */ }
    }

    function imageFrom(element) {
      const values = [element.closest("a[href]")?.getAttribute("href"), element.getAttribute("src"),
        element.getAttribute("data-lazy-src"), element.getAttribute("srcset")?.split(/\s+/)[0],
        element.getAttribute("data-lazy-srcset")?.split(/\s+/)[0]];
      // Explicit original links take precedence over IDs inferred from previews.
      const originals = values.filter(Boolean).filter(value => {
        try { return new URL(value).hostname !== "preview.redd.it"; } catch { return false; }
      });
      return [...originals, ...values.filter(Boolean)].map(value => imageOriginal(value)).find(Boolean);
    }

    function manifests(element) {
      const nodes = [element, ...element.querySelectorAll("shreddit-player[src], video[src], source[src]")];
      const sources = new Map();
      for (const node of nodes) {
        const url = usableVideoUrl(node.getAttribute("src"));
        if (!url) continue;
        const type = {m3u8: "hls", mpd: "dash"}[new URL(url).pathname.split(".").pop()];
        if (type) sources.set(type, {type, url});
      }
      return [...sources.values()];
    }

    function galleryMedia(card, entry) {
      const carousel = card.querySelector("gallery-carousel");
      if (!carousel) return false;
      const slides = [...carousel.querySelectorAll('li[slot^="page-"]')];
      const positions = slides.map(slide => Number(slide.getAttribute("slot").slice(5)));
      const declaredCount = Number(carousel.querySelector("faceplate-pagination-indicator[pages]")?.getAttribute("pages") ||
        card.querySelector("faceplate-pagination-indicator[pages]")?.getAttribute("pages"));
      // Reddit's hydrated carousel can expose the complete ordered slot list
      // even when its pagination indicator lives in a shadow root.
      const count = declaredCount || (positions.every((position, index) => position === index + 1) ? positions.length : 0);
      if (!Number.isSafeInteger(count) || count <= 0) return true;
      entry.gallerySize = Math.max(entry.gallerySize, count);
      for (const slide of slides) {
        const match = /^page-([1-9]\d*)$/.exec(slide.getAttribute("slot"));
        if (!match) continue;
        const index = Number(match[1]);
        entry.gallerySize = Math.max(entry.gallerySize, index);
        const image = [...slide.querySelectorAll("img")].find(img => imageFrom(img));
        if (image) entry.sources.set(`image-${index}`, {type: "image", index, url: imageFrom(image)});
        else for (const item of manifests(slide)) entry.sources.set(`${item.type}-${index}`, {...item, index});
      }
      return true;
    }

    function richMedia(card, entry) {
      const body = card.querySelector('shreddit-post-text-body, [slot="text-body"]');
      if (!body) return;
      const items = [];
      const seen = new Set();
      for (const element of body.querySelectorAll("img, shreddit-player, video")) {
        if (element.closest("shreddit-player") && element.tagName !== "SHREDDIT-PLAYER") continue;
        const item = element.tagName === "IMG" ? [{type: "image", url: imageFrom(element)}] : manifests(element);
        if (!item.length || !item[0].url) return; // Keep incomplete posts unresolved.
        if (!seen.has(item[0].url)) items.push(item);
        seen.add(item[0].url);
      }
      if (!items.length) return;
      entry.gallerySize = items.length;
      for (const [position, sources] of items.entries()) {
        for (const item of sources) entry.sources.set(`${item.type}-${position + 1}`, {...item, index: position + 1});
      }
    }

    function captureMedia(card, entry) {
      const kind = entry.attributes["post-type"];
      if (kind === "gallery" || kind === "crosspost") {
        if (galleryMedia(card, entry)) return;
      }
      if (["multi_media", "text"].includes(kind)) {
        richMedia(card, entry);
        return;
      }
      if (["video", "gif", "crosspost"].includes(kind)) {
        for (const item of manifests(card)) entry.sources.set(item.type, item);
      }
      if (kind === "crosspost" && !entry.sources.size) {
        const media = card.querySelector('img.media-lightbox-img, img[slot="image"]');
        const url = media && imageFrom(media);
        if (url) entry.sources.set("image", {type: "image", url});
      }
    }

    function hasMediaElements(card) {
      return Boolean(card.querySelector(
        'gallery-carousel, shreddit-player, shreddit-media-ui, video, audio, iframe, embed, object, ' +
        'img.media-lightbox-img, img[slot="image"], [slot="post-media"]'
      ));
    }

    function confirmedTextOnly(card, source) {
      if (!["text", "multi_media"].includes(source.attributes["post-type"]) || source.gallerySize || source.sources.size) return false;
      const body = card.querySelector('shreddit-post-text-body, [slot="text-body"]');
      if (!body?.textContent.trim()) return false;
      if (body.querySelector("img, picture, figure, video, audio, source, iframe, embed, object, shreddit-player, gallery-carousel, faceplate-partial, [data-media-id], [data-lazy-src]")) return false;
      if (hasMediaElements(card)) return false;
      return ![...body.querySelectorAll("a[href]")].some(link => {
        try {
          const url = new URL(link.getAttribute("href"), location.origin);
          return ["i.redd.it", "v.redd.it", "i.imgur.com", "preview.redd.it"].includes(url.hostname) ||
            /\.(?:jpe?g|png|gif|webp|avif|mp4|webm|mov|m3u8|mpd)$/i.test(url.pathname);
        } catch { return true; }
      });
    }

    function confirmedRemoved(card, source) {
      if (source.gallerySize || source.sources.size || hasMediaElements(card)) return false;
      if (imageOriginal(source.attributes["content-href"]) || usableVideoUrl(source.attributes["content-href"])) {
        return false;
      }
      const author = source.attributes.author || "";
      const text = card.textContent || "";
      if (author === "[deleted]" && /post has been removed|was deleted by the person|deleted by user/i.test(text)) {
        return true;
      }
      return Boolean(card.querySelector('[slot="post-removed-banner"], shreddit-post-removal-banner')) ||
        /sorry,\s*this post has been removed|sorry,\s*this post was deleted/i.test(text);
    }

    function hasMediaEvidence(entry) {
      return Boolean(entry.gallerySize || entry.sources.size);
    }

    function complete(entry) {
      if (entry.attributes["data-no-media"] === "true" && !hasMediaEvidence(entry)) return true;
      if (entry.attributes["post-type"] === "crosspost" && entry.attributes["data-resolved-post-type"] === "link" &&
          entry.attributes["content-href"] && !hasMediaEvidence(entry)) {
        return true;
      }
      if (entry.gallerySize) {
        const positions = new Set([...entry.sources.values()].map(item => item.index));
        return Array.from({length: entry.gallerySize}, (_, index) => index + 1).every(index => positions.has(index));
      }
      return entry.sources.size > 0 || Boolean(
        imageOriginal(entry.attributes["content-href"]) ||
        usableVideoUrl(entry.attributes["content-href"])
      );
    }

    function postId(value) {
      return /\/(?:comments|gallery)\/([a-z0-9]+)(?:\/|$)/i.exec(value || "")?.[1]?.toLowerCase();
    }

    function inertHTML(html) {
      const template = document.createElement("template");
      template.innerHTML = html;
      return template.content;
    }

    function countIncomplete(entries) {
      let count = 0;
      for (const entry of entries) {
        if (RECOVERABLE_KINDS.has(entry.attributes["post-type"]) && !complete(entry)) {
          count += 1;
        }
      }
      return count;
    }

    function checkTargetOverlap(entries, target) {
      if (!target) return {hasTarget: false, reached: false, matchedId: null, viaAnchor: false};
      const positions = new Map(entries.map((entry, idx) => [entry.id, idx]));
      const anchors = target.anchorIds;
      // Match reddit_saved_capture.py: a 1-post baseline confirms on that post;
      // multi-post baselines require at least two remembered anchors in recorded order
      // so a single unsaved-and-re-saved post near the top cannot falsely confirm overlap.
      if (anchors.length < 2) {
        if (positions.has(target.postId)) {
          return {hasTarget: true, reached: true, matchedId: target.postId, viaAnchor: false};
        }
        return {hasTarget: true, reached: false, matchedId: null, viaAnchor: false};
      }
      const matched = [];
      for (const [anchorIdx, anchorId] of anchors.entries()) {
        if (positions.has(anchorId)) matched.push([anchorIdx, positions.get(anchorId), anchorId]);
      }
      let bestPair = null;
      for (let i = 0; i < matched.length; i += 1) {
        const [ai1, pos1, id1] = matched[i];
        for (let j = i + 1; j < matched.length; j += 1) {
          const [ai2, pos2] = matched[j];
          if (ai1 < ai2 && pos1 < pos2) {
            if (!bestPair || pos2 < bestPair.pos2) {
              bestPair = {id1, pos2};
            }
          }
        }
      }
      if (!bestPair) {
        return {hasTarget: true, reached: false, matchedId: null, viaAnchor: false};
      }
      return {
        hasTarget: true,
        reached: true,
        matchedId: bestPair.id1,
        viaAnchor: bestPair.id1 !== target.postId,
      };
    }

    function renderTargetRow(entries) {
      if (!rememberedTarget) {
        targetRow.style.display = "none";
        return {hasTarget: false, reached: false, matchedId: null, viaAnchor: false};
      }
      const overlap = checkTargetOverlap(entries, rememberedTarget);
      const titleSuffix = rememberedTarget.title ? ` (“${shortLabel(rememberedTarget.title)}”)` : "";
      if (overlap.reached) {
        targetText.textContent = overlap.viaAnchor
          ? `✓ Reached last capture via anchor ${overlap.matchedId}`
          : `✓ Reached last capture target ${rememberedTarget.postId}${titleSuffix}`;
      } else {
        targetText.textContent = `Last capture top: ${rememberedTarget.postId}${titleSuffix} — scroll further to overlap`;
      }
      targetRow.style.display = "flex";
      clearTargetBtn.disabled = busy;
      return overlap;
    }

    async function enrich(entries, signal) {
      const needed = entries.filter(entry => RECOVERABLE_KINDS.has(entry.attributes["post-type"]) && !complete(entry));
      let blocked = false;
      function updateEnrichProgress(label) {
        const noMediaSoFar = needed.filter(item => item.attributes["data-no-media"] === "true").length;
        const incompleteSoFar = needed.filter(item => !complete(item)).length;
        const recoveredSoFar = needed.length - incompleteSoFar - noMediaSoFar;
        status.textContent =
          `${label} (${recoveredSoFar} recovered, ${noMediaSoFar} empty, ${incompleteSoFar} incomplete)…`;
      }
      if (needed.length > 0) setEnrichButtonsVisible(true);
      for (const [index, entry] of needed.entries()) {
        if (signal.aborted) break;
        updateEnrichProgress(`Recovering ${index + 1}/${needed.length}`);
        const a = entry.attributes;
        const reference = a["post-type"] === "crosspost" ? a["content-href"] : a.permalink;
        const id = postId(reference);
        if (!id) continue;
        try {
          const response = await fetchTextWithAbort(`/comments/${id}/`, signal, 25000);
          if (signal.aborted) break;
          if ([403, 429].includes(response.status)) {
            blocked = true;
            break;
          }
          if (!response.ok) continue;
          const page = response.text;
          const card = [...inertHTML(page).querySelectorAll("shreddit-post")].find(
            candidate => candidate.getAttribute("post-id")?.toLowerCase() === `t3_${id}` ||
              postId(candidate.getAttribute("permalink")) === id);
          if (!card) {
            if (/blocked by network security|access denied|you['’]ve been blocked/i.test(page)) {
              blocked = true;
              break;
            }
            continue;
          }
          const source = {
            attributes: Object.fromEntries([...card.attributes].map(attr => [attr.name, attr.value])),
            gallerySize: 0,
            sources: new Map(),
          };
          captureMedia(card, source);
          if (!hasMediaEvidence(entry) && (confirmedTextOnly(card, source) || confirmedRemoved(card, source))) {
            a["data-no-media"] = "true";
            continue;
          }
          const targetType = source.attributes["post-type"];
          const targetHref = source.attributes["content-href"];
          const direct = imageOriginal(targetHref);
          const video = usableVideoUrl(targetHref);
          if (["image", "gif", "video"].includes(targetType) && (direct || video)) {
            a["content-href"] = direct || video;
            a["data-resolved-post-type"] = targetType;
          } else if (a["post-type"] === "crosspost" && targetType === "link" && targetHref && !hasMediaEvidence(entry)) {
            a["content-href"] = direct || targetHref;
            a["data-resolved-post-type"] = "link";
          }
          if (complete(source)) {
            if (!entry.gallerySize || (source.gallerySize >= entry.gallerySize && source.sources.size)) {
              entry.gallerySize = source.gallerySize;
              entry.sources = source.sources;
              if (targetType) a["data-resolved-post-type"] = targetType;
            }
          }
        } catch (error) {
          if (signal.aborted) break;
          console.warn("Saved media recovery:", id, error.message);
        } finally {
          if (!signal.aborted && !blocked && index < needed.length - 1) {
            updateEnrichProgress(`Pausing before ${index + 2}/${needed.length}`);
            await sleepAbortable(3000 + Math.random() * 3000, signal);
          }
        }
      }
      const remaining = needed.filter(entry => !complete(entry)).length;
      const noMedia = needed.filter(entry => entry.attributes["data-no-media"] === "true").length;
      return {recovered: needed.length - remaining - noMedia, noMedia, remaining, blocked, action: enrichAction};
    }

    function parseFeedIndex(value) {
      return /^\d+$/.test(value ?? "") && Number.isSafeInteger(Number(value)) ? Number(value) : null;
    }

    function isPromotedPost(card) {
      return card.hasAttribute("is-promoted") && card.getAttribute("is-promoted") !== "false";
    }

    function claim(index, id) {
      if (index === null || !id) return;
      const bounds = unplacedComments.get(id);
      if ((bounds && (index < bounds.start || index >= bounds.end)) ||
          (owners.has(index) && owners.get(index) !== id) ||
          (positions.has(id) && positions.get(id) !== index)) {
        orderChanged = true;
        return;
      }
      owners.set(index, id);
      positions.set(id, index);
      unplacedComments.delete(id);
      unidentifiedSlots.delete(index);
    }

    function cardIndex(card) {
      let index = null;
      for (let node = card; node && node !== feed; node = node.parentElement) {
        const next = parseFeedIndex(node.getAttribute("feedindex"));
        if (next === null) continue;
        if (index !== null && index !== next) orderChanged = true;
        index = next;
      }
      return index;
    }

    function matchesRow(card, id) {
      for (let node = card; node && node !== feed; node = node.parentElement) {
        const rowId = node.getAttribute("data-feed-element-id");
        const post = node.getAttribute("data-post-id");
        if ((rowId && rowId !== id) || (post && id.startsWith("t3_") && post !== id)) return false;
      }
      return true;
    }

    // A mismatch can be temporary while Reddit replaces a card. Never cache
    // or claim either identity until the card and its wrappers agree.
    function postIdentity(card) {
      const link = postId(card.getAttribute("permalink"));
      const attr = card.getAttribute("post-id");
      const id = link || /^t3_([a-z0-9]+)$/i.exec(attr || "")?.[1]?.toLowerCase();
      if (!id) {
        if (knownPosts.has(card) || card.closest("[data-post-id], [data-feed-element-id]")) return null;
        return undefined;
      }
      const full = `t3_${id}`;
      if ((attr && attr.toLowerCase() !== full) || !matchesRow(card, full)) return null;
      return id;
    }

    function savedCommentId(card, index) {
      const article = card.parentElement;
      const id = card.getAttribute("comment-id");
      const outer = article?.getAttribute("data-feed-element-id");
      if (id && !matchesRow(card, id)) return null;
      if (!article?.matches("article") || article.parentElement?.closest("article")) return null;
      if (id && id === outer && COMMENT_ID.test(id)) {
        knownComments.set(card, {article, id});
        return id;
      }
      // A blank card can only stand in for its previous verified position.
      const prior = knownComments.get(card);
      if (prior?.article === article && positions.has(prior.id) &&
          (index === null || positions.get(prior.id) === index) &&
          (!id || id === prior.id) && matchesRow(card, prior.id)) {
        return prior.id;
      }
      return null;
    }

    function rowIdentity(root) {
      return root.getAttribute("data-feed-element-id") || root.getAttribute("data-post-id");
    }

    function rowElement(root) {
      // One indexed or identified wrapper should describe one row. Stop on
      // independent branches instead of silently choosing the first card.
      let row = root;
      while (!row.matches(CARD_SELECTOR) && !row.matches("article")) {
        const children = [...row.querySelectorAll(FEED_ROW_SELECTOR)]
          .filter(node => node.parentElement.closest(FEED_ROW_SELECTOR) === row);
        if (children.length > 1) unexpectedLayout = true;
        if (children.length !== 1) break;
        row = children[0];
      }
      return row;
    }

    function rowCard(row) {
      if (row.matches(CARD_SELECTOR)) return row;
      if (!row.matches("article")) return null;
      // Ignore nested replies, but count a separate post article even
      // before Reddit inserts its card.
      const selector = `article, ${CARD_SELECTOR}`;
      const branches = [...row.querySelectorAll(selector)].filter(node =>
        node.parentElement.closest(selector) === row &&
        (!node.matches("article") || rowIdentity(node)?.startsWith("t3_")));
      if (branches.length > 1) unexpectedLayout = true;
      return branches.length === 1 && branches[0].matches(CARD_SELECTOR) ? branches[0] : null;
    }

    function feedRow(root, row) {
      const card = rowCard(row);
      const index = cardIndex(card || row);
      function unfinished() {
        // Preserve the original clues across unloading and in-place reuse.
        const prior = unfinishedRows.get(root);
        // The slot and its identity can live on different wrappers.
        let identity;
        for (let node = card?.parentElement ?? row; node && node !== feed; node = node.parentElement) {
          identity = rowIdentity(node);
          if (identity) break;
        }
        const comment = card?.getAttribute("comment-id");
        const cardId = card && (rowIdentity(card) || card.getAttribute("post-id") ||
          (COMMENT_ID.test(comment) ? comment : null));
        const identities = [identity, cardId].filter(Boolean);
        const link = card?.matches("shreddit-post") && postId(card.getAttribute("permalink"));
        if (link) identities.push(`t3_${link}`);
        unfinishedRows.set(root, {
          index: prior?.index ?? index,
          identities: prior?.identities.length ? prior.identities : identities,
        });
        waitingForRows = true;
        return {index, id: null};
      }
      if (!card) return unfinished();
      if (card.matches("shreddit-post")) {
        const id = postIdentity(card);
        if (id === null) return unfinished();
        if (!isPromotedPost(card)) {
          if (!id && owners.has(index)) return unfinished();
          return {index, id: id ? `t3_${id}` : null};
        }
      }
      if (card.matches("shreddit-profile-comment")) {
        const id = savedCommentId(card, index);
        if (!id) return unfinished();
        return {index, id};
      }
      // Ads and other non-post cards must agree with the enclosing row.
      if (index === null) return unfinished();
      let identity;
      for (let node = card; node && node !== feed; node = node.parentElement) {
        for (const name of ["data-feed-element-id", "data-post-id", "post-id", "comment-id"]) {
          const value = node.getAttribute(name);
          if (!value) continue;
          if (identity && identity !== value) return unfinished();
          identity = value;
        }
      }
      if (card.matches("shreddit-comment")) {
        return COMMENT_ID.test(identity) ? {index, id: identity} : unfinished();
      }
      return {index, id: `nonpost:${index}`, identity};
    }

    // Test whether each bounded comment could still occupy a distinct free
    // slot. Earliest deadlines get first choice. Never export these choices.
    function commentsFit() {
      const ranges = [...unplacedComments.values()].filter(range => Number.isFinite(range.end));
      ranges.sort((a, b) => a.end - b.end);
      // Compress each search path so overlapping ranges jump past occupied slots.
      const next = new Map();
      for (const {start, end} of ranges) {
        let slot = start;
        while (slot < end && (next.has(slot) || owners.has(slot))) {
          slot = next.get(slot) ?? slot + 1;
        }
        if (slot >= end) return false;
        let cursor = start;
        while (cursor <= slot) {
          const following = next.get(cursor) ?? cursor + 1;
          next.set(cursor, slot + 1);
          cursor = following;
        }
      }
      return true;
    }

    function observeOrder() {
      waitingForRows = false;
      let start = 0;
      let ids = [];
      const verifiedRows = new Map();
      const verifiedSlots = new Set();
      function finish(end) {
        // Verified neighbors delimit this view. Only a complete comment
        // run can fill the interval. Partial runs can only restrict it.
        if (end < start) orderChanged = true;
        let next = start;
        for (const id of ids) {
          if (!id) continue;
          const prior = unplacedComments.get(id);
          const range = {
            start: Math.max(start, prior?.start ?? 0),
            end: Math.min(end, prior?.end ?? Infinity),
          };
          if (id.startsWith("t1_")) unplacedComments.set(id, range);
          next = Math.max(next, range.start);
          while (owners.has(next)) next++;
          if (next >= range.end) orderChanged = true;
          next++;
        }
        if (ids.length === end - start && ids.every(id => id?.startsWith("t1_"))) {
          ids.forEach((id, offset) => claim(start + offset, id));
        }
        ids = [];
      }
      for (const root of feed.querySelectorAll(FEED_ROW_SELECTOR)) {
        if (root.parentElement?.closest(FEED_ROW_SELECTOR)) continue;
        const row = rowElement(root);
        const {index, id, identity} = feedRow(root, row);
        if (id) {
          const key = identity || id;
          if (verifiedRows.has(key)) orderChanged = true;
          verifiedRows.set(key, id);
          // A row without an identity or slot can only resolve in place.
          for (const node of [root, row]) {
            const pending = unfinishedRows.get(node);
            if (pending && pending.index === null && !pending.identities.length) unfinishedRows.delete(node);
          }
        }
        const boundary = index ?? positions.get(id);
        if (boundary === undefined) {
          ids.push(id);
          continue;
        }
        finish(boundary);
        claim(boundary, id);
        start = boundary + 1;
      }
      finish(Infinity);
      // Apply the same identity and position checks to reused and new nodes.
      for (const id of verifiedRows.values()) {
        if (positions.has(id)) verifiedSlots.add(positions.get(id));
      }
      for (const [root, {index, identities}] of unfinishedRows) {
        const matches = key => verifiedRows.has(key) &&
          (index === null || positions.get(verifiedRows.get(key)) === index);
        if (identities.length ? identities.some(matches) : verifiedSlots.has(index)) unfinishedRows.delete(root);
      }
      if (!commentsFit()) orderChanged = true;
    }

    function collect(card) {
      if (!feed.contains(card) || !card.matches("shreddit-post")) return;
      if (card.parentElement?.closest("shreddit-post")) return;
      if (isPromotedPost(card)) {
        unidentifiedNoIndex.delete(card);
        return;
      }
      const id = postIdentity(card);
      if (id === null) return;
      const idx = cardIndex(card);
      if (!id) {
        if (idx !== null) {
          unidentifiedNoIndex.delete(card);
          if (!owners.get(idx)?.startsWith("t3_")) unidentifiedSlots.add(idx);
        } else {
          unidentifiedNoIndex.add(card);
        }
        return;
      }
      knownPosts.add(card);
      unidentifiedNoIndex.delete(card);
      claim(idx, `t3_${id}`);
      const entry = cards.get(id) ?? {
        id,
        attributes: {"post-id": `t3_${id}`},
        gallerySize: 0,
        sources: new Map(),
      };
      for (const name of POST_ATTRIBUTES) {
        if (!card.hasAttribute(name)) continue;
        // Keep enriched crosspost/media targets instead of reverting to the unrecovered DOM attribute.
        if (name === "content-href" && entry.attributes["data-resolved-post-type"]) continue;
        const value = card.getAttribute(name);
        // Guard against dehydrated virtualized skeletons overwriting captured metadata with empty strings.
        if (value || !(name in entry.attributes)) {
          entry.attributes[name] = value;
        }
      }
      if (idx !== null) entry.attributes.feedindex = String(idx);
      captureMedia(card, entry);
      cards.set(id, entry);
    }

    function collectFrom(node) {
      if (node.nodeType !== Node.ELEMENT_NODE) return;
      if (node.matches("shreddit-post")) collect(node);
      node.querySelectorAll("shreddit-post").forEach(collect);
    }

    function position(entry) {
      const idx = parseFeedIndex(entry.attributes.feedindex);
      return idx === null ? Infinity : idx;
    }

    function orderedEntries() {
      return Array.from(cards.values()).sort((left, right) => position(left) - position(right));
    }

    function snapshotEntries(entries) {
      return entries.map(entry => ({
        id: entry.id,
        attributes: {...entry.attributes},
        gallerySize: entry.gallerySize,
        sources: new Map([...entry.sources.entries()].map(([key, item]) => [key, {...item}])),
      }));
    }

    function analyzeCoverage(entries, snapshot = null) {
      const postIndices = new Set();
      let duplicateIndexCount = 0;
      let missingIndexCount = 0;
      for (const entry of entries) {
        const idx = parseFeedIndex(entry.attributes.feedindex);
        if (idx === null) missingIndexCount += 1;
        else if (postIndices.has(idx)) duplicateIndexCount += 1;
        else postIndices.add(idx);
      }
      const snapshotSkips = snapshot && new Set(snapshot.effectiveSkipped);
      const effectiveSkipped = [];
      for (const [index, owner] of owners) {
        if (!owner.startsWith("t3_") && !postIndices.has(index) && !unidentifiedSlots.has(index) &&
            (!snapshotSkips || snapshotSkips.has(index))) effectiveSkipped.push(index);
      }
      effectiveSkipped.sort((a, b) => a - b);

      // Both lists are sorted. Count holes without allocating an entry for
      // every missing position, even if Reddit changes its numbering.
      const firstIndex = entries.length ? parseFeedIndex(entries[0].attributes.feedindex) : null;
      let skip = 0, start = 0, missingTop = 0, totalMissing = 0, gapCount = 0;
      let firstGap;
      for (let i = 0; i < entries.length; i++) {
        const end = parseFeedIndex(entries[i].attributes.feedindex);
        const before = skip;
        while (end !== null && skip < effectiveSkipped.length && effectiveSkipped[skip] < end) skip++;
        const missing = end === null ? 0 : Math.max(0, end - start - (skip - before));
        if (!i) missingTop = missing;
        else if (missing || end === null) {
          gapCount++;
          totalMissing += missing;
          firstGap ??= entries[i - 1];
        }
        if (end !== null) start = end + 1;
      }
      const startsAtTop = firstIndex !== null && missingTop === 0;

      const unidentifiedCount = Math.max(
        snapshot?.unidentifiedCount ?? 0, unidentifiedSlots.size + unidentifiedNoIndex.size
      );
      const warnings = [];
      let blocker = document.querySelector("shreddit-feed") !== feed ?
        "Saved feed replaced. Reload Saved and capture again from the top." :
        orderChanged ? "Saved order changed. Reload Saved and capture again from the top." :
        unexpectedLayout ? "Unexpected Saved layout. Multiple rows share one feed position. Reload Saved and capture again." :
        waitingForRows || unfinishedRows.size ?
          "Waiting for Saved cards to load. Scroll back over unfinished rows or reload Saved and capture again." : "";
      if (entries.length > 0 && !startsAtTop) {
        if (firstIndex === null) {
          warnings.push("top post is missing feedindex (cannot verify start of Saved)");
        } else {
          warnings.push(
            `missing top of Saved: first captured slot is #${firstIndex} ` +
            `(${missingTop} unaccounted slot(s) above it — scroll to the very top)`
          );
        }
      }
      if (gapCount) {
        const title = shortLabel(firstGap.attributes["post-title"]);
        warnings.push(
          `${gapCount} internal feed gap(s)` +
          (totalMissing ? ` (${totalMissing} missing slot(s))` : "") +
          (title ? ` — scroll back to “${title}” and check the cards below it` : " — scroll back over the gap before saving")
        );
      }
      // A non-post boundary can hide a hole beyond the last captured post.
      // Never report clean coverage while bounded comments remain unplaced.
      if (!blocker && !gapCount && startsAtTop &&
          [...unplacedComments.values()].some(range => Number.isFinite(range.end))) {
        blocker = "Unverified saved comment positions. Scroll back over the comments or reload Saved and capture again.";
      }
      if (duplicateIndexCount) {
        warnings.push(`${duplicateIndexCount} duplicate feedindex value(s)`);
      }
      if (missingIndexCount) {
        warnings.push(`${missingIndexCount} post(s) missing feedindex`);
      }
      if (unidentifiedCount) {
        warnings.push(`${unidentifiedCount} unidentified post card(s)`);
      }

      return {
        blocker,
        startsAtTop,
        missingSlotCount: missingTop + totalMissing,
        effectiveSkipped,
        duplicateIndexCount,
        unidentifiedCount,
        warnings,
      };
    }

    let busy = false;
    function updateStatus() {
      if (busy) return;
      save.disabled = cards.size === 0;
      const entries = orderedEntries();
      const coverage = analyzeCoverage(entries);
      const incomplete = countIncomplete(entries);
      const overlap = renderTargetRow(entries);
      if (coverage.blocker) {
        control.style.cssText = ALERT_STYLE;
        status.textContent = `${entries.length} posts captured. ${coverage.blocker}`;
      } else if (coverage.warnings.length) {
        control.style.cssText = ALERT_STYLE;
        const incNote = incomplete ? `, ${incomplete} incomplete` : "";
        status.textContent = `WARNING (${entries.length} posts${incNote}): ${coverage.warnings.join("; ")}.`;
      } else {
        control.style.cssText = overlap.reached ? REACHED_STYLE : NORMAL_STYLE;
        if (!entries.length) {
          status.textContent = "0 posts captured";
        } else {
          status.textContent = `${entries.length} posts captured (contiguous from top #0 · ${incomplete} need source recovery)`;
        }
      }
    }

    function collectVisibleCards() {
      collectFrom(feed);
      observeOrder();
      updateStatus();
    }

    const positionAttributes = ["feedindex", "comment-id", "data-feed-element-id", "data-post-id", "post-id", "permalink", "is-promoted"];
    const observer = new MutationObserver((mutations) => {
      const changed = new Set();
      let positionsChanged = false;
      for (const mutation of mutations) {
        const card = mutation.target.closest?.("shreddit-post");
        if (card) changed.add(card);
        if (positionAttributes.includes(mutation.attributeName) || (mutation.type === "childList" && !card)) {
          positionsChanged = true;
        }
        if (positionAttributes.includes(mutation.attributeName) && !card) collectFrom(mutation.target);
        if (mutation.type === "childList") mutation.addedNodes.forEach(collectFrom);
      }
      changed.forEach(collect);
      if (positionsChanged) observeOrder();
      updateStatus();
    });
    observer.observe(feed, {
      childList: true, subtree: true, attributes: true,
      attributeFilter: [...positionAttributes, "src", "pages", "content-href", "post-type"],
    });
    collectVisibleCards();

    function normalizeSubreddit(entry) {
      const raw = (entry.attributes["subreddit-prefixed-name"] || "").trim();
      if (raw) {
        if (/^r\//i.test(raw)) return raw.slice(2);
        if (/^u\//i.test(raw)) return `u_${raw.slice(2)}`;
        if (/^user\//i.test(raw)) return `u_${raw.slice(5)}`;
        return raw;
      }
      const permalink = entry.attributes.permalink || "";
      const match = /^\/(r|u|user)\/([A-Za-z0-9_]+)\/(?:comments|gallery)\//i.exec(permalink);
      if (!match) return "";
      return match[1].toLowerCase() === "r" ? match[2] : `u_${match[2]}`;
    }

    function normalizeAuthor(raw) {
      const cleaned = (raw || "").trim().replace(/^u\//i, "");
      if (cleaned === "[deleted]" || /^[A-Za-z0-9_-]{1,32}$/.test(cleaned)) return cleaned;
      return "";
    }

    function normalizeTimestamp(raw) {
      if (!raw || !/(?:Z|[+-]\d\d:?\d\d)$/i.test(raw.trim())) return "";
      const parsed = new Date(raw);
      return Number.isNaN(parsed.getTime()) ? "" : parsed.toISOString();
    }

    function buildPayload(entries, coverage, capturedAt) {
      return {
        schema_version: 1,
        captured_at: capturedAt,
        source: "reddit-saved",
        starts_at_top: coverage.startsAtTop,
        skipped_indices: coverage.effectiveSkipped,
        unidentified_count: coverage.unidentifiedCount,
        posts: entries.map(entry => {
          const a = entry.attributes;
          const sources = [...entry.sources.values()]
            .map(item => ({kind: item.type, index: item.index || 0, url: item.url}))
            .sort((left, right) => left.index - right.index || left.kind.localeCompare(right.kind));
          return {
            post_id: entry.id,
            subreddit: normalizeSubreddit(entry),
            title: (a["post-title"] || "").replace(/\s+/g, " ").trim(),
            feed_index: parseFeedIndex(a.feedindex),
            kind: a["post-type"] || "",
            content_url: a["content-href"] || "",
            gallery_size: entry.gallerySize || 0,
            author: normalizeAuthor(a.author),
            posted_at: normalizeTimestamp(a["created-timestamp"]),
            sources,
            no_media: a["data-no-media"] === "true",
            resolved_kind: a["data-resolved-post-type"] || "",
          };
        }),
      };
    }

    function mergeRecoveredIntoLive(entries) {
      for (const entry of entries) {
        const live = cards.get(entry.id);
        if (!live || complete(live) || !complete(entry)) continue;
        const a = entry.attributes;
        if (a["data-no-media"] === "true" && !live.gallerySize && !live.sources.size) {
          live.attributes["data-no-media"] = "true";
        }
        if (a["data-resolved-post-type"]) {
          live.attributes["data-resolved-post-type"] = a["data-resolved-post-type"];
        }
        if (a["content-href"] && a["content-href"] !== live.attributes["content-href"]) {
          live.attributes["content-href"] = a["content-href"];
        }
        if (entry.gallerySize) live.gallerySize = entry.gallerySize;
        if (entry.sources.size) {
          live.sources = new Map([...entry.sources.entries()].map(([key, item]) => [key, {...item}]));
        }
      }
    }

    function exportEntries(entries, coverage, capturedAt) {
      const payload = buildPayload(entries, coverage, capturedAt);
      const blob = new Blob([JSON.stringify(payload, null, 2) + "\n"], {type: "application/json;charset=utf-8"});
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = `reddit-saved-${capturedAt.replace(/[:.]/g, "-")}.json`;
      link.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    }

    function rememberTopTarget(entries, coverage, capturedAt) {
      if (!entries.length || !coverage.startsAtTop || coverage.warnings.length > 0) {
        return;
      }
      const top = entries[0];
      const nextTarget = {
        postId: top.id,
        anchorIds: entries.slice(0, TARGET_ANCHOR_WINDOW).map(entry => entry.id),
        title: (top.attributes["post-title"] || "").replace(/\s+/g, " ").trim().slice(0, 80),
        savedAt: capturedAt,
      };
      if (writeSavedTarget(nextTarget)) {
        rememberedTarget = nextTarget;
      }
    }

    save.addEventListener("click", async () => {
      if (busy) return;
      collectVisibleCards();
      const capturedAt = new Date().toISOString();
      const entries = snapshotEntries(orderedEntries());
      if (!entries.length) return;
      const initialCoverage = analyzeCoverage(entries);
      if (initialCoverage.blocker) {
        window.alert(initialCoverage.blocker);
        return;
      }
      if (initialCoverage.duplicateIndexCount) {
        window.alert(
          `Cannot save capture: ${initialCoverage.duplicateIndexCount} duplicate feedindex value(s) detected. ` +
          "Scroll briefly or reload the Saved page so Reddit assigns unique feed positions before saving."
        );
        return;
      }
      const overlap = checkTargetOverlap(entries, rememberedTarget);
      const confirmItems = [...initialCoverage.warnings];
      if (overlap.hasTarget && !overlap.reached) {
        confirmItems.push(
          `have not reached remembered last capture target (${rememberedTarget.postId}) — ` +
          "saving now may open a coverage gap unless older posts were unsaved"
        );
      }
      if (confirmItems.length) {
        const proceed = window.confirm(
          "Capture integrity warning:\n\n" +
          confirmItems.map(item => `- ${item}`).join("\n") +
          "\n\nSave anyway?"
        );
        if (!proceed) return;
      }
      busy = true;
      enrichAction = null;
      enrichController = new AbortController();
      save.disabled = true;
      save.textContent = "Recovering…";
      clearTargetBtn.disabled = true;
      let refreshStatus = false;
      try {
        const result = await enrich(entries, enrichController.signal);
        mergeRecoveredIntoLive(entries);
        if (result.action === "cancel") {
          const liveEntries = orderedEntries();
          const liveCoverage = analyzeCoverage(liveEntries);
          const liveOverlap = renderTargetRow(liveEntries);
          control.style.cssText = liveCoverage.warnings.length
            ? ALERT_STYLE
            : (liveOverlap.reached ? REACHED_STYLE : NORMAL_STYLE);
          status.textContent =
            `Recovery cancelled (${result.recovered} recovered, ${result.noMedia} confirmed empty kept in memory; ` +
            `${result.remaining} still incomplete).`;
          return;
        }
        collectVisibleCards();
        const coverage = analyzeCoverage(entries, initialCoverage);
        if (coverage.blocker) {
          refreshStatus = true;
          window.alert(coverage.blocker);
          return;
        }
        // Revalidation can only remove skips from the original snapshot.
        const worsened = coverage.unidentifiedCount > initialCoverage.unidentifiedCount ||
          coverage.missingSlotCount > initialCoverage.missingSlotCount;
        if (worsened) {
          const proceed = window.confirm(
            "Capture coverage changed during recovery.\n\n" +
            coverage.warnings.map(item => `- ${item}`).join("\n") +
            "\n\nSave anyway?"
          );
          if (!proceed) {
            refreshStatus = true;
            return;
          }
        }
        exportEntries(entries, coverage, capturedAt);
        rememberTopTarget(entries, coverage, capturedAt);
        const liveOverlap = renderTargetRow(orderedEntries());
        const earlyNote = result.action === "save-now" ? "Saved early: " : "";
        const summary = `${earlyNote}${entries.length} posts saved. ${result.recovered} sources recovered, ` +
          `${result.noMedia} confirmed empty, ${result.remaining} still unresolved.` +
          `${result.blocked ? " Reddit stopped recovery." : ""}`;
        if (coverage.warnings.length) {
          control.style.cssText = ALERT_STYLE;
          status.textContent = `WARNING: Saved with coverage issues — ${summary}`;
        } else {
          control.style.cssText = liveOverlap.reached ? REACHED_STYLE : NORMAL_STYLE;
          status.textContent = summary;
        }
      } finally {
        busy = false;
        enrichController = null;
        enrichAction = null;
        setEnrichButtonsVisible(false);
        save.textContent = "Save captured Reddit posts";
        save.disabled = cards.size === 0;
        clearTargetBtn.disabled = false;
        if (refreshStatus || orderChanged || waitingForRows) updateStatus();
      }
    });
  }

  const existingFeed = document.querySelector("shreddit-feed");
  if (existingFeed && document.body) {
    mount(existingFeed);
  } else {
    const bootObserver = new MutationObserver(() => {
      const feed = document.querySelector("shreddit-feed");
      if (feed && document.body) {
        bootObserver.disconnect();
        mount(feed);
      }
    });
    bootObserver.observe(document.documentElement, {childList: true, subtree: true});
  }
})();
