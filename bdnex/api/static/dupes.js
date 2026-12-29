// The Duplicates view: the files that look like one book, a pair (or more) at a time. Each file shows its cover (click it to read),
// its name, where `move` would put it, its size, pages and sharpness; you choose what each one is (the main file, a spare version,
// another version with its own album, or the trash) and press Resolve once every file has an answer. Nothing is changed before that.
// *Match with an album…* and *Edit…* open the Library's own dialogs on top of this page (`libraryDialogs`, library.js); when one is
// closed only the card it was opened for is read again, and it goes away when its files are not a duplicate any more.
// Uses `el`, `api`, `cover`, `size`, `readerDialog`, `komgaButton`, `header`, `render`, `canChange`, `toast` of app.js and library.js.

const DUP_ACTIONS = [
  ["keep", "Keep", "The main file of the album: the one `move` puts in the collection"],
  ["spare", "Spare version", "Kept, as a spare version of the same album (the spare versions folder)"],
  ["version", "Another version…", "Its own album (N&B, Scénario, a dossier…), linked to the first as a version"],
  ["trash", "Trash", "Moves it to the trash (it can be restored from the Trash page)"],
  ["unlink", "Unlink", "Not this album: the file stays where it is, with no album (the Review page and the Library list it, to match it again)"],
];
const DUP_PAGE = 20;
const DUP_RELATION = { identical: "the very same bytes: a true duplicate", "same book": "same page count and cover: the same book",
  "probably the same book": "same page count (covers not compared)", different: "different page count or cover: perhaps another version, or not a duplicate" };

// Compare (`compareFilesDialog`: the Review page has its own `compareDialog`): the files of one group open at the same time, side by side, and one control turns the page of all of them (as the reader does for one
// file). A file with fewer pages shows "end" once the others go on. Up to four files; a phone shows two across, the rest below.
const COMPARE_MAX = 4;
function compareFilesDialog(files, title) {
  const dialog = $("#dialog");
  const shown = files.slice(0, COMPARE_MAX);
  let page = 1, token_ = 0;
  const headers = () => ({ "X-Bdnex-Page": "1", ...(token ? { Authorization: "Bearer " + token } : {}) });
  const width = shown.length > 2 ? 700 : 1000;
  const cache = new Map();  // "file@n" -> Promise<{ url, total }>
  const load = (file, n) => {
    const key = file.file_id + "@" + n;
    if (!cache.has(key)) {
      cache.set(key, fetch(`/api/files/${file.file_id}/page/${n}?width=${width}`, { headers: headers() }).then(async r => {
        if (!r.ok) { let m = r.statusText; try { m = (await r.json()).detail || m; } catch (e) { /* not JSON */ } throw new Error(m); }
        return { url: URL.createObjectURL(await r.blob()), total: Number(r.headers.get("X-Page-Count")) || file.pages || 0 };
      }));
      cache.get(key).catch(() => cache.delete(key));  // (a page that failed is asked again the next time)
      if (cache.size > 60) { const old = cache.keys().next().value; cache.get(old).then(v => URL.revokeObjectURL(v.url), () => 0); cache.delete(old); }
    }
    return cache.get(key);
  };
  const most = Math.max(...shown.map(f => f.pages || 0), 1);
  const message = el("p", { class: "err", role: "alert" });
  const number = el("input", { type: "number", min: "1", value: "1", "aria-label": "page number", class: "reader-n", onchange: () => go(Number(number.value) || 1) });
  const ranger = pageRange(n => go(n));
  const prev = el("button", { type: "button", "aria-label": "previous page", onclick: () => go(page - 1) }, "◀");
  const next = el("button", { type: "button", "aria-label": "next page", onclick: () => go(page + 1) }, "▶");
  const columns = shown.map(file => {
    const img = el("img", { class: "reader-page", alt: "page of " + file.name, draggable: "false" });
    const end = el("div", { class: "cmp-end hint", hidden: true }, "end: this file has no page here");
    const state = el("div", { class: "cmp-state hint" });
    const stage = el("div", { class: "cmp-stage reader-stage pic-frame" }, img, end);  // (a frame: it shows a wheel while this file's page loads)
    return { file, img, end, state, stage, node: el("div", { class: "cmp-col" },
      el("div", { class: "cmp-name", title: file.path }, file.damaged ? [brokenMark(), " "] : null, file.name),
      file.damaged ? el("div", { class: "tag bad" }, "damaged: its pages may be missing or unreadable") : null,
      el("div", { class: "hint" }, [file.pages != null ? file.pages + " pages" : "", size(file.size), file.quality].filter(Boolean).join(" · ")),
      stage, state) };
  });
  const go = n => { page = Math.max(1, Math.min(most, n)); draw(); };
  const draw = () => {
    const mine = ++token_;
    number.value = String(page); prev.disabled = page <= 1; next.disabled = page >= most; ranger.set(page, most);
    message.textContent = "";
    for (const c of columns) {
      const total = c.file.pages || 0;
      const past = total && page > total;
      c.end.hidden = !past; c.img.hidden = !!past; c.state.textContent = past ? "" : `page ${page} of ${total || "?"}`;
      if (past) { c.stage.classList.remove("loading"); continue; }
      c.stage.classList.add("loading");  // the wheel, over the page that was there, until this file's new page is drawn
      load(c.file, page).then(async v => { if (mine === token_) { c.img.src = v.url; c.img.hidden = false; await c.img.decode().catch(() => 0); if (mine === token_) c.stage.classList.remove("loading"); } },
        e => { if (mine === token_) { c.stage.classList.remove("loading"); c.img.removeAttribute("src"); message.textContent = `${c.file.name}: ${e.message}`; } });
      if (page < (total || most)) load(c.file, page + 1).catch(() => 0);  // the next page is ready when you turn
    }
  };
  let startX = null;
  const touch = el("div", { class: "cmp-grid", style: `--n:${shown.length}` }, columns.map(c => c.node));
  touch.addEventListener("touchstart", e => { startX = e.touches[0].clientX; }, { passive: true });
  touch.addEventListener("touchend", e => { if (startX == null) return; const dx = e.changedTouches[0].clientX - startX; startX = null; if (Math.abs(dx) > 60) go(page + (dx < 0 ? 1 : -1)); });
  const keys = e => {
    if (e.target === number || e.target === ranger.range) return;
    if (e.key === "ArrowLeft") go(page - 1); else if (e.key === "ArrowRight" || e.key === " ") { e.preventDefault(); go(page + 1); }
    else if (e.key === "Home") go(1); else if (e.key === "End") go(most);
  };
  dialog.classList.add("reader", "compare");
  dialog.addEventListener("close", () => { dialog.classList.remove("reader", "compare"); for (const p of cache.values()) p.then(v => URL.revokeObjectURL(v.url), () => 0); cache.clear(); }, { once: true });
  dialog.replaceChildren(el("button", { class: "d-close", "aria-label": "close", onclick: () => dialog.close() }, "×"),
    el("div", { class: "reader-box", tabindex: "-1", id: "reader-box", onkeydown: keys },
      el("h2", { class: "reader-title" }, "Compare: " + title + (files.length > shown.length ? ` (the first ${shown.length} of ${files.length} files)` : "")), message, touch,
      el("div", { class: "row d-actions reader-bar" }, prev, number, el("span", { class: "hint" }, `of ${most}`), next, ranger.range, ranger.label)));
  if (!dialog.open) dialog.showModal();
  $("#reader-box").focus();
  draw();
}

// Is the match right? The fields where a file's own tags (ComicInfo: series, title, number, year, publisher, writer) disagree with the album it is linked to:
// [[field, what the file says, what the album says]]. The same rule as the Review page's table (nothing is said when one side is empty, or one contains the other).
const dupPlain = v => String(v ?? "").toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "").replace(/[^a-z0-9]+/g, " ").trim();
function tagsDisagree(file) {
  const says = file.says || {}, a = file.album;
  if (!a) return [];
  return [["Series", says.Series, a.series], ["Title", says.Title, a.title], ["Number", says.Number, a.volume], ["Year", says.Year, a.year], ["Publisher", says.Publisher, a.publisher], ["Writer", says.Writer, a.authors]]
    .filter(([, mine, theirs]) => mine != null && mine !== "" && theirs != null && theirs !== "" && dupPlain(mine) !== dupPlain(theirs)
      && !dupPlain(theirs).includes(dupPlain(mine)) && !dupPlain(mine).includes(dupPlain(theirs)));
}
const dupAlbumLabel = a => [a.series, a.volume != null ? "T" + String(a.volume).padStart(2, "0") : a.special, a.title && a.title !== a.series ? a.title : ""].filter(Boolean).join(" · ");

// The AI of this page (library/dupes_ai.py): a button that asks it about the copies (a task: no file changes), the prompt beside it, and the list of what it
// said, where you untick what you do not want and confirm. Only then do files go to the trash.
const dupPrice = cost => cost < 0.01 ? "less than $0.01" : `about $${cost.toFixed(2)}`;
function aiPanel(changed, gone) {
  const status = el("p", { class: "hint", role: "status" }), words = el("div", { class: "dup-ai-words", hidden: true });
  const node = el("div", { class: "panel dup-ai" });
  let now = null;
  const show = el("button", { type: "button", "aria-expanded": "false", onclick: () => { words.hidden = !words.hidden; show.textContent = words.hidden ? "Show prompt" : "Hide prompt"; show.setAttribute("aria-expanded", String(!words.hidden)); } }, "Show prompt");
  const ask = el("button", { type: "button", class: "primary", busy: "Starting…", onclick: async () => {
    if (now.off) { alert("The AI cannot be asked: " + now.off); return; }
    if (!now.to_ask) { if (now.ready.length) answers(); else toast("There is no group left for the AI: the others are for you to decide."); return; }
    if (!await askYes(`Ask ${AI_NAMES[now.provider]} (${now.model}) about ${now.to_ask} group(s) of copies in the whole library?\n\nIt costs ${dupPrice(now.cost)}, and stops at $${now.max_cost}. The names, tags and sizes of the files are sent, no picture. No file is changed: you get a list to confirm.`, "Ask the AI")) return;
    let job;
    try { job = await api("/api/jobs", { method: "POST", body: { command: "duplicates-ai", preview: false, queue: true } }); } catch (e) { alert(e.message); return; }
    ask.disabled = true;
    const link = () => el("a", { href: "#/tasks?job=" + job.id }, "See the task");
    status.replaceChildren(el("span", { class: "spin small", "aria-hidden": "true" }), " The AI is looking at the copies… ", link());
    waitForJob(job.id, { stop: gone }).then(async done => {
      if (gone()) return;
      ask.disabled = false;
      await draw();
      if (!done || done.status !== "done") status.replaceChildren("The AI did not finish: ", ((done && done.lines) || []).slice(-1)[0] || "", " ", link());
      else if (now.ready.length) answers();
    });
  } }, "✨ Resolve with AI…");
  function answers() {
    const ticks = new Map(now.ready.map(g => [g.key, el("input", { type: "checkbox", checked: true, onchange: () => count() })]));
    const chosen = () => [...ticks].filter(([, t]) => t.checked).map(([key]) => key);
    const message = el("p", { class: "err", role: "alert" });
    const go = el("button", { type: "button", class: "danger", busy: "Moving…", onclick: async () => {
      try {
        const done = await api("/api/dupes/ai/apply", { method: "POST", body: { keys: chosen() } });
        box.close();
        toast(`${done.trashed} file(s) moved to the trash, ${done.groups} group(s) resolved` + (done.failed.length ? `; ${done.failed.length} left for you: ${done.failed[0]}` : ""));
        await draw(); await changed();
      } catch (e) { message.textContent = e.message; }
    } });
    const count = () => {
      const keys = new Set(chosen()), files = now.ready.filter(g => keys.has(g.key)).reduce((n, g) => n + g.trash.length, 0);
      go.textContent = `Keep the best, move ${files} to the trash`; go.disabled = !files || !canChange();
    };
    const box = el("dialog", { class: "dup-ai-list", "aria-label": "What the AI says" }, el("h2", {}, "✨ What the AI says"),
      el("p", { class: "hint" }, "Untick a group to leave it for yourself. The files can be restored from the Trash page."),
      el("div", { class: "dup-ai-groups" }, now.ready.map(g => el("label", { class: "dup-ai-group" }, ticks.get(g.key), el("div", {}, el("b", {}, g.title),
        el("div", { class: "dup-ai-keep" }, "keep ", g.keep, el("span", { class: "hint" }, ` (${g.reason})`)), g.trash.map(name => el("div", { class: "dup-ai-trash" }, "trash ", name)),
        el("div", { class: "hint" }, (g.by === "model" ? "✨ " : "") + g.why))))), message,
      el("div", { class: "row ask-actions" }, go, el("button", { type: "button", autofocus: true, onclick: () => box.close() }, "Close")));
    box.addEventListener("close", () => box.remove());
    document.body.append(box);
    count();
    box.showModal();
  }
  async function draw() {
    try { now = await api("/api/dupes/ai"); } catch (e) { node.replaceChildren(el("p", { class: "hint" }, "✨ AI: " + e.message)); return; }
    words.replaceChildren(el("b", {}, "What bdnex does by itself"), el("ul", {}, now.rules.map(r => el("li", {}, r))), el("b", {}, "What the AI is told"), el("pre", { class: "log ai-words" }, now.prompt),
      el("p", { class: "hint" }, "Your own advice to it is on the ", el("a", { href: "#/ai" }, "AI page"), "."));
    const waiting = now.ready.length, left = Object.entries(now.yours);
    const yours = left.length ? ` ${left.reduce((n, [, many]) => n + many, 0)} other(s) are for you to decide: ${left.map(([why, many]) => `${many} ${why}`).join(", ")}.` : "";
    ask.disabled = !canChange();
    status.replaceChildren(...(now.off ? ["The AI is off. ", el("a", { href: "#/ai" }, "Set it up")]
      : [`${now.to_ask} group(s) to ask about` + (now.to_ask ? `, ${dupPrice(now.cost)}` : "") + `. You confirm a list before anything moves.${yours}`]));
    fill(node, el("div", { class: "row" }, ask, show, waiting ? el("button", { type: "button", onclick: answers }, `See its ${waiting} answer(s)…`) : null, status), words);
  }
  draw();
  return node;
}

// A file's score out of 100 beside the others of its group (versions.py), with the points it is made of; a file that is out says why instead.
function dupScore(file, best) {
  const score = file.score;
  if (!score) return null;
  if (score.total == null) return el("div", { class: "dup-score out" }, "not suggested: " + score.out);
  const parts = Object.entries(score.parts).map(([name, [points, most]]) => `${name} ${points}/${most}`).join(" · ");
  return el("div", { class: "dup-score" + (best ? " best" : ""), title: "The points for each thing, against the best file of this group" }, el("b", {}, `score ${score.total}`), el("span", { class: "hint" }, " " + parts));
}

async function drawDupes() {
  const mine = ++drawToken;
  if (typeof komgaStatus === "function") komgaStatus();  // starts the background reading of Komga's books, so each file's button answers at once
  const album = (/[?&]album=(\d+)/.exec(location.hash) || [])[1] || null;  // `#/dupes?album=ID`: a file card's "look at them here": only that album's groups, the decided ones too
  const view = new URLSearchParams(location.hash.split("?")[1] || "");  // `#/dupes?folder=…&facet=…&q=…&scope=…`: only the Library view they were opened from
  for (const key of ["album", "staged", "file"]) view.delete(key);
  const inView = [...view.keys()].length > 0;
  const state = { show: album ? "all" : "open", why: "", album, view, staged: /[?&]staged=1/.test(location.hash), editions: false, items: [], total: 0, counts: { open: 0, resolved: 0 }, labels: [], remembered: [], scanned: true, loading: false, pending: new Set() };
  const list = el("div", { class: "dup-list" });
  const bar = el("div", { class: "dup-bar" });
  const ai = aiPanel(() => load(true), () => !list.isConnected);
  const more = el("div", { class: "more" });
  autoLoad(more);
  const status = el("p", { class: "hint dup-note-top" });
  document.addEventListener("bdnex:version-labels", function follow(e) {  // a name remembered or forgotten: the cards built from now on offer it too
    if (!list.isConnected) { document.removeEventListener("bdnex:version-labels", follow); return; }
    state.labels = e.detail.labels; state.remembered = e.detail.remembered;
  });
  const nodes = new Map();  // item -> its card (a card is replaced or removed alone: the answers staged on the others stay)
  let asked = null;         // the group a Library dialog was opened for

  // ---------------------------------------------------------------- the Library's dialogs, on top of this page
  async function follow(id, text) {  // a change queued behind a running task: say where it is, read the card again when it ends
    const job = await waitForJob(id, { stop: () => !list.isConnected, onLook: now => {
      status.className = "hint warn";
      status.replaceChildren(now.status === "queued" ? `${text}: waiting for the running task to end, then it is done by itself. ` : `${text}: going on… `, el("a", { href: "#/tasks?job=" + id }, "the queue"));
    } });
    if (!job) return;
    status.className = job.status === "done" ? "hint ok" : "hint warn";
    status.replaceChildren(job.status === "done" ? `✓ ${text}: done. ` : `${text}: it did not finish (${job.status}). `, el("a", { href: "#/tasks?job=" + id }, "See the task"));
    if (job.status === "done" && job.result && job.result.job) follow(job.result.job, "Reading the album pages");
    if (asked) await refreshGroup(asked);
  }
  const hostState = { items: [], ticked: new Set(), current: null };  // (`items` names the files of the dialog: the files of the group it was opened for)
  const dialogs = libraryDialogs({
    state: hostState, status,
    reloadAll: async () => { if (asked) await refreshGroup(asked); },
    drawTable() {}, drawBar() {}, followOperation: follow, followJob: id => follow(id, "Reading the album pages"),
  });
  const openDialog = (item, file, which) => {
    asked = item;
    hostState.items = item.files.map(f => ({ file_id: f.file_id, name: f.name }));
    status.textContent = "";
    return dialogs[which]([file.file_id]);
  };

  // ---------------------------------------------------------------- reading the list
  // The one request for the groups (the page, and the recount of the bar): the filters of the bar AND the Library view this page was opened from
  // (its folders, filters, search, window). A second copy of this list is how a count once ignored the search.
  const listing = (offset, limit) => api("/api/dupes?" + new URLSearchParams([...state.view.getAll("folder").map(f => ["folder", f]), ...state.view.getAll("facet").map(f => ["facet", f])]),
    { params: { state: state.show, why: state.why, editions: state.editions ? "true" : "false", staged: state.staged ? "true" : "", album: state.album || "",
      q: state.view.get("q") || "", scope: state.view.get("scope") || "", virtual: state.view.get("virtual") || "", offset, limit } });
  async function load(reset) {
    if (state.loading) return;
    state.loading = true;
    try {
      const got = await listing(reset ? 0 : state.items.length, DUP_PAGE);
      if (mine !== drawToken) return;
      const before = state.items.length;
      // (a decision queued behind a running task is not done yet: the server still lists its group, which must not come back to be decided a second time)
      const fresh = got.items.filter(i => !state.pending.has(i.key) && (reset || !state.items.some(x => x.key === i.key)));
      state.items = reset ? fresh : [...state.items, ...fresh];
      Object.assign(state, { total: Math.max(0, got.total - state.pending.size), counts: got.counts, labels: got.version_labels, remembered: got.version_labels_remembered || [], scanned: got.covers_scanned, reasons: got.reasons });
      if (!reset && before) {  // "show more": the new cards are added, the answers staged on the ones above stay
        fresh.forEach((item, i) => list.append(groupCard(item, before + i)));
        drawBar();
        fill(more, state.items.length < state.total ? el("button", { type: "button", onclick: () => load(false) }, `Show more (${state.total - state.items.length})`) : null);
        return;
      }
    } finally { state.loading = false; }
    draw();
  }

  function viewText() {  // what the view was, in a few words
    const parts = [...state.view.getAll("folder").map(f => f || "the top folder"), ...state.view.getAll("facet"), state.view.get("q") ? `search “${state.view.get("q")}”` : "", state.view.get("scope") || ""].filter(Boolean);
    return parts.length > 3 ? `${parts.slice(0, 3).join(", ")} and ${parts.length - 3} more` : parts.join(", ") || "a view of the Library";
  }
  function drawBar() {
    const reasons = el("select", { "aria-label": "reason", onchange: e => { state.why = e.target.value; load(true); } },
      el("option", { value: "" }, "every reason"), ...(state.reasons || []).map(r => el("option", { value: r, selected: r === state.why }, r)));
    const resolved = el("input", { type: "checkbox", id: "dup-resolved", checked: state.show !== "open", onchange: e => { state.show = e.target.checked ? "all" : "open"; load(true); } });
    fill(bar,
      inView ? el("span", { class: "dup-album" }, el("b", {}, "This view only"), ` · ${viewText()} · `, el("a", { href: "#/dupes" }, "the whole library")) : null,
      state.album ? el("span", { class: "dup-album" }, el("b", {}, "One album only"), " · ", el("a", { href: "#/dupes" }, "all the albums")) : null,
      el("span", { class: "dup-count" }, `${state.counts.open} to decide`, state.counts.resolved ? ` · ${state.counts.resolved} resolved` : ""),
      reasons,
      el("label", { class: "dup-tick", for: "dup-staged", title: "Only the pairs with a file the watch imported that waits in the holding folder" },
        el("input", { type: "checkbox", id: "dup-staged", checked: state.staged, onchange: e => { state.staged = e.target.checked; load(true); } }), " Only the imported files waiting for your check"),
      el("label", { class: "dup-tick", for: "dup-resolved" }, resolved, " Show the resolved ones"),
      el("label", { class: "dup-tick", for: "dup-editions", title: "Two files you chose different editions for (the original and a reprint) are two books: they are not listed unless you tick this" },
        el("input", { type: "checkbox", id: "dup-editions", checked: !!state.editions, onchange: e => { state.editions = e.target.checked; load(true); } }), " Include different editions"),
      el("button", { type: "button", disabled: !canChange() || !state.counts.open, title: "Identical copies of one album: keep the best, trash the others (a preview first)", onclick: settleIdentical }, "Settle identical copies…"),
      el("button", { type: "button", disabled: !canChange(), title: "Reads the first page of every file once (slow on a big library) so covers that look alike are found", onclick: () => startJob("duplicates-covers", {}) },
        state.scanned ? "Scan new covers" : "Scan covers"));
  }

  async function settleIdentical() {
    const seen = await api("/api/dupes/identical", { method: "POST", body: { preview: true } });
    if (!seen.groups) { alert("No group of identical copies under one album waits for you."); return false; }
    const example = seen.examples[0];
    const text = `${seen.groups} group(s) of identical copies: keep the best file of each and move ${seen.to_trash} to the trash (restorable).\n\nFor example, keep:\n${example.keep}\n\nand trash:\n${example.trash.join("\n")}\n\nGo ahead?`;
    if (!await askYes(text, "Go ahead", true)) return false;
    const done = await api("/api/dupes/identical", { method: "POST", body: { preview: false } });
    toast(`${done.trashed} file(s) moved to the trash` + (done.failed.length ? `; ${done.failed.length} group(s) left for you` : ""));
    await load(true);
  }

  // ---------------------------------------------------------------- one card
  function groupCard(item, at) {
    const choice = {};  // file id -> { action }
    const versionOf = {}; // file id -> the choice of the name of its version (shown when the answer is "Another version…")
    const files = item.files;
    const alone = files.length === 1;  // a spare file nothing else holds the album of
    const common = item.common;
    const different = common.album_id != null && !common.same_album;  // linked to different albums: each file says its own below
    const title = different ? "Linked to different albums" : (dupAlbumLabel(common) || files[0].name);
    const metaLine = !different ? [common.authors, common.publisher, common.year].filter(Boolean).join(" · ") : "";
    const note = el("div", { class: "dup-status hint" });
    const fail = e => { note.className = "dup-status err"; note.textContent = e.message; return false; };
    const resolve = el("button", { type: "button", class: "primary", disabled: true, busy: "Resolving…", onclick: async () => {
      const body = { key: item.key, choices: files.map(f => ({ file_id: f.file_id, action: choice[f.file_id].action, note: choice[f.file_id].action === "version" ? versionOf[f.file_id].value() : "" })) };
      try {
        const done = await api("/api/dupes/resolve", { method: "POST", body });
        if (done.queued) { queuedDecision(item, done.queued, "Decision"); return; }  // a task is running: it is done when the task ends
        for (const f of files) if (choice[f.file_id].action === "version") await versionOf[f.file_id].keep();  // a new name: kept for next time when asked
        finish(item, `Resolved: ${[done.trashed ? done.trashed + " trashed" : "", done.main ? "1 kept" : "", done.spare ? done.spare + " spare" : "", done.versions ? done.versions + " version(s)" : "", done.unlinked ? done.unlinked + " unlinked" : ""].filter(Boolean).join(", ")}`);
      } catch (e) { return fail(e); }
    } }, alone ? "Make it the main file" : "Resolve");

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
        if (!why && files.some(f => choice[f.file_id].action === "version" && !versionOf[f.file_id].value())) why = "name the version (choose a name, or type another)";
      }
      resolve.disabled = !!why || !canChange() || item.resolved != null;
      note.className = "dup-status hint";
      note.textContent = !canChange() ? "Changes are not allowed on this server (`api.allow_changes`)." : why;
    }

    const buttons = {};
    const show = (file, action) => {  // which button of the file is pressed (none: it has no answer yet)
      for (const [a, b] of Object.entries(buttons[file.file_id])) { b.classList.toggle("on", a === action); b.setAttribute("aria-pressed", String(a === action)); }
      if (versionOf[file.file_id]) versionOf[file.file_id].node.hidden = action !== "version";
    };
    function pick(file, action) {
      choice[file.file_id] = { action };
      // one main file per album: pressing Keep on another file of the same album lets go of the first (it needs a new answer)
      if (action === "keep" && file.album_id != null) {
        for (const other of files) if (other !== file && other.album_id === file.album_id && choice[other.file_id] && choice[other.file_id].action === "keep") { delete choice[other.file_id]; show(other, null); }
      }
      show(file, action);
      check();
    }
    // a second press on the button that is pressed takes the answer back (the file has no answer again)
    function toggle(file, action) {
      if (choice[file.file_id] && choice[file.file_id].action === action) { delete choice[file.file_id]; show(file, null); check(); } else pick(file, action);
    }
    const column = file => {
      buttons[file.file_id] = {};
      const offered = alone ? [["keep", "Make it the main file", "It is the only file of its album: it goes with the album, not in the spare versions folder"], DUP_ACTIONS.find(a => a[0] === "unlink")] : DUP_ACTIONS;
      const offeredHere = file.album_id == null ? offered.filter(a => a[0] !== "unlink") : offered;  // a file with no album has none to leave
      const choices = el("div", { class: "dup-choices", role: "group", "aria-label": "what is " + file.name }, offeredHere.map(([action, text, help]) => {
        const b = el("button", { type: "button", class: "dup-choice " + action, title: help, "aria-pressed": "false", disabled: item.resolved != null, onclick: () => toggle(file, action) }, text);
        buttons[file.file_id][action] = b;
        return b;
      }));
      const control = versionControl({ labels: state.labels, remembered: state.remembered, none: "(choose the name of the version)", base: common.title || common.series || "" });
      control.node.hidden = true;
      control.select.addEventListener("change", check); control.name.addEventListener("input", check);
      versionOf[file.file_id] = control;
      const best = item.suggest.file_id === file.file_id;
      return el("div", { class: "dup-file" + (best && files.length > 1 ? " best" : "") },
        el("div", { class: "thumb" }, cover(`/api/files/${file.file_id}/cover?width=360`, file.name),
          el("button", { type: "button", class: "read-over", title: "Read this file", "aria-label": "Read " + file.name, onclick: () => readerDialog({ file_id: file.file_id, name: file.name }) },
            el("span", { class: "ro-icon", "aria-hidden": "true" }, "▶"), el("span", { class: "ro-text" }, " Read"))),
        el("div", { class: "dup-tags" }, best && files.length > 1 ? el("span", { class: "tag ok", title: item.suggest.reason }, "★ suggested") : null,
          file.damaged ? el("span", { class: "tag bad" }, brokenMark(), " damaged") : null, file.spare ? el("span", { class: "tag" }, "spare now") : null,
          !file.exists ? el("span", { class: "tag bad" }, "not on the disk") : null),
        el("div", { class: "dup-name" }, file.name),
        different && file.album ? el("div", { class: "dup-album" }, el("b", {}, "album "), dupAlbumLabel(file.album), file.album.authors ? el("div", { class: "hint" }, file.album.authors) : null) : null,
        (() => {  // is this file really this album? what its own tags say, against the album
          const bad = tagsDisagree(file);
          if (bad.length) return el("div", { class: "dup-says bad", title: "The tags written inside the file disagree with the album it is linked to: check the match" },
            "⚠ its own tags say: " + bad.map(([name, mine, theirs]) => `${name} “${mine}” (the album: ${theirs})`).join(" · "));
          return file.album && Object.keys(file.says || {}).length ? el("div", { class: "dup-says ok", title: "What the file's own tags say matches the album" }, "✓ its own tags agree with the album") : null;
        })(),
        el("div", { class: "dup-facts" }, formatBadge(file.format), " " + [file.pages != null ? file.pages + " pages" : "pages ?", size(file.size), file.quality].filter(Boolean).join(" · ")),
        files.length > 1 ? dupScore(file, best) : null,
        el("div", { class: "dup-path", title: file.path }, el("b", {}, "now "), file.where),
        file.dest ? el("div", { class: "dup-path", title: file.dest }, el("b", {}, "goes to "), file.dest) : null,
        el("div", { class: "dup-tools" }, komgaButton(file.file_id),
          el("button", { type: "button", disabled: !canChange(), title: "The Library's dialog to choose this file's album, on top of this page", onclick: () => openDialog(item, file, "linkDialog") }, "Match with an album…"),
          el("button", { type: "button", disabled: !canChange(), title: "The Library's form for this file: every field, kind, volume", onclick: () => openDialog(item, file, "bulkDialog") }, "Edit…")),
        choices, versionOf[file.file_id].node);
    };

    const relationText = alone ? "marked as a spare version, but no other file holds this album: `move` would put the only copy in the spare versions folder" : (DUP_RELATION[item.relation] || "");
    const card = el("section", { class: "panel dup-card" + (item.resolved ? " done" : ""), id: "dup-" + item.key },
      el("header", { class: "dup-head" },
        el("div", {}, el("h2", {}, title), metaLine ? el("div", { class: "dup-meta" }, metaLine) : null, el("div", { class: "hint" }, rich(`${item.reasons.join(" + ")} — ${relationText}`)),
          alone ? null : el("div", { class: "dup-why" }, el("b", {}, "★ " + (files.find(f => f.file_id === item.suggest.file_id) || {}).name), ": " + item.suggest.reason,
            item.suggest.close ? el("span", { class: "dup-close" }, " Close call: compare them before you choose.") : null)),
        el("div", { class: "dup-head-tools" }, files.length > 1 ? el("button", { type: "button", class: "dup-compare", title: "Open the files side by side, one control turns the page of all of them",
          onclick: () => compareFilesDialog(files, title) }, el("span", { "aria-hidden": "true" }, "📖"), " Compare") : null,
          item.resolved ? el("span", { class: "tag ok" }, "resolved: " + item.resolved.how) : null)),
      el("div", { class: "dup-files", style: `--n:${files.length}` }, files.map(column)),
      item.resolved ? el("div", { class: "dup-foot" },
        el("button", { type: "button", disabled: !canChange(), onclick: async () => { const got = await api("/api/dupes/reopen", { method: "POST", body: { key: item.key } }); if (got.queued) queuedDecision(item, got.queued, "Answer"); else await load(true); } }, "Decide again"))
      : el("div", { class: "dup-foot" },
        alone ? null : el("button", { type: "button", title: "Keeps the ★ file and marks the other copies of the same edition for the trash (nothing is done before you press Resolve). A file of another album is left for you to answer",
          onclick: () => { for (const f of files) { delete choice[f.file_id]; show(f, null); } for (const f of files) if (f.advice) pick(f, f.advice); check(); } }, "Use the suggestion"),
        el("button", { type: "button", disabled: !canChange(), title: alone ? "Leave it a spare version as it is: it is not listed again" : "These are different books (or fine as they are): they are not listed again", busy: "Saving…", onclick: async () => {
          try {
            const got = await api("/api/dupes/dismiss", { method: "POST", body: { key: item.key, how: alone ? "kept as they are" : "not a duplicate" } });
            if (got.queued) queuedDecision(item, got.queued, "Answer"); else finish(item, alone ? "Left as it is" : "Marked as not a duplicate");
          }
          catch (e) { return fail(e); } } }, alone ? "Leave it as it is" : "Not a duplicate"),
        resolve, note));
    if (!item.resolved) check();
    nodes.set(item, card);
    return card;
  }

  // ---------------------------------------------------------------- a card changes alone
  async function recount() {  // the numbers of the bar (a group may have appeared or gone elsewhere)
    try {
      const got = await listing(0, 1);
      Object.assign(state, { total: got.total, counts: got.counts, scanned: got.covers_scanned });
      drawBar();
      fill(more, state.items.length < state.total ? el("button", { type: "button", onclick: () => load(false) }, `Show more (${state.total - state.items.length})`) : null);
    } catch (e) { /* the bar keeps its old numbers */ }
  }
  function remove(item) {
    const node = nodes.get(item);
    const at = state.items.indexOf(item);
    if (at >= 0) state.items.splice(at, 1);
    nodes.delete(item);
    if (node) node.remove();
    if (!state.items.length) draw();
  }
  // after a dialog: this group again as it is now. Not a group any more (its files were linked elsewhere, edited, trashed): the card goes away.
  async function refreshGroup(old) {
    const got = await api("/api/dupes/group", { params: { key: old.key, editions: state.editions ? "true" : "false" } });
    const at = state.items.indexOf(old);
    if (at < 0) return;
    if (!got.item) {
      toast("No longer a duplicate: its card is gone.");
      remove(old);
    } else {
      const node = nodes.get(old), fresh = groupCard(got.item, at);
      state.items[at] = got.item; nodes.delete(old);
      if (node) node.replaceWith(fresh);
      asked = got.item;
    }
    await recount();
  }
  // While a task runs the server queues a decision behind it (it answers `queued: <job>`). The group leaves the list as if decided; this follows the
  // job and says when it is done, or why it was not (then the list is read again and the group is back, still to decide).
  async function queuedDecision(item, job, what) {
    state.pending.add(item.key);  // (hidden until its turn has come: see `load`)
    toast(`${what} queued: it is done when the running task ends (see the Tasks page).`);
    await finish(item, `${what} queued behind the running task`);
    const info = await waitForJob(job);
    state.pending.delete(item.key);
    if (!info || !list.isConnected) return;  // (not over, not asked, or the page was left)
    if (info.status === "done") toast(`\u2713 ${what} done.`);
    else toast(`${what} was not made: ${(info.lines.slice(-1)[0] || info.status)}`);
    await load(true); refreshBadge();
  }
  // a decided group leaves the list (the next one comes up); with "show the resolved ones" it stays, marked
  async function finish(item, text) {
    toast(text);
    refreshBadge();
    if (state.show === "open") {
      const next = state.items[state.items.indexOf(item) + 1];
      remove(item);
      await recount();
      const target = next && nodes.get(next);
      if (target) target.scrollIntoView({ block: "start", behavior: "smooth" });
      if (state.items.length < DUP_PAGE && state.items.length < state.total) await load(false);
    } else await load(true);
  }

  function draw() {
    nodes.clear();
    drawBar();
    const shown = state.items.map((item, at) => groupCard(item, at));
    fill(list, shown.length ? shown : el("div", { class: "panel" }, state.show === "open"
      ? (state.counts.resolved ? "Nothing left to decide. Tick “Show the resolved ones” to look at them again." : "No duplicates found. Use Scan covers to also look for first pages that look alike.")
      : state.album ? "This album's files do not make a group of duplicates: it has one file, or its files are different editions (tick “Include different editions” to see them anyway)."
      : "Nothing here."));
    fill(more, state.items.length < state.total ? el("button", { type: "button", onclick: () => load(false) }, `Show more (${state.total - state.items.length})`) : null);
  }

  render(...header("Duplicates", "The same book in several files. Choose what each file is, then press Resolve: nothing changes before that. A file you trash goes to the trash and can be restored."), ai, bar, status, list, more);
  await load(true);
}
