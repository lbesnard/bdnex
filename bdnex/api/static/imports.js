"use strict";
// The Imports page: the Library (the same list, filters, ticks, forms and sheets: drawLibrary of library.js) opened on what was added last, with the folder watch
// above it: on or off, when it looks next, Import now, and what waits in the import folders. Loaded after library.js. Everything from the server goes through textContent.
(() => {
  const when = t => t ? new Date(t * 1000).toLocaleString() : "never";
  const STATES = [
    ["new", "Ready to import", "Imported at the next automatic import, or press “Import now”."],
    ["changing", "Still being copied", "Changed a moment ago, so it may not be complete. It is imported automatically once it has stopped changing."],
    ["skipped", "Not matched", "An import found no album it was sure of, so the file stayed in its folder. Tick the ones to put in the holding folder (no album, edit them by hand below), or ask about them again on the Tasks page (“import: only files skipped earlier”)."],
    ["duplicate", "Already in the library", "An import found this very file in the library, so it stayed in its folder and is not looked at again. Tick the ones to trash (restorable) or compare them first. (Another file of an album that has one is taken as a spare version: the Duplicates page decides.)"],,
    ["corrupted", "Corrupted", "The archive is damaged (a page fails its check, or it does not open). It is left where it is and never put in the holding folder: download it again."]];
  const clock = t => new Date(t * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  const inMinutes = seconds => seconds < 60 ? "in under a minute" : seconds < 3600 ? `in ${Math.round(seconds / 60)} min` : `in ${Math.floor(seconds / 3600)} h ${Math.round(seconds % 3600 / 60)} min`;
  const spinner = () => el("span", { class: "spin small", "aria-hidden": "true" });
  const live = r => r.status === "running" || r.status === "queued";
  // A run that has not ended has no result list yet: say how far it is, not "no file"
  const progressOf = r => r.progress ? "matching: " + r.progress : r.status === "queued" ? "waiting for the running task" : "starting…";
  const outcomeText = o => Object.entries(o || {}).map(([k, n]) => `${n} ${k}`).join(", ") || "no file";

  // A file of the inbox next to the library files it may duplicate: the first pages side by side, format, size, pages, sharpness, and which one is better. Read from the whole file: a moment.
  // ← and → (or the arrows) go to the next file of the list; trashing one goes to the next. `after()` redraws the page once the dialog is closed.
  async function compareDialog(files, start, after) {
    const dialog = $("#dialog");
    const list = [...files];
    let at = start, changed = false, token = 0;
    const trashed = [];
    const url = path => `/api/imports/cover?width=360&path=${encodeURIComponent(path)}`;
    const close = () => { document.removeEventListener("keydown", onkey); dialog.removeEventListener("close", onclose); dialog.close(); if (changed) after(trashed); };
    const onclose = () => { document.removeEventListener("keydown", onkey); dialog.removeEventListener("close", onclose); if (changed) after(trashed); };
    const onkey = e => { if (/^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement.tagName)) return; if (e.key === "ArrowRight") go(1); else if (e.key === "ArrowLeft") go(-1); };
    const go = step => { if (list.length < 2) return; at = (at + step + list.length) % list.length; show(); };
    const facts = x => [x.format, x.pages != null ? `${x.pages} pages` : "pages unknown", size(x.size), x.quality, x.damaged ? "damaged" : null].filter(Boolean).join(" · ");
    const card = (title, thumb, x, extra) => el("div", { class: "panel", style: "flex:1;min-width:230px" }, el("b", {}, title), thumb, el("div", {}, x.name), el("div", { class: "hint" }, facts(x)), ...extra);
    const RELATION = { identical: "The very same bytes: a true duplicate.", "same book": "Same page count and cover: the same book.", "probably the same book": "Same page count (covers not compared).",
      different: "Different page count or cover: perhaps another version, or not the same book." };
    const head = f => [el("button", { class: "d-close", "aria-label": "close", onclick: close }, "×"),
      el("div", { class: "row", style: "padding:14px 18px 0" }, el("button", { type: "button", "aria-label": "previous file", disabled: list.length < 2, onclick: () => go(-1) }, "‹"),
        el("b", {}, `${at + 1} / ${list.length}`), el("button", { type: "button", "aria-label": "next file", disabled: list.length < 2, onclick: () => go(1) }, "›"), el("span", { class: "hint" }, "← → keys"))];
    async function show() {
      const f = list[at], mine = ++token;
      dialog.replaceChildren(...head(f), el("div", { style: "padding:18px" }, el("h2", { style: "margin-top:0" }, f.name), el("p", { class: "hint" }, "Reading the file and the library's copies…")));
      let got;
      try { got = await api("/api/imports/compare", { params: { path: f.path } }); } catch (e) { if (mine === token) dialog.replaceChildren(...head(f), el("div", { style: "padding:18px" }, el("p", { class: "hint warn" }, e.message))); return; }
      if (mine !== token) return;  // (another file was asked for meanwhile)
      const cards = got.others.map(o => {
        const same = o.relation === "identical", tie = o.reason === "nothing tells them apart";
        return card("In the library (" + o.how + ")", cover(`/api/files/${o.file_id}/cover?width=360`, o.name), o,
          [el("div", { class: "hint" }, o.path), el("p", {}, same || tie ? el("span", { class: "tag" }, "nothing to choose") : el("span", { class: "tag " + (o.suggestion === "library" ? "ok" : "warn") }, o.suggestion === "library" ? "the library file looks better" : "the inbox file looks better"),
            same || tie ? " " : ` ${o.reason}. `, RELATION[o.relation])]);
      });
      dialog.replaceChildren(...head(f), el("div", { style: "padding:18px" }, el("h2", { style: "margin-top:0" }, "Compare"),
        el("div", { class: "row", style: "align-items:flex-start;flex-wrap:wrap" }, card("In the inbox", cover(url(f.path), f.name), got.file, [el("div", { class: "hint" }, f.source)]), ...cards),
        got.others.length ? null : el("p", { class: "hint" }, "Nothing in the library looks like this file: its album could not be found there."),
        el("div", { class: "row d-actions" },
          el("button", { type: "button", class: "danger", disabled: !canChange(), busy: "Moving…", title: "Move the inbox file to the trash (the Trash page restores it), then show the next one", onclick: async () => {
            const done = await api("/api/imports/trash", { method: "POST", body: { paths: [f.path] } });
            toast(done.trashed ? "The inbox file is in the trash." : done.left.join("; "));
            if (!done.trashed) return;
            changed = true; trashed.push(f.path); list.splice(at, 1);
            if (!list.length) { close(); return; }
            at = Math.min(at, list.length - 1); show();
          } }, "Trash the inbox file"), list.length > 1 ? el("button", { type: "button", onclick: () => go(1) }, "Keep it: next") : null, el("button", { type: "button", onclick: close }, "Close"))));
    }
    document.addEventListener("keydown", onkey); dialog.addEventListener("close", onclose);
    if (!dialog.open) dialog.showModal();
    show();
  }

  async function watchPanel(scope) {
    let data = await api("/api/imports");
    const ticked = new Set(), dupes = new Set(), progress = el("div", {}), opened = new Set(), box = el("div", {});  // kept from one drawing to the next
    let nextSpan = null;
    const nextText = w => !w.enabled ? "`watch.enabled` turns it on (Settings)" : !w.next_at ? `looks every ${w.interval} min`
      : w.next_at - w.now > 0 ? `next automatic import at ${clock(w.next_at)} (${inMinutes(w.next_at - w.now)}), then every ${w.interval} min` : "importing now…";
    const build = () => {
    const w = data.watch, c = data.counts;
    const status = el("span", { class: "hint", role: "status" });
    const look = el("button", { type: "button", class: "primary", busy: "Starting…", disabled: !canChange() || !data.sources.length,
      title: canChange() ? "Import what is new in the folders, now (it waits behind a running task)" : "Read-only server: `api.allow_changes` lets you do this",
      onclick: async () => {
        const got = await api("/api/imports/look", { method: "POST", body: {} });
        if (got.started) { followJob(got.job, progress, st => { if (st === "done" || st === "failed") { data = null; refresh(); } }); return; }  // (the run is followed here, not on the Tasks page)
        status.textContent = got.reason || "Nothing started.";
      } }, "Import now");
    const runs = data.runs.map(r => {
      const list = el("div", {}), key = "run" + r.id;
      let loaded = false;
      const fill = async () => {
        if (loaded) return; loaded = true;
        try {
          const got = await api("/api/imports/run/" + r.id);
          const ORDER = [["failed", "Failed"], ["imported", "Imported"], ["partial", "Imported, details still to fetch"], ["skipped", "Not matched"], ["duplicate", "Already in the library"]];
          const line = i => el("div", { class: "row" }, el("span", {}, i.name), i.album ? el("span", { class: "hint" }, "→ " + i.album) : null,
            i.score != null && i.album ? el("span", { class: "hint" }, `${Math.round(i.score)}%`) : null, i.why && !i.album ? el("span", { class: "hint" }, "— " + i.why) : null);
          const groups = ORDER.map(([key, title]) => [key, title, got.items.filter(i => i.outcome === key)]).filter(([, , items]) => items.length);
          list.replaceChildren(...(groups.length ? groups.map(([key, title, items]) => el("details", { open: key === "failed" || key === "imported" },
            el("summary", {}, el("span", { class: "tag " + (key === "imported" ? "ok" : key === "failed" ? "warn" : "") }, title), ` ${items.length}`), ...items.map(line)))
            : [live(r) ? el("p", { class: "row" }, spinner(), el("span", {}, "This run is still going: its files are listed here when it ends. " + progressOf(r))) : el("p", { class: "hint" }, "This run looked at no file.")]),
            ...got.problems.map(t => el("p", { class: "hint warn" }, t)));
        } catch (e) { loaded = false; list.replaceChildren(el("p", { class: "hint" }, e.message)); }
      };
      const one = el("details", { open: opened.has(key), ontoggle: e => { e.target.open ? opened.add(key) : opened.delete(key); if (e.target.open) fill(); } },
        el("summary", {}, `${when(r.started)} · `, el("span", { class: "tag " + (r.status === "failed" ? "warn" : r.status === "done" ? "ok" : "warn") }, ...(live(r) ? [spinner(), " "] : []), r.status), ` · ${live(r) ? progressOf(r) : outcomeText(r.outcomes)} · `,
          el("a", { href: "#/imports?scope=" + encodeURIComponent(`run:${r.started}:${r.finished || Date.now() / 1000}`), title: "The albums this run linked, in the list below (the files it did not match have no album)" }, "see its albums below")), list);
      if (opened.has(key)) fill();
      return one;
    });
    // A file that has no metadata on the site (or that you do not want matched) is put in the holding folder (`import.unsorted`) and recorded with no album, nothing
    // changed (the task "park"; a move source moves it, a copy source copies it). It then shows in the list below, ready to edit by hand ("Edit this file…").
    const recordBar = el("div", { class: "row" });
    const again = () => draw(new URLSearchParams(location.hash.split("?")[1] || ""));  // (not route(): the Library would put its list back in place and keep this panel as it was)
    const drawBar = () => recordBar.replaceChildren(el("button", { type: "button", disabled: !ticked.size || !canChange() || !data.unsorted.folder, busy: "Starting…",
      title: !data.unsorted.folder ? "`import.unsorted` is empty: there is no holding folder (Settings)" : canChange() ? `Put the ticked files in the holding folder (${data.unsorted.folder}) and record them with no album: nothing is matched, downloaded or written. A move source moves them, a copy source copies them.` : "Read-only server: `api.allow_changes` lets you do this",
      onclick: async () => {
        const job = await api("/api/jobs", { method: "POST", body: { command: "park", queue: true, preview: false, paths: [...ticked] } });
        ticked.clear(); drawBar();
        followJob(job.id, progress, st => { if (st === "done") again(); });
      } }, ticked.size ? `Put the ${ticked.size} ticked in the holding folder` : "Put the ticked in the holding folder"));
    drawBar();
    // The files an import found in the library already: tick them and send them to the trash (restorable). Not the ones the other button takes.
    const dupBar = el("div", { class: "row" });
    const drawDupBar = () => dupBar.replaceChildren(el("button", { type: "button", disabled: !dupes.size || !canChange(), busy: "Moving…",
      title: canChange() ? "Move the ticked files to the trash: the Trash page restores them. A file in a source that is only copied from is left alone." : "Read-only server: `api.allow_changes` lets you do this",
      onclick: async () => {
        if (!(await askYes(`Move ${dupes.size} file(s) of the import folder to the trash? An import found them in the library already; the Trash page restores them.`, "Move to the trash", true))) return;
        const got = await api("/api/imports/trash", { method: "POST", body: { paths: [...dupes] } });
        dupes.clear(); drawDupBar();
        progress.replaceChildren(el("p", { class: got.left_count ? "hint warn" : "hint ok" }, `${got.trashed} file(s) moved to the trash.` + (got.left_count ? ` ${got.left_count} left: ${got.left.join("; ")}` : "")));
        data = await api("/api/imports"); box.replaceChildren(build());
      } }, dupes.size ? `Move the ${dupes.size} ticked to the trash` : "Move the ticked to the trash"));
    drawDupBar();
    const group = ([key, title, hint]) => {
      if (!c[key]) return null;
      const files = data.files[key];
      const pickable = key === "new" || key === "skipped" || key === "duplicate";  // (a file still being copied is not recorded: it would be read truncated)
      const mine = key === "duplicate" ? dupes : ticked, redraw = key === "duplicate" ? drawDupBar : drawBar;
      const boxes = [];
      const box = f => { const b = el("input", { type: "checkbox", checked: mine.has(f.path), "aria-label": "tick " + f.name, onchange: e => { e.target.checked ? mine.add(f.path) : mine.delete(f.path); redraw(); } }); boxes.push([b, f]); return b; };
      const all = key === "duplicate" ? el("label", { class: "row" }, el("input", { type: "checkbox", "aria-label": "tick every file listed", onchange: e => { boxes.forEach(([b, f]) => { b.checked = e.target.checked; e.target.checked ? mine.add(f.path) : mine.delete(f.path); }); redraw(); } }), el("span", { class: "hint" }, "tick all listed")) : null;
      return el("details", { class: "panel", open: opened.has(key) || (!opened.has("-" + key) && files.length <= 5 && key !== "skipped"), ontoggle: e => { e.target.open ? (opened.add(key), opened.delete("-" + key)) : (opened.delete(key), opened.add("-" + key)); } }, el("summary", {}, `${title}: ${c[key]}`), el("p", { class: "hint" }, hint),
        all, ...files.map(f => el("label", { class: "row" }, ...(pickable ? [box(f)] : []), el("span", {}, f.name), el("span", { class: "hint" }, `${f.source} · ${size(f.size)}` + (f.problem ? ` · ${f.problem}` : "")),
          key === "duplicate" ? el("button", { type: "button", class: "link", onclick: e => { e.preventDefault(); compareDialog(files, files.indexOf(f), gone => { gone.forEach(p => dupes.delete(p)); return reload(); }); } }, "compare") : null)),
        c[key] > files.length ? el("p", { class: "hint" }, `…and ${c[key] - files.length} more`) : null, key === "duplicate" ? dupBar : null);
    };
    const waiting = c.new + c.changing + c.skipped + c.corrupted + c.duplicate;
    return el("div", { class: "panel" },
      el("div", { class: "row" }, look, el("span", { class: "tag " + (w.enabled ? "ok" : "") }, w.enabled ? "watch on" : "watch off"),
        data.runs[0] && live(data.runs[0]) ? el("span", { class: "tag warn", role: "status" }, spinner(), " importing: " + progressOf(data.runs[0]).replace("matching: ", "")) : null,
        nextSpan = el("span", { class: "hint" }, nextText(w)),
        el("span", { class: "hint" }, `a file is taken ${w.settle ? `once it has stood still for ${w.settle} s` : "at once"}`), status),
      data.sources.length ? el("div", { class: "hint" }, data.sources.map(s => `${s.name || s.path}: ${s.path} (${s.mode})${s.present ? "" : " — not there"}`).join(" · ") + ` · ${c.imported} file(s) already imported`)
        : el("div", { class: "panel warn", role: "alert" }, el("b", {}, "No import folder is set up, so there is nothing to watch. "),
          "Add one to ", el("code", {}, "bdnex.yaml"), " (Settings, or the file itself) and restart: ", el("pre", {}, "import:\n  sources:\n    - path: /inbox\n      mode: move\n      name: inbox\nwatch:\n  enabled: true"),
          "Paths are the ones bdnex sees: with Docker, the folder is a volume of ", el("code", {}, "compose.yaml"), " (the ", el("code", {}, "INBOX_DIR"), " line) and the path is the one inside the container. ",
          "An example file is ", el("code", {}, "examples/docker/bdnex.yaml"), " in the repository."),
      data.unsorted.folder ? el("div", { class: "row" }, el("a", { href: "#/imports?scope=any%20time&folder=" + encodeURIComponent(data.unsorted.folder) }, `To sort: ${data.unsorted.count} file(s) in ${data.unsorted.folder}`),
        el("span", { class: "hint" }, "files nothing could be matched to; edit them or match them with an album, then they are placed like the others (Actions → move)")) : null,
      ...STATES.map(group).filter(Boolean), (c.new || c.skipped) ? recordBar : null, progress,
      c.clearable ? el("div", { class: "row" }, el("button", { type: "button", disabled: !canChange(), busy: "Starting…",
        title: "Move to the trash the originals in your copy sources that are unchanged since they were copied and whose copy is in the library. `bdnex trash` (the Trash page) restores them. New, skipped and changed files are not touched.",
        onclick: async () => {
          if (!(await askYes(`Move the originals of ${c.clearable} imported file(s) to the trash? Their copies stay in the library; the Trash page restores them.`, "Clear", true))) return;
          const job = await api("/api/jobs", { method: "POST", body: { command: "clear-sources", queue: true, preview: false } });
          followJob(job.id, progress, st => { if (st === "done") again(); });
        } }, `Clear the ${c.clearable} imported originals…`), el("span", { class: "hint" }, "to the trash: only files that are copied and unchanged since")) : null, data.sources.length && !waiting ? el("div", { class: "hint" }, "Nothing is waiting in the folders.") : null,
      runs.length ? el("details", { open: true }, el("summary", {}, "Latest automatic imports"), ...runs) : null,
      scope.startsWith("run:") ? el("div", { class: "hint" }, "Below: what the run you picked put in the library: the albums it linked, and the files it put in the holding folder. A file it did not match, or found in the library already, is still in its folder: it is in the run's own list above.") : null,
      el("div", { class: "hint" }, `Below: the files taken from the import folders (${data.added.day} in the last day, ${data.added.week} in the last 7 days). The filters count only these files, not the whole library.`));
    };
    // The panel keeps itself up to date: the next import's time, the files waiting, a run that ends (then the list below is drawn again, unless you are in the middle of ticking files).
    const signature = d => JSON.stringify({ ...d, watch: { ...d.watch, now: 0 } });
    box.replaceChildren(build());
    const reload = async () => { data = await api("/api/imports"); box.replaceChildren(build()); };
    const refresh = async () => { data = await api("/api/imports"); box.replaceChildren(build()); if (!ticked.size) again(); };  // (a run you started ended: the panel and the list show what it did)
    const timer = setInterval(async () => {
      if (!box.isConnected) { clearInterval(timer); return; }
      if (document.hidden) return;
      try {
        const next = await api("/api/imports");
        if (signature(next) === signature(data)) { data.watch = next.watch; if (nextSpan) nextSpan.textContent = nextText(data.watch); return; }  // (nothing new: only the countdown moves, what is open stays open)
        const ended = next.runs[0] && (!data.runs[0] || next.runs[0].id !== data.runs[0].id || next.runs[0].status !== data.runs[0].status) || next.added.day !== data.added.day;
        data = next; box.replaceChildren(build());
        if (ended && !ticked.size && !document.querySelector(".lib-detail .card")) again();
      } catch (e) { /* the next tick tries again */ }
    }, 15000);
    return box;
  }

  const draw = async params => drawLibrary(params || new URLSearchParams(), { id: "imports", title: "Imports", scoped: true, top: await watchPanel((params || new URLSearchParams()).get("scope") || ""),
    subtitle: "What was imported lately, and what waits in the import folders. The list is the Library's (the same filters, forms and actions), limited to the files taken from the import folders in the time you choose." });

  const order = Object.entries(VIEWS);
  for (const [id] of order) delete VIEWS[id];
  for (const [id, v] of order) { VIEWS[id] = v; if (id === "library") VIEWS.imports = { name: "Imports", icon: "⇩", draw }; }
})();
