// ==UserScript==
// @name         Reddit Saved Media Capture
// @namespace    local.reddit-saved-media
// @version      1.1.1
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

  const NON_POST_SELECTOR = [
    "shreddit-ad-post",
    "shreddit-dynamic-ad-link",
    "shreddit-feed-ad",
    "shreddit-profile-comment",
    "shreddit-comment",
  ].join(", ");
  const FEED_ROW_SELECTOR = `[feedindex], shreddit-post, ${NON_POST_SELECTOR}`;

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
    const skippedIndices = new Set();
    const commentBounds = new Map();
    const commentRuns = new Map();
    let previousBarriers = new WeakMap();
    const disputedSlots = new Set();
    const unidentifiedSlots = new Set();
    const unidentifiedNoIndex = new Set();
    const knownCardIds = new WeakMap();
    const knownPostIndices = new Set();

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
      return /^\d+$/.test(value ?? "") ? Number(value) : null;
    }

    function isPromotedPost(card) {
      return card.hasAttribute("is-promoted") && card.getAttribute("is-promoted") !== "false";
    }

    function savedCommentId(row) {
      if (!row?.matches("shreddit-profile-comment")) return null;
      const id = row.getAttribute("comment-id");
      const article = row.parentElement;
      if (!article?.matches("article") || article.parentElement?.closest("article")) return null;
      return /^t1_[a-z0-9]+$/.test(id) && article.getAttribute("data-feed-element-id") === id ? id : null;
    }

    function constrainComment(id, min, max) {
      // Removal during virtualization can widen the observed bounds. Keep the
      // intersection, with null marking irreconcilable observations.
      const prior = commentBounds.get(id);
      if (prior === null) return;
      if (prior) {
        min = Math.max(min, prior.min);
        max = Math.min(max, prior.max);
      }
      commentBounds.set(id, min <= max ? {min, max} : null);
    }

    function recordSkippedSlot(element) {
      if (element.nodeType !== Node.ELEMENT_NODE) return;
      const idx = parseFeedIndex(element.getAttribute("feedindex"));
      if (idx === null) return;
      if (element.matches("shreddit-post")) {
        if (isPromotedPost(element)) {
          skippedIndices.add(idx);
          unidentifiedSlots.delete(idx);
        }
        return;
      }
      const hasRegularPost = [...element.querySelectorAll("shreddit-post")].some(post => !isPromotedPost(post));
      if (hasRegularPost) return;
      const isNonPost = element.matches(NON_POST_SELECTOR) ||
        Boolean(element.querySelector(NON_POST_SELECTOR)) ||
        [...element.querySelectorAll("shreddit-post")].some(isPromotedPost);
      if (isNonPost) {
        // An explicitly indexed comment cannot also explain a different gap.
        const comment = element.matches("shreddit-profile-comment")
          ? element : element.querySelector("shreddit-profile-comment");
        const id = savedCommentId(comment);
        if (id) constrainComment(id, idx, idx);
        skippedIndices.add(idx);
        unidentifiedSlots.delete(idx);
      }
    }

    function recordBarrier(row, min, max, barriers) {
      // Virtualization can widen an existing row's possible range. Only a new
      // row or a move to a disjoint range contradicts earlier observations.
      const prior = previousBarriers.get(row);
      if (prior && prior.min <= max && prior.max >= min) {
        barriers.set(row, {min: Math.max(min, prior.min), max: Math.min(max, prior.max)});
        return;
      }
      barriers.set(row, {min, max});
      for (const [key, run] of commentRuns) {
        if (run.start <= max && run.start + run.ids.length > min) commentRuns.delete(key);
      }
    }

    function recordCommentInterval(start, end, rows, barriers) {
      if (!rows.length) return;
      // Even an incomplete interval constrains each comment's possible position.
      const seen = new Set();
      let disputed = rows.length > end - start;
      for (const [offset, row] of rows.entries()) {
        const min = start + offset;
        const max = end - rows.length + offset;
        const id = savedCommentId(row);
        if (!id) {
          recordBarrier(row, min, max, barriers);
          continue;
        }
        if (seen.has(id)) {
          disputed = true;
          commentBounds.set(id, null);
        }
        seen.add(id);
        constrainComment(id, min, max);
      }
      if (disputed && end !== Infinity) {
        for (let slot = start; slot < end; slot++) disputedSlots.add(slot);
      }
      // Hydration can split a complete run. Keep each distinct observation so
      // a shorter prefix cannot erase evidence for a virtualized tail.
      if (!disputed && seen.size === rows.length && rows.length === end - start) {
        const ids = [...seen];
        commentRuns.set(JSON.stringify([start, ids]), {start, ids});
      }
    }

    function recordCommentSlots() {
      const barriers = new WeakMap();
      let start = 0;
      let rows = [];
      for (const row of feed.querySelectorAll(FEED_ROW_SELECTOR)) {
        if (row.parentElement?.closest(FEED_ROW_SELECTOR)) continue;
        const article = row.closest("article");
        if (article?.parentElement?.closest("article")) continue;
        const index = parseFeedIndex(row.getAttribute("feedindex"));
        if (index === null) {
          rows.push(row);
          continue;
        }
        recordCommentInterval(start, index, rows, barriers);
        start = index + 1;
        rows = [];
      }
      recordCommentInterval(start, Infinity, rows, barriers);
      previousBarriers = barriers;
    }

    function collect(card) {
      if (!card.matches("shreddit-post")) return;
      if (card.parentElement?.closest("shreddit-post")) return;
      if (isPromotedPost(card)) {
        const promotedIdx = parseFeedIndex(card.getAttribute("feedindex") ?? card.closest("[feedindex]")?.getAttribute("feedindex"));
        if (promotedIdx !== null) {
          skippedIndices.add(promotedIdx);
          unidentifiedSlots.delete(promotedIdx);
        }
        unidentifiedNoIndex.delete(card);
        return;
      }
      const permalinkId = postId(card.getAttribute("permalink"));
      const attrId = /^t3_([a-z0-9]+)$/i.exec(card.getAttribute("post-id") || "")?.[1]?.toLowerCase();
      const idMismatch = Boolean(permalinkId && attrId && permalinkId !== attrId);
      const id = idMismatch ? undefined : (permalinkId || attrId);
      const idx = parseFeedIndex(card.getAttribute("feedindex"));
      if (!id) {
        if (idx !== null) {
          unidentifiedNoIndex.delete(card);
          if (idMismatch || !knownPostIndices.has(idx)) unidentifiedSlots.add(idx);
        } else if (idMismatch || !knownCardIds.has(card)) {
          unidentifiedNoIndex.add(card);
        }
        return;
      }
      knownCardIds.set(card, id);
      unidentifiedNoIndex.delete(card);
      if (idx !== null) {
        knownPostIndices.add(idx);
        unidentifiedSlots.delete(idx);
      }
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
      captureMedia(card, entry);
      cards.set(id, entry);
    }

    function collectFrom(node) {
      if (node.nodeType !== Node.ELEMENT_NODE) return;
      if (node.matches("shreddit-post")) collect(node);
      if (node.hasAttribute("feedindex")) recordSkippedSlot(node);
      if (node.matches(NON_POST_SELECTOR)) {
        const container = node.closest("[feedindex]");
        if (container) recordSkippedSlot(container);
      }
      node.querySelectorAll("shreddit-post").forEach(collect);
      node.querySelectorAll("[feedindex]").forEach(recordSkippedSlot);
      node.querySelectorAll(NON_POST_SELECTOR).forEach(el => {
        const container = el.closest("[feedindex]");
        if (container) recordSkippedSlot(container);
      });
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
      const effectiveSkipped = new Set([...skippedIndices].filter(idx => !postIndices.has(idx) && !knownPostIndices.has(idx)));
      for (const {start, ids} of commentRuns.values()) {
        const valid = ids.every((id, offset) => {
          const slot = start + offset;
          const bounds = commentBounds.get(id);
          return bounds && bounds.min === slot && bounds.max === slot &&
            !disputedSlots.has(slot) && !knownPostIndices.has(slot) && !unidentifiedSlots.has(slot);
        });
        if (valid) ids.forEach((_, offset) => effectiveSkipped.add(start + offset));
      }
      // Recovery can disprove a skip, but rows added after Save are outside the snapshot.
      if (snapshot) {
        const original = new Set(snapshot.effectiveSkipped);
        for (const slot of effectiveSkipped) {
          if (!original.has(slot)) effectiveSkipped.delete(slot);
        }
      }
      const firstIndex = entries.length ? parseFeedIndex(entries[0].attributes.feedindex) : null;
      const missingTopIndices = [];
      if (firstIndex !== null) {
        for (let slot = 0; slot < firstIndex; slot += 1) {
          if (!effectiveSkipped.has(slot)) missingTopIndices.push(slot);
        }
      }
      const startsAtTop = entries.length > 0 && firstIndex !== null && missingTopIndices.length === 0;

      const internalGaps = [];
      for (let i = 0; i < entries.length - 1; i += 1) {
        const prevIdx = parseFeedIndex(entries[i].attributes.feedindex);
        const nextIdx = parseFeedIndex(entries[i + 1].attributes.feedindex);
        if (prevIdx === null || nextIdx === null) {
          internalGaps.push({
            newerId: entries[i].id,
            olderId: entries[i + 1].id,
            missingIndices: [],
          });
          continue;
        }
        const missing = [];
        for (let slot = prevIdx + 1; slot < nextIdx; slot += 1) {
          if (!effectiveSkipped.has(slot)) missing.push(slot);
        }
        if (missing.length) {
          internalGaps.push({
            newerId: entries[i].id,
            olderId: entries[i + 1].id,
            missingIndices: missing,
          });
        }
      }

      const unidentifiedCount = Math.max(
        snapshot?.unidentifiedCount ?? 0, unidentifiedSlots.size + unidentifiedNoIndex.size
      );
      const warnings = [];
      if (entries.length > 0 && !startsAtTop) {
        if (firstIndex === null) {
          warnings.push("top post is missing feedindex (cannot verify start of Saved)");
        } else {
          warnings.push(
            `missing top of Saved: first captured slot is #${firstIndex} ` +
            `(${missingTopIndices.length} unaccounted slot(s) above it — scroll to the very top)`
          );
        }
      }
      const totalMissing = internalGaps.reduce((sum, gap) => sum + gap.missingIndices.length, 0);
      if (internalGaps.length) {
        warnings.push(
          `${internalGaps.length} internal feed gap(s)` +
          (totalMissing ? ` (${totalMissing} missing slot(s))` : "") +
          " — scroll back over the gap before saving"
        );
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
        startsAtTop,
        missingSlotCount: missingTopIndices.length + totalMissing,
        effectiveSkipped: [...effectiveSkipped].sort((a, b) => a - b),
        internalGaps,
        duplicateIndexCount,
        missingIndexCount,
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
      if (coverage.warnings.length) {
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
      recordCommentSlots();
      updateStatus();
    }

    const positionAttributes = ["feedindex", "comment-id", "data-feed-element-id"];
    const observer = new MutationObserver((mutations) => {
      const changed = new Set();
      let positionsChanged = false;
      for (const mutation of mutations) {
        const card = mutation.target.closest?.("shreddit-post");
        if (card) changed.add(card);
        if (positionAttributes.includes(mutation.attributeName) || (mutation.type === "childList" && !card)) {
          positionsChanged = true;
        }
        const slot = mutation.target.closest?.("[feedindex]");
        if (slot) recordSkippedSlot(slot);
        else if (mutation.attributeName === "data-feed-element-id" && mutation.target.matches("article")) {
          // The comment itself may carry the index while its parent finishes hydrating.
          mutation.target.querySelectorAll("[feedindex]").forEach(recordSkippedSlot);
        }
        if (mutation.type === "childList") {
          mutation.addedNodes.forEach(collectFrom);
          mutation.removedNodes.forEach(collectFrom);
        }
      }
      changed.forEach(collect);
      if (positionsChanged) recordCommentSlots();
      updateStatus();
    });
    observer.observe(feed, {
      childList: true, subtree: true, attributes: true,
      attributeFilter: [...positionAttributes, "permalink", "post-id", "src", "pages", "content-href", "post-type"],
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
        const coverage = analyzeCoverage(entries, initialCoverage);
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
            busy = false;
            updateStatus();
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
