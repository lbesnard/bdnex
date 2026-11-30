"use strict";
// The library browser: the review screen's folder tree, filters and table, on the page. Loaded after app.js, which holds the helpers
// (el, api, render, header, cover, label, canChange...). Everything from the server goes through textContent (the `el` helper).
const STATUS_LEVEL = { done: "green", auto: "cyan", medium: "orange", problem: "red" };
const LEVEL_HINT = { green: "confirmed", cyan: "auto matched", orange: "medium match", red: "doubtful or no album" };
const dot = level => el("span", { class: "lv-dot lv-bg-" + level, title: LEVEL_HINT[level] || level });

async function drawLibrary(params) {
  const mine = ++drawToken;
  const state = { folders: new Set(params.getAll("folder")), facets: new Set(params.getAll("facet")), open: new Set([""]), tab: (params.getAll("facet").length && !params.getAll("folder").length) ? "filters" : "folders",
                  items: [], count: 0, current: null };
  const [tree, found] = await Promise.all([api("/api/browse/tree"), api("/api/browse/facets")]);
  if (mine !== drawToken) return;

  for (const f of state.folders) { const parts = f.split("/"); for (let i = 1; i < parts.length; i++) state.open.add(parts.slice(0, i).join("/") + "|"); }  // show where a selected folder is
  let wanted = Number(params.get("file")) || null;  // a link to one file
  const treeBox = el("div", { class: "lib-tree", hidden: state.tab !== "folders" }), filterBox = el("div", { class: "lib-filters", hidden: state.tab !== "filters" });
  const chips = el("div", { class: "row lib-chips" }), table = el("div", { class: "panel scroll" }), more = el("div", { class: "more" });
  const detail = el("div", { class: "lib-detail" }), status = el("p", { class: "hint" });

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
    const rows = state.items.map(item => el("tr", { class: state.current === item ? "current" : "", onclick: () => { state.current = item; remember(); drawTable(); drawDetail(); } },
      el("td", {}, dot(item.level)), el("td", {}, item.name, item.spare ? el("span", { class: "tag" }, "spare") : null),
      el("td", {}, item.album || el("span", { class: "hint" }, "no album")),
      el("td", {}, item.link || ""), el("td", {}, item.score != null ? item.score.toFixed(0) : ""), el("td", {}, item.review ? item.review.replace(/^checked=/, "") : ""),
      el("td", { class: "dest" }, item.dest || "")));
    table.replaceChildren(el("table", { class: "lib-table" }, el("thead", {}, el("tr", {}, ["", "File", "Album", "Link", "Score", "Review", "Would go to"].map(h => el("th", {}, h)))),
      el("tbody", {}, rows)));
    more.replaceChildren(...(state.count > state.items.length ? [el("button", { onclick: () => load(true) }, `Show more (${state.count - state.items.length})`)] : []));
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
        allowed ? null : el("p", { class: "hint" }, "Read-only server: `api.allow_changes` lets you decide here."))));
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
      el("div", { class: "lib-main" }, chips, status, detail, table, more)));
  await load(false);
}
