// The Duplicates view: the files that look like one book, a pair (or more) at a time. Each file shows its cover (click it to read),
// its name, where `move` would put it, its size, pages and sharpness; you choose what each one is (the main file, a spare version,
// another version with its own album, or the trash) and press Resolve once every file has an answer. Nothing is changed before that.
// Uses `el`, `api`, `cover`, `size`, `readerDialog`, `komgaButton`, `header`, `render`, `canChange` of app.js and library.js.

const DUP_ACTIONS = [
  ["keep", "Keep", "The main file of the album: the one `move` puts in the collection"],
  ["spare", "Spare version", "Kept, as a spare version of the same album (the spare versions folder)"],
  ["version", "Another version…", "Its own album (N&B, Scénario, a dossier…), linked to the first as a version"],
  ["trash", "Trash", "Moves it to the trash (it can be restored from the Trash page)"],
];
const DUP_PAGE = 20;

async function drawDupes() {
  const mine = ++drawToken;
  if (typeof komgaStatus === "function") komgaStatus();  // starts the background reading of Komga's books, so each file's button answers at once
  const state = { show: "open", why: "", items: [], total: 0, counts: { open: 0, resolved: 0 }, labels: [], scanned: true, loading: false };
  const list = el("div", { class: "dup-list" });
  const bar = el("div", { class: "dup-bar" });
  const more = el("div", { class: "more" });

  async function load(reset) {
    if (state.loading) return;
    state.loading = true;
    try {
      const got = await api("/api/dupes", { params: { state: state.show, why: state.why, offset: reset ? 0 : state.items.length, limit: DUP_PAGE } });
      if (mine !== drawToken) return;
      state.items = reset ? got.items : [...state.items, ...got.items];
      Object.assign(state, { total: got.total, counts: got.counts, labels: got.version_labels, scanned: got.covers_scanned, reasons: got.reasons });
    } finally { state.loading = false; }
    draw();
  }

  function drawBar() {
    const reasons = el("select", { "aria-label": "reason", onchange: e => { state.why = e.target.value; load(true); } },
      el("option", { value: "" }, "every reason"), ...(state.reasons || []).map(r => el("option", { value: r, selected: r === state.why }, r)));
    const resolved = el("input", { type: "checkbox", id: "dup-resolved", checked: state.show !== "open", onchange: e => { state.show = e.target.checked ? "all" : "open"; load(true); } });
    fill(bar,
      el("span", { class: "dup-count" }, `${state.counts.open} to decide`, state.counts.resolved ? ` · ${state.counts.resolved} resolved` : ""),
      reasons,
      el("label", { class: "dup-tick", for: "dup-resolved" }, resolved, " Show the resolved ones"),
      el("button", { type: "button", disabled: !canChange() || !state.counts.open, title: "Identical copies of one album: keep the best, trash the others (a preview first)", onclick: settleIdentical }, "Settle identical copies…"),
      el("button", { type: "button", disabled: !canChange(), title: "Reads the first page of every file once (slow on a big library) so covers that look alike are found", onclick: () => startJob("duplicates-covers", {}) },
        state.scanned ? "Scan new covers" : "Scan covers"));
  }

  async function settleIdentical() {
    const seen = await api("/api/dupes/identical", { method: "POST", body: { preview: true } });
    if (!seen.groups) { alert("No group of identical copies under one album waits for you."); return false; }
    const example = seen.examples[0];
    const text = `${seen.groups} group(s) of identical copies: keep the best file of each and move ${seen.to_trash} to the trash (restorable).\n\nFor example, keep:\n${example.keep}\n\nand trash:\n${example.trash.join("\n")}\n\nGo ahead?`;
    if (!confirm(text)) return false;
    const done = await api("/api/dupes/identical", { method: "POST", body: { preview: false } });
    toast(`${done.trashed} file(s) moved to the trash` + (done.failed.length ? `; ${done.failed.length} group(s) left for you` : ""));
    await load(true);
  }

  function groupCard(item, at) {
    const choice = {};  // file id -> { action, note }
    const noteBox = {}; // file id -> the box for the note of a version
    const files = item.files;
    const common = item.common;
    const title = [common.series, common.volume != null ? "T" + String(common.volume).padStart(2, "0") : common.special, common.title && common.title !== common.series ? common.title : ""].filter(Boolean).join(" · ") || "(different albums)";
    const status = el("div", { class: "dup-status hint" });
    const resolve = el("button", { type: "button", class: "primary", disabled: true, busy: "Resolving…", onclick: async () => {
      const body = { key: item.key, choices: files.map(f => ({ file_id: f.file_id, action: choice[f.file_id].action, note: (noteBox[f.file_id] && noteBox[f.file_id].value || "").trim() })) };
      try {
        const done = await api("/api/dupes/resolve", { method: "POST", body });
        finish(item, `Resolved: ${[done.trashed ? done.trashed + " trashed" : "", done.main ? "1 kept" : "", done.spare ? done.spare + " spare" : "", done.versions ? done.versions + " version(s)" : ""].filter(Boolean).join(", ")}`);
      } catch (e) { status.className = "dup-status err"; status.textContent = e.message; return false; }
    } }, "Resolve");

    // what is missing before Resolve can be pressed (the server checks the same rules again)
    function check() {
      const answered = files.filter(f => choice[f.file_id]);
      let why = "";
      if (answered.length < files.length) why = `${files.length - answered.length} file(s) still need an answer`;
      else if (files.every(f => choice[f.file_id].action === "trash")) why = "at least one file has to stay";
      else {
        const byAlbum = new Map();
        for (const f of files) if (["keep", "spare"].includes(choice[f.file_id].action)) byAlbum.set(f.album_id, [...(byAlbum.get(f.album_id) || []), choice[f.file_id].action]);
        for (const [album, actions] of byAlbum) {
          if (album == null) { if (actions.includes("spare")) why = "a file with no album cannot be a spare version"; continue; }
          if (actions.filter(a => a === "keep").length !== 1) why = "the files that stay on one album need exactly one main file (Keep); the others are spare versions";
        }
        if (!why && files.some(f => choice[f.file_id].action === "version" && f.album_id == null)) why = "a file with no album cannot be a version: match it with an album first";
      }
      resolve.disabled = !!why || !canChange() || item.resolved != null;
      status.className = "dup-status hint";
      status.textContent = !canChange() ? "Changes are not allowed on this server (`api.allow_changes`)." : why;
    }

    const buttons = {};
    function pick(file, action) {
      choice[file.file_id] = { action };
      for (const [a, b] of Object.entries(buttons[file.file_id])) b.classList.toggle("on", a === action);
      if (noteBox[file.file_id]) noteBox[file.file_id].hidden = action !== "version";
      check();
    }
    const column = file => {
      buttons[file.file_id] = {};
      const choices = el("div", { class: "dup-choices", role: "group", "aria-label": "what is " + file.name }, DUP_ACTIONS.map(([action, text, help]) => {
        const b = el("button", { type: "button", class: "dup-choice " + action, title: help, "aria-pressed": "false", disabled: item.resolved != null, onclick: () => pick(file, action) }, text);
        buttons[file.file_id][action] = b;
        return b;
      }));
      noteBox[file.file_id] = el("input", { type: "text", class: "dup-note", hidden: true, placeholder: "N&B, Scénario…", list: "dup-labels-" + at, "aria-label": "what sets it apart" });
      const best = item.suggest.file_id === file.file_id;
      return el("div", { class: "dup-file" + (best && files.length > 1 ? " best" : "") },
        el("div", { class: "thumb" }, cover(`/api/files/${file.file_id}/cover?width=360`, file.name),
          el("button", { type: "button", class: "read-over", title: "Read this file", "aria-label": "Read " + file.name, onclick: () => readerDialog({ file_id: file.file_id, name: file.name }) },
            el("span", { class: "ro-icon", "aria-hidden": "true" }, "▶"), el("span", { class: "ro-text" }, " Read"))),
        el("div", { class: "dup-tags" }, best ? el("span", { class: "tag ok", title: item.suggest.reason }, "★ suggested") : null,
          file.damaged ? el("span", { class: "tag bad" }, "damaged") : null, file.spare ? el("span", { class: "tag" }, "spare now") : null,
          !file.exists ? el("span", { class: "tag bad" }, "not on the disk") : null),
        el("div", { class: "dup-name" }, file.name),
        el("div", { class: "dup-facts" }, [file.format.toUpperCase(), file.pages != null ? file.pages + " pages" : "pages ?", size(file.size), file.quality].filter(Boolean).join(" · ")),
        el("div", { class: "dup-path", title: file.path }, el("b", {}, "now "), file.where),
        file.dest ? el("div", { class: "dup-path", title: file.dest }, el("b", {}, "goes to "), file.dest) : null,
        el("div", { class: "dup-tools" }, komgaButton(file.file_id),
          el("a", { class: "btn", href: `#/library?file=${file.file_id}`, target: "_blank", rel: "noopener", title: "Opens the file in the Library: its card has Match with a different album…" }, "Wrong album…")),
        choices, noteBox[file.file_id]);
    };

    const reasonText = item.reasons.join(" + ");
    const relationText = ({ identical: "the very same bytes: a true duplicate", "same book": "same page count and cover: the same book", "probably the same book": "same page count (covers not compared)", different: "different page count or cover: perhaps another version, or not a duplicate" })[item.relation] || "";
    const card = el("section", { class: "panel dup-card" + (item.resolved ? " done" : ""), id: "dup-" + item.key },
      el("header", { class: "dup-head" },
        el("div", {}, el("h2", {}, title), el("div", { class: "hint" }, `${reasonText} — ${relationText}`)),
        el("span", { class: "tag" }, `${at + 1} of ${state.total}`), item.resolved ? el("span", { class: "tag ok" }, "resolved: " + item.resolved.how) : null),
      el("datalist", { id: "dup-labels-" + at }, state.labels.map(l => el("option", { value: l }))),
      el("div", { class: "dup-files", style: `--n:${files.length}` }, files.map(column)),
      item.resolved ? el("div", { class: "dup-foot" },
        el("button", { type: "button", disabled: !canChange(), onclick: async () => { await api("/api/dupes/reopen", { method: "POST", body: { key: item.key } }); await load(true); } }, "Decide again"))
      : el("div", { class: "dup-foot" },
        el("button", { type: "button", title: item.suggest.reason, onclick: () => { for (const f of files) pick(f, f.file_id === item.suggest.file_id ? "keep" : (item.relation === "identical" ? "trash" : "spare")); } }, "Use the suggestion"),
        el("button", { type: "button", disabled: !canChange(), title: "These are different books (or fine as they are): they are not listed again", busy: "Saving…", onclick: async () => {
          try { await api("/api/dupes/dismiss", { method: "POST", body: { key: item.key, how: "not a duplicate" } }); finish(item, "Marked as not a duplicate"); }
          catch (e) { status.className = "dup-status err"; status.textContent = e.message; return false; } } }, "Not a duplicate"),
        resolve, status));
    if (!item.resolved) check();
    return card;
  }

  // a decided pair leaves the list (the next one comes up); in "show resolved" it stays, marked
  async function finish(item, text) {
    toast(text);
    refreshBadge();
    const at = state.items.indexOf(item);
    if (state.show === "open") {
      state.items.splice(at, 1);
      state.total -= 1; state.counts.open -= 1; state.counts.resolved += 1;
      draw();
      const next = document.getElementById("dup-" + (state.items[at] || {}).key);
      if (next) next.scrollIntoView({ block: "start", behavior: "smooth" });
      if (state.items.length < DUP_PAGE && state.items.length < state.total) await load(false);
    } else await load(true);
  }

  function draw() {
    drawBar();
    const shown = state.items.map((item, at) => groupCard(item, at));
    fill(list, shown.length ? shown : el("div", { class: "panel" }, state.show === "open"
      ? (state.counts.resolved ? "Nothing left to decide. Tick “Show the resolved ones” to look at them again." : "No duplicates found. Use Scan covers to also look for first pages that look alike.")
      : "Nothing here."));
    fill(more, state.items.length < state.total ? el("button", { type: "button", onclick: () => load(false) }, `Show more (${state.total - state.items.length})`) : null);
  }

  render(...header("Duplicates", "The same book in several files. Choose what each file is, then press Resolve: nothing changes before that. A file you trash goes to the trash and can be restored."), bar, list, more);
  await load(true);
}
