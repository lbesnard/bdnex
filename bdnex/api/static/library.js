"use strict";
// The library browser: the review screen's folder tree, filters and table, on the page. Loaded after app.js, which holds the helpers
// (el, api, render, header, cover, label, canChange...). Everything from the server goes through textContent (the `el` helper).
const STATUS_LEVEL = { done: "green", auto: "cyan", medium: "orange", problem: "red" };
const LEVEL_HINT = { green: "confirmed", cyan: "auto matched", orange: "medium match", red: "doubtful or no album" };
// a small book (not Komga's own logo): the button of the link to this file in Komga
const bookIcon = () => {
  const ns = "http://www.w3.org/2000/svg", svg = document.createElementNS(ns, "svg"), path = document.createElementNS(ns, "path");
  svg.setAttribute("viewBox", "0 0 24 24"); svg.setAttribute("width", "16"); svg.setAttribute("height", "16"); svg.setAttribute("aria-hidden", "true");
  svg.style.cssText = "vertical-align:-3px;margin-right:4px"; path.setAttribute("fill", "currentColor");
  path.setAttribute("d", "M5 3h11a3 3 0 0 1 3 3v15H8a3 3 0 0 1-3-3V3zm2 2v13a1 1 0 0 0 1 1h9V6a1 1 0 0 0-1-1H7zm2 3h6v2H9V8z");
  svg.append(path); return svg;
};
const dot = level => el("span", { class: "lv-dot lv-bg-" + level, title: LEVEL_HINT[level] || level });

async function drawLibrary(params) {
  const mine = ++drawToken;
  const state = { folders: new Set(params.getAll("folder")), facets: new Set(params.getAll("facet")), open: new Set([""]), tab: (params.getAll("facet").length && !params.getAll("folder").length) ? "filters" : "folders",
                  items: [], count: 0, current: null, ticked: new Set(), last: null };
  const [tree, found] = await Promise.all([api("/api/browse/tree"), api("/api/browse/facets")]);
  if (mine !== drawToken) return;

  for (const f of state.folders) { const parts = f.split("/"); for (let i = 1; i < parts.length; i++) state.open.add(parts.slice(0, i).join("/") + "|"); }  // show where a selected folder is
  let wanted = Number(params.get("file")) || null;  // a link to one file
  const treeBox = el("div", { class: "lib-tree", hidden: state.tab !== "folders" }), filterBox = el("div", { class: "lib-filters", hidden: state.tab !== "filters" });
  const chips = el("div", { class: "row lib-chips" }), table = el("div", { class: "panel scroll" }), more = el("div", { class: "more" });
  const detail = el("div", { class: "lib-detail" }), status = el("p", { class: "hint" }), bar = el("div", { class: "row lib-bar" });

  const remember = () => {  // the selection is in the address, so a view can be bookmarked; no redraw
    const q = new URLSearchParams();
    state.folders.forEach(f => q.append("folder", f)); state.facets.forEach(f => q.append("facet", f));
    if (state.current) q.set("file", String(state.current.file_id));
    history.replaceState(null, "", "#/library" + (q.toString() ? "?" + q : ""));
  };
  const queryString = (offset) => {
    const q = new URLSearchParams({ limit: "100", offset: String(offset) });
    state.folders.forEach(f => q.append("folder", f)); state.facets.forEach(f => q.append("facet", f));
    return q.toString();
  };

  // ---------------------------------------------------------------- the files of the selection
  async function load(append) {
    const token = ++drawToken;
    const offset = append ? state.items.length : 0;
    let data;
    try { data = await api("/api/browse/files?" + queryString(offset)); } catch (e) { status.textContent = e.message; status.className = "hint err"; return; }
    if (token !== drawToken) return;
    state.items = append ? [...state.items, ...data.items] : data.items;
    state.count = data.count;
    if (!append) state.current = state.items.find(i => i.file_id === wanted) || null;
    if (!append) wanted = null;
    drawTable(); drawChips(); drawDetail();
  }
  const reloadAll = async () => {  // after a decision: the counts of the tree and the page again
    const fresh = await api("/api/browse/tree");
    drawTree(fresh);
    const keep = state.current && state.current.file_id, shown = Math.max(100, state.items.length);
    const data = await api("/api/browse/files?" + (() => { const q = new URLSearchParams({ limit: String(Math.min(shown, 1000)), offset: "0" });
      state.folders.forEach(f => q.append("folder", f)); state.facets.forEach(f => q.append("facet", f)); return q.toString(); })());
    state.items = data.items; state.count = data.count;
    state.current = state.items.find(i => i.file_id === keep) || null;
    drawTable(); drawDetail();
  };

  function drawChips() {
    const parts = [...state.folders].map(f => ({ text: "folder: " + (f || "(top)"), drop: () => state.folders.delete(f) }))
      .concat([...state.facets].map(f => ({ text: f.replace(":", ": "), drop: () => state.facets.delete(f) })));
    chips.replaceChildren(...parts.map(p => el("button", { class: "chip", title: "remove", onclick: () => { p.drop(); changed(); } }, p.text, " ×")),
      ...(parts.length ? [el("button", { onclick: () => { state.folders.clear(); state.facets.clear(); changed(); } }, "Clear")] : []));
    status.className = "hint";
    status.textContent = `${state.count} file(s)` + (parts.length ? "" : " in the whole library") + (state.count > state.items.length ? `, ${state.items.length} shown` : "");
  }

  function drawTable() {
    if (!state.items.length) { table.replaceChildren(el("p", { class: "hint" }, "No file for this selection.")); more.replaceChildren(); return; }
    const rows = state.items.map((item, index) => el("tr", { class: state.current === item ? "current" : "", onclick: () => { state.current = item; remember(); drawTable(); drawDetail(); } },
      el("td", { onclick: e => e.stopPropagation() }, el("input", { type: "checkbox", "aria-label": "tick " + item.name, checked: state.ticked.has(item.file_id),
        onclick: e => tick(index, e.target.checked, e.shiftKey) })),
      el("td", {}, dot(item.level)), el("td", {}, item.name, item.spare ? el("span", { class: "tag" }, "spare") : null),
      el("td", {}, item.album || el("span", { class: "hint" }, "no album")),
      el("td", {}, item.link || ""), el("td", {}, item.score != null ? item.score.toFixed(0) : ""), el("td", {}, item.review ? item.review.replace(/^checked=/, "") : ""),
      el("td", { class: "dest" }, item.dest || "")));
    table.replaceChildren(el("table", { class: "lib-table" }, el("thead", {}, el("tr", {}, el("th", {}, el("input", { type: "checkbox", "aria-label": "tick the files shown", checked: state.items.length && state.items.every(i => state.ticked.has(i.file_id)),
        onclick: e => { state.items.forEach(i => e.target.checked ? state.ticked.add(i.file_id) : state.ticked.delete(i.file_id)); drawTable(); drawBar(); } })),
      ...["", "File", "Album", "Link", "Score", "Review", "Would go to"].map(h => el("th", {}, h)))),
      el("tbody", {}, rows)));
    drawBar();
    more.replaceChildren(...(state.count > state.items.length ? [el("button", { onclick: () => load(true) }, `Show more (${state.count - state.items.length})`)] : []));
  }

  // ---------------------------------------------------------------- ticking files
  function tick(index, on, shift) {
    const item = state.items[index];
    if (shift && state.last != null && state.items[state.last]) {  // shift-click: everything from the last tick to this one
      const [a, b] = [state.last, index].sort((x, y) => x - y);
      for (let i = a; i <= b; i++) on ? state.ticked.add(state.items[i].file_id) : state.ticked.delete(state.items[i].file_id);
    } else on ? state.ticked.add(item.file_id) : state.ticked.delete(item.file_id);
    state.last = index;
    drawTable();
  }
  async function tickAll() {
    const q = new URLSearchParams(); state.folders.forEach(f => q.append("folder", f)); state.facets.forEach(f => q.append("facet", f));
    const data = await api("/api/browse/ids?" + q);
    data.ids.forEach(id => state.ticked.add(id));
    if (data.truncated) alert(`Only the first ${data.ids.length} of ${data.count} files are ticked: narrow the selection to edit the rest.`);
    drawTable();
  }
  function drawBar() {
    const n = state.ticked.size, target = n ? [...state.ticked] : (state.current ? [state.current.file_id] : []);
    bar.replaceChildren(
      el("button", { disabled: !state.count, onclick: tickAll, title: "Tick every file of this selection, not only the ones shown" }, `Tick all ${state.count}`),
      n ? el("button", { onclick: () => { state.ticked.clear(); drawTable(); } }, "Clear ticks") : null,
      el("span", { class: "hint" }, n ? `${n} ticked` : "none ticked"),
      el("button", { class: "primary", disabled: !target.length || !canChange(),
        title: canChange() ? "Set fields on the ticked files together (or on the file you are looking at, when none is ticked)" : "Read-only server: `api.allow_changes` lets you edit here",
        onclick: () => bulkDialog(target) }, n ? `Edit the ${n} ticked…` : "Edit this file…"));
  }

  // ---------------------------------------------------------------- one form for the ticked files (the review screen's E)
  async function bulkDialog(ids) {
    const dialog = $("#dialog");
    let form;
    try { form = await api("/api/browse/bulk/form", { method: "POST", body: { file_ids: ids } }); } catch (e) { alert(e.message); return; }
    const cleared = new Set(), restored = new Set(), inputs = {}, buttons = {};
    const problem = el("p", { class: "err" });
    const holder = f => f.shared === null ? "(several values)" : (f.shared || (f.key === "series" && form.series_hint) || f.hint);
    const kindBox = el("select", { id: "bulk-kind" }, [...(form.kind ? [] : [el("option", { value: "" }, form.kind === null ? "(several values)" : "(no album yet)")]),
      el("option", { value: "series" }, "series"), el("option", { value: "oneshot" }, "one-shot")]);
    kindBox.value = form.kind || "";
    kindBox.addEventListener("change", () => {  // "series" asks for its name: fill the box with what they share, or the folder's name
      const box = inputs.series;
      if (kindBox.value === "series" && box && !box.value.trim()) box.value = (form.fields.find(f => f.key === "series") || {}).shared || form.series_hint || "";
    });
    const rows = form.fields.map(f => {
      const input = f.key === "summary" ? el("textarea", { rows: 2 }) : el("input", { type: "text" });
      input.placeholder = holder(f); inputs[f.key] = input;
      if (f.shared === null) input.classList.add("several");
      input.addEventListener("input", () => { if (input.value) { cleared.delete(f.key); restored.delete(f.key); input.classList.remove("emptied", "restoring"); } });
      const clear = f.shared === "" ? null : el("button", { type: "button", title: "Empty this field on every file", onclick: () => {
        if (cleared.has(f.key)) { cleared.delete(f.key); input.classList.remove("emptied"); input.placeholder = holder(f); clear.textContent = "Clear"; return; }
        cleared.add(f.key); restored.delete(f.key); input.value = ""; input.classList.add("emptied"); input.classList.remove("restoring"); input.placeholder = "(will be cleared on every file)"; clear.textContent = "Keep"; } }, "Clear");
      const back = form.restorable && !["series", "volume"].includes(f.key) ? el("button", { type: "button", title: "Put it back to what the site says, each album its own", onclick: () => {
        if (restored.has(f.key)) { restored.delete(f.key); input.classList.remove("restoring"); input.placeholder = holder(f); back.textContent = "Restore"; return; }
        restored.add(f.key); cleared.delete(f.key); input.value = ""; input.classList.add("restoring"); input.classList.remove("emptied"); input.placeholder = "(will go back to the site's value)"; back.textContent = "Keep"; } }, "Restore") : null;
      return el("div", { class: "bulk-row" }, el("label", {}, f.label), input, clear, back);
    });
    const numbers = form.files.map(f => el("input", { type: "text", value: f.number, size: 6, "aria-label": "volume of " + f.name }));
    const fill = list => numbers.forEach((box, i) => { box.value = list[i]; });
    const mark = el("input", { type: "checkbox", checked: true });
    const save = async () => {
      const values = {};
      for (const f of form.fields) {
        const typed = inputs[f.key].value.trim();
        if (typed) values[f.key] = typed === "-" ? "" : typed; else if (cleared.has(f.key)) values[f.key] = "";
      }
      const volumes = {}, specials = {};
      form.files.forEach((f, i) => {
        const text = numbers[i].value.trim();
        if (text === f.number) return;
        if (/^[0-9]+$/.test(text)) { volumes[f.file_id] = Number(text); specials[f.file_id] = null; } else { volumes[f.file_id] = null; specials[f.file_id] = text || null; }
      });
      const kind = kindBox.value && kindBox.value !== (form.kind || "") ? kindBox.value : null;
      if (kind === "series" && !(values.series || "").trim()) { problem.textContent = "Type the name of the series, or choose another kind."; inputs.series.focus(); return; }
      problem.textContent = "";
      try {
        const done = await api("/api/browse/bulk", { method: "POST", body: { file_ids: ids, values, kind, volumes, specials,
          restore: [...restored].filter(k => !(k in values)), mark: mark.checked } });
        dialog.close(); state.ticked.clear();
        await reloadAll(); refreshBadge();
        status.className = "hint ok"; status.textContent = `${done.changed} album(s) changed, ${done.created} written by hand, ${done.marked} file(s) confirmed.`;
      } catch (e) { problem.textContent = e.message; }
    };
    dialog.replaceChildren(el("button", { class: "d-close", "aria-label": "close", onclick: () => dialog.close() }, "×"),
      el("div", { class: "bulk-form" },
        el("h2", { style: "margin-top:0" }, `${ids.length} file(s): set what they share, the kind, a volume each`),
        el("p", { class: "hint" }, "A field you leave as it is stays as it is on every file; one you type is set on all of them (`-` or Clear empties it). Grey: what they all have; orange: they differ. Everything is checked first: one refused value writes nothing."),
        el("div", { class: "bulk-row" }, el("label", {}, "Kind"), kindBox), ...rows,
        el("h3", {}, "Volume of each file"),
        el("p", { class: "hint" }, "Its number in the series (5), or a word for a book with no number (HS 1 = hors-série, INT = intégrale)."),
        el("div", { class: "row" }, el("button", { type: "button", onclick: () => fill(form.files.map((_, i) => String(i + 1))) }, "Number them 1, 2, 3…"),
          el("button", { type: "button", onclick: () => fill(form.files.map((_, i) => "HS " + (i + 1))) }, "Hors-série HS 1, HS 2…")),
        el("div", { class: "bulk-files" }, form.files.map((f, i) => el("div", { class: "row" }, numbers[i], el("span", {}, f.name, el("small", { class: "hint" }, ` [${f.kind || "no album"}]`))))),
        el("label", { class: "tick" }, mark, " also confirm these files (they were looked at, and set by hand)"),
        problem, el("div", { class: "row" }, el("button", { class: "primary", type: "button", onclick: save }, "Save"), el("button", { type: "button", onclick: () => dialog.close() }, "Cancel"))));
    if (!dialog.open) dialog.showModal();
  }

  // ---------------------------------------------------------------- the same file in Komga
  function komgaButton(item) {
    const note = el("p", { class: "hint" });
    const open = el("button", { type: "button", class: "komga", title: "Open this file in Komga (paired by file name and size)", onclick: async () => {
      note.textContent = "Asking Komga…"; note.className = "hint";
      try {
        const got = await api(`/api/files/${item.file_id}/komga`);
        if (got.state === "found" && safeUrl(got.url)) { note.textContent = ""; window.open(safeUrl(got.url), "_blank", "noopener"); return; }
        note.className = "hint warn";
        note.replaceChildren(...rich(got.message), ...(got.state === "not_configured" ? [" ", el("a", { href: "#/settings" }, "Open the settings")] : []));
      } catch (e) { note.className = "hint err"; note.textContent = e.message; }
    } }, bookIcon(), "Komga");
    return el("div", {}, open, note);
  }

  // ---------------------------------------------------------------- the file under the cursor
  function drawDetail() {
    const item = state.current;
    if (!item) { detail.replaceChildren(); return; }
    const decide = async action => {
      try { await api(`/api/review/${item.file_id}/decide`, { method: "POST", body: { action } }); await reloadAll(); refreshBadge(); }
      catch (e) { detail.append(el("p", { class: "err" }, e.message)); }
    };
    const allowed = canChange();
    detail.replaceChildren(el("div", { class: "panel lib-card" },
      el("div", { class: "pair" },
        el("figure", {}, cover(`/api/files/${item.file_id}/cover`, "file"), el("figcaption", {}, "the file")),
        el("figure", {}, cover(item.album_id ? `/api/albums/${item.album_id}/cover` : null, "?"), el("figcaption", {}, item.album_id ? "the album" : "no album"))),
      el("div", { class: "r-text" },
        el("h3", {}, dot(item.level), " ", item.album || "(no album)"),
        el("p", { class: "path" }, item.path),
        item.facts ? el("p", { class: "hint" }, item.facts) : null,
        item.why.length ? el("p", { class: "warn" }, item.why.join(" · ")) : null,
        el("p", { class: "hint" }, [item.link ? `link: ${item.link}` : null, item.score != null ? `import score ${item.score.toFixed(0)}` : null,
          item.cover != null ? `cover ${item.cover.toFixed(0)}` : null].filter(Boolean).join(" · ")),
        item.dest ? el("p", { class: "hint" }, "a move would put it at ", el("code", {}, item.dest)) : null,
        item.album_id ? el("p", {}, el("a", { href: "#/albums?q=" + encodeURIComponent(`id:${item.album_id}`) }, "the album"),
          safeUrl(item.album_url) ? [" · ", el("a", { href: safeUrl(item.album_url), target: "_blank", rel: "noopener" }, "its page ↗")] : null) : null,
        el("div", { class: "row" },
          el("button", { class: "primary", disabled: !allowed, onclick: () => decide("keep") }, item.album_id ? "Confirm the match" : "Confirm: no album online"),
          item.album_id ? el("button", { disabled: !allowed, onclick: () => confirm("Unlink this file from its album? It stays on disk.") && decide("unlink") }, "Unlink") : null),
        allowed ? null : el("p", { class: "hint" }, "Read-only server: `api.allow_changes` lets you decide here."),
        komgaButton(item))));
  }

  // ---------------------------------------------------------------- the folders
  function drawTree(root) {
    const node = (n, depth) => {
      const level = STATUS_LEVEL[n.status] || "cyan";
      const openable = n.children.length > 0, isOpen = state.open.has(n.path + "|" + n.group);
      const key = n.path + "|" + n.group;
      const line = el("div", { class: "node" + (!n.group && state.folders.has(n.path) ? " on" : ""), style: `padding-left:${depth * 14}px` },
        openable ? el("button", { class: "twist", "aria-label": isOpen ? "collapse" : "expand", onclick: () => { isOpen ? state.open.delete(key) : state.open.add(key); drawTree(root); } }, isOpen ? "▾" : "▸")
          : el("span", { class: "twist" }),
        dot(level),
        el("button", { class: "name", title: n.path || n.name, onclick: () => {
          if (n.group) { isOpen ? state.open.delete(key) : state.open.add(key); drawTree(root); return; }
          state.folders.has(n.path) ? state.folders.delete(n.path) : state.folders.add(n.path); changed(); } }, n.name),
        el("span", { class: "count" }, `${n.confirmed}/${n.total}`), n.issues ? el("span", { class: "count bad" }, `!${n.issues}`) : null);
      return [line, isOpen ? n.children.map(c => node(c, depth + 1)) : null];
    };
    treeBox.replaceChildren(...(root.children.length ? root.children.map(c => node(c, 0)).flat(Infinity).filter(Boolean)
      : [el("p", { class: "hint" }, "The library has no file yet.")]));
  }

  // ---------------------------------------------------------------- the filters
  function drawFilters(groups) {
    const valueBox = (group, values) => values.map(v => {
      const id = `${group.name}:${v.value}`;
      const box = el("input", { type: "checkbox", checked: state.facets.has(id), onchange: () => { box.checked ? state.facets.add(id) : state.facets.delete(id); changed(true); } });
      return el("label", { class: "tick lib-value", title: v.hint || "" }, box, group.name === "Colour" ? dot(v.value) : null, " ", v.value, el("span", { class: "count" }, String(v.count)),
        v.hint ? el("small", { class: "hint" }, v.hint) : null);
    });
    filterBox.replaceChildren(...groups.map(group => {
      const list = el("div", { class: "lib-values" }, valueBox(group, group.values));
      const search = group.described || group.total <= group.values.length ? null : el("form", { class: "row", onsubmit: async e => {
        e.preventDefault();
        const data = await api("/api/browse/facets", { params: { group: group.name, q: e.target.elements.q.value } });
        list.replaceChildren(...valueBox(group, data.groups[0].values));
      } }, el("input", { type: "search", name: "q", placeholder: `search ${group.total} values` }));
      const open = [...state.facets].some(f => f.startsWith(group.name + ":"));
      return el("details", { class: "lib-group", open }, el("summary", {}, group.name, el("span", { class: "count" }, String(group.total))), search, list);
    }));
  }

  function changed(keepFilters) {
    remember();
    drawTree(tree);
    if (!keepFilters) drawFilters(found.groups);  // (a ticked box is already drawn)
    load(false);
  }

  const tab = (id, text) => el("button", { class: "tab" + (state.tab === id ? " on" : ""), onclick: () => {
    state.tab = id; treeBox.hidden = id !== "folders"; filterBox.hidden = id !== "filters"; tabs.replaceChildren(...tabButtons()); } }, text);
  const tabButtons = () => [tab("folders", "Folders"), tab("filters", "Filters")];
  const tabs = el("div", { class: "row lib-tabs" }, tabButtons());

  drawTree(tree); drawFilters(found.groups);
  render(...header("Library", "Your folders, coloured by what they need: green confirmed, cyan auto matched, orange medium match, red doubtful or no album. Pick folders or filters to see their files."),
    el("div", { class: "lib" },
      el("div", { class: "panel lib-side" }, tabs, treeBox, filterBox),
      el("div", { class: "lib-main" }, chips, status, bar, detail, table, more)));
  await load(false);
}
