// ==UserScript==
// @name         Reddit Saved Media Capture
// @namespace    local.reddit-saved-media
// @version      0.2.0
// @description  Capture Reddit Saved post cards and media sources as you scroll. Works both as a Userscript and as a Chrome DevTools Snippet.
// @match        https://www.reddit.com/user/*/saved*
// @match        https://www.reddit.com/u/*/saved*
// @match        https://reddit.com/user/*/saved*
// @match        https://reddit.com/u/*/saved*
// @run-at       document-idle
// @grant        none
// ==/UserScript==

// Run from a Userscript manager or Chrome DevTools Sources > Snippets on your Reddit Saved tab.
(() => {
  "use strict";

  const isReddit = ["www.reddit.com", "reddit.com"].includes(location.hostname);
  const isSaved = /^\/(?:user|u)\/[^/]+\/saved\/?$/.test(location.pathname);
  if (!isReddit || !isSaved) {
    if (typeof GM_info === "undefined") {
      window.alert("Open your Reddit Saved page and let the post list load first.");
    }
    return;
  }

  const controlId = "local-saved-post-capture";
  if (document.getElementById(controlId)) return;

  function start(feed) {
    if (document.getElementById(controlId)) return;

    const cards = new Map();
    const skippedIndices = new Set();
    const postAttributes = [
      "permalink", "post-title", "subreddit-prefixed-name", "post-type", "content-href", "feedindex",
      "author", "created-timestamp",
    ];
    const control = document.createElement("div");
    control.id = controlId;
    control.style.cssText = [
      "position:fixed", "right:16px", "bottom:16px", "z-index:2147483647",
      "background:#172122", "color:white", "display:flex", "align-items:center",
      "gap:12px", "padding:12px 16px", "border-radius:8px", "font:14px system-ui",
    ].join(";");
    const status = document.createElement("span");
    status.setAttribute("role", "status");
    const save = document.createElement("button");
    save.textContent = "Save captured Reddit posts";
    save.style.cssText = "color:#172122;background:white;padding:6px 10px;border-radius:4px";
    control.append(status, save);
    document.body.append(control);

    function directUrl(value, host) {
      try {
        const url = new URL(value);
        return url.protocol === "https:" && url.hostname === host && !url.username && !url.password
          ? url.href : undefined;
      } catch {
        return undefined;
      }
    }

    function imageOriginal(value) {
      try {
        const url = new URL(value);
        if (url.protocol !== "https:" || url.username || url.password) return;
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
        const url = directUrl(node.getAttribute("src"), "v.redd.it");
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

    function confirmedTextOnly(card, source) {
      if (!["text", "multi_media"].includes(source.attributes["post-type"]) || source.gallerySize || source.sources.size) return false;
      const body = card.querySelector('shreddit-post-text-body, [slot="text-body"]');
      if (!body?.textContent.trim()) return false;
      if (body.querySelector("img, picture, figure, video, audio, source, iframe, embed, object, shreddit-player, gallery-carousel, faceplate-partial, [data-media-id], [data-lazy-src]")) return false;
      if (card.querySelector('gallery-carousel, shreddit-player, shreddit-media-ui, video, audio, iframe, embed, object, img.media-lightbox-img, img[slot="image"], [slot="post-media"]')) return false;
      return ![...body.querySelectorAll("a[href]")].some(link => {
        try {
          const url = new URL(link.getAttribute("href"), location.origin);
          return ["i.redd.it", "v.redd.it", "i.imgur.com", "preview.redd.it"].includes(url.hostname) || /\.(?:jpe?g|png|gif|webp|avif|mp4|webm|mov|m3u8|mpd)$/i.test(url.pathname);
        } catch { return true; }
      });
    }

    function confirmedRemovedWithoutMedia(card, source) {
      const removed = (card.hasAttribute("is-removed") && card.getAttribute("is-removed") !== "false") ||
        Boolean(card.getAttribute("removed-by-category"));
      if (!removed) return false;
      return !source.gallerySize && !source.sources.size &&
        !imageOriginal(source.attributes["content-href"]) &&
        !directUrl(source.attributes["content-href"], "v.redd.it");
    }

    function externalNonMediaLink(value) {
      try {
        const url = new URL(value);
        if (!["http:", "https:"].includes(url.protocol)) return false;
        if (["www.reddit.com", "reddit.com", "old.reddit.com", "new.reddit.com", "redd.it"].includes(url.hostname)) {
          return false;
        }
        return !imageOriginal(url.href) && !directUrl(url.href, "v.redd.it");
      } catch {
        return false;
      }
    }

    function complete(entry) {
      if (entry.attributes["data-no-media"] === "true" && !entry.gallerySize && !entry.sources.size) return true;
      if (entry.gallerySize) {
        const positions = new Set([...entry.sources.values()].map(item => item.index));
        return Array.from({length: entry.gallerySize}, (_, index) => index + 1).every(index => positions.has(index));
      }
      return entry.sources.size > 0 || Boolean(imageOriginal(entry.attributes["content-href"]) ||
        directUrl(entry.attributes["content-href"], "v.redd.it"));
    }

    function postId(value) {
      if (!value) return undefined;
      return /\/(?:comments|gallery)\/([a-z0-9]+)(?:\/|$)/i.exec(value)?.[1] ||
        /^t3_([a-z0-9]+)$/i.exec(value)?.[1];
    }

    function inertHTML(html) {
      const template = document.createElement("template");
      template.innerHTML = html;
      return template.content;
    }

    async function enrich(entries) {
      const enrichable = new Set(["crosspost", "multi_media", "gallery", "video", "gif"]);
      const needed = entries.filter(entry => enrichable.has(entry.attributes["post-type"]) && !complete(entry));
      let blocked = false;
      for (const [index, entry] of needed.entries()) {
        status.textContent = `Recovering post ${index + 1} of ${needed.length}…`;
        const a = entry.attributes;
        const reference = a["post-type"] === "crosspost" ? a["content-href"] : a.permalink;
        const id = postId(reference) || postId(a["post-id"]);
        if (!id) continue;
        try {
          const response = await fetch(`/comments/${id}/`, {credentials: "same-origin", signal: AbortSignal.timeout(25000)});
          if ([403, 429].includes(response.status)) {
            blocked = true;
            break;
          }
          if (!response.ok) continue;
          const page = await response.text();
          const card = [...inertHTML(page).querySelectorAll("shreddit-post")].find(
            candidate => candidate.getAttribute("post-id") === `t3_${id}` || postId(candidate.getAttribute("permalink")) === id);
          if (!card) {
            if (/blocked by network security|access denied|you['’]ve been blocked/i.test(page)) {
              blocked = true;
              break;
            }
            continue;
          }
          const source = {attributes: Object.fromEntries([...card.attributes].map(attr => [attr.name, attr.value])), gallerySize: 0, sources: new Map()};
          captureMedia(card, source);
          if (!entry.gallerySize && !entry.sources.size && confirmedTextOnly(card, source)) {
            a["data-no-media"] = "true";
            continue;
          }
          if (!entry.sources.size && confirmedRemovedWithoutMedia(card, source)) {
            entry.gallerySize = 0;
            a["data-no-media"] = "true";
            continue;
          }
          const targetType = source.attributes["post-type"];
          const targetHref = source.attributes["content-href"];
          const direct = imageOriginal(targetHref);
          const video = directUrl(targetHref, "v.redd.it");
          if (["image", "gif", "video", "link"].includes(targetType) && (direct || video)) {
            a["content-href"] = direct || video;
            a["data-resolved-post-type"] = targetType;
          } else if (a["post-type"] === "crosspost" && targetType === "link" && externalNonMediaLink(targetHref)) {
            a["content-href"] = targetHref;
            a["data-resolved-post-type"] = "link";
            a["data-no-media"] = "true";
          }
          if (complete(source)) {
            entry.gallerySize = source.gallerySize;
            entry.sources = source.sources;
            if (targetType) a["data-resolved-post-type"] = targetType;
          }
        } catch (error) {
          console.warn("Saved media recovery:", id, error.message);
        } finally {
          if (!blocked && index < needed.length - 1) {
            await new Promise(resolve => setTimeout(resolve, 3000 + Math.random() * 3000));
          }
        }
      }
      const remaining = needed.filter(entry => !complete(entry)).length;
      const noMedia = needed.filter(entry => entry.attributes["data-no-media"] === "true").length;
      return {recovered: needed.length - remaining - noMedia, noMedia, remaining, blocked};
    }

    const nonPostSelectors = "shreddit-ad-post, shreddit-comment, shreddit-profile-comment";

    function recordSkipped(element) {
      let target = element;
      if (!target.hasAttribute?.("feedindex")) {
        const wrapper = target.closest?.("[feedindex]");
        if (wrapper && !wrapper.querySelector("shreddit-post")) target = wrapper;
      }
      const index = target?.getAttribute?.("feedindex");
      if (/^\d+$/.test(index ?? "")) skippedIndices.add(Number(index));
    }

    function isNonPostSlot(element) {
      return Boolean(element.matches?.(nonPostSelectors)) &&
        !element.closest("shreddit-post") &&
        !element.querySelector("shreddit-post");
    }

    function collect(card) {
      if (!card.matches("shreddit-post")) return;
      if (card.parentElement?.closest("shreddit-post")) return;
      if (card.hasAttribute("is-promoted") && card.getAttribute("is-promoted") !== "false") {
        recordSkipped(card);
        return;
      }
      const id = postId(card.getAttribute("permalink")) || postId(card.getAttribute("post-id"));
      if (!id) return;
      const entry = cards.get(id) ?? {
        attributes: { "post-id": `t3_${id}` }, gallerySize: 0, sources: new Map(),
      };
      for (const name of postAttributes) {
        const value = card.getAttribute(name);
        if (value !== null && value !== "") entry.attributes[name] = value;
      }
      captureMedia(card, entry);
      cards.set(id, entry);
    }

    function collectFrom(node) {
      if (node.nodeType !== Node.ELEMENT_NODE) return;
      if (node.matches("shreddit-post")) collect(node);
      else if (isNonPostSlot(node)) recordSkipped(node);
      node.querySelectorAll("shreddit-post").forEach(collect);
      node.querySelectorAll(nonPostSelectors).forEach(element => {
        if (isNonPostSlot(element)) recordSkipped(element);
      });
    }

    function position(entry) {
      const index = entry.attributes.feedindex;
      return /^\d+$/.test(index ?? "") ? Number(index) : Infinity;
    }

    let busy = false;
    function updateStatus() {
      if (busy) return;
      save.disabled = cards.size === 0;
      const indices = Array.from(cards.values(), position).filter(Number.isFinite);
      const first = indices.length ? Math.min(...indices) : undefined;
      const firstCovered = first === undefined || first <= 1 ||
        Array.from({length: first - 1}, (_, i) => i + 1).every(i => skippedIndices.has(i));
      status.textContent = !firstCovered
        ? `${cards.size} posts captured from position ${first}. Return to the top to capture earlier posts.`
        : `${cards.size} posts captured`;
    }

    function collectVisibleCards() {
      collectFrom(feed);
      updateStatus();
    }

    const observer = new MutationObserver((mutations) => {
      const changed = new Set();
      for (const mutation of mutations) {
        const card = mutation.target.closest?.("shreddit-post");
        if (card) changed.add(card);
        if (mutation.type === "childList") {
          mutation.addedNodes.forEach(collectFrom);
          mutation.removedNodes.forEach(collectFrom);
        }
      }
      changed.forEach(collect);
      updateStatus();
    });
    observer.observe(feed, {
      childList: true, subtree: true, attributes: true,
      attributeFilter: ["feedindex", "permalink", "src", "srcset", "data-lazy-src", "content-href", "pages"],
    });
    collectVisibleCards();

    function exportEntries(entries) {
      const snapshot = document.implementation.createHTMLDocument("Captured Reddit Saved posts");
      const capturedAt = new Date().toISOString();
      snapshot.documentElement.setAttribute("data-captured-at", capturedAt);
      const capturedIndices = new Set(entries.map(position).filter(Number.isFinite));
      const skipped = [...skippedIndices].filter(index => !capturedIndices.has(index)).sort((a, b) => a - b);
      if (skipped.length) {
        snapshot.documentElement.setAttribute("data-skipped-indices", skipped.join(","));
      }
      for (const entry of entries) {
        const card = snapshot.createElement("shreddit-post");
        for (const [key, value] of Object.entries(entry.attributes)) card.setAttribute(key, value);
        if (entry.gallerySize) card.setAttribute("data-gallery-size", entry.gallerySize);
        for (const {type, index, url} of entry.sources.values()) {
          const media = snapshot.createElement("a");
          media.setAttribute("data-reddit-media", type);
          if (index) media.setAttribute("data-gallery-index", index);
          media.setAttribute("href", url);
          card.append(media);
        }
        snapshot.body.append(card);
      }
      const blob = new Blob(["<!doctype html>\n", snapshot.documentElement.outerHTML], {type: "text/html;charset=utf-8"});
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = `reddit-saved-${capturedAt.replace(/[:.]/g, "-")}.html`;
      link.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    }

    save.addEventListener("click", async () => {
      if (busy) return;
      collectVisibleCards();
      const entries = Array.from(cards.values()).sort((left, right) => position(left) - position(right));
      busy = true;
      save.disabled = true;
      try {
        const result = await enrich(entries);
        exportEntries(entries);
        status.textContent = `${entries.length} posts saved. ${result.recovered} sources recovered, ${result.noMedia} text-only, ${result.remaining} still unresolved.${result.blocked ? " Reddit stopped recovery." : ""}`;
      } finally {
        busy = false;
        save.disabled = cards.size === 0;
      }
    });
  }

  const existingFeed = document.querySelector("shreddit-feed");
  if (existingFeed) {
    start(existingFeed);
    return;
  }
  const waitObserver = new MutationObserver(() => {
    const feed = document.querySelector("shreddit-feed");
    if (feed) {
      waitObserver.disconnect();
      start(feed);
    }
  });
  waitObserver.observe(document.documentElement, {childList: true, subtree: true});
  setTimeout(() => waitObserver.disconnect(), 15000);
})();
