"use strict";
// The Imports page: the Library (the same list, filters, ticks, forms and sheets: drawLibrary of library.js) opened on what was added last, with the folder watch
// above it: on or off, when it looks next, Look now, and what waits in the import folders. Loaded after library.js. Everything from the server goes through textContent.
(() => {
  const when = t => t ? new Date(t * 1000).toLocaleString() : "never";
  const STATES = [["new", "Waiting for the next look", "will be imported by the next look"], ["changing", "Still being copied", "written to in the last moments: left alone until it stands still"],
                  ["skipped", "Skipped earlier", "an import could not decide: it stays in its folder. Tick the ones to put in the library as they are (no album, edit them by hand below), or ask about them again on the Tasks page (“import: only files skipped earlier”)"]];

  async function watchPanel() {
    const data = await api("/api/imports");
    const w = data.watch, c = data.counts;
    const status = el("span", { class: "hint", role: "status" });
    const look = el("button", { type: "button", class: "primary", busy: "Starting…", disabled: !canChange() || !data.sources.length,
      title: canChange() ? "Look at the folders and import what is new, now (it waits behind a running task)" : "Read-only server: `api.allow_changes` lets you do this",
      onclick: async () => {
        const got = await api("/api/imports/look", { method: "POST", body: {} });
        if (got.started) { location.hash = "#/tasks?job=" + got.job; return; }
        status.textContent = got.reason || "Nothing started.";
      } }, "Look now");
    const runs = data.runs.map(r => el("div", { class: "row" }, el("a", { href: "#/tasks?job=" + r.id }, `run ${r.id}`),
      el("span", { class: "tag " + (r.status === "failed" ? "warn" : r.status === "done" ? "ok" : "") }, r.status), el("span", { class: "hint" }, when(r.started)), el("span", { class: "hint" }, r.tail.join(" · "))));
    // A file that has no metadata on the site (or that you do not want matched) is put in the holding folder (`import.unsorted`) and recorded with no album, nothing
    // changed (the task "park"; a move source moves it, a copy source copies it). It then shows in the list below, ready to edit by hand ("Edit this file…").
    const ticked = new Set(), progress = el("div", {});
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
    const group = ([key, title, hint]) => {
      if (!c[key]) return null;
      const files = data.files[key];
      const pickable = key !== "changing";  // (a file still being copied is not recorded: it would be read truncated)
      const box = f => el("input", { type: "checkbox", "aria-label": "tick " + f.name, onchange: e => { e.target.checked ? ticked.add(f.path) : ticked.delete(f.path); drawBar(); } });
      return el("details", { class: "panel", open: files.length <= 5 && key !== "skipped" }, el("summary", {}, `${title}: ${c[key]}`), el("p", { class: "hint" }, hint),
        ...files.map(f => el("label", { class: "row" }, ...(pickable ? [box(f)] : []), el("span", {}, f.name), el("span", { class: "hint" }, `${f.source} · ${size(f.size)}`))),
        c[key] > files.length ? el("p", { class: "hint" }, `…and ${c[key] - files.length} more`) : null);
    };
    const waiting = c.new + c.changing + c.skipped;
    return el("div", { class: "panel" },
      el("div", { class: "row" }, look, el("span", { class: "tag " + (w.enabled ? "ok" : "") }, w.enabled ? "watch on" : "watch off"),
        el("span", { class: "hint" }, w.enabled ? `looks every ${w.interval} min` + (w.next_at ? `, next ${when(w.next_at)}` : "") : "`watch.enabled` turns it on (Settings)"),
        el("span", { class: "hint" }, `a file is taken ${w.settle ? `once it has stood still for ${w.settle} s` : "at once"}`), status),
      data.sources.length ? el("div", { class: "hint" }, data.sources.map(s => `${s.name || s.path}: ${s.path} (${s.mode})${s.present ? "" : " — not there"}`).join(" · ") + ` · ${c.imported} file(s) already imported`)
        : el("div", { class: "panel warn", role: "alert" }, el("b", {}, "No import folder is set up, so there is nothing to watch. "),
          "Add one to ", el("code", {}, "bdnex.yaml"), " (Settings, or the file itself) and restart: ", el("pre", {}, "import:\n  sources:\n    - path: /inbox\n      mode: move\n      name: inbox\nwatch:\n  enabled: true"),
          "Paths are the ones bdnex sees: with Docker, the folder is a volume of ", el("code", {}, "compose.yaml"), " (the ", el("code", {}, "INBOX_DIR"), " line) and the path is the one inside the container. ",
          "An example file is ", el("code", {}, "examples/docker/bdnex.yaml"), " in the repository."),
      data.unsorted.folder ? el("div", { class: "row" }, el("a", { href: "#/imports?folder=" + encodeURIComponent(data.unsorted.folder) }, `To sort: ${data.unsorted.count} file(s) in ${data.unsorted.folder}`),
        el("span", { class: "hint" }, "files nothing could be matched to; edit them or match them with an album, then they are placed like the others (Actions → move)")) : null,
      ...STATES.map(group).filter(Boolean), (c.new || c.skipped) ? recordBar : null, progress,
      c.clearable ? el("div", { class: "row" }, el("button", { type: "button", disabled: !canChange(), busy: "Starting…",
        title: "Move to the trash the originals in your copy sources that are unchanged since they were copied and whose copy is in the library. `bdnex trash` (the Trash page) restores them. New, skipped and changed files are not touched.",
        onclick: async () => {
          if (!(await askYes(`Move the originals of ${c.clearable} imported file(s) to the trash? Their copies stay in the library; the Trash page restores them.`, "Clear", true))) return;
          const job = await api("/api/jobs", { method: "POST", body: { command: "clear-sources", queue: true, preview: false } });
          followJob(job.id, progress, st => { if (st === "done") again(); });
        } }, `Clear the ${c.clearable} imported originals…`), el("span", { class: "hint" }, "to the trash: only files that are copied and unchanged since")) : null, data.sources.length && !waiting ? el("div", { class: "hint" }, "Nothing is waiting in the folders.") : null,
      runs.length ? el("details", {}, el("summary", {}, "Latest automatic imports"), ...runs) : null,
      el("div", { class: "hint" }, `Below: the Library, on the files added in the last 7 days (${data.added.day} in the last day). Change the filter to see more; every filter, form and action of the Library is here.`));
  }

  const draw = async params => drawLibrary(params || new URLSearchParams(), { id: "imports", title: "Imports", defaultFacet: "Added:last 7 days", top: await watchPanel(),
    subtitle: "What the folder watch brought into the library, and what waits in the import folders. It is the Library page: the same list, filters, forms and actions." });

  const order = Object.entries(VIEWS);
  for (const [id] of order) delete VIEWS[id];
  for (const [id, v] of order) { VIEWS[id] = v; if (id === "library") VIEWS.imports = { name: "Imports", icon: "⇩", draw }; }
})();
