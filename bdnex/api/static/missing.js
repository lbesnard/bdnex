"use strict";
// The Missing page: the albums of your series you do not have, as a shopping list (`bdnex missing`). Loaded after app.js and wishlist.js (el, api, render,
// wishHeart, copyText, autoLoad...). Reading only, but for the hearts, which are the wishlist's. Everything from the server goes through textContent.
(() => {
  const PAGE = 40;  // series drawn at once: a big library misses thousands of albums

  async function drawMissing() {
    const mine = ++drawToken;
    const ui = { name: "", fresh: "", specials: false };
    let groups = [], shown = 0, asked = 0;
    const list = el("div", { class: "series" }), more = el("div", { class: "more" }), status = el("p", { class: "hint", role: "status" });
    const params = () => ({ name: ui.name, new: ui.fresh, specials: ui.specials });

    const album = row => el("li", {},
      el("span", { class: "tag" }, row.volume != null ? "T" + String(row.volume).padStart(2, "0") : "special"), " ",
      safeUrl(row.url) ? el("a", { href: safeUrl(row.url), target: "_blank", rel: "noopener", title: "open its page on the site" }, row.title || "no title") : (row.title || "no title"),
      row.url ? wishHeart(row) : null);
    const group = rows => el("div", { class: "panel missing-group" },
      el("div", { class: "row" }, el("a", { href: "#/series?name=" + encodeURIComponent(rows[0].series), title: "The volumes you have and the ones you miss" }, el("strong", {}, rows[0].series)),
        el("span", { class: "tag warn" }, `missing ${rows.length}`)),
      el("ul", { class: "missing-list" }, rows.map(album)));
    function next() {
      list.append(...groups.slice(shown, shown + PAGE).map(group));
      shown = Math.min(groups.length, shown + PAGE);
      more.replaceChildren(...(shown < groups.length ? [el("button", { type: "button", onclick: next }, `Show more (${groups.length - shown} series)`)] : []));
    }

    async function load() {
      const turn = ++asked;
      fill(status, el("span", { class: "spin small", "aria-hidden": "true" }), " Looking for what is missing…");
      let got;
      try { got = await api("/api/missing", { params: params() }); }
      catch (e) { if (mine === drawToken && turn === asked) status.textContent = e.message; return; }
      if (mine !== drawToken || turn !== asked) return;
      const by = new Map();  // (two series can have one name: they are grouped by id)
      for (const row of got.items) by.set(row.series_id, [...(by.get(row.series_id) || []), row]);
      groups = [...by.values()]; shown = 0; list.replaceChildren();
      const none = ui.fresh ? "Nothing new." : ui.name || !got.unknown ? "Nothing missing." : "Nothing known to be missing.";
      status.textContent = (got.count ? `${got.count} album(s) missing from ${got.series} series.` : none)
        + (got.unknown ? ` ${got.unknown} series have no album list yet: it comes with the page of one of their albums.` : "");
      copy.disabled = save.disabled = !got.count;
      next();
    }

    const text = async how => (await api("/api/missing", { params: { ...params(), how } })).text;
    const copy = el("button", { type: "button", disabled: true, title: "One line for each album, to paste in a note", onclick: async () => { await copyText(await text("list"), "The list is copied."); } }, "Copy the list");
    const save = el("button", { type: "button", disabled: true, title: "A file for a spreadsheet: series, volume, title, address", onclick: async () => {
      const address = URL.createObjectURL(new Blob(["\ufeff", await text("csv")], { type: "text/csv" }));  // (the mark tells a spreadsheet the accents are UTF-8)
      el("a", { href: address, download: "missing.csv" }).click();
      setTimeout(() => URL.revokeObjectURL(address), 10000);
    } }, "Download as CSV");

    let typing = 0;
    const search = el("input", { type: "search", placeholder: "words of the series name", "aria-label": "series name" });
    const read = () => { clearTimeout(typing); ui.name = search.value.trim(); load(); };
    search.addEventListener("input", () => { clearTimeout(typing); typing = setTimeout(read, 300); });
    const fresh = el("select", { "aria-label": "since when", title: "A new album is noticed when the page of its series is read again", onchange: () => { ui.fresh = fresh.value; load(); } },
      [["", "Everything missing"], ["30", "New in the last 30 days"], ["60", "New in the last 60 days"], ["365", "New in the last year"]].map(([v, t]) => el("option", { value: v }, t)));
    const specials = el("label", { class: "tick", title: "The albums with no volume number: hors-séries, intégrales, other editions" },
      el("input", { type: "checkbox", onchange: e => { ui.specials = e.target.checked; load(); } }), " also hors-séries, intégrales and other editions");
    render(...header("Missing", "The volumes of your series you do not have. ♡ puts one on your wishlist."),
      el("form", { class: "row", onsubmit: e => { e.preventDefault(); read(); } }, search, fresh, copy, save),
      el("div", { class: "series-ticks" }, specials), status, list, more);
    autoLoad(more);
    await load();
  }

  // the page goes after Wishlist in the menu
  const order = Object.entries(VIEWS);
  for (const [id] of order) delete VIEWS[id];
  for (const [id, v] of order) { VIEWS[id] = v; if (id === "wishlist") VIEWS.missing = { name: "Missing", icon: "◌", async draw() { await drawMissing(); } }; }
})();
