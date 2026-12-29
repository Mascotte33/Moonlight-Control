"use strict";

const cardPictures = (() => {
  const GAP_MS = 15_000;
  const TIMEOUT_MS = 15_000;
  const OLD_MS = 35_000;
  // A browser allows six connections to one host; hanging pictures must leave some for the fleet poll.
  const AT_ONCE = 3;
  const pictures = new Map();
  let busy = 0;
  let held = false;

  function paint(picture) {
    const image = picture.card.querySelector('[data-field="picture"]');
    if (!picture.url) image.removeAttribute("src");
    else if (image.getAttribute("src") !== picture.url) image.src = picture.url;
    image.hidden = !picture.url;
    picture.card.querySelector('[data-field="no-picture"]').hidden = Boolean(picture.url);
    const age = Date.now() - picture.takenAt;
    const old = picture.old || age < 0 || age > OLD_MS;
    picture.card.querySelector(".shot").dataset.old = String(old);
  }

  function drop(picture) {
    if (picture.url) URL.revokeObjectURL(picture.url);
    picture.url = null;
  }

  async function load(picture) {
    const cut = new AbortController();
    picture.busy = true;
    picture.cut = cut;
    busy += 1;
    picture.askedAt = performance.now();
    const takenAt = Date.now();
    const reply = await agentRequest(`/api/worker/screenshot?worker=${encodeURIComponent(picture.name)}`, {
      timeoutMs: TIMEOUT_MS,
      signal: cut.signal,
      read: (r) => (r.ok && (r.headers.get("Content-Type") || "").startsWith("image/png") ? r.blob() : null),
    });
    picture.busy = false;
    busy -= 1;
    if (!picture.card) return;
    if (cut.signal.aborted) return;
    drop(picture);
    if (reply.status === 200 && reply.body) {
      picture.url = URL.createObjectURL(reply.body);
      picture.takenAt = takenAt;
      picture.old = !picture.running;
    }
    paint(picture);
  }

  function ask() {
    if (document.hidden || held) return;
    const now = performance.now();
    [...pictures.values()]
      .filter((p) => p.card && p.onScreen && p.reachable && !p.busy && now - p.askedAt >= GAP_MS)
      .sort((a, b) => a.askedAt - b.askedAt)
      .slice(0, Math.max(0, AT_ONCE - busy))
      .forEach(load);
  }

  const watcher = new IntersectionObserver((entries) => {
    for (const entry of entries) {
      const picture = pictures.get(entry.target.dataset.worker);
      if (picture && picture.card === entry.target) picture.onScreen = entry.isIntersecting;
    }
    ask();
  });

  function detach(picture) {
    if (picture.card) watcher.unobserve(picture.card);
    picture.card = null;
    picture.onScreen = false;
  }

  function show(card, name, { reachable, running }) {
    let picture = pictures.get(name);
    if (!picture) {
      picture = { name, card: null, url: null, takenAt: 0, askedAt: -GAP_MS, busy: false };
      pictures.set(name, picture);
    }
    if (picture.card !== card) {
      detach(picture);
      picture.card = card;
      card.dataset.worker = name;
      card.querySelector('[data-field="picture"]').addEventListener("error", () => {
        drop(picture);
        if (picture.card) paint(picture);
      });
      watcher.observe(card);
    }
    picture.reachable = reachable;
    picture.running = running;
    picture.old = !running || Boolean(picture.old);
    paint(picture);
  }

  function keep(names) {
    for (const picture of pictures.values()) {
      if (names.includes(picture.name)) continue;
      detach(picture);
      drop(picture);
    }
  }

  function hold(wanted) {
    held = wanted;
    if (held) pictures.forEach((picture) => { if (picture.busy) picture.cut.abort(); });
  }

  return { show, ask, keep, hold, clear: () => keep([]) };
})();
