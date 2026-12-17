"use strict";
// The Imports page. The folder watch imports what arrives in the import folders and puts it in the holding folder, linked to its album: this page is where that is
// checked and accepted (the list is the Library's own: the same filters, forms and actions, limited to what waits for the check), where the files left in the inbox
// are dealt with (rejected, already in the library), and where every run of the watch can be read and searched. Loaded after library.js.
// Everything from the server goes through textContent.
(() => {
  const when = t => t ? new Date(t * 1000).toLocaleString() : "never";
  const clock = t => new Date(t * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  const inMinutes = seconds => seconds < 60 ? "in under a minute" : seconds < 3600 ? `in ${Math.round(seconds / 60)} min` : `in ${Math.floor(seconds / 3600)} h ${Math.round(seconds % 3600 / 60)} min`;
  const lasted = s => s == null ? "" : s < 90 ? `${s} s` : s < 5400 ? `${Math.round(s / 60)} min` : `${(s / 3600).toFixed(1)} h`;
  const live = r => r.status === "running" || r.status === "queued";
  const spinner = () => el("span", { class: "spin small", "aria-hidden": "true" });
  // What can become of a file, in one place: its word, its colour (the bars and dots), and what it means
  const OUTCOME = [
    ["imported", "Imported", "var(--ok)", "Matched, linked to its album and put in the holding folder, to check."],
    ["partial", "Imported, details to fetch", "var(--ok)", "Matched and put in the holding folder; the album's details are read later."],
    ["skipped", "Not matched", "var(--warn)", "No album it was sure of: put in the holding folder with no album, to fix by hand."],
    ["duplicate", "Already in the library", "var(--accent)", "The library has this file, or another file of the same album: left in its folder (identical) or kept as a spare version."],
    ["rejected", "Rejected", "var(--bad)", "Damaged, or not a comic archive: never imported, and not read again until the file changes."],
    ["failed", "Failed", "var(--red)", "An error on the way (the site, the network): tried again at the next look."]];
  const info = Object.fromEntries(OUTCOME.map(o => [o[0], o]));
  const dot = key => el("span", { class: "dot-o", style: "background:" + (info[key] ? info[key][2] : "var(--muted)") });
  const countText = o => OUTCOME.filter(x => o && o[x[0]]).map(x => `${o[x[0]]} ${x[1].toLowerCase()}`).join(" · ");
  const barOf = o => el("span", { class: "runbar", role: "img", "aria-label": countText(o) || "no file" },
    ...OUTCOME.filter(x => o && o[x[0]]).map(x => el("i", { style: `flex:${o[x[0]]};background:${x[2]}`, title: `${o[x[0]]} ${x[1].toLowerCase()}` })));
  // A run that has not ended has no result list yet: say how far it is, not "no file"
  const progressOf = r => r.progress ? r.progress : r.status === "queued" ? "waiting for the running task" : "starting…";

  // A file of the inbox next to the library files it may duplicate: the first pages side by side, format, size, pages, sharpness, and which one is better. Read from the whole file: a moment.
  // ← and → (or the arrows) go to the next file of the list; trashing one goes to the next. `after()` redraws the page once the dialog is closed.
  // A trash that waits behind a running task: the window (or the list) goes on at once; when the task is over this says what was done, then `then` draws the list again.
  async function followTrash(id, then) {
    for (let waited = 0; waited < 7200; waited += 2) {
      let job;
      try { job = await api(`/api/jobs/${id}`, { params: { after: "0" } }); } catch (e) { return; }
      if (job.status === "queued" || job.status === "running") { await new Promise(r => setTimeout(r, 2000)); continue; }
      const r = job.result || {};
      toast(job.status === "done" ? `${r.trashed || 0} inbox file(s) moved to the trash` + (r.left_count ? `; ${r.left_count} left: ${(r.left || []).join("; ")}` : "") : `The trash did not finish (${job.status}).`);
      if (then && location.hash.startsWith("#/imports")) await then(r);  // (not when you went to another page meanwhile)
      return;
    }
  }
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
    // a damaged file is said three times: the icon and a tag on its card, and a warning above the cards (it decides which file to keep)
    const card = (title, thumb, x, extra) => el("div", { class: "panel", style: "flex:1;min-width:230px" }, el("b", {}, title), thumb,
      el("div", {}, x.damaged ? [brokenMark(), " "] : null, x.name), x.damaged ? el("div", { class: "tag bad" }, "damaged") : null, el("div", { class: "hint" }, facts(x)), ...extra);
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
      const problem = el("p", { class: "hint warn", role: "alert" });  // (a refusal, say a task that is running: said here, not lost)
      const cards = got.others.map(o => {
        const same = o.relation === "identical", tie = o.reason === "nothing tells them apart";
        return card("In the library (" + o.how + ")", cover(`/api/files/${o.file_id}/cover?width=360`, o.name), o,
          [el("div", { class: "hint" }, o.path), el("p", {}, same || tie ? el("span", { class: "tag" }, "nothing to choose") : el("span", { class: "tag " + (o.suggestion === "library" ? "ok" : "warn") }, o.suggestion === "library" ? "the library file looks better" : "the inbox file looks better"),
            same || tie ? " " : ` ${o.reason}. `, RELATION[o.relation])]);
      });
      dialog.replaceChildren(...head(f), el("div", { style: "padding:18px" }, el("h2", { style: "margin-top:0" }, "Compare"), got.notice ? el("p", { class: "hint warn" }, got.notice) : null,
        got.file.damaged ? el("p", { class: "hint warn", role: "status" }, brokenMark(), " The inbox file is damaged: it did not open cleanly. ", got.others.some(o => !o.damaged) ? "The library has a file that opens." : "") : null,
        ...got.others.filter(o => o.damaged).map(o => el("p", { class: "hint warn", role: "status" }, brokenMark(), ` The library file ${o.name} is damaged: it did not open cleanly.`, got.file.damaged ? "" : " The inbox file opens.")),
        el("div", { class: "row", style: "align-items:flex-start;flex-wrap:wrap" }, card("In the inbox", cover(url(f.path), f.name), got.file, [el("div", { class: "hint" }, f.source)]), ...cards),
        got.others.length ? null : el("p", { class: "hint" }, "Nothing in the library looks like this file: its album could not be found there."),
        problem,
        el("div", { class: "row d-actions" },
          el("button", { type: "button", class: "danger", disabled: !canChange(), busy: "Moving…", title: "Move the inbox file to the trash (the Trash page restores it), then show the next one", onclick: async () => {
            problem.textContent = "";
            let done;
            try { done = await api("/api/imports/trash", { method: "POST", body: { paths: [f.path] } }); } catch (e) { problem.textContent = e.message; return; }
            if (done.queued) { toast("A task is running: this file goes to the trash when it ends."); followTrash(done.queued, () => after([])); }  // (on to the next one; the list is drawn again when it is done)
            else if (!done.trashed) { problem.textContent = done.left.join("; "); return; }  // (a copy-only source, a file that is not a duplicate: the reason stays on screen)
            else toast("The inbox file is in the trash.");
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
    const dupes = new Set(), progress = el("div", {}), opened = new Set(), top = el("div", {}), bottom = el("div", {});  // kept from one drawing to the next
    let nextSpan = null, search = "", found = null;
    const nextText = w => !w.enabled ? "`watch.enabled` turns it on (Settings)" : !w.next_at ? `looks every ${w.interval} min`
      : w.next_at - w.now > 0 ? `next automatic import at ${clock(w.next_at)} (${inMinutes(w.next_at - w.now)}), then every ${w.interval} min` : "importing now…";
    const again = () => draw(new URLSearchParams(location.hash.split("?")[1] || ""));  // (not route(): the Library would put its list back in place and keep this panel as it was)
    const reload = async () => { data = await api("/api/imports"); paint(); };
    const refresh = async () => { data = await api("/api/imports"); paint(); again(); };  // (a run you started ended: the panels and the list show what it did)

    // ---------------------------------------------------------------- the status: on or off, when next, Import now, how far a running import is
    const statusPanel = () => {
      const w = data.watch, c = data.counts, running = data.runs[0] && live(data.runs[0]) ? data.runs[0] : null;
      const status = el("span", { class: "hint", role: "status" });
      const look = el("button", { type: "button", class: "primary", busy: "Starting…", disabled: !canChange() || !data.sources.length,
        title: canChange() ? "Import what is new in the folders, now (it waits behind a running task)" : "Read-only server: `api.allow_changes` lets you do this",
        onclick: async () => {
          const got = await api("/api/imports/look", { method: "POST", body: {} });
          if (got.started) { followJob(got.job, progress, st => { if (st === "done" || st === "failed") { data = null; refresh(); } }); return; }  // (the run is followed here, not on the Tasks page)
          status.textContent = got.reason || "Nothing started.";
        } }, "Import now");
      const waiting = c.new + c.changing + c.skipped;
      const left = c.corrupted + c.duplicate + c.failed;
      return el("div", { class: "panel" },
        el("div", { class: "row" }, look, el("span", { class: "tag " + (w.enabled ? "ok" : "") }, w.enabled ? "watch on" : "watch off"),
          running ? el("span", { class: "tag warn", role: "status" }, spinner(), " importing: " + progressOf(running)) : null,
          nextSpan = el("span", { class: "hint" }, nextText(w)), status),
        data.sources.length ? el("div", { class: "hint" }, data.sources.map(s => `${s.name || s.path}: ${s.path} (${s.mode})${s.present ? "" : " — not there"}`).join(" · ")
            + (waiting ? ` · ${waiting} waiting for the next import` + (c.changing ? ` (${c.changing} still being copied: taken once ${w.settle} s have passed without a change)` : "") : " · nothing waiting"))
          : el("div", { class: "panel warn", role: "alert" }, el("b", {}, "No import folder is set up, so there is nothing to watch. "),
            "Add one to ", el("code", {}, "bdnex.yaml"), " (Settings, or the file itself) and restart: ", el("pre", {}, "import:\n  sources:\n    - path: /inbox\n      mode: move\n      name: inbox\nwatch:\n  enabled: true"),
            "Paths are the ones bdnex sees: with Docker, the folder is a volume of ", el("code", {}, "compose.yaml"), " (the ", el("code", {}, "INBOX_DIR"), " line) and the path is the one inside the container. ",
            "An example file is ", el("code", {}, "examples/docker/bdnex.yaml"), " in the repository."),
        left ? el("div", { class: "hint" }, el("a", { href: "#/imports", onclick: e => { e.preventDefault(); const t = document.getElementById("inbox-left"); if (t) { t.open = true; t.scrollIntoView({ block: "start" }); } } },
          `${left} file(s) left in the inbox need a look`), " (rejected, already in the library, failed): below the list.") : null, progress);
    };
    // ---------------------------------------------------------------- the four steps, so a first visit says what to expect
    const stepsPanel = () => el("details", { class: "panel", open: !data.unsorted.count },
      el("summary", {}, el("b", {}, "How it works: four steps")),
      el("ol", {},
        el("li", {}, el("b", {}, "Import. "), "Press Import now (or wait for the watch): what arrives in the import folder is matched and put in the holding folder, linked to its album."),
        el("li", {}, el("b", {}, "Check the matches "), "in the list below (it shows what waits in the holding folder): open a file to fix a wrong album."),
        el("li", {}, el("b", {}, "Resolve the duplicates. "), el("a", { href: "#/dupes?staged=1" }, "Open the Duplicates page, only for the files you just imported"), "."),
        el("li", {}, el("b", {}, "Write and move. "), "Back in the list below, tick the files (the box at the top left ticks them all), then press the Write and move button, or Actions ▾ → Write, convert and move: their tags are written and they move into the collection.")));
    // ---------------------------------------------------------------- 1. to check: the Library's list below is this
    const checkPanel = () => {
      const u = data.unsorted;
      return el("div", { class: "panel" }, el("div", { class: "imports-lead" }, el("h2", { style: "margin:0" }, `To check: ${u.count}`),
        el("span", { class: "hint" }, u.folder
          ? (data.watch.stage ? `What the watch imported waits in ${u.folder}, linked to its album. Check the matches in the list below, fix what is wrong, then tick the good ones and accept them: they move into the collection.`
            : `The watch places files at once (watch.stage is off); ${u.folder} holds the files nothing could be matched to.`)
          : "`import.unsorted` is empty, so there is no holding folder: the watch leaves what it could not match in the inbox, and places the rest at once.")));
    };
    // ---------------------------------------------------------------- 2. left in the inbox: what is not imported, and why
    const INBOX = [
      ["corrupted", "Rejected", "rejected", "Damaged, or not a comic archive. Never imported, and not read again until the file changes: download it again."],
      ["duplicate", "Already in the library", "duplicate", "The identical file is in the library (compare it, then trash it), or another file of the same album was kept as a spare version (see Duplicates)."],
      ["failed", "Failed", "failed", "An error on the way (the site, the network): tried again at the next look."],
      ["skipped", "Not matched yet", "skipped", "Put in the holding folder, with no album, by the next import."],
      ["new", "Waiting for the next import", "imported", "Imported at the next automatic import, or press “Import now”."],
      ["changing", "Still being copied", "imported", "Changed a moment ago, so it may not be complete. It is imported once it has stopped changing."]];
    const dupBar = el("div", { class: "row" });
    const drawDupBar = () => dupBar.replaceChildren(el("button", { type: "button", disabled: !dupes.size || !canChange(), busy: "Moving…",
      title: canChange() ? "Move the ticked files to the trash: the Trash page restores them. A file in a source that is only copied from is left alone." : "Read-only server: `api.allow_changes` lets you do this",
      onclick: async () => {
        if (!(await askYes(`Move ${dupes.size} file(s) of the import folder to the trash? An import found them in the library already; the Trash page restores them.`, "Move to the trash", true))) return;
        let got;
        try { got = await api("/api/imports/trash", { method: "POST", body: { paths: [...dupes] } }); } catch (e) { progress.replaceChildren(el("p", { class: "hint warn", role: "alert" }, e.message)); return; }  // (say a task is running: nothing was moved)
        if (got.queued) {  // a task is running: they go when it ends
          const n = dupes.size;
          dupes.clear(); drawDupBar();
          progress.replaceChildren(el("p", { class: "hint warn" }, `A task is running: the ${n} file(s) go to the trash when it ends. `, el("a", { href: "#/tasks?job=" + got.queued }, "the queue")));
          followTrash(got.queued, reload);
          return;
        }
        dupes.clear(); drawDupBar();
        progress.replaceChildren(el("p", { class: got.left_count ? "hint warn" : "hint ok" }, `${got.trashed} file(s) moved to the trash.` + (got.left_count ? ` ${got.left_count} left: ${got.left.join("; ")}` : "")));
        await reload();
      } }, dupes.size ? `Move the ${dupes.size} ticked to the trash` : "Move the ticked to the trash"));
    drawDupBar();
    const inboxGroup = ([key, title, outcome, hint]) => {
      const c = data.counts[key];
      if (!c) return null;
      const files = data.files[key], pickable = key === "duplicate", boxes = [];
      const one = f => { const b = el("input", { type: "checkbox", checked: dupes.has(f.path), "aria-label": "tick " + f.name, onchange: e => { e.target.checked ? dupes.add(f.path) : dupes.delete(f.path); drawDupBar(); } }); boxes.push([b, f]); return b; };
      const all = pickable ? el("label", { class: "row" }, el("input", { type: "checkbox", "aria-label": "tick every file listed", onchange: e => { boxes.forEach(([b, f]) => { b.checked = e.target.checked; e.target.checked ? dupes.add(f.path) : dupes.delete(f.path); }); drawDupBar(); } }), el("span", { class: "hint" }, "tick all listed")) : null;
      return el("details", { class: "panel", open: opened.has(key) || (!opened.has("-" + key) && ["corrupted", "duplicate", "failed"].includes(key) && files.length <= 8), ontoggle: e => { e.target.open ? (opened.add(key), opened.delete("-" + key)) : (opened.delete(key), opened.add("-" + key)); } },
        el("summary", {}, dot(outcome), `${title}: ${c}`), el("p", { class: "hint" }, hint), all,
        ...files.map(f => el("label", { class: "row" }, ...(pickable ? [one(f)] : []), el("span", {}, f.name), el("span", { class: "hint" }, `${f.source} · ${size(f.size)}` + (f.problem ? ` · ${f.problem}` : "")),
          pickable ? el("button", { type: "button", class: "link", onclick: e => { e.preventDefault(); compareDialog(files, files.indexOf(f), gone => { gone.forEach(p => dupes.delete(p)); return reload(); }); } }, "compare") : null)),
        c > files.length ? el("p", { class: "hint" }, `…and ${c - files.length} more`) : null, key === "duplicate" ? dupBar : null);
    };
    const inboxPanel = () => {
      const c = data.counts, groups = INBOX.map(inboxGroup).filter(Boolean);
      return el("details", { class: "panel", id: "inbox-left", open: groups.length > 0 && (c.corrupted || c.duplicate || c.failed) > 0 },
        el("summary", {}, "Left in the inbox", el("span", { class: "hint" }, ` — ${c.corrupted + c.duplicate + c.failed + c.skipped + c.new + c.changing} file(s)`)),
        groups.length ? null : el("p", { class: "hint" }, "Nothing is left in the folders: what the watch imported is in the list above."),
        ...groups,
        c.clearable ? el("div", { class: "row" }, el("button", { type: "button", disabled: !canChange(), busy: "Starting…",
          title: "Move to the trash the originals in your copy sources that are unchanged since they were copied and whose copy is in the library. `bdnex trash` (the Trash page) restores them. New, skipped and changed files are not touched.",
          onclick: async () => {
            if (!(await askYes(`Move the originals of ${c.clearable} imported file(s) to the trash? Their copies stay in the library; the Trash page restores them.`, "Clear", true))) return;
            const job = await api("/api/jobs", { method: "POST", body: { command: "clear-sources", queue: true, preview: false } });
            followJob(job.id, progress, st => { if (st === "done") again(); });
          } }, `Clear the ${c.clearable} imported originals…`), el("span", { class: "hint" }, "to the trash: only files that are copied and unchanged since")) : null);
    };
    // ---------------------------------------------------------------- 3. the log: every run as a bar, its files by what became of them, and a search over everything
    const runRow = r => {
      const body = el("div", {}), key = "run" + r.id;
      let loaded = false, items = [], problems = [], only = null;
      const paint = () => {
        if (!items.length) { body.replaceChildren(live(r) ? el("p", { class: "row" }, spinner(), el("span", {}, "This run is still going: its files are listed here when it ends. " + progressOf(r))) : el("p", { class: "hint" }, "This run looked at no file.")); return; }
        const kinds = OUTCOME.filter(o => items.some(i => i.outcome === o[0]));
        const shown = only ? items.filter(i => i.outcome === only) : items;
        const chips = el("div", { class: "chip-row" }, el("button", { type: "button", "aria-pressed": String(!only), onclick: () => { only = null; paint(); } }, `All ${items.length}`),
          ...kinds.map(o => el("button", { type: "button", "aria-pressed": String(only === o[0]), title: o[3], onclick: () => { only = only === o[0] ? null : o[0]; paint(); } }, dot(o[0]), `${o[1]} ${items.filter(i => i.outcome === o[0]).length}`)));
        const line = i => el("div", { class: "row" }, el("span", {}, i.name), i.album ? el("span", { class: "hint" }, "→ " + i.album) : null, i.score != null && i.album ? el("span", { class: "hint" }, `${Math.round(i.score)}%`) : null);
        const sections = kinds.filter(o => shown.some(i => i.outcome === o[0])).map(o => {
          const mine = shown.filter(i => i.outcome === o[0]);
          const reasons = new Map();
          for (const i of mine) { const why = o[0] === "imported" || o[0] === "partial" ? "" : (i.why || "").replace(/\/\S+/g, "…"); (reasons.get(why) || reasons.set(why, []).get(why)).push(i); }
          return el("div", {}, el("div", { class: "reason-group" }, dot(o[0]), `${o[1]} ${mine.length}`),
            ...[...reasons.entries()].map(([why, list]) => el("div", {}, why ? el("div", { class: "hint" }, `${list.length} × ${why}`) : null, ...list.slice(0, 200).map(line), list.length > 200 ? el("p", { class: "hint" }, `…and ${list.length - 200} more`) : null)));
        });
        body.replaceChildren(chips, ...sections, ...problems.map(t => el("p", { class: "hint warn" }, t)),
          el("div", { class: "row" }, el("a", { href: "#/imports?scope=" + encodeURIComponent(`run:${r.started}:${r.finished || Date.now() / 1000}`), title: "The albums this run linked, and the files it put in the holding folder, in the list above" }, "show what this run put in the library, in the list above")));
      };
      const fill = async () => {
        if (loaded) return; loaded = true;
        try { const got = await api("/api/imports/run/" + r.id); items = got.items; problems = got.problems; } catch (e) { loaded = false; body.replaceChildren(el("p", { class: "hint" }, e.message)); return; }
        paint();
      };
      const one = el("details", { open: opened.has(key), ontoggle: e => { e.target.open ? opened.add(key) : opened.delete(key); if (e.target.open) fill(); } },
        el("summary", {}, el("span", { class: "run-line" }, el("b", {}, when(r.started)),
          el("span", { class: "tag " + (r.status === "failed" ? "warn" : r.status === "done" ? "ok" : "warn") }, ...(live(r) ? [spinner(), " "] : []), r.status),
          live(r) ? el("span", {}, progressOf(r)) : [barOf(r.outcomes), el("span", { class: "hint" }, countText(r.outcomes) || "no file")], r.seconds != null ? el("span", { class: "hint" }, lasted(r.seconds)) : null)), body);
      if (opened.has(key)) fill();
      return one;
    };
    const searchBox = () => {
      const out = el("div", {}), input = el("input", { type: "search", "aria-label": "find a file in the import log", placeholder: "Find a file: what did the imports do with it?", value: search });
      const run = async () => {
        search = input.value.trim();
        if (!search) { found = null; out.replaceChildren(); return; }
        try { found = (await api("/api/imports/history", { params: { q: search } })).items; } catch (e) { out.replaceChildren(el("p", { class: "hint warn" }, e.message)); return; }
        out.replaceChildren(found.length ? el("table", { class: "lib-table" }, el("tbody", {}, found.map(i => el("tr", {}, el("td", {}, i.name), el("td", {}, dot(i.outcome), (info[i.outcome] || [0, i.outcome])[1]),
          el("td", { class: "hint" }, [i.album ? "→ " + i.album : "", i.score != null ? `${Math.round(i.score)}%` : "", i.why].filter(Boolean).join(" · ")), el("td", { class: "hint" }, i.at + " UTC"))))) : el("p", { class: "hint" }, "No file of that name in the import log."));
      };
      input.addEventListener("keydown", e => { if (e.key === "Enter") run(); });
      if (search) run();
      return el("div", {}, el("div", { class: "row" }, input, el("button", { type: "button", onclick: run }, "Find")), out);
    };
    const logPanel = () => el("div", { class: "panel" }, el("h2", { style: "margin-top:0" }, "Activity"),
      el("div", { class: "chip-row", "aria-label": "colours" }, ...OUTCOME.map(o => el("span", { class: "hint", title: o[3] }, dot(o[0]), o[1]))),
      searchBox(), data.runs.length ? el("div", {}, ...data.runs.map(runRow)) : el("p", { class: "hint" }, "No automatic import has run yet." + (data.watch.enabled ? "" : " The watch is off (`watch.enabled`): Import now runs one.")));

    const paint = () => { top.replaceChildren(statusPanel(), stepsPanel(), checkPanel()); bottom.replaceChildren(inboxPanel(), logPanel()); };
    // The panel keeps itself up to date: the next import's time, the files waiting, a run that ends (then the list is drawn again, unless you are in the middle of something).
    const signature = d => JSON.stringify({ ...d, watch: { ...d.watch, now: 0 } });
    paint();
    const onTaskEnded = () => { if (!top.isConnected) { document.removeEventListener("bdnex:task-ended", onTaskEnded); return; } reload().catch(() => {}); };  // (the list reloads itself: the Library's part)
    document.addEventListener("bdnex:task-ended", onTaskEnded);
    const timer = setInterval(async () => {
      if (!top.isConnected) { clearInterval(timer); return; }
      if (document.hidden) return;
      try {
        const next = await api("/api/imports");
        if (signature(next) === signature(data)) { data.watch = next.watch; if (nextSpan) nextSpan.textContent = nextText(data.watch); return; }  // (nothing new: only the countdown moves, what is open stays open)
        const ended = next.runs[0] && (!data.runs[0] || next.runs[0].id !== data.runs[0].id || next.runs[0].status !== data.runs[0].status) || next.unsorted.count !== data.unsorted.count;
        data = next; paint();
        if (ended && !dupes.size && !document.querySelector(".lib-detail .card") && !document.querySelector(".lib-main input[type=checkbox]:checked")) again();
      } catch (e) { /* the next tick tries again */ }
    }, 15000);
    return { top, bottom };
  }

  const draw = async params => {
    const p = params || new URLSearchParams(), panels = await watchPanel(p.get("scope") || "");
    return drawLibrary(p, { id: "imports", title: "Imports", scoped: true, top: panels.top, bottom: panels.bottom,
      subtitle: "What the folder watch imported, to check before it goes into the collection, what is left in the inbox, and what every run did." });
  };

  const order = Object.entries(VIEWS);
  for (const [id] of order) delete VIEWS[id];
  for (const [id, v] of order) { VIEWS[id] = v; if (id === "library") VIEWS.imports = { name: "Imports", icon: "⇩", draw }; }
})();
