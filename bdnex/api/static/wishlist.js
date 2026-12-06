"use strict";
// The Wishlist page: albums you want and have no file for. Loaded after app.js (el, api, render, header, cover, canChange, startJob...).
// Adding is offline (the record comes from the album list); a task then reads the pages and covers. A file linked to the album grants the wish and
// the server takes it off the list, so there is nothing to tick off here. Everything from the server goes through textContent.
(() => {
// Copy a text to the clipboard (a plain page on http has no navigator.clipboard: a hidden field and the old command do it)
async function copyText(text) {
  try { await navigator.clipboard.writeText(text); }
  catch (e) { const t = el("textarea", { style: "position:fixed;opacity:0" }); t.value = text; document.body.append(t); t.select(); try { document.execCommand("copy"); } catch (x) { /* nothing more to try */ } t.remove(); }
  toast("Copied: " + text);
}
  // The copy icon every site has (GitHub's two sheets); a tick shows for a moment once it is copied. SVG is built by hand: `el` makes HTML elements.
  const COPY = "M0 6.75C0 5.784.784 5 1.75 5h1.5a.75.75 0 0 1 0 1.5h-1.5a.25.25 0 0 0-.25.25v7.5c0 .138.112.25.25.25h7.5a.25.25 0 0 0 .25-.25v-1.5a.75.75 0 0 1 1.5 0v1.5A1.75 1.75 0 0 1 9.25 16h-7.5A1.75 1.75 0 0 1 0 14.25Zm5-5C5 .784 5.784 0 6.75 0h7.5C15.216 0 16 .784 16 1.75v7.5A1.75 1.75 0 0 1 14.25 11h-7.5A1.75 1.75 0 0 1 5 9.25Zm1.75-.25a.25.25 0 0 0-.25.25v7.5c0 .138.112.25.25.25h7.5a.25.25 0 0 0 .25-.25v-7.5a.25.25 0 0 0-.25-.25Z";
  const TICK = "M13.78 4.22a.75.75 0 0 1 0 1.06l-7.25 7.25a.75.75 0 0 1-1.06 0L2.22 9.28a.751.751 0 0 1 .018-1.042.751.751 0 0 1 1.042-.018L6 10.94l6.72-6.72a.75.75 0 0 1 1.06 0Z";
  const icon = d => { const ns = "http://www.w3.org/2000/svg", svg = document.createElementNS(ns, "svg"), path = document.createElementNS(ns, "path");
    svg.setAttribute("viewBox", "0 0 16 16"); svg.setAttribute("width", "14"); svg.setAttribute("height", "14"); svg.setAttribute("aria-hidden", "true"); svg.style.fill = "currentColor";
    path.setAttribute("d", d); svg.append(path); return svg; };
  const copyButton = text => {
    const b = el("button", { type: "button", class: "copy-title", title: "Copy the title", "aria-label": "copy the title" }, icon(COPY));
    b.onclick = async () => { await copyText(text); b.replaceChildren(icon(TICK)); setTimeout(() => b.replaceChildren(icon(COPY)), 1500); };
    return b;
  };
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

  // ---------------------------------------------------------------- the readers' Top 5 of bdgest.com: a month, a year
  const MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
  const ORIGINS = [["0", "All origins"], ["1", "Franco-Belge"], ["2", "Manga"], ["3", "Comics"]];
  const FIRST_YEAR = 2009;  // the oldest year the site offers
  const monthsOf = year => { const now = new Date(); return Array.from({ length: year === now.getFullYear() ? now.getMonth() + 1 : 12 }, (_, i) => i + 1); };  // (a month to come has no page yet)
  const siteUrl = s => {  // the address the server will read (the server builds and checks it again: this one is only shown)
    if (s.mode === "month") return `https://www.bdgest.com/top?DL=${String(s.month).padStart(2, "0")}%2F${s.year}`;
    if (s.mode === "months") return `the monthly pages of ${s.year}, one after the other (${monthsOf(s.year).length})`;
    if (s.mode === "year") return `https://www.bdgest.com/top/annuel?annee=${s.year}` + (s.origin !== "0" ? `&genre=${s.origin}` : "");
    return s.address.trim();
  };

  function topsDialog(redraw) {
    const dialog = $("#dialog"), now = new Date();
    const s = { mode: "month", year: now.getFullYear(), month: now.getMonth() + 1, origin: "0", address: "", refresh: false };
    const problem = el("p", { class: "err" }), progress = el("p", { class: "hint", role: "status" }), body = el("div", { class: "tops-form" });
    const close = el("button", { class: "d-close", "aria-label": "close", onclick: () => dialog.close() }, "×");
    const show = (...kids) => dialog.replaceChildren(el("div", { class: "tops-form", style: "padding:18px" }, close, ...kids));
    let added = 0, job = null;

    // ------------------------------------------------ step 1: which page
    function choose() {
      const select = (value, options, set) => { const x = el("select", { onchange: () => { set(x.value); redraw1(); } }, options.map(([v, t]) => el("option", { value: v }, t))); x.value = String(value); return x; };
      const years = Array.from({ length: now.getFullYear() - FIRST_YEAR + 1 }, (_, i) => [String(now.getFullYear() - i), String(now.getFullYear() - i)]);
      const will = el("p", { class: "hint tops-url" }), look = el("button", { type: "button", class: "primary", busy: "Reading the page…", onclick: () => lookAt(false) }, "Look at it");
      const mode = (id, text, hint) => el("label", { class: "tick tops-mode", title: hint }, el("input", { type: "radio", name: "tops-mode", value: id, checked: s.mode === id, onchange: () => { s.mode = id; choose(); } }), " ", text);
      const redraw1 = () => { const u = siteUrl(s); will.replaceChildren("Will read: ", safeUrl(u) ? el("a", { href: safeUrl(u), target: "_blank", rel: "noopener" }, u) : el("code", {}, u || "(nothing yet)")); };
      const address = el("input", { type: "text", placeholder: "https://www.bdgest.com/top?DL=09%2F2026  or  https://www.bdgest.com/top/annuel?annee=2026", value: s.address, style: "width:100%",
        oninput: () => { s.address = address.value; redraw1(); } });
      redraw1();
      show(el("h2", { style: "margin-top:0" }, "Add the albums of a BDGest Top 5"),
        el("p", { class: "hint" }, "The readers' favourites of a month (with the albums of that month the editors reviewed), or of a whole year. You see the covers first and untick what you do not want. Nothing is added yet."),
        el("div", { class: "row" }, mode("month", "A month", "the Top 5 of one month, and the editors' picks"), mode("months", "Every month of a year", "the twelve monthly pages of a year, read one after the other and shown together"), mode("year", "A whole year", "the Top 100 of the year"), mode("address", "An address", "paste the address of a Top 5 page")),
        s.mode === "address" ? address : el("div", { class: "row" },
          select(s.year, years, v => { s.year = Number(v); }),
          s.mode === "month" ? select(s.month, MONTHS.map((m, i) => [String(i + 1), m]), v => { s.month = Number(v); }) : select(s.origin, ORIGINS, v => { s.origin = v; })),
        will,
        el("label", { class: "tick" }, el("input", { type: "checkbox", checked: s.refresh, onchange: e => { s.refresh = e.target.checked; } }), " Download the page again, even if the library already keeps it ",
          el("span", { class: "hint" }, "(a kept page is read again offline, with the latest reader of bdnex)")),
        progress, problem, el("div", { class: "row d-actions" }, look, el("button", { type: "button", onclick: () => dialog.close() }, "Cancel")));
    }

    async function lookAt(refresh) {
      problem.textContent = ""; progress.textContent = "";
      if (s.mode === "months") return lookAtMonths(refresh);
      const request = s.mode === "address" ? { kind: "address", url: s.address } : s.mode === "month" ? { kind: "month", year: s.year, month: s.month } : { kind: "year", year: s.year, origin: Number(s.origin) };
      try { pick(await api("/api/bdgest/preview", { method: "POST", body: { ...request, refresh: refresh || s.refresh } })); }
      catch (e) { problem.textContent = e.message; return false; }
    }

    // Every monthly page of the year, one request after the other (each is the same preview a single month uses), shown as one list to pick from.
    // A month the site has no page for is said and skipped; the others go on.
    async function lookAtMonths(refresh) {
      const lists = [], skipped = [], months = monthsOf(s.year);
      for (const [n, month] of months.entries()) {
        progress.textContent = `Reading ${MONTHS[month - 1]} ${s.year}… (${n + 1} of ${months.length})`;
        try {
          const got = await api("/api/bdgest/preview", { method: "POST", body: { kind: "month", year: s.year, month, refresh: refresh || s.refresh } });
          got.lists.forEach(one => lists.push({ ...one, id: `${month}-${one.id}`, label: `${MONTHS[month - 1]}: ${one.label}` }));
        } catch (e) {
          if (!n && !skipped.length && /read-only|allow_changes/i.test(e.message)) { progress.textContent = ""; problem.textContent = e.message; return false; }
          skipped.push(`${MONTHS[month - 1]} (${e.message})`);
        }
      }
      progress.textContent = "";
      if (!lists.length) { problem.textContent = "No monthly page could be read" + (skipped.length ? ": " + skipped.join("; ") : "."); return false; }
      pick({ lists, title: `Every month of ${s.year}`, when: skipped.length ? `Not read: ${skipped.join("; ")}.` : "The monthly pages are kept in your library." });
    }

    // ------------------------------------------------ step 2: which albums
    function pick(page) {
      problem.textContent = "";
      const on = new Map();  // album id -> ticked (an album in several lists is one choice)
      const known = new Map();
      page.lists.forEach(one => one.items.forEach(item => { item.listOrigin = one.origin; known.set(item.album_id, item); if (!on.has(item.album_id)) on.set(item.album_id, item.state === "new"); }));
      const counter = el("span", { class: "hint" }), go = el("button", { type: "button", class: "primary", busy: "Adding…", disabled: !canChange() }, "Add");
      const sync = id => document.querySelectorAll(`dialog input[data-album="${id}"]`).forEach(b => { b.checked = on.get(id); });
      const count = () => { const n = [...on].filter(([id, v]) => v && known.get(id).state === "new").length; counter.textContent = `${n} album(s) ticked`; go.textContent = `Add ${n} to the wishlist`; go.disabled = !n || !canChange(); };
      const tickList = (one, value) => { one.items.forEach(i => { if (i.state === "new") { on.set(i.album_id, value); sync(i.album_id); } }); count(); };
      const card = item => {
        const free = item.state === "new";
        const box = el("input", { type: "checkbox", "data-album": item.album_id, checked: on.get(item.album_id), disabled: !free, "aria-label": "add " + item.label, onchange: e => { on.set(item.album_id, e.target.checked); sync(item.album_id); count(); } });
        const facts = [item.authors, item.publisher].filter(Boolean).join(" · ");
        const score = item.note != null ? `editors ${String(item.note).replace(".", ",")}/10` : item.votes != null ? `${item.votes} votes` : "";
        return el("label", { class: "top-card" + (free ? "" : " is-have"), title: item.label },
          el("div", { class: "thumb" }, item.has_cover ? cover("/api/bdgest/cover?url=" + encodeURIComponent(item.cover), item.label) : cover(null, item.label), box,
            item.rank != null ? el("span", { class: "rank" }, "#" + item.rank) : null),
          el("div", { class: "cap" }, el("strong", {}, item.label), facts ? el("div", { class: "hint" }, facts) : null,
            el("div", { class: "hint" }, [score, [item.origin, item.released].filter(Boolean).join(" · ")].filter(Boolean).join(" · ")),
            free ? null : el("span", { class: "tag " + (item.state === "owned" ? "ok" : "") }, item.state === "owned" ? "you have it" : "already wished"),
            safeUrl(item.url) ? el("a", { href: safeUrl(item.url), target: "_blank", rel: "noopener", onclick: e => e.stopPropagation(), title: "open its page on the site" }, "page ↗") : null));
      };
      const sections = page.lists.map((one, i) => el("details", { class: "link-sec", open: i === 0 || one.id === "editorial" },
        el("summary", {}, `${one.label} (${one.items.length})`),
        el("div", { class: "link-body" }, el("div", { class: "row" }, el("button", { type: "button", onclick: () => tickList(one, true) }, "Tick all"), el("button", { type: "button", onclick: () => tickList(one, false) }, "Untick all")),
          el("div", { class: "tops-grid" }, one.items.map(card)))));
      go.addEventListener("click", async () => {
        const urls = [...on].filter(([id, v]) => v && known.get(id).state === "new").map(([id]) => known.get(id).url);
        let messages = [];
        const origins = {};  // what the page said of each album (the site's origin), kept so that the wishlist can be filtered by it
        [...on].filter(([id, v]) => v && known.get(id).state === "new").forEach(([id]) => { const i = known.get(id), o = ORIGINS.map(x => x[1]).slice(1).find(n => [i.origin, i.listOrigin].some(t => String(t || "").trim().toLowerCase() === n.toLowerCase())); if (o) origins[i.url] = o; });
        for (let i = 0; i < urls.length; i += 100) {  // the server takes a hundred at a time
          const got = await api("/api/wishlist", { method: "POST", body: { albums: urls.slice(i, i + 100), fetch: true, origins } });
          added += got.added.length; if (got.job) job = got.job; messages = messages.concat(got.messages);
        }
        dialog.close();
        if (messages.length) alert(messages.join("\n"));
      });
      dialog.addEventListener("close", () => { if (added) redraw(job); }, { once: true });
      const when = page.when ? page.when : page.from_library ? `Page kept in your library${page.fetched ? " since " + page.fetched.slice(0, 10) : ""}: read again offline.` : "Page just read from the site and kept in your library.";
      show(el("h2", { style: "margin-top:0" }, page.title || "BDGest Top 5"),
        el("p", { class: "hint" }, [page.voters ? `${page.voters} voters` : null, page.votes ? `${page.votes} votes` : null].filter(Boolean).join(" · "), page.voters || page.votes ? " · " : "", when, " ",
          safeUrl(page.url) ? el("a", { href: safeUrl(page.url), target: "_blank", rel: "noopener" }, "open the page ↗") : null),
        el("div", { class: "row" }, el("button", { type: "button", busy: "Reading the page…", title: "Ask the site again (the votes change during the month)", onclick: () => lookAt(true) }, "Download it again"),
          el("button", { type: "button", onclick: choose }, "‹ Choose another")),
        ...sections, problem, el("div", { class: "row d-actions tops-bar" }, go, counter, el("button", { type: "button", onclick: () => dialog.close() }, "Close")));
      count();
    }

    choose();
    dialog.showModal();
  }

  const seen = new Map();  // every wish loaded so far, by album id: a ticked one stays downloadable after a filter hides it
  const FIELDS = ["label", "series", "volume", "year", "publisher", "authors", "genres", "url", "added"];
  // the ticked albums as a file the browser saves (nothing goes to the server)
  function saveAs(items, format) {
    const rows = items.map(i => Object.fromEntries(FIELDS.map(f => [f, f === "genres" ? i.genres.join("; ") : (i[f] ?? "")])));
    const cell = v => { let t = String(v); if (/^[=+\-@\t\r]/.test(t)) t = "'" + t; return /[",\n\r;]/.test(t) ? '"' + t.replace(/"/g, '""') + '"' : t; };  // (a leading = + - @ is not run as a formula by a spreadsheet)
    const text = format === "json" ? JSON.stringify(items.map(i => ({ ...Object.fromEntries(FIELDS.map(f => [f, f === "genres" ? i.genres : (i[f] ?? null)])) })), null, 2)
      : "\ufeff" + [FIELDS.join(","), ...rows.map(r => FIELDS.map(f => cell(r[f])).join(","))].join("\r\n") + "\r\n";
    const url = URL.createObjectURL(new Blob([text], { type: format === "json" ? "application/json" : "text/csv;charset=utf-8" }));
    const a = el("a", { href: url, download: `wishlist.${format}` });
    document.body.append(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 5000);
  }
  const picked = new Set();  // the wishes ticked to be taken off (by album id)
  // what you looked at last (kept across redraws and visits): how it is sorted and filtered. The sorting, the filters and the paging are the server's, on the
  // whole list, so the albums that load as you scroll go on from the same order.
  const SORTS = [["added", "Date added"], ["title", "Title"], ["series", "Series"], ["year", "Year"], ["authors", "Author"], ["publisher", "Publisher"]];
  const ui = (() => { try { return { sort: "added", desc: true, ...JSON.parse(localStorage.getItem("bdnex.wishlist") || "{}"), q: "", genre: "", year: "", kind: "", origin: "" }; } catch (e) { return { sort: "added", desc: true, q: "", genre: "", year: "", kind: "", origin: "" }; } })();
  const remember = () => { try { localStorage.setItem("bdnex.wishlist", JSON.stringify({ sort: ui.sort, desc: ui.desc })); } catch (e) {} };
  const PAGE = 60;

  async function drawWishlist(follow = null) {  // `follow`: the id of a task to show here while it reads the details
    const mine = ++drawToken;
    const progress = el("div", {}), coverLine = el("p", { class: "hint", role: "status" }), removeBar = el("div", { class: "row" }), status = el("p", { class: "hint", role: "status" });
    const listBox = el("div", { class: "panel wishes" }), more = el("div", { class: "more" }), details = el("span");
    let loaded = [], total = 0, count = 0, loading = false, unread = 0, coversRunning = false, pagesOver = true;

    const drawBar = () => {
      const n = picked.size;
      removeBar.replaceChildren(...(loaded.length ? [
        el("button", { type: "button", onclick: () => { loaded.forEach(i => picked.add(i.album_id)); drawTicks(); } }, `Tick the ${loaded.length} shown`),
        n ? el("button", { type: "button", onclick: () => { picked.clear(); drawTicks(); } }, "Clear ticks") : null,
        ...(n ? ["json", "csv"].map(f => el("button", { type: "button", title: "Save the ticked albums as a file (title, series, volume, year, publisher, authors, genres, address, day wished)",
          onclick: () => saveAs([...picked].map(id => seen.get(id)).filter(Boolean), f) }, `Download ${f.toUpperCase()}`)) : []),
        el("button", { type: "button", class: n ? "danger" : "", disabled: !n || !canChange(), busy: "Removing…", title: "Take the ticked albums off the wishlist (one step Undo takes back)",
          onclick: async () => { if (!(await askYes(`Take ${n} album(s) off the wishlist?`, "Remove", true))) return; await api("/api/wishlist/remove", { method: "POST", body: { album_ids: [...picked] } }); picked.clear(); await drawWishlist(follow); } },
          n ? `Remove the ${n} ticked` : "Remove the ticked")].filter(Boolean) : []));
    };
    const drawTicks = () => { document.querySelectorAll("input[data-wish]").forEach(b => { b.checked = picked.has(Number(b.dataset.wish)); }); drawBar(); };
    const remove = item => async () => {
      if (!(await askYes(`Take ${item.label} off the wishlist?`, "Remove"))) return;
      await api(`/api/wishlist/${item.album_id}`, { method: "DELETE" });
      await drawWishlist(follow);
    };
    // a click opens the album's own window: its authors and genres (each a link to the albums you have with them), its summary, its page
    const open = item => e => { e.preventDefault(); albumDialog(item.album_id); };
    const card = item => el("div", { class: "wish" },
      el("input", { type: "checkbox", "data-wish": item.album_id, "aria-label": "tick " + item.label, checked: picked.has(item.album_id), onchange: e => { e.target.checked ? picked.add(item.album_id) : picked.delete(item.album_id); drawBar(); } }),
      el("a", { href: "#/albums/" + item.album_id, class: "thumb wish-cover", title: "Details", onclick: open(item) }, cover(item.has_cover ? `/api/albums/${item.album_id}/cover` : null, item.label)),
      el("div", { class: "wish-text" },
        el("div", { class: "wish-head" },
          el("a", { href: "#/albums/" + item.album_id, class: "wish-title", title: "Authors, genres, summary…", onclick: open(item) }, item.label),
          copyButton(item.label)),
        el("div", { class: "wish-facts" }, ...[item.authors, item.year, item.publisher].filter(Boolean).flatMap((f, n) => n ? [" · ", String(f)] : [String(f)])),
        el("div", { class: "wish-tags" }, ...item.genres.map(g => el("span", { class: "tag" }, g)), el("span", { class: "hint" }, `wished on ${item.added || "?"}`),
          item.read ? null : el("span", { class: "tag", title: "its page is read by a task: press “Fetch missing details”" }, "details not read yet"))),
      el("div", { class: "hit-act" }, safeUrl(item.url) ? el("a", { href: safeUrl(item.url), target: "_blank", rel: "noopener", title: "open its page on the site" }, "page ↗") : null,
        el("button", { type: "button", disabled: !canChange(), onclick: remove(item) }, "Remove")));

    // ------------------------------------------------ the filters: words, sort, genre, year
    const search = el("input", { type: "search", placeholder: "Search title, series, author, publisher…", value: ui.q, "aria-label": "search the wishlist", style: "min-width:230px" });
    const sortBox = el("select", { "aria-label": "sort by", onchange: () => { ui.sort = sortBox.value; remember(); load(false); } }, SORTS.map(([v, t]) => el("option", { value: v }, t)));
    sortBox.value = ui.sort;
    const way = el("button", { type: "button", title: "Ascending or descending", onclick: () => { ui.desc = !ui.desc; remember(); way.textContent = ui.desc ? "↓" : "↑"; load(false); } }, ui.desc ? "↓" : "↑");
    const genreBox = el("select", { "aria-label": "genre", onchange: () => { ui.genre = genreBox.value; load(false); } }, el("option", { value: "" }, "All genres"));
    const yearBox = el("select", { "aria-label": "year", onchange: () => { ui.year = yearBox.value; load(false); } }, el("option", { value: "" }, "All years"));
    const kindBox = el("select", { "aria-label": "series or one-shot", onchange: () => { ui.kind = kindBox.value; load(false); } },
      [["", "Series and one-shots"], ["series", "Series only"], ["oneshot", "One-shots only"]].map(([v, t]) => el("option", { value: v }, t)));
    kindBox.value = ui.kind;
    const originBox = el("select", { "aria-label": "origin", onchange: () => { ui.origin = originBox.value; load(false); } }, el("option", { value: "" }, "All origins"));
    let typing = 0;
    search.addEventListener("input", () => { clearTimeout(typing); typing = setTimeout(() => { ui.q = search.value.trim(); load(false); }, 300); });
    const facets = (box, all, pairs, current) => { box.replaceChildren(el("option", { value: "" }, all), ...pairs.map(([v, n]) => el("option", { value: String(v) }, `${v} (${n})`))); if (current && !pairs.some(([v]) => String(v) === current)) box.append(el("option", { value: current }, current)); box.value = current; };

    // ------------------------------------------------ loading: the first page, then the next ones as the end comes near (the server sorts and filters)
    // `live`: drawn again while a task reads (what is shown stays, the counts and the albums that got their details change)
    async function load(append, live = false) {
      if (loading) return;
      loading = true;
      const params = { sort: ui.sort, desc: String(ui.desc), limit: String(live ? Math.max(PAGE, loaded.length) : PAGE), offset: String(append ? loaded.length : 0) };
      if (ui.q) params.q = ui.q;
      if (ui.genre) params.genre = ui.genre;
      if (ui.year) params.year = ui.year;
      if (ui.kind) params.kind = ui.kind;
      if (ui.origin) params.origin = ui.origin;
      if (!live) fill(status, el("span", { class: "spin small", "aria-hidden": "true" }), " Loading the wishlist…");
      let got;
      try { got = await api("/api/wishlist", { params }); } catch (e) { loading = false; if (!live) { status.className = "hint err"; status.textContent = e.message; } return; }
      if (mine !== drawToken) return;
      loading = false;
      loaded = append ? loaded.concat(got.items) : got.items;
      got.items.forEach(i => seen.set(i.album_id, i));
      total = got.total; count = got.count; unread = got.missing;
      for (const id of [...picked]) if (!loaded.some(i => i.album_id === id) && !append && count === total) picked.delete(id);  // (what left the list is no longer ticked)
      if (!append && !live) { facets(genreBox, "All genres", got.genres, ui.genre); facets(yearBox, "All years", got.years, ui.year); facets(originBox, "All origins", got.origins, ui.origin); [...originBox.options].forEach(o => { if (o.value === "none") o.textContent = o.textContent.replace("none", "origin not known"); }); }
      listBox.replaceChildren(...(loaded.length ? loaded.map(card) : [el("p", { class: "hint", style: "margin:8px" }, total ? "No album matches these filters." : "")]));
      more.replaceChildren(...(count > loaded.length ? [el("button", { type: "button", onclick: () => load(true) }, `Show more (${count - loaded.length})`)] : []));
      status.className = "hint"; status.textContent = total ? `${count} album(s)` + (count !== total ? ` of ${total}` : "") + (count > loaded.length ? `, ${loaded.length} shown` : "") : "";
      details.replaceChildren(...(unread ? [readButton()] : []));
      listBox.hidden = !total;
      empty.hidden = !!total;
      drawBar();
    }
    const readButton = () => el("button", { type: "button", disabled: !canChange() || follow != null, busy: "Starting…",
      title: "Read the page and download the cover of every wished album that still lacks them (a task: it reaches the site). Adding an album starts it by itself: this is for the ones that failed, were added while another task ran, or were left unfinished when the server was restarted.",
      onclick: async () => {  // two tasks, in two queues that go side by side: the pages (through the site's fetcher), and the covers (plain requests)
        const job = await api("/api/jobs", { method: "POST", body: { command: "wish-fetch", queue: true, preview: false } });
        await api("/api/jobs", { method: "POST", body: { command: "wish-covers", queue: true, preview: false } });
        await drawWishlist(job.id);
      } }, `Fetch missing details (${unread})`);
    async function watchCovers() {  // the covers task has no log of its own to follow: a line says it runs, polled until it ends
      let was = false;
      for (let n = 0; n < 20000 && mine === drawToken; n++) {
        let running;
        try { running = (await api("/api/jobs")).items.find(j => j.command === "wish-covers" && (j.status === "running" || j.status === "queued")); } catch (e) { return; }
        coversRunning = !!running;
        if (!running) { coverLine.replaceChildren(); if (was && pagesOver) drawWishlist(); return; }  // over: the covers are there now (unless the pages are still read: that task redraws)
        was = true;
        fill(coverLine, el("span", { class: "spin small", "aria-hidden": "true" }), ` Downloading the covers… (${running.status === "queued" ? "waiting" : "going on beside the pages"})`);
        await new Promise(r => setTimeout(r, 2500));
      }
    }
    const empty = el("div", { class: "panel", hidden: true }, "Nothing wanted yet. “Add albums…” searches the album list; the missing volumes of a series are in ", el("a", { href: "#/series" }, "Series"), ".");

    render(...header("Wishlist", "Albums you want and do not have yet. When a file is linked to one (an import, or by hand) it leaves this list by itself."),
      el("div", { class: "row" },
        el("button", { type: "button", class: "primary", disabled: !canChange(), title: canChange() ? "" : "Read-only server: `api.allow_changes` lets you add", onclick: () => addDialog(drawWishlist) }, "Add albums…"),
        el("button", { type: "button", disabled: !canChange(), title: canChange() ? "The readers' favourites of a month or a year on bdgest.com, and the albums the editors reviewed: you see the covers and untick" : "Read-only server: `api.allow_changes` lets you add",
          onclick: () => topsDialog(drawWishlist) }, "Add from BDGest tops…"), details),
      el("div", { class: "row wish-filters" }, search, el("label", { class: "hint" }, "Sort "), sortBox, way, genreBox, yearBox, originBox, kindBox),
      progress, coverLine, status, removeBar, listBox, empty, more);
    autoLoad(more);  // "Show more" presses itself when the end of the list comes near
    load(false);

    // A task that reads the details (started from here, or before this page was opened: after a reload it is still running) is shown in place, with its
    // progress; the list is drawn again when it ends (the tags "not read yet" go).
    if (follow == null) {
      try { const running = (await api("/api/jobs")).items.find(j => j.command === "wish-fetch" && (j.status === "running" || j.status === "queued")); if (running && mine === drawToken) follow = running.id; } catch (e) { /* no jobs list: nothing to follow */ }
    }
    // The covers are another task, in a queue of their own: a line says so, and the list is drawn again once both are over.
    pagesOver = follow == null;
    if (follow != null && mine === drawToken) { followJob(follow, progress, st => { pagesOver = true; if (st === "done" && !coversRunning) drawWishlist(); }); details.replaceChildren(...(unread ? [readButton()] : [])); }
    watchCovers();
    // While a task works the counts go down and the details appear: the list is read again every few seconds (the albums shown stay where they are).
    (async () => {
      for (let n = 0; n < 20000 && mine === drawToken; n++) {
        await new Promise(r => setTimeout(r, 4000));
        if (mine !== drawToken || (pagesOver && !coversRunning)) return;
        await load(false, true);
      }
    })();
  }

  // the page goes after Series in the menu
  const order = Object.entries(VIEWS);
  for (const [id] of order) delete VIEWS[id];
  for (const [id, v] of order) { VIEWS[id] = v; if (id === "series") VIEWS.wishlist = { name: "Wishlist", icon: "♡", async draw() { await drawWishlist(); } }; }
})();
