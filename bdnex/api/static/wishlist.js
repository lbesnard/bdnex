"use strict";
// The Wishlist page: albums you want and have no file for. Loaded after app.js (el, api, render, header, cover, canChange, startJob...).
// Adding is offline (the record comes from the album list); a task then reads the pages and covers. A file linked to the album grants the wish and
// the server takes it off the list, so there is nothing to tick off here. Everything from the server goes through textContent.
(() => {
  // the same window as "Choose the album of a file": search the album list, or give an address or a number. Each hit adds one album and stays open.
  function addDialog(redraw) {  // `redraw(jobId)`: the page again, following the task that reads the new albums
    const dialog = $("#dialog"), problem = el("p", { class: "err" }), done = el("p", { class: "hint ok" });
    let added = 0, job = null;
    const wish = async (albums, button) => {
      problem.textContent = "";
      try {
        const got = await api("/api/wishlist", { method: "POST", body: { albums, fetch: true } });
        if (got.queued) { done.textContent = "A task is running: your wish waits behind it."; return true; }
        added += got.added.length;
        if (got.job) job = got.job;
        if (got.messages.length) problem.textContent = got.messages.join(" · ");
        if (got.added.length) done.textContent = `${added} album(s) added. Their details are read by a task, in the background.`;
        return got.added.length > 0;
      } catch (e) { problem.textContent = e.message; return false; }
    };
    const hit = h => {
      const add = el("button", { type: "button", class: "primary", busy: "Adding…", disabled: !canChange(),
        onclick: async () => { if (await wish([h.url])) { add.disabled = true; add.textContent = "Wanted"; } } }, "Want it");
      return el("div", { class: "hit" }, el("div", { class: "hit-label" }, el("strong", {}, h.label), h.score != null ? el("span", { class: "tag" }, `score ${h.score}`) : null),
        el("div", { class: "hit-act" }, safeUrl(h.url) ? el("a", { href: safeUrl(h.url), target: "_blank", rel: "noopener", title: "open its page on the site" }, "page ↗") : null, add));
    };
    const list = el("div", { class: "hits" }), input = el("input", { type: "search", placeholder: "series, title…" });
    const search = async () => {
      if (!input.value.trim()) return;
      list.replaceChildren(el("p", { class: "hint thinking", role: "status" }, el("span", { class: "spin small", "aria-hidden": "true" }), " Searching the album list…"));
      try {
        const got = await api("/api/albumlist/search", { params: { q: input.value.trim(), albums: "true" } });
        list.replaceChildren(...(got.items.length ? got.items.map(hit) : [el("p", { class: "hint" }, "Nothing found. Try fewer words.")]));
      } catch (e) { list.replaceChildren(el("p", { class: "err" }, e.message)); }
    };
    const address = el("input", { type: "text", placeholder: "an album's page address or its number" });
    const sections = [];
    const section = (title, ...kids) => {
      const d = el("details", { class: "link-sec" }, el("summary", {}, title), el("div", { class: "link-body" }, ...kids));
      d.addEventListener("toggle", () => { if (d.open) sections.forEach(o => { if (o !== d && o.open) o.open = false; }); });
      sections.push(d); return d;
    };
    const close = el("button", { class: "d-close", "aria-label": "close", onclick: () => dialog.close() }, "×");
    dialog.replaceChildren(el("div", { class: "link-form", style: "padding:18px" }, close, el("h2", { style: "margin-top:0" }, "Add albums you want"),
      el("p", { class: "hint" }, "Nothing is downloaded now: the albums are written down from the album list, and a task reads their pages and covers afterwards. When you get a file for one, it leaves the list by itself."),
      section("Search the album list", el("p", { class: "hint" }, "Offline, over every album of Bédéthèque: words in any order, a typo is forgiven."),
        el("form", { class: "row", onsubmit: e => { e.preventDefault(); search(); } }, input, el("button", { class: "primary", type: "submit" }, "Search")), list),
      section("An address or a number", el("p", { class: "hint" }, "An album's page on Bédéthèque (…-123456.html) or its number."),
        el("form", { class: "row", onsubmit: async e => { e.preventDefault(); const t = address.value.trim(); if (t && await wish([t])) address.value = ""; } },
          address, el("button", { class: "primary", type: "submit", disabled: !canChange() }, "Want it"))),
      done, problem, el("div", { class: "row d-actions" }, el("button", { type: "button", onclick: () => dialog.close() }, "Close"))));
    sections[0].open = true;
    dialog.addEventListener("close", () => { if (added) redraw(job); }, { once: true });
    dialog.showModal();
    input.focus();
  }

  async function drawWishlist(follow = null) {  // `follow`: the id of a task to show here while it reads the details
    const mine = ++drawToken;
    const got = await api("/api/wishlist");
    if (mine !== drawToken) return;
    const items = got.items, unread = items.filter(i => !i.read).length, progress = el("div", {});
    const remove = item => async () => {
      if (!(await askYes(`Take ${item.label} off the wishlist?`, "Remove"))) return;
      await api(`/api/wishlist/${item.album_id}`, { method: "DELETE" });
      await drawWishlist(follow);
    };
    // a click opens the album's own window: its authors and genres (each a link to the albums you have with them), its summary, its page
    const card = item => el("div", { class: "wish" }, el("a", { href: "#/albums/" + item.album_id, class: "thumb wish-cover", title: "Details", onclick: e => { e.preventDefault(); albumDialog(item.album_id); } },
        cover(item.has_cover ? `/api/albums/${item.album_id}/cover` : null, item.label)),
      el("div", { class: "wish-text" }, el("a", { href: "#/albums/" + item.album_id, class: "wish-title", title: "Authors, genres, summary…", onclick: e => { e.preventDefault(); albumDialog(item.album_id); } }, item.label),
        el("div", { class: "hint" }, [item.publisher, item.year].filter(Boolean).join(" · ") || null, (item.publisher || item.year) ? " · " : null, `wished on ${item.added || "?"}`),
        item.read ? null : el("span", { class: "tag", title: "its page is read by a task: press “Read their details”" }, "details not read yet")),
      el("div", { class: "hit-act" }, safeUrl(item.url) ? el("a", { href: safeUrl(item.url), target: "_blank", rel: "noopener", title: "open its page on the site" }, "page ↗") : null,
        el("button", { type: "button", disabled: !canChange(), onclick: remove(item) }, "Remove")));
    render(...header("Wishlist", "Albums you want and do not have yet. When a file is linked to one (an import, or by hand) it leaves this list by itself."),
      el("div", { class: "row" },
        el("button", { type: "button", class: "primary", disabled: !canChange(), title: canChange() ? "" : "Read-only server: `api.allow_changes` lets you add", onclick: () => addDialog(drawWishlist) }, "Add albums…"),
        unread ? el("button", { type: "button", disabled: !canChange() || follow != null, busy: "Starting…", title: "Read the pages and download the covers (a task: it reaches the site). Adding an album starts it by itself: this is for the ones that failed or were added while another task ran.",
          onclick: async () => { const job = await api("/api/jobs", { method: "POST", body: { command: "wish-fetch", queue: true, preview: false } }); await drawWishlist(job.id); } }, `Read their details (${unread})`) : null),
      progress,
      items.length ? el("div", { class: "panel wishes" }, items.map(card))
        : el("div", { class: "panel" }, "Nothing wanted yet. “Add albums…” searches the album list; the missing volumes of a series are in ", el("a", { href: "#/series" }, "Series"), "."));
    // the task that reads the details shows here, not on the Tasks page; the list is drawn again when it is done (the tags "not read yet" go)
    if (follow != null) followJob(follow, progress, status => { if (status === "done") drawWishlist(); });
  }

  // the page goes after Series in the menu
  const order = Object.entries(VIEWS);
  for (const [id] of order) delete VIEWS[id];
  for (const [id, v] of order) { VIEWS[id] = v; if (id === "series") VIEWS.wishlist = { name: "Wishlist", icon: "♡", async draw() { await drawWishlist(); } }; }
})();
