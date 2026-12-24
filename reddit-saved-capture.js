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

  function captureMedia(card, entry) {
    if (entry.attributes["post-type"] === "gallery") {
      const carousel = card.querySelector("gallery-carousel");
      const pageCount = Number(card.querySelector("faceplate-pagination-indicator[pages]")?.getAttribute("pages"));
      if (Number.isSafeInteger(pageCount) && pageCount > 0) {
        entry.gallerySize = Math.max(entry.gallerySize, pageCount);
      }
      for (const slide of carousel?.querySelectorAll('li[slot^="page-"]') ?? []) {
        const match = /^page-([1-9]\d*)$/.exec(slide.slot);
        if (!match) continue;
        const index = Number(match[1]);
        entry.gallerySize = Math.max(entry.gallerySize, index);
        for (const image of slide.querySelectorAll("img[src]")) {
          const url = directUrl(image.getAttribute("src"), "i.redd.it");
          if (url && !new URL(url).search) entry.sources.set(`image-${index}`, { type: "image", index, url });
        }
      }
    } else if (entry.attributes["post-type"] === "video") {
      for (const source of card.querySelectorAll("shreddit-player[src], video[src], source[src]")) {
        const url = directUrl(source.getAttribute("src"), "v.redd.it");
        if (!url) continue;
        const type = { m3u8: "hls", mpd: "dash" }[new URL(url).pathname.split(".").pop()];
        if (type) entry.sources.set(type, { type, url });
      }
    }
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

  function updateStatus() {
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

  save.addEventListener("click", () => {
    collectVisibleCards();
    const snapshot = document.implementation.createHTMLDocument("Captured Reddit Saved posts");
    const capturedAt = new Date().toISOString();
    snapshot.documentElement.setAttribute("data-captured-at", capturedAt);
    const sortedCards = Array.from(cards.values()).sort((left, right) => position(left) - position(right));
    for (const entry of sortedCards) {
      const card = snapshot.createElement("shreddit-post");
      for (const [key, value] of Object.entries(entry.attributes)) card.setAttribute(key, value);
      if (entry.gallerySize) card.setAttribute("data-gallery-size", String(entry.gallerySize));
      for (const { type, index, url } of entry.sources.values()) {
        const media = snapshot.createElement("a");
        media.setAttribute("data-reddit-media", type);
        if (index) media.setAttribute("data-gallery-index", String(index));
        media.setAttribute("href", url);
        card.append(media);
      }
      snapshot.body.append(card);
    }
    const html = "<!doctype html>\n" + snapshot.documentElement.outerHTML;
    const url = URL.createObjectURL(new Blob([html], { type: "text/html;charset=utf-8" }));
    const link = document.createElement("a");
    link.href = url;
    link.download = `reddit-saved-${capturedAt.replace(/[:.]/g, "-")}.html`;
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  });
})();
