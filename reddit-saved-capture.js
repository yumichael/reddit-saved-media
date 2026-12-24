// Run once from Chrome DevTools Sources > Snippets on your Reddit Saved tab.
(() => {
  "use strict";

  const isReddit = ["www.reddit.com", "reddit.com"].includes(location.hostname);
  const isSaved = /^\/(?:user|u)\/[^/]+\/saved\/?$/.test(location.pathname);
  const feed = document.querySelector("shreddit-feed");
  if (!isReddit || !isSaved || !feed) {
    window.alert("Open your Reddit Saved page and let the post list load first.");
    return;
  }

  const controlId = "local-saved-post-capture";
  if (document.getElementById(controlId)) return;

  const cards = new Map();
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
  const repair = document.createElement("button");
  repair.textContent = "Repair earlier capture";
  repair.style.cssText = save.style.cssText;
  const fileInput = document.createElement("input");
  fileInput.type = "file";
  fileInput.accept = ".html,text/html";
  fileInput.hidden = true;
  control.append(status, save, repair, fileInput);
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
    return /\/(?:comments|gallery)\/([a-z0-9]+)(?:\/|$)/i.exec(value || "")?.[1];
  }

  function inertHTML(html) {
    const template = document.createElement("template");
    template.innerHTML = html;
    return template.content;
  }

  function readCapture(html) {
    return [...inertHTML(html).querySelectorAll("shreddit-post")].map(card => {
      const attributes = Object.fromEntries([...card.attributes].map(attr => [attr.name, attr.value]));
      const sources = new Map([...card.querySelectorAll("a[data-reddit-media][href]")].map(a => {
        const type = a.getAttribute("data-reddit-media");
        const index = Number(a.getAttribute("data-gallery-index")) || undefined;
        return [`${type}-${index || 0}`, {type, index, url: a.getAttribute("href")}];
      }));
      return {attributes, sources, gallerySize: Number(card.getAttribute("data-gallery-size")) || 0};
    });
  }

  async function enrich(entries) {
    const needed = entries.filter(entry => ["crosspost", "multi_media"].includes(entry.attributes["post-type"]) && !complete(entry));
    let blocked = false;
    for (const [index, entry] of needed.entries()) {
      status.textContent = `Recovering post ${index + 1} of ${needed.length}…`;
      const a = entry.attributes;
      const reference = a["post-type"] === "crosspost" ? a["content-href"] : a.permalink;
      const id = postId(reference);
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
        const direct = imageOriginal(source.attributes["content-href"]);
        const video = directUrl(source.attributes["content-href"], "v.redd.it");
        if (["image", "gif", "video"].includes(source.attributes["post-type"]) && (direct || video)) {
          a["content-href"] = direct || video;
        }
        if (complete(source)) {
          entry.gallerySize = source.gallerySize;
          entry.sources = source.sources;
        }
      } catch (error) {
        console.warn("Saved media recovery:", id, error.message);
      } finally {
        if (index < needed.length - 1) await new Promise(resolve => setTimeout(resolve, 3000 + Math.random() * 3000));
      }
    }
    const remaining = needed.filter(entry => !complete(entry)).length;
    const noMedia = needed.filter(entry => entry.attributes["data-no-media"] === "true").length;
    return {recovered: needed.length - remaining - noMedia, noMedia, remaining, blocked};
  }

  function collect(card) {
    if (!card.matches("shreddit-post")) return;
    if (card.parentElement?.closest("shreddit-post")) return;
    if (card.hasAttribute("is-promoted") && card.getAttribute("is-promoted") !== "false") return;
    const id = card.getAttribute("permalink")?.match(/\/comments\/([a-z0-9]+)(?:\/|$)/i)?.[1];
    if (!id) return;
    const attributes = Object.fromEntries(postAttributes
      .filter((name) => card.hasAttribute(name))
      .map((name) => [name, card.getAttribute(name)]));
    const entry = cards.get(id) ?? {
      attributes: { "post-id": `t3_${id}` }, gallerySize: 0, sources: new Map(),
    };
    Object.assign(entry.attributes, attributes);
    captureMedia(card, entry);
    cards.set(id, entry);
  }

  function collectFrom(node) {
    if (node.nodeType !== Node.ELEMENT_NODE) return;
    if (node.matches("shreddit-post")) collect(node);
    node.querySelectorAll("shreddit-post").forEach(collect);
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
    status.textContent = first > 1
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
    attributeFilter: ["feedindex", "permalink", "src", "pages"],
  });
  collectVisibleCards();

  function exportEntries(entries, prefix) {
    const snapshot = document.implementation.createHTMLDocument("Captured Reddit Saved posts");
    const capturedAt = new Date().toISOString();
    snapshot.documentElement.setAttribute("data-captured-at", capturedAt);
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
    link.download = `reddit-${prefix}-${capturedAt.replace(/[:.]/g, "-")}.html`;
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  async function saveEntries(entries, prefix) {
    if (busy) return;
    busy = true;
    save.disabled = repair.disabled = true;
    try {
      const result = await enrich(entries);
      exportEntries(entries, prefix);
      status.textContent = `${entries.length} posts saved. ${result.recovered} sources recovered, ${result.noMedia} text-only, ${result.remaining} still unresolved.${result.blocked ? " Reddit stopped recovery." : ""}`;
    } finally {
      busy = false;
      save.disabled = cards.size === 0;
      repair.disabled = false;
    }
  }

  save.addEventListener("click", () => {
    collectVisibleCards();
    saveEntries(Array.from(cards.values()).sort((left, right) => position(left) - position(right)), "saved");
  });
  repair.addEventListener("click", () => fileInput.click());
  fileInput.addEventListener("change", async () => {
    const file = fileInput.files[0];
    fileInput.value = "";
    if (!file) return;
    const entries = readCapture(await file.text()).filter(entry => ["crosspost", "multi_media"].includes(entry.attributes["post-type"]) ||
      entry.attributes["content-href"]?.startsWith("https://i.imgur.com/") ||
      entry.attributes["post-type"] === "gif" && entry.attributes["content-href"]?.startsWith("https://v.redd.it/"));
    if (!entries.length) {
      status.textContent = "No repairable post types found in that capture.";
      return;
    }
    await saveEntries(entries, "repair");
  });
})();
