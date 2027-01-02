"use strict";
// The library browser: the folder tree, the filters and the table. Loaded after app.js, which holds the helpers
// (el, api, render, header, cover, label, canChange...). Everything from the server goes through textContent (the `el` helper).
const STATUS_LEVEL = { done: "green", auto: "cyan", medium: "orange", problem: "red" };
const LEVEL_HINT = { green: "confirmed", cyan: "auto matched", orange: "medium match", red: "doubtful or no album" };
// Komga's own icon (MIT, gotson/komga; its licence is in static/komga-logo.LICENSE.txt): the button of the link to this file in Komga
const bookIcon = () => el("img", { src: "/static/komga-logo.png", alt: "", width: "16", height: "16" });
// Komga's list of books is read once, in the background (the server starts it when it starts and when the Library opens). While it is not
// ready the button waits, then says so: the click that follows is at once (a window opened after a long wait would be blocked by the browser)
const komgaStatus = () => fetch("/api/komga/status", { headers: { "X-Bdnex-Page": "1", ...(token ? { Authorization: "Bearer " + token } : {}) } })
  .then(r => r.json()).catch(() => ({ state: "error", message: "Komga's status could not be read." }));
async function waitForKomga(button, note) {
  button.disabled = true; note.className = "hint";
  const began = Date.now();
  while (button.isConnected) {
    note.textContent = `Reading Komga's list of books… ${Math.round((Date.now() - began) / 1000)} s (once: the next clicks are at once)`;
    await new Promise(done => setTimeout(done, 1500));
    const st = await komgaStatus();
    if (st.state === "ready") { note.textContent = "Komga's list is ready: click again."; button.disabled = false; return; }
    if (st.state === "error" || st.state === "not_configured") { note.className = "hint warn"; note.textContent = st.message || "Komga could not be read."; button.disabled = false; return; }
  }
}
// the same file in Komga: a button that opens its book there, or says what to set (also used by the album dialog of the Albums view)
function komgaButton(fileId) {
  const note = el("p", { class: "hint" });
  const open = el("button", { type: "button", class: "komga", title: "Open this file in Komga (paired by file name and size)", onclick: async () => {
    note.textContent = "Asking Komga…"; note.className = "hint";
    try {
      const got = await api(`/api/files/${fileId}/komga`);
      if (got.state === "loading") { waitForKomga(open, note); return; }
      if (got.state === "found" && safeUrl(got.url)) { note.textContent = ""; window.open(safeUrl(got.url), "_blank", "noopener"); return; }
      note.className = "hint warn";
      note.replaceChildren(...rich(got.message), ...(got.state === "not_configured" ? [" ", el("a", { href: "#/settings" }, "Open the settings")] : []));
    } catch (e) { note.className = "hint err"; note.textContent = e.message; return false; }
  } }, bookIcon(), "Komga");
  return el("div", {}, open, note);
}

// What the toolbar's Actions menu offers for the ticked files (or the whole view): the tasks of the Tasks page that take "only these files" (`fileid:`
// terms). A preview first for the ones that change something and have one.
const ACTIONS = [
  { command: "write", icon: "✎", label: "Write the tags into the files", help: "`bdnex write`: the album's values go into each file's ComicInfo.xml. A CBZ is rewritten; a CBR or PDF becomes a CBZ next to the original, and the original goes to the trash. Nothing moves. A file whose tags are already right is left alone." },
  { command: "move", icon: "➜", label: "Write, convert and move", help: "`bdnex move` does three things, and only the ones a file needs: it writes the tags, converts a CBR or PDF to CBZ (the original goes to the trash), then puts the file where the `paths` template says. A CBZ whose tags are already right is only moved, not rebuilt. The preview says, for each file, what it would do. `bdnex undo` takes a run back.", asIs: true },
  { command: "repair", icon: "🛠", label: "Repair the damaged files", help: "`bdnex repair`: rebuilds each damaged archive as a clean CBZ, every page as it is. It never leaves a page out: if one can not be read, that file is left as it is and the page is named (download it again). A page whose checksum was wrong but which still opens as a picture is kept and named, so you can look at it. The Preview reads the pages and says which of the two it is, and changes nothing; the original goes to the trash." },
  { command: "convert", icon: "⇄", label: "Convert PDFs or CBRs to CBZ", help: "`bdnex convert`: lossless; the original goes to the trash.", formats: true },
  { command: "komga-push", icon: "komga", label: "Send the metadata to Komga", help: "`bdnex komga push`: title, summary, credits and the rest, for the books Komga also holds (paired by file name and size). Only what differs is sent, and the fields sent are locked in Komga. No comic file is changed.", komga: true },
  { command: "komga-show", icon: "komga", label: "Compare with Komga", help: "`bdnex komga show`: what Komga holds next to what the library would send. Changes nothing.", komga: true },
  { command: "editions", icon: "◫", label: "Choose the edition by the cover (automatic)", help: "`bdnex check --editions --fix`: for the files whose album has several editions (the original and its reprints), the edition the file's cover looks like. The preview lists what would be chosen; a real run downloads the covers of the editions that are not on disk (a plain request each) and records the ones that clearly stand out. A file that already has an edition, or whose cover looks like none of them clearly, is left alone." },
  { command: "editions-recheck", icon: "◫", label: "Recheck the editions by the cover", help: "`bdnex check --editions --recheck --fix`: as above, and also the files that already have an edition: it is changed when another edition's cover is clearly closer to the file's. An edition you picked yourself is left alone (bdnex remembers your picks from this version on, so read the preview the first time). No comic file is changed, and Undo takes it back." },
  { command: "matches", icon: "≟", label: "Check the matches against their album pages", help: "`bdnex check --matches`: weighs each file's tags, volume, year, authors and folder against its album. The preview lists the ones that look wrong; a real run flags them for the Review page (and settles what `bdnex check --fix` settles). No comic file is changed." },
  { command: "review-ai", icon: "✦", label: "Let the AI review the matches", help: "`bdnex review --ai`: the AI of the `ai` settings searches the album of the files you have not confirmed, within what those settings allow. What it links is cyan, for you to confirm. The preview says how many files and about what it costs, and sends nothing; a real run sends names of files and albums to the provider, and a picture only if `ai.read_picture` is on." },
  { command: "quality", icon: "◎", label: "Measure how sharp the files are", help: "`bdnex check --quality`: the dpi of the files that have none yet. It reads the files and stores a number; no comic file is changed.", noPreview: true },
  { command: "reparse", icon: "↻", label: "Update the albums from their stored pages", help: "`bdnex import --reparse`: reads the saved album pages again (no download)." },
  { command: "update", icon: "⟲", label: "Read the changed files again", help: "`bdnex update`: files that another tool changed (size, checksum, pages, damage)." },
  // not a task: the ticked files go to the trash folder at once (after a question), and the Trash page restores them. Only ticked files: never "the whole view".
  { command: "trash", icon: "🗑", label: "Move to the trash", help: "Moves the ticked files to the trash folder (restore them from the Trash page). A file of a source that is only copied from is never touched.", trash: true },
];
// A file's size in MB, short enough for a corner of a cover: one decimal under 10 MB (a 0.4 MB file is not "0"), whole above, empty when unknown.
const megabytes = b => b == null || b === "" ? "" : b < 1e7 ? Math.max(0.1, b / 1e6).toFixed(1) + " MB" : Math.round(b / 1e6).toLocaleString("en") + " MB";
// When the file came into the library, in the reader's own time (the server keeps UTC)
const addedOn = item => item.fields && item.fields.added ? new Date(item.fields.added.replace(" ", "T") + "Z").toLocaleString([], { dateStyle: "medium", timeStyle: "short" }) : "";
const sizeLine = item => item.fields && item.fields.size != null ? el("div", { class: "sz", title: "Size of the file" }, megabytes(item.fields.size)) : null;
const actionIcon = action => el("span", { class: "act-icon", "aria-hidden": "true" }, action.icon === "komga" ? bookIcon() : action.icon);

// Why a file has no "would go to" (its path template refuses it): the first sentence in the cell, all of it on hover and in the file's card.
function refusedNote(item, extra = "") {
  if (!item.dest_why || !item.album_id) return "";
  return el("span", { class: ("hint warn " + extra).trim(), title: item.dest_why }, "can not be placed: " + item.dest_why.split(/: |\. /)[0]);
}

function actionDialog(action, ids, what, truncated) {
  const dialog = $("#dialog"), out = el("div", {});
  const formats = action.formats ? el("select", {}, [["pdf", "PDF files"], ["cbr", "CBR files"], ["pdf,cbr", "PDF and CBR files"]].map(([v, t]) => el("option", { value: v }, t))) : null;
  const only = action.komga ? el("select", {}, [["", "books and series"], ["books", "books only"], ["series", "series only"]].map(([v, t]) => el("option", { value: v }, t))) : null;
  const withReview = action.command === "komga-push" ? el("input", { type: "checkbox" }) : null;
  const writes = !action.command.endsWith("show");
  const asking = ["write", "move", "convert"].includes(action.command) ? el("input", { type: "checkbox" }) : null;
  const erase = ["write", "move", "convert", "repair"].includes(action.command) ? el("input", { type: "checkbox" }) : null;  // delete each original at once, not to the trash
  const dryRun = action.command === "review-ai" ? el("input", { type: "checkbox" }) : null;  // the AI is asked and its answers shown; no match changes
  const asIs = action.asIs ? el("input", { type: "checkbox" }) : null;  // `move --as-is`: only the place changes
  const run = preview => {
    // By default nothing is asked: a run of 58 files must not wait on 58 questions. The tick brings the questions back.
    const options = { query: ["fileid:" + ids.join(",")], preview, interactive: !!(asking && asking.checked), delete_originals: true };
    if (dryRun && dryRun.checked) options.dry_run = true;
    if (asIs && asIs.checked) options.as_is = true;
    if (erase && erase.checked) options.erase_originals = true;
    if (formats) options.formats = formats.value.split(",");
    if (only && only.value) options.only = only.value;
    if (withReview) options.with_review = withReview.checked;
    // a real run that ends tells the page behind the window (the Library, the Imports page): the files it moved are gone from the list at once
    startJob(action.command, options, out, preview ? undefined : status => document.dispatchEvent(new CustomEvent("bdnex:task-ended", { detail: { command: action.command, ids, status } })));
    if (preview) { previewed = true; real.disabled = !canChange(); }
  };
  let previewed = false;
  const real = el("button", { class: "danger", type: "button", disabled: true, title: canChange() ? "Run it for real: preview first" : "Read-only server: `api.allow_changes` lets you run for real",
    onclick: async () => { if (previewed && await askYes(`${action.label}: ${ids.length} file(s), for real? It changes your files or your library.` + (erase && erase.checked ? " Each converted original is deleted for good once its new file is checked." : ""), "Run for real", true)) run(false); } }, "Run for real");
  if (erase) erase.addEventListener("change", () => { previewed = false; real.disabled = true; });  // the preview's room estimate was for the other choice: look again
  dialog.replaceChildren(el("button", { class: "d-close", "aria-label": "close", onclick: () => dialog.close() }, "×"),
    el("div", { style: "padding:18px" }, el("h2", { style: "margin-top:0" }, action.label),
      el("p", {}, `For ${what}.`), el("p", { class: "hint" }, ...rich(action.help)),
      truncated ? el("p", { class: "hint warn" }, `Only the first ${ids.length} files of this selection are used: narrow it to do the rest.`) : null,
      action.komga ? el("p", { class: "hint" }, "Komga needs ", el("code", {}, "komga.url"), " and an API key: ", el("a", { href: "#/settings", onclick: () => dialog.close() }, "the settings"), ".") : null,
      asking ? el("p", { class: "hint" }, "Nothing is asked: the database wins, name clashes get a number, a converted original goes to the trash. ",
        el("label", { class: "tick" }, asking, " Ask me about each file instead")) : null,
      erase ? el("p", { class: "hint" }, el("label", { class: "tick" }, erase, " Delete each original as soon as its new file has been checked, instead of sending it to the trash. The trash otherwise keeps every original until you empty it, so the disk holds both; this frees the room file by file. There is no taking it back.")) : null,
      asIs ? el("p", { class: "hint" }, el("label", { class: "tick" }, asIs, " Only move the files: write no tags, convert nothing, rebuild nothing (a CBR stays a CBR). Quick; for a change of folders.")) : null,
      dryRun ? el("p", { class: "hint" }, el("label", { class: "tick" }, dryRun, " Dry run: ask the AI and show what it would do, but change no match. It is paid for; its answers are kept, so the real run after it does not pay again.")) : null,
      formats || only || withReview ? el("div", { class: "row" }, formats, only ? el("label", {}, "Send ", only) : null,
        withReview ? el("label", { class: "tick" }, withReview, " also the files whose match waits for a review") : null) : null,
      el("div", { class: "row d-actions" },
        el("button", { type: "button", disabled: !!action.noPreview && !canChange(), onclick: () => run(!action.noPreview) }, writes && !action.noPreview ? "Preview" : "Run"),
        writes && !action.noPreview ? real : null), out));
  if (!dialog.open) dialog.showModal();
}

// What the symbols of the folder tree mean (a phone has no hover text: this is the same explanations, in one place)
function legendDialog() {
  const dialog = $("#dialog");
  const row = (symbol, text) => el("div", { class: "legend-row" }, el("span", { class: "legend-sym" }, symbol), el("span", {}, text));
  dialog.replaceChildren(el("button", { class: "d-close", "aria-label": "close", onclick: () => dialog.close() }, "×"),
    el("div", { style: "padding:18px" }, el("h2", { style: "margin-top:0" }, "What the folder tree says"),
      el("p", { class: "hint" }, "A folder takes the colour of its worst file that is not confirmed yet, and counts everything below it."),
      el("h3", {}, "The dot: how sure the matches are"),
      row(dot("green"), "confirmed: you kept the match, linked the file, or said it has no album online"),
      row(dot("cyan"), "auto matched: a strong match, nothing against it (or an album you wrote by hand, or one the AI chose), not confirmed yet"),
      row(dot("orange"), "a medium match: bdnex was not sure"),
      row(dot("red"), "doubtful, or no album: something contradicts the match, or the file has no album"),
      el("h3", {}, "The numbers"),
      row(el("span", { class: "count" }, "1398/14551"), "files confirmed out of all the files in this folder and below"),
      row(el("span", { class: "count bad" }, "!2859"), "files that need a look: no album, or a doubtful match"),
      el("h3", {}, "To check by hand"),
      row(el("span", { class: "chk" }, "\u2260"), "this folder's files are of more than one series, or would land in more than one folder when you move them (the same series with a collection or a publisher written two ways), or series and one-shots are mixed. Open it to see why"),
      row(el("span", { class: "chk sub" }, "\u2260598"), "this many folders below need that check (it is the folder's total: open it to find them, or use the toggle above the tree)"),
      row(el("span", { class: "chk fine" }, "\u2260"), "dimmed: you said this folder is fine as it is (a folder that really holds several series), so it is not counted"),
      el("div", { class: "row d-actions" }, el("button", { type: "button", onclick: () => dialog.close() }, "Close"))));
  if (!dialog.open) dialog.showModal();
}

// `replaceChildren` does not skip null (the `el` helper does): children that may be absent go through here
const fill = (node, ...kids) => node.replaceChildren(...kids.flat(Infinity).filter(k => k != null && k !== false));

// A row of buttons that never wraps: what does not fit on one line goes into a "More ▾" menu at its end, in the same order, and comes back when the
// window grows. A menu inside the row (Actions ▾) opens inside the "More" one, as a sub menu. `keep` marks what stays in the row whatever the width.
function setRow(row, kids, keep = () => false) {
  const items = kids.flat(Infinity).filter(k => k != null && k !== false);
  row._items = items; row._keep = keep;
  layoutRow(row);
  if (!row._watch && typeof ResizeObserver !== "undefined") {
    row._watch = new ResizeObserver(() => { if (row.offsetWidth !== row._width) layoutRow(row); });  // (a change of height alone is ours)
    row._watch.observe(row);
  }
}
function layoutRow(row) {
  const items = row._items || [];
  row._width = row.offsetWidth;
  row.replaceChildren(...items);
  if (!row.offsetWidth) return;  // not on the page yet (the observer comes back when it is)
  const wraps = () => {  // some button is a line lower than the others (not a few pixels: a checkbox sits a little off the buttons' line)
    const shown = [...row.children].filter(c => c.offsetParent), top = Math.min(...shown.map(c => c.offsetTop)), small = Math.min(...shown.map(c => c.offsetHeight));
    return shown.length > 1 && shown.some(c => c.offsetTop > top + small * 0.6);
  };
  if (!wraps()) return;
  const menu = el("div", { class: "menu" }), more = el("details", { class: "actions more-menu" }, el("summary", { class: "btn", title: "The other buttons" }, "More \u25be"), menu);
  menu.addEventListener("click", e => { if (e.target.closest("button, a") && !e.target.closest("summary")) more.open = false; });
  row.append(more);
  const movable = items.filter(i => !row._keep(i));
  while (wraps() && movable.length) {
    const item = movable.pop();
    menu.prepend(item);
    item.classList.add("in-menu");
  }
  if (!menu.children.length) more.remove();
}
// a menu left open closes when you press elsewhere
document.addEventListener("click", e => document.querySelectorAll("details.more-menu[open]").forEach(d => { if (!d.contains(e.target)) d.open = false; }));
// A menu drops down leftwards from its button; where that would put it off the screen (a button at the left of a phone) it goes rightwards instead.
document.addEventListener("toggle", e => {
  const menu = e.target.matches && e.target.matches("details.actions") && e.target.open && e.target.querySelector(":scope > .menu");
  if (!menu) return;
  menu.style.left = menu.style.right = "";
  if (menu.getBoundingClientRect().left < 8) { menu.style.left = "0"; menu.style.right = "auto"; }
}, true);  // (`toggle` does not bubble)
const dot = level => el("span", { class: "lv-dot lv-bg-" + level, title: LEVEL_HINT[level] || level });

// route() asks this first when the address is the Library's: the open page puts a Back / Forward step in place (see `restore`)
// The choice of the name of a version ("Noir et blanc", "Autres couleurs"…), the same in every place that makes one: the names of the list (the
// configuration's, and the ones people chose to remember: marked ★), "another name…", what the title will read, and, for a name that is not in the
// list, a box to remember it for next time. `none`: the label of a first choice that means "not a version".
function versionControl({ labels = [], remembered = [], base = "", none = null }) {
  let known = new Set(), kept = new Set();
  const select = el("select", { "aria-label": "Version of the album" });
  // (re)build the list: the names, ★ on the remembered ones, then "another name…"; what was chosen stays chosen when it is still there
  const fillOptions = (names, rememberedNames) => {
    const was = select.value;
    known = new Set(names.map(l => l.toLowerCase())); kept = new Set(rememberedNames);
    select.replaceChildren(...(none ? [el("option", { value: "" }, none)] : []), ...names.map(l => el("option", { value: l }, l + (kept.has(l) ? " ★" : ""))),
      el("option", { value: "__other__" }, "another name…"));
    select.value = [...select.options].some(o => o.value === was) ? was : select.options[0].value;
  };
  fillOptions(labels, remembered);
  const name = el("input", { type: "text", placeholder: "the name, e.g. Autres couleurs", hidden: true, maxlength: "60", "aria-label": "name of the version" });
  const preview = el("div", { class: "hint ver-preview" });
  const remember = el("input", { type: "checkbox", checked: true });
  const rememberRow = el("label", { class: "tick ver-remember", hidden: true }, remember, " Remember this name for next time");
  const forgetNote = el("span", { class: "hint" });
  const tell = got => document.dispatchEvent(new CustomEvent("bdnex:version-labels", { detail: got }));  // every choice on the page (and the page's own list) follows
  const forget = el("button", { type: "button", class: "linkish", hidden: true, title: "Stop offering this remembered name", onclick: async () => {
    const gone = select.value;
    try {
      const got = await api("/api/version-labels/forget", { method: "POST", body: { name: gone } });
      forgetNote.textContent = `“${gone}” is no longer offered.`;
      select.value = none !== null ? "" : select.options[0].value;
      tell(got);
    } catch (e) { forgetNote.textContent = e.message; return false; }
  } }, "Forget this name");
  const value = () => (select.value === "__other__" ? name.value : select.value).trim().replace(/\s+/g, " ");
  const isNew = () => !!value() && !known.has(value().toLowerCase());
  function refresh() {
    name.hidden = select.value !== "__other__";
    const v = value();
    preview.textContent = v ? `The title will read: ${base || "Title"} (${v})` : "";
    rememberRow.hidden = !isNew();
    forget.hidden = !(select.value && kept.has(select.value));
  }
  select.addEventListener("change", () => { forgetNote.textContent = ""; refresh(); if (!name.hidden) name.focus(); });
  name.addEventListener("input", refresh);
  const node = el("div", { class: "ver-control" }, el("div", { class: "row" }, select, name), preview, rememberRow, el("div", { class: "row" }, forget, forgetNote));
  const follow = e => {  // the list changed somewhere on the page (a name remembered or forgotten)
    if (!node.isConnected) { document.removeEventListener("bdnex:version-labels", follow); return; }
    const typed = name.value;
    fillOptions(e.detail.labels, e.detail.remembered); name.value = typed; refresh();
  };
  document.addEventListener("bdnex:version-labels", follow);
  refresh();
  return { node, select, name, value, isNew, wantsRemember: () => isNew() && remember.checked,
    // after the version was made: keep a new name for next time when asked (a failure here never undoes what was done)
    async keep() { if (isNew() && remember.checked) { try { tell(await api("/api/version-labels", { method: "POST", body: { name: value() } })); } catch (e) { /* the version is made: only the list misses it */ } } } };
}

// The dialogs of the Library that change files: the form for ticked files, "another version" and "choose the album". `host` is what they need of
// the page that opens them: `state` (`items` to name the files, `ticked`), `status` (a line to say what was done), `reloadAll` (called after a change),
// `drawTable` / `drawBar` (the Library's own redraws; nothing for another page), `followOperation(job, text)` (follows a queued change) and
// `followJob(job)` (waits for the task that reads the pages of new albums).
// The Library and the Duplicates page each pass their own, so a dialog works on top of either, and closing it leaves the page as it was.
function libraryDialogs(host) {
  const { state, status, reloadAll, drawTable, drawBar, followOperation, followJob } = host;
  // ---------------------------------------------------------------- one form for the ticked files
  // `found`: details to start with (read on the cover), each only where there is nothing yet: nothing is saved before Save, like all that is typed here
  async function bulkDialog(ids, found) {
    const dialog = $("#dialog");
    let form;
    try { form = await api("/api/browse/bulk/form", { method: "POST", body: { file_ids: ids } }); } catch (e) { alert(e.message); return; }
    const cleared = new Set(), restored = new Set(), inputs = {}, buttons = {};
    const problem = el("p", { class: "err" });
    const holder = f => f.shared === null ? "(several values)" : (f.shared || (f.key === "series" && form.series_hint) || f.hint);
    const kindBox = el("select", { id: "bulk-kind" }, [...(form.kind ? [] : [el("option", { value: "" }, form.kind === null ? "(several values)" : "(no album yet)")]),
      el("option", { value: "series" }, "series"), el("option", { value: "oneshot" }, "one-shot")]);
    kindBox.value = form.kind || "";
    // a one-shot has no series: choosing it greys the series name out (it is not sent); choosing "series" asks for the name, filled with what they
    // share or the folder's name
    const syncSeries = () => {
      const box = inputs.series;
      if (!box) return;
      const one = kindBox.value === "oneshot";
      box.disabled = one;
      if (one) { box.dataset.was = box.placeholder; box.placeholder = "(a one-shot has no series)"; } else if (box.dataset.was !== undefined) { box.placeholder = box.dataset.was; delete box.dataset.was; }
    };
    kindBox.addEventListener("change", () => {
      const box = inputs.series;
      syncSeries();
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
      const used = (form.path_fields || []).includes(f.key);
      const person = ["writer", "artist", "inker", "colorist", "letterer", "coverartist"].includes(f.key);  // (a name of someone already in the library is chosen from a list)
      return el("div", { class: "bulk-row" + (used ? " in-paths" : ""), title: used ? PATH_HINT : null }, el("label", {}, f.label), person ? personPicker(input) : f.key === "category" ? categoryPicker(input) : input, clear, back);
    });
    syncSeries();  // (all of them already one-shots: the series name starts grey)
    const numbers = form.files.map(f => el("input", { type: "text", value: f.number, size: 6, "aria-label": "volume of " + f.name }));
    const fill = list => numbers.forEach((box, i) => { box.value = list[i]; });
    // confirming the match of every file is a decision of its own: it is ticked for you only when the form says which album they are (a series, a
    // title, a volume, the kind). A category, a collection or a publisher says nothing about the match, so it confirms nothing unless you tick it.
    // another version of the album (a black and white edition, a dossier, sketches…): each file gets an album of its own, titled `Title (Noir et blanc)`,
    // linked to the first as its version; `move` puts its file in the spare versions folder. The names are `duplicates.version_labels`; one can be typed.
    const VERSION_HINT = "Makes each file another version of its album (a black and white edition, a dossier, sketches…): it gets an album of its own, titled “Title (name)”, linked to the first, and its file goes to the spare versions folder. Leave it on the first choice to change nothing.";
    const titleField = form.fields.find(f => f.key === "title");
    const versions = versionControl({ labels: form.version_labels || [], remembered: form.version_labels_remembered || [], none: "(not a version: leave as it is)",
      base: titleField && titleField.shared ? titleField.shared : "" });
    const chosenVersion = () => versions.value();
    const mark = el("input", { type: "checkbox", checked: false });
    // files of the same album outside the selection: a change would reach them too, so the selection can take an album of its own (a copy) first
    const only = el("input", { type: "checkbox", checked: form.shared_with > 0 });
    let markTouched = false;
    if (found) {
      for (const f of form.fields) if (found[f.key] && f.shared === "" && inputs[f.key] && f.key !== "volume") inputs[f.key].value = found[f.key];
      if (!form.kind && form.without_album) kindBox.value = found.series ? "series" : "oneshot";
      if (found.volume && numbers.length === 1 && !form.files[0].number) numbers[0].value = found.volume;
      syncSeries();
    }
    mark.addEventListener("change", () => { markTouched = true; });
    const refreshMark = () => {
      if (markTouched) return;
      const typed = key => inputs[key] && inputs[key].value.trim() !== "";
      mark.checked = typed("series") || typed("title") || cleared.has("series") || cleared.has("title") || !!(kindBox.value && kindBox.value !== (form.kind || ""))
        || form.files.some((f, i) => numbers[i].value.trim() !== f.number);
    };
    const save = async () => {
      if (!await settleJoined(["writer", "artist", "inker", "colorist", "letterer", "coverartist"].map(k => inputs[k]).filter(Boolean))) return false;  // (a name with a comma: two people?)
      const values = {};
      for (const f of form.fields) {
        if (f.key === "series" && kindBox.value === "oneshot") continue;  // grey: a one-shot has no series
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
      if (values.series === "" && kindBox.value !== "oneshot") { problem.textContent = "A series needs a name: type it, or choose the kind One-shot."; inputs.series.focus(); return; }
      if (kind === "series" && !(values.series || "").trim()) { problem.textContent = "Type the name of the series, or choose another kind."; inputs.series.focus(); return; }
      if (versions.select.value === "__other__" && !chosenVersion()) { problem.textContent = "Type the name of the version, or choose another one."; versions.name.focus(); return; }
      const version = chosenVersion();
      if (version && !await askYes(`Make the ${ids.length} file(s) another version of their album, “${version}”? Each gets an album of its own (titled “Title (${version})”), linked to the first, and goes to the spare versions folder when you move.`, "Make them versions")) return false;
      problem.textContent = "";
      try {
        const done = await api("/api/browse/bulk", { method: "POST", body: { file_ids: ids, values, kind, volumes, specials,
          restore: [...restored].filter(k => !(k in values)), mark: mark.checked, version, only_these: form.shared_with > 0 && only.checked } });
        if (done.queued) {  // a task is running: the edit waits its turn behind it and is done by itself (a form that would be refused was refused above)
          dialog.close(); drawTable(); drawBar();  // (the ticks stay: the next thing to do, a write or another edit, is for the same files)
          if (version) await versions.keep();
          followOperation(done.queued, `Editing ${ids.length} file(s)`);
          return;
        }
        dialog.close();
        if (version) await versions.keep();  // a new name: kept for next time when the box was ticked
        await reloadAll(); refreshBadge();
        status.className = "hint ok"; status.textContent = `${done.changed} album(s) changed, ${done.created} written by hand, ${done.marked} file(s) confirmed`
          + (version ? `, ${done.versions} made “${version}” versions` + (done.version_failed.length ? ` (not: ${done.version_failed.join("; ")})` : "") : "")
          + (done.skipped ? `; ${done.skipped} file(s) left alone: no album (${done.skipped_names.join(", ")}${done.skipped > done.skipped_names.length ? "…" : ""})` : "") + ".";
      } catch (e) { problem.textContent = e.message; return false; }
    };
    dialog.replaceChildren(el("button", { class: "d-close", "aria-label": "close", onclick: () => dialog.close() }, "×"),
      el("div", { class: "bulk-form", oninput: refreshMark, onchange: refreshMark },
        el("h2", { style: "margin-top:0" }, `${ids.length} file(s): set what they share, the kind, a volume each`),
        found ? el("p", { class: "hint" }, "Filled with what you ticked from the cover, only where there was nothing. Check it, then Save.") : null,
        el("p", { class: "hint" }, "A field you leave as it is stays as it is on every file; one you type is set on all of them (`-` or Clear empties it). Grey: what they all have; orange: they differ. Everything is checked first: one refused value writes nothing."),
        pathNote((form.path_fields || []).length),
        el("div", { class: "bulk-row in-paths", title: PATH_HINT }, el("label", {}, "Kind"), kindBox), ...rows,
        el("div", { class: "bulk-row", title: VERSION_HINT }, el("label", {}, "Version of the album"), versions.node),
        el("small", { class: "hint" }, VERSION_HINT),
        el("h3", {}, "Volume of each file"),
        el("p", { class: "hint" }, "Its number in the series (5), or a word for a book with no number (HS 1 = hors-série, INT = intégrale)."),
        el("div", { class: "row" }, el("button", { type: "button", onclick: () => fill(form.files.map((_, i) => String(i + 1))) }, "Number them 1, 2, 3…"),
          el("button", { type: "button", onclick: () => fill(form.files.map((_, i) => "HS " + (i + 1))) }, "Hors-série HS 1, HS 2…")),
        el("div", { class: "bulk-files" }, form.files.map((f, i) => el("div", { class: "row" }, numbers[i], el("span", {}, f.name, el("small", { class: "hint" }, ` [${f.kind || "no album"}]`))))),
        form.without_album ? el("p", { class: "hint" }, form.without_album === ids.length
          ? `${form.without_album === 1 ? "This file has" : `These ${form.without_album} files have`} no album yet: saving writes one by hand for each (titled after the file name unless you type a title), with what you fill in.`
          : `${form.without_album} of these files have no album yet: they are left alone unless you type a title or choose the kind Series (link them first, or edit them on their own).`) : null,
        form.shared_with > 0 ? el("label", { class: "tick" }, only, ` Only ${ids.length > 1 ? "these files" : "this file"}: ${form.shared_with} other file(s) share ${ids.length > 1 ? "their" : "its"} album, so a change would reach them. Ticked, ${ids.length > 1 ? "these get" : "it gets"} an album of ${ids.length > 1 ? "their" : "its"} own (a copy: same series, credits and page) and only ${ids.length > 1 ? "they change" : "it changes"}.`) : null,
        el("label", { class: "tick" }, mark, " also confirm these files' matches (ticked for you when you say which album they are: series, title, volume, kind; a category confirms nothing)"),
        problem, el("div", { class: "row d-actions" }, el("button", { class: "primary", type: "button", onclick: save }, "Save"), el("button", { type: "button", onclick: () => dialog.close() }, "Cancel"))));
    if (!dialog.open) dialog.showModal();
  }

  // this file is another version of its album (N&B, Scénario, a dossier…): the one choice of the form for many files, asked alone
  async function versionDialog(item) {
    const dialog = $("#dialog");
    let form;
    try { form = await api("/api/browse/bulk/form", { method: "POST", body: { file_ids: [item.file_id] } }); } catch (e) { alert(e.message); return; }
    const titleField = form.fields.find(f => f.key === "title");
    const choice = versionControl({ labels: form.version_labels || [], remembered: form.version_labels_remembered || [], none: "(choose the name of the version)", base: titleField && titleField.shared ? titleField.shared : "" });
    const problem = el("p", { class: "err" }), out = el("p", { class: "hint" });
    const save = async () => {
      const version = choice.value();
      if (!version) { problem.textContent = "Choose or type the name of the version."; return; }
      problem.textContent = ""; out.textContent = "Saving…";
      try {
        await api("/api/browse/bulk", { method: "POST", body: { file_ids: [item.file_id], values: {}, version } });
        await choice.keep();  // a new name: kept for next time when the box was ticked
        dialog.close();
      } catch (e) { out.textContent = ""; problem.textContent = e.message; }
    };
    dialog.replaceChildren(el("button", { class: "d-close", "aria-label": "close", onclick: () => dialog.close() }, "×"),
      el("div", { style: "padding:18px" }, el("h2", { style: "margin-top:0" }, "Another version of the album"),
        el("p", { class: "hint" }, `“${item.name || item.path.split("/").pop()}” and the other file(s) of this album are the same book, but this one is an edition of its own (black and white, scenario, a dossier…). It gets an album of its own, titled “Title (name)”, linked to the first as its version, and goes to the spare versions folder when you move. The other files keep the album.`),
        choice.node, problem, out,
        el("div", { class: "row d-actions" }, el("button", { class: "primary", type: "button", onclick: save }, "Make it a version"), el("button", { type: "button", onclick: () => dialog.close() }, "Cancel"))));
    dialog.addEventListener("close", () => reloadAll(), { once: true });
    if (!dialog.open) dialog.showModal();
  }

  // ---------------------------------------------------------------- choose the album of the file(s): the likely ones, a search of a source, a link
  function linkDialog(ids) {
    const dialog = $("#dialog"), many = ids.length > 1;
    const out = el("div", { class: "link-form" });
    const close = el("button", { class: "d-close", "aria-label": "close", onclick: () => dialog.close() }, "×");
    // each way of choosing is a folded section (a triangle); opening one folds the others, so only one is in front of you
    const sections = [];
    const section = (title, ...kids) => {
      const d = el("details", { class: "link-sec" }, el("summary", {}, title), el("div", { class: "link-body" }, ...kids));
      d.addEventListener("toggle", () => { if (d.open) sections.forEach(o => { if (o !== d && o.open) o.open = false; }); });
      sections.push(d); return d;
    };
    const problem = el("p", { class: "err" });
    // what is going on, at the top of the window where it is seen: a spinner, what is asked, the seconds so far. The buttons of the window wait.
    const slot = el("div", { class: "work-slot" });
    let ticking = 0;
    const working = text => {
      const secs = el("span", { class: "hint" }, "0 s"), began = Date.now();
      clearInterval(ticking); ticking = setInterval(() => { secs.textContent = Math.round((Date.now() - began) / 1000) + " s"; }, 500);
      fill(slot, el("div", { class: "work", role: "status" }, el("span", { class: "spin", "aria-hidden": "true" }), el("span", {}, text, " "), secs));
      out.setAttribute("aria-busy", "true"); problem.textContent = "";
      return () => { clearInterval(ticking); fill(slot); out.removeAttribute("aria-busy"); };
    };
    // a line with a spinning wheel, in the place the answer will come (the strip at the top of the window says it too, but may be scrolled away)
    const thinking = text => el("p", { class: "hint thinking", role: "status" }, el("span", { class: "spin small", "aria-hidden": "true" }), " ", text);
    const askingAbout = text => !/bedetheque\.com|^\d+$/i.test(text) ? "Reading the page…"
      : /serie[-s]/i.test(text) ? "Reading the series page and each of its albums on Bédéthèque… (a few seconds: pages come through your page fetcher)"
      : "Reading the album on Bédéthèque… (a few seconds: the page comes through your page fetcher)";
    const plan = async (text, asSeries) => {
      const stop = working(askingAbout(text));
      try { showPlan(await api("/api/browse/link/plan", { method: "POST", body: { file_ids: ids, text, as_series: !!asSeries } })); }
      catch (e) { problem.textContent = e.message; return false; } finally { stop(); }
    };
    // a result is a card: its name and what we know of it on the left, ITS buttons on the right (never read as the next card's)
    // `elsewhere`: a result of another source than Bédéthèque, which has no "series of this album"
    const hitRow = (h, extra, elsewhere) => el("div", { class: "hit" + (h.type === "series" ? " is-series" : "") },
      el("div", { class: "hit-label" }, el("strong", {}, h.label), h.score != null ? el("span", { class: "tag" }, `score ${h.score}`) : null,
        h.type === "series" ? el("span", { class: "tag" }, "series") : null,
        extra && extra !== "series" ? el("div", { class: "hint" }, extra) : null),
      el("div", { class: "hit-act" }, safeUrl(h.url) ? el("a", { href: safeUrl(h.url), target: "_blank", rel: "noopener", title: "open its page on the site" }, "page ↗") : null,
      h.type === "series" ? null : (!many ? el("button", { type: "button", busy: "Fetching metadata…", onclick: () => plan(h.url, false) }, "Use for this file") : null),
      h.type === "series"
        ? el("button", { type: "button", title: "Each file gets the album of this series with the volume number in its name", busy: "Fetching metadata…", onclick: () => plan(h.url, false) }, many ? "Link by volume to this series" : "Link by volume")
        : elsewhere ? (many ? el("span", { class: "hint" }, "one book: tick one file to use it") : null)
        : el("button", { type: "button", title: "Link the file(s) to the albums of this album's series, by the volume number in the file name", busy: "Fetching metadata…", onclick: () => plan(h.url, true) }, many ? "Link by volume to its series" : "Its series, by volume")));
    // what the search of the album list looks in: the series (a series gives each file its volume) and the albums (one book)
    const showSeries = el("input", { type: "checkbox", checked: true }), showAlbums = el("input", { type: "checkbox", checked: true });
    // the sources: Bédéthèque at once, the others when the server has named them. One box for all: the words stay when another one is picked
    const main = { name: "bedetheque", title: "Bédéthèque", search: true, help: "", missing: "" };
    let sources = [main];
    const where = el("select", { class: "where", "aria-label": "Where to search" });
    const words = el("input", { type: "search", placeholder: "series, title…" });
    const searchHelp = el("p", { class: "hint" }), found = el("div", { class: "hits" }), linkHelp = el("p", { class: "hint" }), broken = el("p", { class: "err" });
    const ticks = el("div", { class: "row" }, el("label", { class: "tick" }, showSeries, " Series"), el("label", { class: "tick" }, showAlbums, " Albums"));
    const picked = () => sources.find(s => s.name === where.value) || main;
    let asked = 0;  // (an answer that comes after another search was started, or another source picked, is not shown)
    const describe = () => {
      ticks.style.display = picked() === main ? "" : "none";
      searchHelp.textContent = picked().missing ? `${picked().title}: ${picked().missing}.` : picked().help;
    };
    const turnTo = () => { asked++; found.replaceChildren(); describe(); };
    const drawSources = () => {
      const before = where.value;
      where.replaceChildren(...sources.filter(s => s.search).map(s => el("option", { value: s.name }, s.title)));
      where.value = before || main.name;
      const names = sources.map(s => s.title);
      linkHelp.textContent = `The page of an album or a series, from ${names.length > 1 ? names.slice(0, -1).join(", ") + " or " + names[names.length - 1] : names[0]}.`
        + sources.filter(s => s.missing).map(s => ` ${s.title}: ${s.missing}.`).join("");
      describe();
    };
    drawSources();
    // ---- the cover of one file, looked at only when the button is pressed: by this computer, an AI, a plugin
    let readers = [];
    const reader = el("select", { class: "where", "aria-label": "Who reads the cover" }), coverHelp = el("p", { class: "hint" }), coverFound = el("div");
    const sendName = el("input", { type: "checkbox", checked: true }), sendRow = el("label", { class: "tick" }, sendName, " Also send the name of the file");
    const readIt = el("button", { class: "primary", type: "button", busy: "Reading the cover…", onclick: () => lookAtCover() }, "Read the cover");
    const turnReader = () => {
      const r = readers.find(x => x.name === reader.value);
      coverFound.replaceChildren();
      if (!r) return;
      readIt.disabled = !!r.missing || !canChange();
      sendRow.style.display = r.sends && !r.missing ? "" : "none";
      coverHelp.textContent = r.missing ? `Not ready: ${r.missing}.` : r.help + (r.sends ? ` The cover is sent to ${r.sends} when you press the button.` : "");
    };
    reader.addEventListener("change", turnReader);
    const LABELS = { series: "Series", volume: "Volume", title: "Title", writer: "Writer", artist: "Artist", people: "Names", publisher: "Publisher", collection: "Collection",
      alternate_number: "Special", inker: "Inker", colorist: "Colours", letterer: "Letterer", coverartist: "Cover artist", cycle: "Cycle", isbn: "ISBN", year: "Year", month: "Month", day: "Day", pages: "Pages", language: "Language", genres: "Genres", summary: "Summary" };
    // (the page a detail comes from: a link only when it is one)
    const pageOf = address => { try { const u = new URL(address); return /^https?:$/.test(u.protocol) ? el("a", { href: u.href, target: "_blank", rel: "noopener noreferrer" }, u.hostname.replace(/^www\./, "")) : address; } catch (e) { return address; } };
    const lookAtCover = async () => {
      const r = readers.find(x => x.name === reader.value), stop = working(r.sends ? `${r.sends} is reading the cover…` : "Reading the cover…");
      coverFound.replaceChildren(thinking("Reading the cover…"));
      try {
        const got = await api("/api/browse/cover/read", { method: "POST", body: { file_id: ids[0], service: r.name, with_name: sendName.checked } });
        if (reader.value === r.name) showReading(got);
      } catch (e) { coverFound.replaceChildren(el("p", { class: "err" }, e.message)); } finally { stop(); }
    };
    const showReading = got => {
      const read = el("input", { type: "search", value: got.words, "aria-label": "Words read on the cover" });
      const rows = Object.entries(got.fields).map(([key, f]) => {
        // a name whose part the cover does not say: the person says it, or it is left out
        const part = key === "people" ? el("select", { "aria-label": "What they did" }, el("option", { value: "" }, "(their part?)"), el("option", { value: "writer" }, "writer"), el("option", { value: "artist" }, "artist")) : null;
        const tick = el("input", { type: "checkbox", checked: key !== "people", "aria-label": "use " + LABELS[key] });
        if (part) part.addEventListener("change", () => { tick.checked = !!part.value; });
        return { key, f, tick, part, node: el("tr", {}, el("td", {}, tick), el("th", {}, LABELS[key] || key), el("td", {}, f.value, part ? el("div", {}, part) : null),
          el("td", { class: "hint" }, f.source ? pageOf(f.source) : f.printed ? `“${f.printed}”` : ""), el("td", {}, f.source ? "" : f.agrees ? el("span", { class: "ok", title: "This computer read it on the cover too" }, "✓ read twice") : el("span", { class: "hint" }, "please check"))) };
      });
      const use = () => {
        const values = {};
        for (const r of rows) {
          const key = r.part ? r.part.value : r.key;
          if (r.tick.checked && key) values[key] = values[key] && values[key] !== r.f.value ? `${values[key]}; ${r.f.value}` : r.f.value;
        }
        bulkDialog(ids, values);
      };
      const item = state.items.find(i => i.file_id === ids[0]) || {};
      const fromWeb = rows.some(r => r.f.source), inList = el("div", { class: "hits" });
      // a book found on the web has its real title: the same book in Bédéthèque's list is one click away (offline). Also by the series and the number: a foreign edition has another title
      if (fromWeb && got.words) {
        const said = key => (got.fields[key] || {}).value, asks = new Set([got.words, said("series") && said("volume") ? `${said("series")} ${said("volume")}` : got.words]);
        Promise.all([...asks].map(q => api("/api/albumlist/search", { params: { q, series: "false", albums: "true" } }))).then(all => {
          const near = [...new Map(all.flatMap(r => r.items.slice(0, 2)).map(h => [h.url, h])).values()];
          inList.replaceChildren(el("p", { class: "hint" }, near.length ? "The nearest in Bédéthèque's list:" : "Bédéthèque's list has no album of that name."), ...near.map(h => hitRow(h, h.about || "")));
        }).catch(() => {});
      }
      coverFound.replaceChildren(
        got.note ? el("p", {}, got.note) : "",
        got.items.length ? el("div", { class: "hits" }, got.items.map(h => hitRow(h, h.about || "", true))) : "", inList,
        got.left_out ? el("p", { class: "hint" }, `${got.left_out} page(s) of sites bdnex does not read are left out.`) : "",
        got.words ? el("div", {}, el("p", { class: "hint" }, fromWeb ? "Search it in Bédéthèque, or in another source:" : "Correct what was read, then search it:"),
          el("form", { class: "row", onsubmit: e => { e.preventDefault(); words.value = read.value; words.closest("details").open = true; lookFor(); } }, read, el("button", { class: "primary", type: "submit" }, "Search these words"))) : "",
        rows.length ? el("div", {}, el("table", { class: "cover-read" }, el("tbody", {}, rows.map(r => r.node))),
          el("p", { class: "hint" }, (fromWeb ? "Each detail has the page it comes from: open one to check it." : "Only what is printed on the cover.") + " If no site bdnex reads has the book, start from this: a form opens, and nothing is saved before you check it."),
          el("button", { type: "button", onclick: use }, item.album_id ? "Fill the empty fields of its album…" : "Create the album from the cover…")) : "",
        !got.words && !rows.length && !got.items.length && !got.note ? el("p", { class: "hint" }, "Nothing could be read on this cover.") : "",
        got.cost ? el("p", { class: "hint" }, `Cost: $${got.cost.toFixed(4)}`) : "");
    };
    api("/api/browse/sources").then(got => {
      readers = got.covers || [];
      reader.replaceChildren(...readers.map(r => el("option", { value: r.name }, r.title)));
      turnReader();
      sources = [Object.assign(main, got.items[0]), ...got.items.slice(1)];
      broken.textContent = got.problems.join(" ");
      drawSources();
    }).catch(() => {});  // (Bédéthèque alone is still there)
    const lookFor = async () => {
      if (!words.value.trim()) return;
      const source = picked(), mine = ++asked, q = words.value.trim(), here = source === main;
      found.replaceChildren(thinking(here ? "Searching the album list…" : `Searching ${source.title}…`));
      const stop = working(here ? "Searching the album list… (right after the server started, the list is still being loaded: a few seconds)" : `Searching ${source.title}…`);
      try {
        // the two boxes go as words: api() leaves a `false` out, and the server's default for `albums` is on
        const got = here ? await api("/api/albumlist/search", { params: { q, series: String(showSeries.checked), albums: String(showAlbums.checked) } })
          : await api("/api/browse/sources/search", { params: { q, source: source.name } });
        if (mine === asked) found.replaceChildren(...(got.items.length ? got.items.map(h => hitRow(h, h.about || "", !here)) : [el("p", { class: "hint" }, "Nothing found.")]));
      } catch (e) { if (mine === asked) found.replaceChildren(el("p", { class: "err" }, e.message)); } finally { stop(); }
    };
    where.addEventListener("change", turnTo);
    [showSeries, showAlbums].forEach(box => box.addEventListener("change", lookFor));  // a tick box asks again
    const likely = el("div", { class: "hits" }, thinking("Looking for the likely albums…"));
    if (!many) api("/api/browse/candidates", { params: { file_id: ids[0] } }).then(got => likely.replaceChildren(...(got.items.length ? got.items.map(c =>
      hitRow({ label: c.album, url: c.url, score: c.score }, [c.verdict, c.year, c.publisher].filter(Boolean).join(" · "))) : [el("p", { class: "hint" }, "No likely album.")])))
      .catch(e => likely.replaceChildren(el("p", { class: "err" }, e.message)));
    // the file name, shown again: it is what you search with. A single file's name, cleaned of its extension and separators, fills the search.
    const names = ids.map(id => (state.items.find(i => i.file_id === id) || {}).name).filter(Boolean);
    const guess = names.length === 1 ? names[0].replace(/\.[A-Za-z0-9]{2,4}$/, "").replace(/[_.]+/g, " ").replace(/\s+/g, " ").trim() : "";
    words.value = guess;
    const nameBox = names.length ? el("div", { class: "file-names" }, el("small", { class: "hint" }, names.length > 1 ? "The files:" : "The file:"),
      ...names.slice(0, 8).map(n => el("div", { class: "file-name" }, n)), names.length > 8 ? el("small", { class: "hint" }, `…and ${names.length - 8} more`) : null) : null;
    const lookupNote = el("div");  // where "Reading the page…" spins under the address box
    const address = el("input", { type: "text", placeholder: "https://www.bedetheque.com/…" });
    const draw = () => { sections.length = 0; fill(out, close, el("h2", { style: "margin-top:0" }, many ? `${ids.length} files: choose their album` : "Choose the album of this file"), nameBox,
      !many ? section("Likely albums", el("p", { class: "hint" }, "What the matcher thinks, best first, with the score."), likely) : null,
      section("Search for an album", el("form", { class: "row", onsubmit: e => { e.preventDefault(); lookFor(); } }, where, words, el("button", { class: "primary", type: "submit" }, "Search")),
        searchHelp, ticks, found, broken),
      many ? null : section("Search by the cover", el("div", { class: "cover-look" }, cover(`/api/files/${ids[0]}/cover?width=260`, names[0] || ""),
        el("div", {}, el("div", { class: "row" }, reader, readIt), sendRow, coverHelp, coverFound))),
      section("Paste a link", linkHelp,
        el("form", { class: "row", onsubmit: async e => { e.preventDefault(); if (!address.value.trim()) return; lookupNote.replaceChildren(thinking("Reading the page…")); try { await plan(address.value.trim(), false); } finally { lookupNote.replaceChildren(); } } }, address, el("button", { class: "primary", type: "submit" }, "Look it up")), lookupNote),
      problem);
      sections[0].open = true; };
    function showPlan(p) {
      const picks = p.rows.map(r => ({ row: r, on: el("input", { type: "checkbox", checked: !!r.target, disabled: !r.target && !p.choices.length }),
        select: p.choices.length ? el("select", {}, [el("option", { value: "" }, "(left as it is)"), ...p.choices.map(c => el("option", { value: c.id }, c.label))]) : null }));
      picks.forEach(x => { if (x.select) { x.select.value = x.row.target ? x.row.target.id : ""; x.select.addEventListener("change", () => { x.on.checked = !!x.select.value; }); } });
      const chosen = x => x.select ? x.select.value : (x.row.target && x.row.target.id);
      const apply = async () => {
        const links = picks.filter(x => x.on.checked && chosen(x)).map(x => ({ file_id: x.row.file_id, target: String(chosen(x)) }));
        if (!links.length) { problem.textContent = "Nothing is ticked."; return false; }
        problem.textContent = ""; go.disabled = true;
        const stop = working(`Linking ${links.length} file(s)… (the album pages are read afterwards, by a task)`);
        try {
          const done = await api("/api/browse/link/apply", { method: "POST", body: { source: p.source, links, fetch: true } });
          if (done.queued) { dialog.close(); state.ticked.clear(); drawTable(); drawBar(); followOperation(done.queued, `Linking ${links.length} file(s)`); return; }
          dialog.close(); state.ticked.clear(); await reloadAll(); refreshBadge();
          status.className = "hint ok"; status.replaceChildren(`${done.linked} file(s) linked. `, done.messages.some(m => /:.*(refus|not|no )/i.test(m)) ? done.messages.join(" · ") + " " : "",
            done.job ? el("a", { href: "#/tasks?job=" + done.job }, "The pages are being read: follow the task") : "");
          if (done.job) followJob(done.job);
        } catch (e) { problem.textContent = e.message; go.disabled = false; return false; } finally { stop(); }
      };
      const go = el("button", { class: "primary", type: "button", disabled: !canChange(), busy: "Linking…", onclick: apply }, `Link ${picks.filter(x => x.on.checked).length} file(s)`);
      const count = () => { go.textContent = `Link ${picks.filter(y => y.on.checked).length} file(s)`; };
      picks.forEach(x => { x.on.addEventListener("change", count); if (x.select) x.select.addEventListener("change", count); });  // (picking an album ticks its file)
      fill(out, close, el("h2", { style: "margin-top:0" }, p.title), p.note ? el("p", { class: "hint" }, p.note) : null,
        el("p", { class: "hint" }, "Check each file's album; untick one to leave it as it is. Nothing is linked until you press the button."),
        el("div", { class: "link-list" }, el("table", { class: "lib-table" }, el("tbody", {}, picks.map(x => el("tr", {}, el("td", {}, x.on), el("td", { class: "link-name" }, x.row.name),
          el("td", {}, x.select || (x.row.target ? x.row.target.label : el("span", { class: "hint" }, "no album found")), x.row.target && x.row.target.detail ? el("small", { class: "hint" + (x.row.target.warn ? " warn" : "") }, " " + x.row.target.detail) : null)))))),
        problem, el("div", { class: "row d-actions" }, go, el("button", { type: "button", onclick: draw }, "Back")));
    }
    draw();
    if (!dialog.open) { dialog.replaceChildren(slot, out); dialog.showModal(); } else dialog.replaceChildren(slot, out);
  }

  return { bulkDialog, versionDialog, linkDialog };
}

let libraryRestore = null, libraryShellNode = null;
const libraryShell = () => libraryShellNode;

const CONFIRMED = "Review:confirmed";
const NOT_CONFIRMED = "Review:not confirmed";  // the filter group and value of browse.GROUPS

// `page`: the Library, or another page that is the same list with something of its own (the Imports page: its own title, a panel above, and the files added last
// by default). `page.id` is its address (`#/library`, `#/imports`); `page.top` an element drawn above the list.
async function drawLibrary(params, page = { id: "library" }) {
  const mine = ++drawToken;
  if (page.defaultFacet && ![...params.keys()].length) params = new URLSearchParams([["facet", page.defaultFacet]]);
  // A scoped page (Imports) is about the files that came in a window of time: every folder, count and list is of those files, not of the library.
  const scoped = !!page.scoped, scopes = ["to check", "last day", "last 7 days", "last 30 days", "any time"];
  const isRun = v => /^run:[\d.]+:[\d.]+$/.test(v || "");
  komgaStatus();  // starts the background reading of Komga's books (nothing when Komga is not set up), so the button of a file is at once
  const treeToggled = new Set();  // folders opened or closed by hand while a find is in use
  const state = { sort: "", desc: false, treeFilter: null, onlyCheck: params.get("check") === "1", folders: new Set(params.getAll("folder")), facets: new Set(params.getAll("facet")), search: (params.get("q") || "").trim(), open: new Set([""]), tab: ((params.getAll("facet").length && !params.getAll("folder").length)) ? "filters" : "folders", scope: scoped ? (scopes.includes(params.get("scope")) || isRun(params.get("scope")) ? params.get("scope") : "to check") : "",
                  items: [], count: 0, current: null, ticked: new Set(), last: null, virtual: ["virtual", "after"].includes(params.get("show")), counts: null,
                  view: ["details", "small", "large", "compare"].includes(localStorage.getItem("bdnex.libview")) ? localStorage.getItem("bdnex.libview") : "details" };
  // The order of the Imports page outlives a redraw (the page draws itself again when an import ends), not the visit: a new one starts in the folders' order.
  const SORT_KEY = "bdnex.imports.sort";
  if (scoped) { try { Object.assign(state, JSON.parse(sessionStorage.getItem(SORT_KEY) || "{}")); } catch (e) { /* the folders' order */ } }
  function sortBy(key, desc) {
    state.sort = key; state.desc = desc;
    if (scoped) { try { sessionStorage.setItem(SORT_KEY, JSON.stringify({ sort: key, desc })); } catch (e) { /* only for this drawing */ } drawOrder(); }
    load(false);
  }
  // (the Imports page) the order as a box, because the small and large icons and a phone have no header to click. An order chosen on a header is named in it.
  const orderBox = el("select", { "aria-label": "order of the files", onchange: () => sortBy(orderBox.value === "newest" ? "added" : "", orderBox.value === "newest") });
  function drawOrder() {
    const now = !state.sort ? "" : state.sort === "added" && state.desc ? "newest" : "column", named = FIELD_COLUMNS[state.sort];
    orderBox.replaceChildren(...[["", "By folder"], ["newest", "Newest first"], ...(now === "column" ? [["column", "By " + (named ? (named.name || named.label).toLowerCase() : state.sort === "file" ? "file name" : state.sort === "colour" ? "colour" : "rating")]] : [])]
      .map(([value, text]) => el("option", { value, selected: value === now }, text)));
  }
  const readTree = () => {
    const q = new URLSearchParams();
    if (state.virtual) q.set("virtual", "true");
    if (scoped && state.scope !== "any time") q.set("scope", state.scope);
    return api("/api/browse/tree" + (q.toString() ? "?" + q : ""));
  };
  // Each library has its own folders: the ones chosen in the other are kept for when you switch back. The ticks are of files and stay.
  let otherFolders = new Set();
  async function treeOfMode() {
    const mode = state.virtual, scope = state.scope;
    try { const read = await readTree(); if (mode !== state.virtual || scope !== state.scope) return; tree = read; } catch (e) { return; }
    drawTree(tree); drawCheckNote();
  }
  function setMode(on) {
    if (state.virtual === on) return;
    state.virtual = on;
    [state.folders, otherFolders] = [otherFolders, state.folders];
    state.treeFilter = null; treeToggled.clear();
  }
  let [tree, found] = await Promise.all([readTree(), api("/api/browse/facets", { params: { scope: scoped && state.scope !== "any time" ? state.scope : "" } })]);  // (`tree` is replaced when the counts are read again)
  if (mine !== drawToken) return;

  for (const f of state.folders) { const parts = f.split("/"); for (let i = 1; i < parts.length; i++) state.open.add(parts.slice(0, i).join("/") + "|"); }  // show where a selected folder is
  let wanted = Number(params.get("file")) || null;  // a link to one file
  let shell = null;  // the page's layout (the drawer on a phone is a class of it)
  const treeBox = el("div", { class: "lib-tree", hidden: state.tab !== "folders" }), filterBox = el("div", { class: "lib-filters", hidden: state.tab !== "filters" });
  // the search of the albums page, in the language of `bdnex ls`: its files are listed here, with the sheets, the views and the forms of every list
  const searchInput = el("input", { type: "search", value: state.search, placeholder: "Search albums: series:nains year:2010..2015 ^genre:humour", "aria-label": "search albums", title: "The same words as `bdnex ls`: field:value, ranges, ::regex, ^ to exclude" });
  const searchForm = el("form", { class: "row lib-search", onsubmit: e => { e.preventDefault(); state.search = searchInput.value.trim(); changed(true); } }, searchInput, el("button", { type: "submit" }, "Search"));
  if (scoped) {  // the Imports page: suggestions of what it lists (the inbox), and a choice is searched here, among those files
    suggestions(searchForm, searchInput, { scope: () => state.scope === "any time" ? "" : state.scope, pick: query => { searchInput.value = query; state.search = query; changed(true); } });
  }
  const chips = el("div", { class: "row lib-chips" }), table = el("div", { class: "panel scroll" }), more = el("div", { class: "more" });
  autoLoad(more);  // "Show more" presses itself when the end of the list comes near
  // Physical library | Virtual library: the same list, with the files where they are or where `Write, convert and move` would put them
  const modeSwitch = () => el("span", { class: "lib-mode keep", role: "group", "aria-label": "which library is shown" },
    [[false, "Physical library", "Your files as they are on the disk now"], [true, "Virtual library", "Your files as they will be after Actions → Write, convert and move. A preview: nothing is changed"]].map(([on, text, title]) =>
      el("button", { type: "button", title, class: state.virtual === on ? "on" : "", "aria-pressed": String(state.virtual === on),
        onclick: () => { if (state.virtual === on) return; setMode(on); remember(); drawTree(tree); treeOfMode(); load(false); } }, text)));
  const detail = el("div", { class: "lib-detail" }), status = el("p", { class: "hint" }), bar = el("div", { class: "row lib-bar" });
  // The toolbar sticks under the page's top bar and paints a band above itself so the list does not show there. That band must only exist while it
  // sticks: otherwise (a small screen, a toolbar of several lines) it covers the search and the chips just above it. A mark before the bar tells which.
  const barMark = el("div", { class: "lib-bar-mark", "aria-hidden": "true" });
  if (typeof IntersectionObserver !== "undefined") new IntersectionObserver(([e]) => bar.classList.toggle("stuck", !e.isIntersecting && e.boundingClientRect.width > 0 && e.boundingClientRect.top < (e.rootBounds ? e.rootBounds.top : 48)), { rootMargin: "-48px 0px 0px 0px" }).observe(barMark);  // (it fires once, when the mark crosses the edge 48 px down: compared with that edge, not with 0, which a gradual scroll never reaches at that moment)
  // (a phone only: the button that opens the folders drawer; it lives in the toolbar, which stays in view while the list scrolls)
  const panelButton = el("button", { type: "button", class: "lib-panel-btn", onclick: () => setPanel(true) }, "\u2630 Folders and filters");

  // The selection is in the address, so a view can be bookmarked; no redraw. A step that changes what you look at (a folder, a filter, a
  // file) is a step of the browser's history too (`push`), so the Back button goes to the step before it, not to the page before the Library.
  // Browsing inside a step (the arrows of a file's sheet, ticks) only replaces the entry.
  const remember = push => {
    const q = new URLSearchParams();
    state.folders.forEach(f => q.append("folder", f)); state.facets.forEach(f => q.append("facet", f));
    if (state.search) q.set("q", state.search);
    if (scoped) q.set("scope", state.scope);
    if (state.current) q.set("file", String(state.current.file_id));
    if (state.virtual) q.set("show", "virtual");
    const url = "#/" + (page.id || "library") + (q.toString() ? "?" + q : "");
    const drawer = !!(shell && shell.classList.contains("panel-open"));
    const sheet = !!state.current && !!(push || (history.state && history.state.sheet));  // this entry opened the file's card
    if (push && url !== location.hash) history.pushState({ drawer, sheet }, "", url); else history.replaceState({ drawer, sheet }, "", url);
  };
  // Opening a file is ONE step of the history, whichever file you then look at: the first opens the card (a step), the next ones replace it, so the cross
  // (a Back) closes it at once instead of going back through every file you opened (fifty files, fifty closes).
  // a heart given in an album's popup, over this list: the list shows it at once
  const onHeart = e => {
    if (!detail.isConnected) { document.removeEventListener("bdnex-heart", onHeart); return; }
    const item = state.items.find(i => i.file_id === e.detail.file_id);
    if (item && item !== e.detail) { item.favorite = e.detail.favorite; drawTable(); if (state.current === item) drawDetail(); }
  };
  document.addEventListener("bdnex-heart", onHeart);
  const openFile = item => {
    const open = !!state.current && !!(history.state && history.state.sheet);
    state.current = item; remember(!open); drawTable(); drawDetail();
  };
  const closeFile = () => {
    if (history.state && history.state.sheet) { history.back(); return; }  // the step that opened it: Back puts the list as it was
    state.current = null; remember(); drawTable(); drawDetail();
  };
  // The keys of a file's card: Esc closes it, as it does a window, and ← → press its two arrows. Not while something else is on top of it (a window has
  // its own keys), while you are typing, or with Alt, Ctrl or ⌘ (Alt-← is the browser's Back).
  const ARROWS = { ArrowLeft: "previous file", ArrowRight: "next file" };
  const onCardKey = e => {
    if (!detail.isConnected) { document.removeEventListener("keydown", onCardKey); return; }  // another page was drawn since
    if (!(e.key === "Escape" || ARROWS[e.key]) || e.repeat || e.defaultPrevented || e.altKey || e.ctrlKey || e.metaKey || e.shiftKey || !state.current
      || document.querySelector("dialog[open]") || /^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement.tagName) && document.activeElement.type !== "checkbox") return;
    e.preventDefault();
    if (e.key === "Escape") closeFile();
    else { const arrow = detail.querySelector(`.sheet-bar [aria-label="${ARROWS[e.key]}"]`); if (arrow) arrow.click(); }  // (greyed out at either end: nothing happens)
  };
  // ---------------------------------------------------------------- keys for the list (what the terminal screen had, for the things done most)
  // One letter, when you are not typing and no window is open. What a key opens is what its button opens: a write, a convert and a move show their preview first and
  // run nothing by themselves; unlinking and trashing ask first. "The files" are the ticked ones, else the file you are looking at.
  const KEY_OF = { write: "W", convert: "V", move: "M", trash: "Del" };  // (shown in the Actions menu)
  const KEYS = [["j / k", "next / previous file"], ["Space", "tick or untick the file you are looking at"], ["a / n", "tick all of this selection / untick all"],
    ["c", "confirm the match (turns green)"], ["w", "write the tags…"], ["v", "convert CBR / PDF to CBZ…"], ["m", "write, convert and move…"],
    ["e", "edit…"], ["f", "heart / take it off"], ["l", "match with an album…"], ["r", "match the ticked again"], ["u", "unlink the ticked (asks first)"],
    ["Delete", "move the ticked to the trash (asks first)"], ["?", "this list"]];
  const keysWindow = () => {
    const dialog = document.querySelector("#dialog");
    dialog.replaceChildren(el("button", { class: "d-close", "aria-label": "close", onclick: () => dialog.close() }, "×"),
      el("div", { style: "padding:18px" }, el("h2", { style: "margin-top:0" }, "Keyboard shortcuts"),
        el("p", { class: "hint" }, "In the Library, when you are not typing in a box. They work on the ticked files, or on the file you are looking at when none is ticked."),
        el("table", {}, el("tbody", {}, KEYS.map(([key, what]) => el("tr", {}, el("td", {}, ...key.split(" / ").flatMap((k, i) => i ? [" / ", el("kbd", {}, k)] : [el("kbd", {}, k)])), el("td", {}, what)))))));
    if (!dialog.open) dialog.showModal();
  };
  const onListKey = e => {
    if (!shell || !shell.isConnected) { document.removeEventListener("keydown", onListKey); return; }  // another page was drawn since
    if (e.defaultPrevented || e.altKey || e.ctrlKey || e.metaKey || e.repeat || (e.shiftKey && e.key !== "?") || document.querySelector("dialog[open]")) return;
    const here = document.activeElement, typing = here && (/^(TEXTAREA|SELECT)$/.test(here.tagName) || here.tagName === "INPUT" && here.type !== "checkbox" || here.isContentEditable);
    if (typing) return;
    const key = e.key.length === 1 ? e.key.toLowerCase() : e.key, ticked = [...state.ticked];
    const files = ticked.length ? ticked : state.current ? [state.current.file_id] : [];
    const say = text => toast(text);
    const needs = (ids, text) => { if (!ids.length) { say(text); return false; } if (!canChange()) { say("This page is read-only: `api.allow_changes` lets you change files here."); return false; } return true; };
    const doing = command => { if (needs(files, "Tick some files first (Space ticks the file you are looking at).")) actionDialog(ACTIONS.find(a => a.command === command), files, ticked.length ? `the ${ticked.length} ticked file(s)` : "the file you are looking at", false); };
    let done = true;
    switch (key) {
      case "j": case "k": {
        const arrow = detail.querySelector(`.sheet-bar [aria-label="${key === "j" ? "next file" : "previous file"}"]`);
        if (arrow) arrow.click(); else if (!state.current && state.items.length) openFile(state.items[key === "j" ? 0 : state.items.length - 1]);  // (no card yet: the first, or with k the last)
        break;
      }
      case " ": {
        if (here && here.closest("button, a, summary, input")) { done = false; break; }  // (Space on a focused button presses it)
        const index = state.current ? state.items.findIndex(i => i.file_id === state.current.file_id) : -1;
        if (index < 0) { say("Open a file first (j), then Space ticks it."); break; }
        tick(index, !state.ticked.has(state.current.file_id), false);
        break;
      }
      case "a": if (state.count) tickAll(); break;
      case "n": if (ticked.length) { state.ticked.clear(); drawTable(); } break;
      case "c": if (needs(files, "Tick files first (or open one): c confirms their match.")) decideTicked("keep", ticked.length ? undefined : files); break;  // (the ticked ones are unticked after, as the button does)
      case "w": doing("write"); break;
      case "v": doing("convert"); break;
      case "m": doing("move"); break;
      case "e": if (needs(files, "Tick files first (or open one): e edits them.")) bulkDialog(files); break;
      case "f": if (needs(files, "Tick files first (or open one): f puts the heart on them.")) toggleHeart(files); break;
      case "l": if (needs(files, "Tick files first (or open one): l chooses their album.")) linkDialog(files); break;
      case "r": if (needs(ticked, "Tick files first: r looks for their album again.")) matchAgain(ticked); break;
      case "u": if (needs(ticked, "Tick files first: u removes their match.")) unlinkTicked(); break;
      case "Delete": if (needs(ticked, "Tick files first: Delete moves them to the trash.")) trashTicked(); break;
      case "?": keysWindow(); break;
      default: done = false;
    }
    if (done) e.preventDefault();
  };
  // Back and Forward inside the Library: the page puts the step back without drawing everything again (route() asks it first)
  const restore = p => {
    if (!shell || !shell.isConnected || location.hash.slice(2).split("?")[0] !== (page.id || "library")) return false;  // (another page that draws this list: drawn again)
    // Closing (or opening) a file's card is a step of the history too: when the folders, filters, search and window of time are the same, only the card
    // changes. The list stays as it is and so do the ticks (they were cleared with it before: you ticked files, looked at one, and lost your selection).
    const same = (a, b) => a.size === b.size && [...a].every(x => b.has(x));
    const search = (p.get("q") || "").trim(), file = Number(p.get("file")) || null;
    const scope = !scoped ? state.scope : scopes.includes(p.get("scope")) || isRun(p.get("scope")) ? p.get("scope") : "to check";
    const virtual = ["virtual", "after"].includes(p.get("show"));
    if (state.items.length && virtual === state.virtual && same(new Set(p.getAll("folder")), state.folders) && same(new Set(p.getAll("facet")), state.facets) && search === state.search && scope === state.scope) {
      const current = file ? state.items.find(i => i.file_id === file) || null : null;
      if (!file || current) {
        state.current = current;
        shell.classList.toggle("panel-open", !!(history.state && history.state.drawer));
        drawTable(); drawDetail();
        return true;
      }
    }
    const rescoped = scope !== state.scope, modeChanged = virtual !== state.virtual;
    if (modeChanged) setMode(virtual); else state.ticked.clear();
    state.folders = new Set(p.getAll("folder")); state.facets = new Set(p.getAll("facet")); state.search = (p.get("q") || "").trim();
    if (scoped) state.scope = scopes.includes(p.get("scope")) || isRun(p.get("scope")) ? p.get("scope") : "to check";
    if (rescoped || modeChanged) treeOfMode();
    for (const f of state.folders) { const parts = f.split("/"); for (let i = 1; i < parts.length; i++) state.open.add(parts.slice(0, i).join("/") + "|"); }
    wanted = Number(p.get("file")) || null; searchInput.value = state.search;
    shell.classList.toggle("panel-open", !!(history.state && history.state.drawer));
    drawTree(tree); drawFilters(found.groups); load(false);
    return true;
  };
  libraryRestore = restore;
  window.addEventListener("popstate", () => { if (shell && shell.isConnected && shell === libraryShell()) shell.classList.toggle("panel-open", !!(history.state && history.state.drawer)); });
  const queryString = (offset) => {
    const q = new URLSearchParams({ limit: "100", offset: String(offset) });
    state.folders.forEach(f => q.append("folder", f)); state.facets.forEach(f => q.append("facet", f));
    if (state.search) q.set("q", state.search);
    if (scoped && state.scope !== "any time") q.set("scope", state.scope);
    if (state.virtual) q.set("virtual", "true");
    if (state.sort) { q.set("sort", state.sort); if (state.desc) q.set("desc", "true"); }
    return q.toString();
  };

  // ---------------------------------------------------------------- the files of the selection
  let appending = false;  // (the next page is asked for once at a time: the list fills by itself as the end comes near)
  async function load(append) {
    if (append && appending) return;
    appending = !!append;
    try { await loadFiles(append); } finally { appending = false; }
  }
  async function loadFiles(append) {
    const token = ++drawToken;
    const offset = append ? state.items.length : 0;
    const say = text => { fill(status, el("span", { class: "spin small", "aria-hidden": "true" }), text); status.className = "hint"; };
    say(" Loading the files…");
    // (the server usually has the virtual library ready: only a wait is explained)
    const slow = state.virtual ? setTimeout(() => { if (token === drawToken) say(" Working out where every file goes… (a few seconds the first time on a big collection)"); }, 1500) : null;
    let data;
    try { data = await api("/api/browse/files?" + queryString(offset)).finally(() => clearTimeout(slow)); } catch (e) {
      if (token === drawToken && !append) { state.items = []; state.count = 0; state.current = null; drawTable(); drawChips(); drawDetail(); }  // (not the files of the selection before, under the new one's name)
      status.textContent = e.message; status.className = "hint err"; return;
    }
    if (token !== drawToken) return;
    takeCounts(data);
    state.items = append ? [...state.items, ...data.items] : data.items;
    state.count = data.count;
    // a link to one file (or a find result) that is not on the first page: read on until it is there
    while (!append && wanted && !state.items.some(i => i.file_id === wanted) && state.items.length < state.count) {
      try { const more = await api("/api/browse/files?" + queryString(state.items.length)); if (token !== drawToken || !more.items.length) break; state.items = [...state.items, ...more.items]; } catch (e) { break; }
    }
    if (!append) state.current = state.items.find(i => i.file_id === wanted) || null;
    if (!append) wanted = null;
    drawTable(); drawChips(); drawDetail();
  }
  // The virtual library is shown as it was last worked out while the server works it out again (`updating`): asked again until it is new.
  let planTimer = null;
  function takeCounts(data) {
    state.counts = state.virtual ? { moving: data.moving, unplaced: data.unplaced, updating: data.updating } : null;
    clearTimeout(planTimer);
    if (state.virtual && data.updating) planTimer = setTimeout(askPlan, 4000);
  }
  async function askPlan() {
    if (!shell || !shell.isConnected || !state.virtual) return;
    let data;
    try { data = await api("/api/browse/files?virtual=true&limit=1"); } catch (e) { data = { updating: true }; }
    if (!shell || !shell.isConnected || !state.virtual) return;
    if (data.updating) { planTimer = setTimeout(askPlan, 4000); return; }
    try { await reloadAll(); } catch (e) { planTimer = setTimeout(askPlan, 4000); }
  }
  // The album pages of a new link are read by a task. When it ends, the page asks again, so the card shows the metadata that came in
  // without a click back on the file (it gives up when you leave the page, or after ten minutes).
  async function followJob(id) {
    // (a task ahead of it in the queue may run a long time; another page: nothing to refresh here)
    const job = await waitForJob(id, { looks: 1800, stop: () => !shell || !shell.isConnected });
    if (!job) return;
    try { await reloadAll(); refreshBadge(); } catch (e) { return; }
    status.className = job.status === "done" ? "hint ok" : "hint warn";
    status.replaceChildren(job.status === "done" ? "\u2713 The album pages were read: the details are up to date. "
      : "The task that reads the album pages ended with a problem. ", el("a", { href: "#/tasks?job=" + id }, "See the task"));
  }
  // A change asked while a task runs is queued by the server (it answers `queued: <job>`): it is done when its turn comes, in order. This
  // follows it, says where it is, then draws the Library again with the result.
  // The ticked files go through the matching again, as a new import would (the task `match-again`): it is followed here, and the list is read again.
  async function matchAgain(ids) {
    if (!(await askYes(`Look for the album of the ${ids.length} ticked file(s) again? Sure matches are applied and unsure ones are decided by their covers. Files you confirmed or matched yourself are left alone. No comic file is changed.`, "Match again"))) return;
    try {
      const job = await api("/api/jobs", { method: "POST", body: { command: "match-again", query: ["fileid:" + ids.join(",")], preview: false, queue: true } });
      state.ticked.clear(); drawTable(); drawBar();
      followOperation(job.id, `Matching ${ids.length} file(s) again`);
    } catch (e) { status.className = "hint warn"; status.replaceChildren(e.message); }
  }
  async function followOperation(id, text) {
    const link = el("a", { href: "#/tasks?job=" + id }, "the queue");
    const job = await waitForJob(id, { stop: () => !shell || !shell.isConnected, onLook: now => {
      status.className = "hint warn";
      status.replaceChildren(now.status === "queued" ? `${text}: waiting for the running task to end, then it is done by itself. ` : `${text}: going on… `, link);
    } });
    if (!job) return;
    try { await reloadAll(); refreshBadge(); } catch (e) { return; }
    const r = job.result || {};
    status.className = job.status === "done" ? "hint ok" : "hint warn";
    status.replaceChildren(job.status === "done" ? `\u2713 ${text}: done${r.linked != null ? ` (${r.linked} linked)` : r.changed != null ? ` (${r.changed} album(s) changed)` : r.done != null ? ` (${r.done})` : ""}. `
      : `${text}: it did not finish (${job.status}). `, el("a", { href: "#/tasks?job=" + id }, "See the task"));
    if (job.status === "done" && r.job) followJob(r.job);  // the pages of the new albums are read by a task: refresh again when it ends
  }
  // A task started from the window of an action ended (a move, a write…): the list and the counts are read again, and a file that left the list is no longer ticked.
  const MOVES = ["write", "move", "convert", "repair"];
  const onTaskEnded = async e => {
    if (!table.isConnected) { document.removeEventListener("bdnex:task-ended", onTaskEnded); return; }  // another page was drawn since
    try {
      await reloadAll(); refreshBadge();
      if (MOVES.includes(e.detail.command)) {
        const here = new Set(state.items.map(i => i.file_id));
        (e.detail.ids || []).forEach(id => { if (!here.has(id)) state.ticked.delete(id); });
        drawTable(); drawBar();
      }
    } catch (err) { console.error("task-ended refresh", err); }
  };
  document.addEventListener("bdnex:task-ended", onTaskEnded);
  const reloadAll = async () => {  // after a decision: the counts of the tree and the page again
    tree = await readTree();  // kept: the next redraw (opening a folder, choosing another) must not bring the old colours back
    drawTree(tree);
    const keep = state.current && state.current.file_id, shown = Math.max(100, state.items.length);
    const q = new URLSearchParams(queryString(0));
    q.set("limit", String(Math.min(shown, 1000)));
    const data = await api("/api/browse/files?" + q);
    takeCounts(data);
    state.items = data.items; state.count = data.count;
    state.current = state.items.find(i => i.file_id === keep) || null;
    drawTable(); drawChips(); drawDetail();
  };

  const GROUP_SEP = "\u001f", selectionOf = n => n.group ? n.path + GROUP_SEP + n.group : n.path;  // a letter group is chosen as `parent<sep>letter`
  function drawChips() {
    const parts = [...state.folders].map(f => ({ text: "folder: " + (f.includes(GROUP_SEP) ? `${f.split(GROUP_SEP)[0] || "(top)"}, letter ${f.split(GROUP_SEP)[1]}` : (f || "(top)")), drop: () => state.folders.delete(f) }))
      .concat([...state.facets].map(f => ({ text: f.replace(":", ": "), colour: f.startsWith("Colour:") ? f.slice(7) : "", drop: () => state.facets.delete(f) })))
      .concat(state.search ? [{ text: "search: " + state.search, drop: () => { state.search = ""; searchInput.value = ""; } }] : []);
    chips.replaceChildren(...parts.map(p => el("button", { class: "chip" + (p.colour ? " lv-" + p.colour : ""), title: "Stop listing this one (nothing is deleted)", onclick: () => { p.drop(); changed(); } },
        p.colour ? el("span", { class: "lv-dot lv-bg-" + p.colour, "aria-hidden": "true" }) : null, p.colour ? " " : null, p.text, " ×")),  // (a colour filter is drawn in its colour, as the dots of the list)
      ...(parts.length ? [el("button", { title: "Only unselects the folders and filters: no file is touched or deleted", onclick: () => { state.folders.clear(); state.facets.clear(); state.search = ""; searchInput.value = ""; changed(); } }, "Unselect all")] : []));
    drawCheckNote();
    status.className = "hint";
    status.textContent = `${state.count} file(s)` + (parts.length ? "" : " in the whole library") + (state.count > state.items.length ? `, ${state.items.length} shown` : "") + (state.counts ? " · " + virtualSummary() : "");
  }

  // Why the folder you opened is to check, and what to do about it: the Library's own form for its files, or "it is fine as it is" (a folder that really holds several series)
  const checkNote = el("div", { class: "panel lib-checknote", hidden: true });
  function drawCheckNote() {
    const find = (n, path) => n.path === path && !n.group ? n : n.children.map(c => find(c, path)).find(Boolean);
    const one = state.folders.size === 1 ? [...state.folders][0] : null;
    const node = one !== null && !one.includes(GROUP_SEP) ? find(tree, one) : null;
    if (!node || !node.check) { checkNote.hidden = true; return; }
    const say = async fine => {
      try { await api("/api/browse/folder-fine", { method: "POST", body: { folder: node.path, fine } }); tree = await readTree(); drawTree(tree); drawCheckNote(); }
      catch (e) { alert(e.message); return false; }
    };
    checkNote.hidden = false;
    fill(checkNote, el("div", { class: "row" }, el("span", { class: "chk" }, "\u2260 "), el("strong", {}, node.fine ? "You said this folder is fine: " : "To check by hand: "), node.check),
      node.series && node.series.length > 1 ? el("div", { class: "hint" }, "Series: " + node.series.join(" · ")) : null,
      node.dests && node.dests.length > 1 ? el("div", { class: "hint" }, "Would go to: " + node.dests.join(" · ")) : null,
      el("div", { class: "row" },
        el("button", { type: "button", disabled: !(app.overview && app.overview.allow_changes), title: "Ticks the files of this folder and opens the form for them: set the series (or the collection, the publisher…) they should share",
          onclick: async () => { state.ticked.clear(); await tickAll(); if (state.ticked.size) bulkDialog([...state.ticked]); } }, "Edit the files of this folder…"),
        el("button", { type: "button", disabled: !(app.overview && app.overview.allow_changes), busy: "Saving…", onclick: () => say(!node.fine) }, node.fine ? "Check it again" : "It is fine as it is")));
  }

  // Compare covers: the file's own first page next to the cover Bédéthèque shows for its album (the cover of the edition you chose, when it is
  // downloaded), so fifty matches are checked by eye in one screen. A click on a pair opens the file, as in the other views; Ctrl-click ticks it (Shift-click: everything from the last tick),
  // "Confirm the ticked" then confirms them all at once. The picture a pair shows is a help: a missing cover is said, never an error.
  function coverChain(paths, onUsed) {
    const box = el("div", { class: "cover" }), img = el("img", { alt: "", loading: "lazy" });
    let at = 0;
    const next = () => {
      if (at >= paths.length) { img.remove(); box.append(el("span", { class: "ph" }, "?")); if (onUsed) onUsed(-1); return; }
      if (onUsed) onUsed(at);
      picture(img, paths[at++]);
    };
    img.addEventListener("error", next);
    box.append(img); next();
    return box;
  }
  function drawCompare() {
    const tiles = state.items.map((item, index) => {
      const site = item.album_id ? [...(item.edition ? [`/api/albums/${item.album_id}/editions/${encodeURIComponent(item.edition)}/cover`] : []), `/api/albums/${item.album_id}/cover`] : [];
      const said = el("figcaption", {}, item.album_id ? "Bédéthèque" : "no album");
      const siteBox = site.length ? coverChain(site, used => { said.textContent = used < 0 ? "Bédéthèque: no cover saved" : (item.edition && used === 0 ? "Bédéthèque · the edition you chose" : "Bédéthèque"); }) : el("div", { class: "cover" }, el("span", { class: "ph" }, "—"));
      const on = state.ticked.has(item.file_id);
      return el("div", { class: "vs" + (on ? " ticked" : "") + (state.current === item ? " current" : ""), title: item.name,
          onmousedown: noTextSelect, onclick: e => pick(e, index, item) },
        el("div", { class: "vs-covers" },
          // your file's cover carries the same marks as in the small and large icons (tick, colour dot, heart, format, read), so a file is handled the same way in every view
          el("figure", {}, el("div", { class: "thumb" }, coverChain([`/api/files/${item.file_id}/cover?width=260`]),
            el("input", { type: "checkbox", class: "tk", "aria-label": "tick " + item.name, checked: on,
              onclick: e => { e.stopPropagation(); tick(index, e.target.checked, e.shiftKey); } }),
            dot(item.level), readOver(item), heart(item, drawTable), readEye(item), el("span", { class: "fmt-corner" }, formatBadge(item.format)), item.corrupted ? brokenMark() : null), el("figcaption", {}, "your file")),
          el("figure", {}, siteBox, said)),
        el("div", { class: "cap" }, item.name, item.spare ? el("span", { class: "tag" }, "spare") : null),
        el("div", { class: "cap2" }, item.album || "no album"),
        sizeLine(item), addedLine(item),
        el("div", { class: "vs-foot" },
          item.cover != null ? el("span", { class: "tag " + (item.cover >= 60 ? "ok" : item.cover >= 30 ? "warn" : "bad"), title: "How much the two covers look alike (0-100)" }, `covers ${Math.round(item.cover)}%`) : el("span", { class: "hint" }, "not compared"),
          el("button", { type: "button", class: "linkish", onclick: e => { if (modified(e)) return; e.stopPropagation(); openFile(item); } }, "details")));
    });
    table.replaceChildren(el("div", { class: "lib-grid compare" }, tiles));
    drawBar();
    more.replaceChildren(...(state.count > state.items.length ? [el("button", { onclick: () => load(true) }, `Show more (${state.count - state.items.length})`)] : []));
  }

  // small or large icons: the file's first page as a thumbnail (the browser loads the ones in sight only)
  function drawGrid() {
    const width = state.view === "small" ? 200 : 360;
    const tiles = state.items.map((item, index) => el("div", { class: "tile" + (state.current === item ? " current" : "") + (state.ticked.has(item.file_id) ? " ticked" : ""), title: [item.name, item.album].filter(Boolean).join(" — "),
        onmousedown: noTextSelect, onclick: e => pick(e, index, item) },
      el("div", { class: "thumb" }, cover(`/api/files/${item.file_id}/cover?width=${width}`, item.name),
        el("input", { type: "checkbox", class: "tk", "aria-label": "tick " + item.name, checked: state.ticked.has(item.file_id),
          onclick: e => { e.stopPropagation(); tick(index, e.target.checked, e.shiftKey); } }), dot(item.level), ratingMini(item.rating, item.votes, true, item.weighted), readOver(item), item.corrupted ? brokenMark() : null, heart(item, drawTable), readEye(item), el("span", { class: "fmt-corner" }, formatBadge(item.format))),
      el("div", { class: "cap" }, shownName(item), item.spare ? el("span", { class: "tag" }, "spare") : null, moveMark(item)),
      sizeLine(item), addedLine(item),
      state.view === "large" && item.album ? el("div", { class: "cap2" }, item.album) : null));
    table.replaceChildren(el("div", { class: "lib-grid " + state.view }, tiles));
    drawBar();
    more.replaceChildren(...(state.count > state.items.length ? [el("button", { onclick: () => load(true) }, `Show more (${state.count - state.items.length})`)] : []));
  }
  function virtualSummary() {
    const n = x => x.toLocaleString("en"), { moving, unplaced, updating } = state.counts, stay = state.count - moving - unplaced;
    return [updating ? "Updating after a change…" : "", `${n(moving)} will move or be renamed`, `${n(stay)} unchanged`, unplaced ? `${n(unplaced)} can not be placed (at the end of the list)` : ""].filter(Boolean).join(" · ") + ". A preview: nothing is changed.";
  }
  const shownName = item => state.virtual && item.dest ? item.dest.split("/").pop() : item.name;
  // the File cell of the virtual library: the new folder over the new name; where it is now on hover
  // what `Write, convert and move` will do to a file that is not where, or not named as, the virtual library shows it
  function moveMark(item) {
    if (!state.virtual || !item.dest || !item.moving) return null;
    const split = path => { const cut = path.lastIndexOf("/"), name = path.slice(cut + 1), dot = name.lastIndexOf("."); return [path.slice(0, Math.max(cut, 0)), dot < 0 ? name : name.slice(0, dot), dot < 0 ? "" : name.slice(dot + 1).toLowerCase()]; };
    const [folder, name, format] = split(item.now || ""), [toFolder, toName, toFormat] = split(item.dest);
    const what = [folder !== toFolder ? "move" : name !== toName ? "rename" : "", format !== toFormat ? "convert" : ""].filter(Boolean).join(" + ") || "rename";
    return el("span", { class: "tag warn move-mark", title: `Now: ${item.now}\nAfter Write, convert and move: ${item.dest}` }, el("span", { "aria-hidden": "true" }, "\u21E2 "), what);
  }
  // when the files are in the order they came in, each says when (a line here, the Added column in the table): nothing more to read in the other orders
  const addedLine = (item, style = "sz") => state.sort === "added" && addedOn(item) ? el("div", { class: style, title: "Added to the library" }, addedOn(item)) : null;
  function fileCell(item) {
    const mb = item.fields && item.fields.size != null ? el("small", { class: "hint size-hint", title: "Size of the file" }, " " + megabytes(item.fields.size)) : null;  // (always in view: the Size column is far to the right)
    if (!state.virtual) return [item.name, mb, item.spare ? el("span", { class: "tag" }, "spare") : null];
    if (!item.dest) return [item.name, mb, el("span", { class: "tag bad" }, "can not be placed"), el("div", { class: "vpath-why" }, item.dest_why)];
    const cut = item.dest.lastIndexOf("/");
    return [shownName(item), mb, item.spare ? el("span", { class: "tag" }, "spare") : null, moveMark(item) || el("span", { class: "tag" }, "unchanged"),
      el("div", { class: "vpath-folder" }, cut < 0 ? "the top folder" : item.dest.slice(0, cut + 1))];
  }
  function drawTable() {
    if (!state.items.length) { table.replaceChildren(el("p", { class: "hint" }, "No file for this selection.")); more.replaceChildren(); drawBar(); return; }  // (the bar too: it still counted the files of the selection before)
    if (state.view === "compare") { drawCompare(); return; }
    if (state.view !== "details") { drawGrid(); return; }
    const rows = state.items.map((item, index) => el("tr", { class: [state.current === item ? "current" : "", state.ticked.has(item.file_id) ? "ticked" : ""].join(" ").trim(), onmousedown: noTextSelect, onclick: e => pick(e, index, item) },
      el("td", { onclick: e => { if (!modified(e)) e.stopPropagation(); } }, el("input", { type: "checkbox", "aria-label": "tick " + item.name, checked: state.ticked.has(item.file_id),
        onclick: e => { e.stopPropagation(); tick(index, e.target.checked, e.shiftKey); } })),  // (or the row takes it as a second click)
      el("td", {}, dot(item.level), ratingMini(item.rating, item.votes, true, item.weighted)),
      // on a phone the other columns are hidden: the album and where a move would put the file go under the name (see .lib-table .sub)
      el("td", { class: state.virtual ? "vpath" : null, title: state.virtual ? "Now: " + item.now : null }, heart(item, drawTable), readEye(item) || (state.items.some(i => i.read) ? el("span", { class: "read-eye none", "aria-hidden": "true" }) : null), formatBadge(item.format), " ", item.corrupted ? brokenMark() : null, fileCell(item),
        addedLine(item, "sub added-line"), el("div", { class: "sub" }, item.album || "no album"), state.virtual ? null : item.dest ? el("div", { class: "sub dest-line" }, "→ ", item.dest) : refusedNote(item, "sub")),
      drawnColumns().map(key => el("td", { class: key === "dest" ? "dest" : null, "data-col": key }, FIELD_COLUMNS[key].cell(item)))));
    const sized = columnWidths();
    table.replaceChildren(el("table", { class: "lib-table" + (sized ? " sized" : ""), style: sized ? `width:${sized.reduce((a, b) => a + b, 0)}px` : null }, sized ? el("colgroup", {}, sized.map(w => el("col", { style: `width:${w}px` }))) : null, el("thead", {}, el("tr", {}, el("th", {}, allBox()),
      el("th", { class: "rating-head" }, el("div", {}, sortHead("colour", "●", "colour"), " ", sortHead(ratingSortKey(), "★", "rating"), " ", ratingModeToggle(changedRating))),  // (one letter, not a box: the column stays narrow)
      el("th", {}, sortHead("file", "File", "file"), columnMenuButton(null)),
      ...drawnColumns().map(key => el("th", { "data-col": key }, FIELD_COLUMNS[key].sort === false ? FIELD_COLUMNS[key].label : sortHead(key, FIELD_COLUMNS[key].label, FIELD_COLUMNS[key].label.toLowerCase()), columnMenuButton(key))))),
      el("tbody", {}, rows)));
    table.querySelectorAll("thead th").forEach((th, index) => th.append(columnGrip(index)));
    drawBar();
    more.replaceChildren(...(state.count > state.items.length ? [el("button", { onclick: () => load(true) }, `Show more (${state.count - state.items.length})`)] : []));
  }

  // The columns after File are the user's: any of these, in the order they were added, kept in the browser. The ▾ of a header opens the list, with + and − per field.
  const field = key => item => (item.fields || {})[key] ?? "";
  const FIELD_COLUMNS = {
    album: { label: "Album", cell: item => item.album || el("span", { class: "hint" }, "no album") },
    series: { label: "Series", cell: field("series") },
    volume: { label: "Vol.", name: "Volume", cell: item => item.volume ?? "" },
    title: { label: "Title", cell: field("title") },
    year: { label: "Year", cell: field("year") },
    authors: { label: "Authors", cell: field("authors") },
    publisher: { label: "Publisher", cell: field("publisher") },
    collection: { label: "Collection", cell: field("collection") },
    category: { label: "Category", cell: item => item.category || "" },
    genres: { label: "Genres", cell: field("genres") },
    language: { label: "Language", cell: field("language") },
    kind: { label: "Kind", cell: item => item.kind === "oneshot" ? "one-shot" : item.kind || "" },
    edition: { label: "Edition", cell: item => item.edition || "" },
    format: { label: "Format", cell: item => (item.format || "").toUpperCase() },
    pages: { label: "Pages", cell: field("pages") },
    size: { label: "Size", cell: item => megabytes(item.fields && item.fields.size) },
    added: { label: "Added", cell: addedOn },
    link: { label: "Link", cell: item => item.link || "" },
    score: { label: "Score", cell: item => item.score != null ? item.score.toFixed(0) : "" },
    review: { label: "Review", cell: item => item.review ? item.review.replace(/^checked=/, "") : "" },
    dest: { label: "Would go to", sort: false, cell: item => item.dest || refusedNote(item) },
  };
  const COLUMNS_KEY = "bdnex.libfields", DEFAULT_COLUMNS = ["album", "volume", "link", "score", "review", "dest"];
  function shownColumns() {
    try { const found = JSON.parse(localStorage.getItem(COLUMNS_KEY) || "null"); if (Array.isArray(found)) return [...new Set(found)].filter(key => Object.hasOwn(FIELD_COLUMNS, key)); } catch (e) { /* the usual ones */ }
    return [...DEFAULT_COLUMNS];
  }
  // (the virtual library has no *Would go to*: its File column is that)
  // (sorted by the day they were added, with no such column: it is shown first, for as long as that order lasts)
  const addedForNow = () => state.sort === "added" && !shownColumns().includes("added");
  const drawnColumns = () => [...(addedForNow() ? ["added"] : []), ...shownColumns().filter(key => !(state.virtual && key === "dest"))];
  function setColumns(keys) {
    if (keys) localStorage.setItem(COLUMNS_KEY, JSON.stringify(keys)); else localStorage.removeItem(COLUMNS_KEY);
    ["", ".virtual", ".added", ".virtual.added"].forEach(end => localStorage.removeItem(WIDTHS_KEY + end));  // the widths were those of the other columns
    drawTable();
  }
  let closeColumnMenu = () => {};
  function columnMenuButton(at) {
    const open = e => {
      e.stopPropagation();
      closeColumnMenu();
      const menu = el("div", { class: "col-menu", role: "menu" });
      const draw = () => {
        const shown = shownColumns();
        const row = key => {
          const on = shown.includes(key), name = FIELD_COLUMNS[key].name || FIELD_COLUMNS[key].label;
          const change = () => {
            const next = shownColumns().filter(k => k !== key);
            if (!on) next.splice(at === null ? 0 : next.indexOf(at) + 1 || next.length, 0, key);  // a new column goes right after the one whose ▾ was pressed
            setColumns(next); draw();
          };
          return el("button", { type: "button", class: "col-choice" + (on ? " on" : ""), "data-field": key, "aria-label": (on ? "remove the column " : "add the column ") + name, onclick: ev => { ev.stopPropagation(); change(); } },
            el("span", { class: "col-sign", "aria-hidden": "true" }, on ? "−" : "+"), name);
        };
        menu.replaceChildren(el("div", { class: "hint" }, "Columns"), ...Object.keys(FIELD_COLUMNS).filter(key => !(state.virtual && key === "dest")).map(row),
          el("button", { type: "button", class: "col-choice col-reset", onclick: ev => { ev.stopPropagation(); setColumns(null); draw(); } }, "Put the usual columns back"));
      };
      draw();
      document.body.append(menu);
      const box = e.currentTarget.getBoundingClientRect();
      menu.style.left = Math.max(8, Math.min(box.left - 20, window.innerWidth - menu.offsetWidth - 8)) + "px";
      menu.style.top = (box.bottom + 4) + "px";
      menu.style.maxHeight = Math.max(160, window.innerHeight - box.bottom - 16) + "px";
      const away = ev => { if (ev.type === "keydown" ? ev.key === "Escape" : ev.type === "hashchange" || !menu.contains(ev.target)) closeColumnMenu(); };
      closeColumnMenu = () => { menu.remove(); document.removeEventListener("pointerdown", away, true); document.removeEventListener("keydown", away, true); window.removeEventListener("hashchange", away); closeColumnMenu = () => {}; };
      document.addEventListener("pointerdown", away, true); document.addEventListener("keydown", away, true); window.addEventListener("hashchange", away);
    };
    return el("button", { type: "button", class: "col-pick", title: "Choose the columns", "aria-label": "choose the columns", "aria-haspopup": "menu", onclick: open }, "▾");
  }

  // Column widths, as in a spreadsheet: drag the right edge of a header; a double-click on an edge puts them all back. Kept in the browser. Only on a wide screen (a phone
  // shows three columns, sized by the page); a table never sized keeps its automatic widths.
  const WIDTHS_KEY = "bdnex.libcols", MIN_COLUMN = 36;
  const widthsKey = () => WIDTHS_KEY + (state.virtual ? ".virtual" : "") + (addedForNow() ? ".added" : "");
  const wide = () => window.matchMedia("(min-width: 901px)").matches;
  function columnWidths() {
    if (!wide()) return null;
    try { const found = JSON.parse(localStorage.getItem(widthsKey()) || "null"); return Array.isArray(found) && found.length === 3 + drawnColumns().length && found.every(w => w >= MIN_COLUMN) ? found : null; } catch (e) { return null; }
  }
  function columnGrip(index) {
    const start = e => {
      if (e.button !== undefined && e.button !== 0) return;
      e.preventDefault(); e.stopPropagation();
      const tbl = table.querySelector("table"), heads = [...tbl.querySelectorAll("thead th")];
      const widths = columnWidths() || heads.map(th => Math.round(th.getBoundingClientRect().width));
      if (!tbl.classList.contains("sized")) {  // the first drag fixes every column where it is now, so that only the dragged one moves
        tbl.classList.add("sized");
        tbl.prepend(el("colgroup", {}, widths.map(w => el("col", { style: `width:${w}px` }))));
      }
      const cols = [...tbl.querySelectorAll("col")], from = e.clientX, was = widths[index];
      const move = ev => { widths[index] = Math.max(MIN_COLUMN, Math.round(was + ev.clientX - from)); cols[index].style.width = widths[index] + "px"; tbl.style.width = widths.reduce((a, b) => a + b, 0) + "px"; };
      const stop = () => { document.removeEventListener("pointermove", move); document.removeEventListener("pointerup", stop); document.body.classList.remove("col-resizing");
        localStorage.setItem(widthsKey(), JSON.stringify(widths)); };
      document.body.classList.add("col-resizing");
      document.addEventListener("pointermove", move); document.addEventListener("pointerup", stop);
    };
    return el("span", { class: "col-grip", title: "Drag to resize the column; double-click to put every column back", "aria-hidden": "true", onpointerdown: start, onclick: e => e.stopPropagation(),
      ondblclick: e => { e.stopPropagation(); localStorage.removeItem(widthsKey()); drawTable(); } });
  }

  // A header you can click: sorts the whole selection by it (on the server, the page only holds 100 rows), again to turn it round, a third time to go back to the path order.
  function sortHead(key, label, what) {
    const on = state.sort === key;
    return el("button", { class: "sort-head" + (on ? " on" : ""), title: "Sort by " + what + (on ? (state.desc ? " (now Z→A, click for the path order)" : " (now A→Z, click to turn it round)") : ""), "aria-sort": on ? (state.desc ? "descending" : "ascending") : "none",
      onclick: e => { e.stopPropagation(); if (!on) sortBy(key, false); else if (!state.desc) sortBy(key, true); else sortBy("", false); } },
      label, on ? (state.desc ? " ▼" : " ▲") : "");
  }

  // The little box of the ★ header changed which rating is shown: what is sorted by a rating follows, and the stars everywhere are drawn again.
  function changedRating() {
    if (state.sort === "rating" || state.sort === "weighted") sortBy(ratingSortKey(), state.desc); else { drawTable(); drawDetail(); }
  }

  // ---------------------------------------------------------------- ticking files
  // The same click in every view: it opens the file; Ctrl/Cmd-click ticks or unticks it; Shift-click ticks everything from the last tick to it.
  const noTextSelect = e => { if (e.shiftKey) e.preventDefault(); };  // (a shift-click would select the text between the two)
  function pick(e, index, item) {
    if (e.shiftKey) tick(index, !state.ticked.has(item.file_id), true);
    else if (e.ctrlKey || e.metaKey) tick(index, !state.ticked.has(item.file_id), false);
    else openFile(item);
  }
  function tick(index, on, shift) {
    const item = state.items[index];
    if (shift && state.last != null && state.items[state.last]) {  // shift-click: everything from the last tick to this one
      const [a, b] = [state.last, index].sort((x, y) => x - y);
      for (let i = a; i <= b; i++) on ? state.ticked.add(state.items[i].file_id) : state.ticked.delete(state.items[i].file_id);
    } else on ? state.ticked.add(item.file_id) : state.ticked.delete(item.file_id);
    state.last = index;
    drawTable();
  }
  // The box that ticks every file of the selection, also the ones not loaded yet, and unticks them: top left of the table, in the toolbar in the views with covers.
  function allBox() {
    const n = state.ticked.size, all = n > 0 && n >= Math.min(state.count, state.tickCap || state.count);
    const box = el("input", { type: "checkbox", class: "tick-all", "aria-label": "tick all", checked: all, disabled: !state.count,
      title: all ? "Untick every file" : `Tick all ${state.count} files of this selection, also the ones not loaded yet`,
      onclick: async e => {
        if (!e.target.checked) { state.ticked.clear(); drawTable(); return; }
        e.target.disabled = true;
        try { await tickAll(); } catch (err) { alert(err.message); drawTable(); }
      } });
    box.indeterminate = n > 0 && !all;
    return box;
  }
  async function tickAll() {
    const q = new URLSearchParams(); state.folders.forEach(f => q.append("folder", f)); state.facets.forEach(f => q.append("facet", f)); if (state.search) q.set("q", state.search); if (scoped && state.scope !== "any time") q.set("scope", state.scope);
    if (state.virtual) q.set("virtual", "true");
    const data = await api("/api/browse/ids?" + q);
    data.ids.forEach(id => state.ticked.add(id));
    state.tickCap = data.truncated ? data.ids.length : 0;  // as many as can be ticked: the box counts that as all
    if (data.truncated) alert(`Only the first ${data.ids.length} of ${data.count} files are ticked: narrow the selection to edit the rest.`);
    drawTable();
  }
  // the ticked files, or everything in the view (the folders and filters chosen), whatever the Tasks page could not know
  async function trashTicked() {
    const ids = [...state.ticked];
    if (!ids.length) return;
    if (!(await askYes(`Move the ${ids.length} ticked file(s) to the trash? They leave the library and the folder; the Trash page restores them.`, "Move to the trash", true))) return;
    try {
      const got = await api("/api/browse/trash", { method: "POST", body: { file_ids: ids } });
      if (got.queued) { state.ticked.clear(); drawTable(); drawBar(); followOperation(got.queued, `Moving ${ids.length} file(s) to the trash`); return; }  // (a task is running: they go when it ends)
      toast(`${got.trashed} file(s) moved to the trash` + (got.left_count ? `; ${got.left_count} left where they were: ${got.left.slice(0, 3).join("; ")}` : ""));
      state.ticked.clear(); await reloadAll(); drawBar();
    } catch (e) { alert(e.message); }
  }
  async function applyAction(action) {
    if (action.trash) return trashTicked();
    if (state.ticked.size) { actionDialog(action, [...state.ticked], `the ${state.ticked.size} ticked file(s)`, false); return; }
    const q = new URLSearchParams(); state.folders.forEach(f => q.append("folder", f)); state.facets.forEach(f => q.append("facet", f)); if (state.search) q.set("q", state.search); if (scoped && state.scope !== "any time") q.set("scope", state.scope);
    if (state.virtual) q.set("virtual", "true");
    try { const data = await api("/api/browse/ids?" + q); actionDialog(action, data.ids, `the ${data.count} file(s) of this view`, data.truncated); } catch (e) { alert(e.message); }
  }
  async function decideTicked(action, ids) {  // (no ids: the ticked files, which are unticked after; a key may name the one file you are looking at)
    try {
      const own = !ids;
      ids = ids || [...state.ticked];
      const got = await api("/api/browse/decide", { method: "POST", body: { file_ids: ids, action } });
      const n = ids.length;
      if (own) state.ticked.clear();
      if (got.queued) { drawTable(); drawBar(); followOperation(got.queued, `${action === "keep" ? "Confirming" : "Unlinking"} ${n} file(s)`); return; }
      await reloadAll(); refreshBadge();
    } catch (e) { alert(e.message); return false; }
  }
  async function unlinkTicked() {
    const n = state.ticked.size;
    if (n && (await askYes(`Remove the match of the ${n} ticked file(s) with their online albums (they were the wrong books)? The files stay on disk, with no album.`, "Unlink", true))) return decideTicked("unlink");
  }
  // the heart for these files: all of them hearted already, it takes the hearts off
  async function toggleHeart(ids) {
    const files = ids.map(id => state.items.find(i => i.file_id === id)).filter(Boolean), every = files.length && files.every(f => f.favorite);
    const got = await api("/api/favorites", { method: "POST", body: { file_ids: ids, favorite: !every } });
    files.forEach(f => { f.favorite = !every; }); drawTable(); drawBar(); if (state.current) drawDetail();  // (also when a task is running: the heart is put when it ends)
    if (got.queued) followOperation(got.queued, `Putting the heart on ${ids.length} file(s)`);
  }
  // the address of the Duplicates page for this view: the same words as the Library's own (`folder`, `facet`, `q`, `scope`)
  const viewIsWhole = () => !state.folders.size && !state.facets.size && !state.search && (!scoped || state.scope === "any time") && !state.virtual;
  function dupesOfView() {
    if (viewIsWhole()) return "#/dupes";
    const q = new URLSearchParams();
    state.folders.forEach(f => q.append("folder", f)); state.facets.forEach(f => q.append("facet", f));
    if (state.search) q.set("q", state.search);
    if (scoped && state.scope !== "any time") q.set("scope", state.scope);
    if (state.virtual) q.set("virtual", "true");
    return "#/dupes?" + q;
  }
  function drawBar() {
    const n = state.ticked.size, target = n ? [...state.ticked] : (state.current ? [state.current.file_id] : []);
    setRow(bar, [panelButton, modeSwitch(),
      state.view !== "details" && state.count ? el("label", { class: "tick keep" }, allBox(), ` all ${state.count}`) : null,  // (the table has it in its header)
      state.search ? el("button", { disabled: !state.count || !canChange(), title: "Open the form for every file of this search at once: set the series, the collection, the publisher… on all of them",
        onclick: async () => { state.ticked.clear(); await tickAll(); if (state.ticked.size) bulkDialog([...state.ticked]); } }, `Edit all ${state.count} of this search…`) : null,
      // the two are exclusive (both would list everything): ticking one unticks the other
      // (one on top of the other: they take the width of one, and they stay on the row)
      el("span", { class: "tick-stack keep" }, [[NOT_CONFIRMED, CONFIRMED, " only not confirmed", "List only the files you have not confirmed yet (the filter Review: not confirmed): the ones you confirm leave the list"],
          [CONFIRMED, NOT_CONFIRMED, " only confirmed", "List only the files you have confirmed (the filter Review: confirmed): the ones to tick and push to Komga, for example"]].map(([mine, other, label, title]) =>
        el("label", { class: "tick", title },
          el("input", { type: "checkbox", checked: state.facets.has(mine), onchange: e => { state.facets.delete(other); e.target.checked ? state.facets.add(mine) : state.facets.delete(mine); changed(); } }), label))),
      scoped && state.scope === "to check" ? el("button", { class: "primary", disabled: !n || !canChange(), title: canChange() ? "Write the tags, convert and move the ticked files: their tags are written (a CBR or PDF becomes a CBZ) and they move from the holding folder into the collection, where the `paths` template puts them (`bdnex undo` takes it back)" : "Read-only server: `api.allow_changes` lets you do this",
        onclick: () => actionDialog(ACTIONS.find(a => a.command === "move"), [...state.ticked], `the ${n} ticked file(s)`, false) }, n ? `Write and move the ${n} ticked` : "Write and move the ticked") : null,
      el("button", { disabled: !target.length || !canChange(), title: "Choose the album of the ticked files (or of the file you are looking at): search, an address, a whole series by volume, Comic Vine",
        onclick: () => linkDialog(target) }, n > 1 ? `Match the ${n} ticked with an album…` : "Match with an album…"),
      n ? el("button", { disabled: !canChange(), busy: "Starting…",
        title: canChange() ? "Look for the album of every ticked file again, as an import does: sure matches are applied, unsure ones are decided by their covers. Files you confirmed or matched yourself are left alone. No comic file is changed." : "Read-only server: `api.allow_changes` lets you do this",
        onclick: () => matchAgain([...state.ticked]) }, `Match the ${n} ticked again`) : null,
      n ? el("button", { class: "keep", disabled: !canChange(), title: "Confirm the match of every ticked file: they turn green (key C)",
        onclick: () => decideTicked("keep") }, `Confirm the ${n} ticked`) : null,
      n ? el("button", { class: "danger keep", disabled: !canChange(), title: canChange() ? "Move the ticked files to the trash (asks first; the Trash page restores them). Key Delete" : "Read-only server: `api.allow_changes` lets you do this",
        onclick: trashTicked }, `🗑 Trash the ${n} ticked`) : null,
      n ? el("button", { disabled: !canChange(), title: "Remove the match with the online album (Bédéthèque): for a file that was matched to the wrong book. It stays on disk and in the library, with no album, and is not matched again by itself",
        onclick: unlinkTicked }, `Unlink the ${n} ticked`) : null,
      el("button", { class: "primary", disabled: !target.length || !canChange(),
        title: canChange() ? "Set fields on the ticked files together (or on the file you are looking at, when none is ticked)" : "Read-only server: `api.allow_changes` lets you edit here",
        onclick: () => bulkDialog(target) }, n ? `Edit the ${n} ticked…` : "Edit this file…"),
      // the heart for the ticked files (or the file you look at): all of them hearted already, it takes the hearts off. The filter is Favorite: yes, in the Filters.
      (() => {
        const files = target.map(id => state.items.find(i => i.file_id === id)).filter(Boolean), every = files.length && files.every(f => f.favorite);
        return el("button", { type: "button", disabled: !target.length || !canChange(), busy: "Saving…",
          title: canChange() ? "Put the heart on the ticked files (or on the file you are looking at); on files that all have it, take it off. List them with the filter Favorite: yes" : "Read-only server: `api.allow_changes` lets you mark favorites",
          onclick: () => toggleHeart(target) },
          every ? "♥ Not favorite" : "♡ Mark as favorite");
      })(),
      el("button", { type: "button", title: "The keyboard shortcuts of this page (also the ? key)", onclick: keysWindow }, "⌨ Keys"),
      // the Duplicates page, limited to the view as it is now (its folders, filters, search): the pairs with a file in it. The imported ones belong to the Imports page.
      el("a", { class: "btn", href: dupesOfView(), title: viewIsWhole() ? "The Duplicates page, for the whole library" : "The Duplicates page, only the pairs with a file in this view (the folders, filters and search chosen now)" }, viewIsWhole() ? "⧉ Duplicates" : "⧉ Duplicates of this view"),
      scoped ? el("a", { class: "btn", href: "#/dupes?staged=1", title: "The Duplicates page, only the pairs with a file the watch imported that waits in the holding folder" }, "⧉ Duplicates of the imported") : null,
      el("span", { class: "viewmode keep", role: "group", "aria-label": "how the files are shown" }, [["details", "☰", "Details"], ["small", "▦", "Small icons"], ["large", "▩", "Large icons"], ["compare", "▥", "Compare covers with Bédéthèque"]].map(([id, icon, text]) =>
        el("button", { type: "button", title: text, "aria-pressed": String(state.view === id), class: state.view === id ? "on" : "",
          onclick: () => { state.view = id; try { localStorage.setItem("bdnex.libview", id); } catch (e) {} drawTable(); } }, icon))),
      el("details", { class: "acts actions" }, el("summary", { class: "btn" }, "Actions ▾"), el("div", { class: "menu" },
        [...ACTIONS.filter(a => a.trash), ...ACTIONS.filter(a => !a.trash)].map(action => el("button", { type: "button", class: action.trash ? "danger-item" : "", disabled: action.trash ? !state.ticked.size || !canChange() : !state.count, title: action.trash && !state.ticked.size ? "Tick the files to move to the trash first" : action.help.replace(/`/g, ""),
          onclick: ev => { ev.target.closest("details").open = false; return applyAction(action); } }, actionIcon(action), el("span", {}, action.label), KEY_OF[action.command] ? el("kbd", { class: "menu-key" }, KEY_OF[action.command]) : null))))], i => i === panelButton || i.classList.contains("keep"));  // (what is used all the time stays: the ticked files' Confirm, the two 'only' filters, the four views)
  }

  // the dialogs (one form for the ticked files, another version, choose the album) are a factory of their own: the Duplicates page opens them too
  const { bulkDialog, versionDialog, linkDialog } = libraryDialogs({ state, status, reloadAll, drawTable, drawBar, followOperation, followJob });

  // ---------------------------------------------------------------- the file under the cursor
  function drawDetail() {
    const item = state.current;
    if (!item) { detail.replaceChildren(); return; }
    const decide = async action => {
      try { await api(`/api/review/${item.file_id}/decide`, { method: "POST", body: { action } }); await reloadAll(); refreshBadge(); }
      catch (e) { detail.append(el("p", { class: "err" }, e.message)); return false; }
    };
    const allowed = canChange();
    const hintBox = el("div", {}), factBox = el("div", {}), sameBox = el("div", { class: "same-album-box" }), editionBox = el("div", { class: "edition-box" });  // what the file says next to what the album says, and what it is linked to: they arrive a moment after the card
    // the album's cover is the original's; for a file that is another edition (its cover on disk), that edition's own cover is the one to compare with
    const albumFigure = el("figure", {});
    const showAlbum = info => albumFigure.replaceChildren(...albumPicture(item.album_id, item.album_url, info));
    showAlbum(null);
    const showEditions = info => { fill(editionBox, editionRow(item, info, refreshEditions)); showAlbum(info); };
    const refreshEditions = () => { if (state.current === item) api(`/api/browse/file/${item.file_id}`).then(r => showEditions(r.editions)).catch(() => {}); };  // (after the choice is made)
    api(`/api/browse/file/${item.file_id}`).then(d => { if (state.current === item) { fill(hintBox, aiSuggestion(item.file_id, d.suggestion, async queued => { if (queued) { followOperation(queued, "Saving your answer"); hintBox.replaceChildren(); return; } await reloadAll(); drawDetail(); refreshBadge(); })); fill(factBox, factsTable({ path: item.path, file: d.file, album: d.album || {} })); fill(sameBox, sameAlbumPanel(d.same_album)); showEditions(d.editions); } }).catch(() => {});
    // Same album: every file of the album (this one marked, the main file first) and the version links, each a click away; "Open" goes to that file wherever it is
    const sameAlbumPanel = info => {
      if (!info || (info.files.length < 2 && !info.version_of && !info.versions.length)) return null;  // alone on its album, no version: nothing to say
      const row = f => el("div", { class: "sa-row" + (f.current ? " current" : "") },
        el("span", { class: "tag" + (f.spare ? "" : " ok"), title: f.spare ? "a spare version: `move` puts it in the spare versions folder" : "the main file of the album" }, f.spare ? "spare" : "main"),
        el("span", { class: "sa-name", title: f.path }, f.name, f.current ? el("small", { class: "hint" }, " (this file)") : null),
        el("small", { class: "hint" }, formatBadge(f.format), " " + [f.pages != null ? f.pages + " pages" : "", size(f.size)].filter(Boolean).join(" · ")),
        f.current ? null : el("button", { type: "button", class: "sa-open", title: "Open this file's card (its folder opens in the list)", onclick: () => openFound(f) }, "Open"));
      const linked = (title, v) => el("div", { class: "sa-linked" }, el("div", { class: "hint" }, title + " ", el("strong", {}, v.label), " · ",
        el("a", { href: "#/albums?q=" + encodeURIComponent(`id:${v.album_id}`) }, "the album")), v.files.length ? v.files.map(row) : el("small", { class: "hint" }, "no file of its own"));
      return el("details", { class: "same-album", open: true }, el("summary", {}, info.files.length > 1 ? `Same album: ${info.files.length} files` : "Linked albums"),
        info.files.length > 1 ? el("div", { class: "hint" }, info.album.label) : null, info.files.length > 1 ? info.files.map(row) : null,
        // the Duplicates page, for this album only: compare the files side by side and decide which stays, which is a spare version, which goes
        info.files.length > 1 ? el("p", {}, el("a", { class: "btn", href: "#/dupes?album=" + info.album.id, title: "Compare these files side by side and decide: keep, spare version, trash",
          onclick: () => { const open = $("#dialog"); if (open && open.open) open.close(); } }, "Compare and resolve in Duplicates")) : null,
        info.version_of ? linked(`This album is a ${info.version_of.relation} of`, info.version_of) : null,
        ...info.versions.map(v => linked(`A ${v.relation} of this album:`, v)));
    };
    if (shell) shell.classList.remove("panel-open");  // a file chosen from the find box: the folders drawer gets out of the way (no step of its own)
    const at = state.items.indexOf(item);
    const go = step => { const next = state.items[at + step]; if (next) { state.current = next; remember(); drawTable(); drawDetail(); } };
    detail.replaceChildren(el("div", { class: "panel lib-card" },
      // on a phone the card is a full screen sheet: arrows to the next and previous file, and a cross to close it
      el("div", { class: "sheet-bar" },
        el("button", { type: "button", "aria-label": "previous file", title: "Previous file (←)", disabled: at <= 0, onclick: () => go(-1) }, "\u2039"),
        el("span", { class: "hint" }, at >= 0 ? `${at + 1} / ${state.count}` : ""),
        el("button", { type: "button", "aria-label": "next file", title: "Next file (→)", disabled: at < 0 || at >= state.items.length - 1, onclick: () => go(1) }, "\u203a"),
        el("button", { type: "button", class: "sheet-close", "aria-label": "close", title: "Close (Esc)", onclick: closeFile }, "\u00d7")),
      el("div", { class: "pair" },
        filePicture(item),
        albumFigure),
      el("div", { class: "r-text" },
        el("h3", {}, dot(item.level), ratingMini(item.rating, item.votes, false, item.weighted), " ", item.album || "(no album)", " ", heart(item, () => { drawDetail(); drawTable(); }), readEye(item), downloadButton(item.file_id, item.name)),
        item.corrupted ? el("p", { class: "broken-note" }, brokenMark(), " This archive is damaged: it did not open cleanly. ", el("code", {}, "bdnex repair"), " rebuilds it (a copy of the original goes to the trash first). It never leaves a page out: the preview says if every page can be read, and if one can not, the file stays as it is and the page is named. ",
          el("button", { type: "button", disabled: !canChange(), title: canChange() ? "Preview what a repair would do, then repair it" : "Read-only server: `api.allow_changes` lets you repair",
            onclick: () => actionDialog(ACTIONS.find(a => a.command === "repair"), [item.file_id], "this file", false) }, "Try to repair…")) : null,
        // the folder of the file is a link: the Library lists that folder, to see that every file in it is matched
        el("p", { class: "path" }, item.folder != null ? [el("a", { href: "#/library?folder=" + encodeURIComponent(item.folder), title: "Every file of this folder, in the Library" }, item.path.slice(0, item.path.length - item.name.length - 1) || "/"), "/" + item.name] : item.path),
        item.rating ? el("p", { class: "rating", title: ratingTip(item.rating, item.votes, item.weighted) }, ratingText(item.rating, item.votes, item.weighted)) : null,
        hintBox,
        sameBox,
        editionBox,
        factBox,
        item.why.length ? el("p", { class: "warn" }, item.why.join(" · ")) : null,
        linkLine(item),
        item.dest ? el("p", { class: "hint" }, "a move would put it at ", el("code", {}, item.dest)) : (item.dest_why ? el("p", { class: "hint warn" }, "A move can not place it: ", item.dest_why) : null),
        item.album_id ? el("p", {}, el("a", { href: "#/albums?q=" + encodeURIComponent(`id:${item.album_id}`) }, "the album"),
          safeUrl(item.album_url) ? [" · ", el("a", { href: safeUrl(item.album_url), target: "_blank", rel: "noopener" }, "its page ↗")] : null) : null,
        el("div", { class: "row" },
          el("button", { class: "primary", disabled: !allowed, onclick: () => decide("keep") }, item.album_id ? "Confirm the match" : "Confirm: no album online"),
          item.album_id ? el("button", { disabled: !allowed, title: "Remove the match with the online album (Bédéthèque): for a file that was matched to the wrong book. It stays on disk and in the library, with no album, and is not matched again by itself", onclick: async () => (await askYes("Remove this file's match with its online album (it was the wrong book)? The file stays on disk, with no album.", "Unlink", true)) && decide("unlink") }, "Unlink") : null,
          el("button", { disabled: !allowed, onclick: () => linkDialog([item.file_id]) }, item.album_id ? "Match with a different album…" : "Search for its album…"),
          el("button", { title: "Read the file's pages here (it only reads)", onclick: () => readerDialog(item) }, "Read"),
          el("button", { class: "danger", disabled: !allowed, title: "Move this file to the trash: it leaves the library and its folder, and the Trash page restores it",
            onclick: async () => {
              if (!(await askYes(`Move ${item.name} to the trash? It leaves the library and its folder; the Trash page restores it.`, "Move to the trash", true))) return;
              try {
                const got = await api("/api/browse/trash", { method: "POST", body: { file_ids: [item.file_id] } });
                if (got.queued) { followOperation(got.queued, "Moving the file to the trash"); return; }
                toast(got.trashed ? "Moved to the trash." : `Not moved: ${got.left.join("; ")}`);
                if (got.trashed) { state.current = null; state.ticked.delete(item.file_id); remember(); await reloadAll(); refreshBadge(); }
              } catch (e) { detail.append(el("p", { class: "err" }, e.message)); }
            } }, "Move to the trash…"),
          el("button", { disabled: !allowed, title: "Change this file's album: series, volume, title, credits, summary…, and the other versions' name (one form, as for many files)", onclick: () => bulkDialog([item.file_id]) }, "Edit…"),
          item.album_id ? el("button", { disabled: !allowed, title: "This file is another edition of its album (N&B, Scénario, a dossier…): it gets an album of its own, linked to the first as a version", onclick: () => versionDialog(item) }, "Another version…") : null),
        allowed ? null : el("p", { class: "hint" }, "Read-only server: `api.allow_changes` lets you decide here."),
        komgaButton(item.file_id))));
  }

  // ---------------------------------------------------------------- the folders
  // One folder at a time: a tap (or click) chooses it and drops the others, so a forgotten selection never leaks into the next action.
  // To work on several, press and hold (a phone) or Ctrl/Cmd/Shift-click (a computer): that adds or removes this one.
  // a letter group (#, A, B…) is chosen like a folder: its selection is `parent<sep>letter`, which the server turns into the folders of that group
  function folderButton(n) {
    let timer = null, held = false;
    const id = selectionOf(n);
    const addOrDrop = () => { state.folders.has(id) ? state.folders.delete(id) : state.folders.add(id); changed(); };
    const only = () => {
      if (state.folders.size === 1 && state.folders.has(id)) state.folders.clear();  // a second tap on the only one lets go of it
      else { state.folders.clear(); state.folders.add(id); }
      changed();
    };
    const stop = () => { clearTimeout(timer); timer = null; };
    return el("button", { class: "name", title: (n.group ? `The folders of ${n.path || "the collection"} starting with ${n.name}` : (n.path || n.name)) + "\nTap: only this one. Press and hold, or Ctrl-click: add it to the others",
      onpointerdown: e => { if (e.pointerType === "mouse") return; held = false; timer = setTimeout(() => { held = true; if (navigator.vibrate) navigator.vibrate(20); addOrDrop(); }, 450); },
      onpointerup: stop, onpointerleave: stop, onpointercancel: stop, onpointermove: e => { if (timer && (Math.abs(e.movementX) > 6 || Math.abs(e.movementY) > 6)) stop(); },
      oncontextmenu: e => e.preventDefault(),  // a long press must not open the browser's menu
      onclick: e => {
        if (held) { held = false; return; }                     // the press and hold already did it
        if (e.ctrlKey || e.metaKey || e.shiftKey) addOrDrop(); else only();
      } }, n.name);
  }

  function drawTree(root) {
    // a find in use (`state.treeFilter`: the folders that hold a match): only those and the way to them, opened; a folder that holds a match is the answer, so it stays closed
    // the folders to check by hand (their files do not say one series, or would not land in one folder): the toggle at the top shows only those
    const flagged = new Set();
    (function walk(n) { if (n.check && !n.fine && !n.group) flagged.add(n.path); n.children.forEach(walk); })(root);
    const only = state.treeFilter || (state.onlyCheck && !state.virtual ? flagged : null);
    const kept = n => !only || (!n.group && only.has(n.path)) || n.children.some(kept);
    const node = (n, depth) => {
      const level = STATUS_LEVEL[n.status] || "cyan";
      const kids = only ? n.children.filter(kept) : n.children;
      const key = n.path + "|" + n.group;
      const openable = kids.length > 0;
      const isOpen = only ? openable && (!only.has(n.path) !== treeToggled.has(key)) : state.open.has(key);
      const flip = () => { const set = only ? treeToggled : state.open; set.has(key) ? set.delete(key) : set.add(key); drawTree(tree); };
      const line = el("div", { class: "node" + (state.folders.has(selectionOf(n)) ? " on" : ""), style: `padding-left:${depth * 14}px` },
        openable ? el("button", { class: "twist", "aria-label": isOpen ? "collapse" : "expand", onclick: flip }, isOpen ? "▾" : "▸")
          : el("span", { class: "twist" }),
        dot(level),
        folderButton(n),
        (n.below_check - (n.check && !n.fine ? 1 : 0)) > 0 ? el("span", { class: "chk sub", title: `${n.below_check - (n.check && !n.fine ? 1 : 0)} folder(s) below this one to check by hand: their files are of more than one series, or would not land in the same folder when you move them. Open it to see which.`, "aria-label": "folders to check below" }, "\u2260" + (n.below_check - (n.check && !n.fine ? 1 : 0))) : null,
        n.check ? el("span", { class: "chk" + (n.fine ? " fine" : ""), title: n.check + (n.fine ? " (you said it is fine)" : " — to check by hand"), "aria-label": "to check: " + n.check }, "\u2260") : null,
        el("span", { class: "count", title: `${n.confirmed} of the ${n.total} file(s) in this folder and below are confirmed (you kept their match, or linked them)` }, `${n.confirmed}/${n.total} confirmed`),
        n.issues ? el("span", { class: "count bad", title: `${n.issues} file(s) in this folder and below need a look: no album, or a doubtful match` }, `!${n.issues}`) : null);
      return [line, isOpen ? kids.map(c => node(c, depth + 1)) : null];
    };
    const top = only ? root.children.filter(kept) : root.children;
    const toggle = !state.virtual && (root.to_check || root.checking || state.onlyCheck)
      ? el("label", { class: "lib-check-toggle", title: "A folder that holds books should hold one series, and all of them should land in the same folder when you move" },
          el("input", { type: "checkbox", checked: state.onlyCheck, onchange: e => { state.onlyCheck = e.target.checked; drawTree(tree); } }),
          el("span", { class: "chk" }, " \u2260"), ` Only the folders to check (${root.to_check || 0})`, root.checking ? el("span", { class: "hint" }, " · working out…") : null)
      : null;
    const stale = state.virtual && root.updating;
    treeBox.classList.toggle("stale", !!stale);
    fill(treeBox, toggle, stale ? el("p", { class: "hint lib-tree-updating", role: "status" }, el("span", { class: "spin small", "aria-hidden": "true" }), " Updating folders… these are from before your last change.") : null, ...(top.length ? top.map(c => node(c, 0)).flat(Infinity).filter(Boolean)
      : [el("p", { class: "hint" }, state.treeFilter ? "No folder has a file like that." : state.virtual ? "No file can be placed yet." : state.onlyCheck && !state.virtual ? "No folder to check." : scoped ? "No file in this window." : "The library has no file yet.")]));
    watchChecks(root);
    watchPlan(root);
  }
  // The folders of the virtual library are those of the last plan while a new one is worked out: asked again until they are the new ones.
  let watchingPlan = false;
  async function watchPlan(root) {
    if (!state.virtual || !root.updating || watchingPlan) return;
    watchingPlan = true;
    try {
      while (shell && shell.isConnected && state.virtual && tree.updating) {
        await new Promise(r => setTimeout(r, 3000));
        let read;
        try { read = await readTree(); } catch (e) { continue; }
        if (!state.virtual || read.updating) continue;
        try { await reloadAll(); } catch (e) { /* the next look tries again */ }
      }
    } finally { watchingPlan = false; }
  }
  // The folders to check are worked out in the background (about two seconds for a big library, after each change): ask again until they are
  let watching = false;
  async function watchChecks(root) {
    if (!root.checking || watching) return;
    watching = true;
    try {
      for (let tries = 0; tries < 20 && shell && shell.isConnected; tries++) {
        await new Promise(r => setTimeout(r, 2500));
        tree = await readTree();
        if (!tree.checking) break;
      }
    } catch (e) { /* the marks stay as they were */ } finally { watching = false; }
    if (shell && shell.isConnected) { drawTree(tree); drawCheckNote(); }
  }

  // ---------------------------------------------------------------- the filters
  // Size, as a shop does its prices: ranges to tick, and two boxes for your own (only a maximum: below it; only a minimum: above it; both: between).
  // Your own range takes the place of the ticked ones, and ticking one takes the place of yours: two answers to "what size" at once would only confuse.
  function sizeBox(group) {
    const ids = group.values.map(v => `Size:${v.value}`), own = () => [...state.facets].find(f => f.startsWith("Size:") && !ids.includes(f)) || "";
    const typed = own().slice(5), numbers = typed.match(/[\d.]+/g) || [], under = typed.startsWith("under ");
    const field = (label, value) => el("input", { type: "text", inputmode: "decimal", autocomplete: "off", placeholder: label, "aria-label": `${label} size in MB`, value: value || "" });
    const min = field("Min", under ? "" : numbers[0]), max = field("Max", under ? numbers[0] : numbers[1]), wrong = el("p", { class: "hint err", role: "alert", hidden: true });
    const boxes = group.values.map((v, i) => {
      const box = el("input", { type: "checkbox", checked: state.facets.has(ids[i]), onchange: () => {
        state.facets.delete(own()); min.value = max.value = ""; wrong.hidden = true;
        box.checked ? state.facets.add(ids[i]) : state.facets.delete(ids[i]);
        changed(true);
      } });
      return el("label", { class: "tick lib-value" }, box, " ", v.value, el("span", { class: "count" }, String(v.count)));
    });
    const apply = () => {
      const texts = [min, max].map(box => box.value.trim().replace(",", "."));  // (a French keyboard has a comma)
      const bad = texts.some(t => t && !/^\d{1,6}(\.\d{1,3})?$/.test(t));
      let [low, high] = texts.map(Number);
      if (low && high && low > high) { [low, high] = [high, low]; [min.value, max.value] = [max.value, min.value]; }
      wrong.textContent = bad ? "Write a size in MB, such as 80 or 7.5." : low && low === high ? "The two sizes are the same." : "";
      wrong.hidden = !wrong.textContent;
      if (!wrong.hidden) return;
      const value = low && high ? `${low} to ${high} MB` : high ? `under ${high} MB` : low ? `${low} MB and more` : "";
      if (value ? state.facets.has("Size:" + value) : !own()) return;  // (nothing new: leaving the boxes and the button both come here)
      [...state.facets].filter(f => f.startsWith("Size:")).forEach(f => state.facets.delete(f));
      if (value) state.facets.add("Size:" + value);
      boxes.forEach((label, i) => { label.querySelector("input").checked = state.facets.has(ids[i]); });
      changed(true);
    };
    // (leaving the boxes applies them too: on a phone the next tap is "Show the files", and what you typed would be lost)
    return [...boxes, el("form", { class: "lib-size", onsubmit: e => { e.preventDefault(); apply(); }, onfocusout: e => { if (!e.currentTarget.contains(e.relatedTarget)) apply(); } },
      min, el("span", {}, "to"), max, el("span", {}, "MB"), el("button", { type: "submit" }, "Apply")), wrong];
  }
  function drawFilters(groups) {
    const valueBox = (group, values) => values.map(v => {
      const id = `${group.name}:${v.value}`;
      const box = el("input", { type: "checkbox", checked: state.facets.has(id), onchange: () => { box.checked ? state.facets.add(id) : state.facets.delete(id); changed(true); } });
      return el("label", { class: "tick lib-value", title: v.hint || "" }, box, group.name === "Colour" ? dot(v.value) : null, " ", v.value, el("span", { class: "count" }, String(v.count)),
        v.hint ? el("small", { class: "hint" }, v.hint) : null);
    });
    filterBox.replaceChildren(...groups.map(group => {
      const list = el("div", { class: "lib-values" + (group.name === "Size" ? " lib-sizes" : "") }, group.name === "Size" ? sizeBox(group) : valueBox(group, group.values));
      const search = group.described || group.total <= group.values.length ? null : el("form", { class: "row", onsubmit: async e => {
        e.preventDefault();
        const data = await api("/api/browse/facets", { params: { group: group.name, q: e.target.elements.q.value, scope: scoped && state.scope !== "any time" ? state.scope : "" } });
        list.replaceChildren(...valueBox(group, data.groups[0].values));
      } }, el("input", { type: "search", name: "q", placeholder: `search ${group.total} values` }));
      const open = [...state.facets].some(f => f.startsWith(group.name + ":"));
      return el("details", { class: "lib-group", open }, el("summary", {}, group.name, el("span", { class: "count" }, String(group.total))), search, list);
    }));
  }

  function changed(keepFilters) {
    state.ticked.clear();  // ticks belong to what you see: files ticked in another folder would be edited without being on screen
    remember(!(shell && shell.classList.contains("panel-open")));  // choosing folders inside the open drawer is one step, not one per tap
    drawTree(tree);
    if (!keepFilters) drawFilters(found.groups);  // (a ticked box is already drawn)
    load(false);
  }

  const tab = (id, text) => el("button", { class: "tab" + (state.tab === id ? " on" : ""), onclick: () => {
    state.tab = id; pickHint.hidden = id !== "folders"; treeBox.hidden = id !== "folders"; filterBox.hidden = id !== "filters"; tabs.replaceChildren(...tabButtons()); } }, text);
  const tabButtons = () => [tab("folders", "Folders"), tab("filters", "Filters")];
  const tabs = el("div", { class: "row lib-tabs" }, tabButtons());
  const pickHint = el("p", { class: "hint lib-pick-hint", hidden: state.tab !== "folders" }, "Tap a folder to see only it. To add more, press and hold (Ctrl-click on a computer). ",
    el("button", { type: "button", class: "linkish legend-btn", title: "What the dots, the numbers and the ≠ of the tree mean", onclick: legendDialog }, "What do these mean?"));

  // ---------------------------------------------------------------- find a file by a few letters (fzf style)
  const findBox = el("input", { type: "search", class: "lib-find", placeholder: "Find a file… (a few letters: gun t3)", "aria-label": "Find a file", autocomplete: "off" });
  const findList = el("div", { class: "lib-found", hidden: true });
  const finding = el("span", { class: "spin find-spin", hidden: true, "aria-label": "searching" });
  // the red cross: forgets the find (the box, the list and the folders it hid)
  const clearFind = el("button", { type: "button", class: "find-clear", hidden: true, title: "Clear the search", "aria-label": "Clear the search", onclick: () => { endFind(); findBox.focus(); } }, "\u00d7");
  const endFind = () => {
    clearTimeout(findTimer); ++findSeq; findAgain = false;
    findBox.value = ""; findList.hidden = true; clearFind.hidden = true; finding.hidden = true;
    if (state.treeFilter) { state.treeFilter = null; treeToggled.clear(); drawTree(tree); }
  };
  let findTimer = 0, findSeq = 0, findBusy = false, findAgain = false;
  const openFound = item => {
    if (scoped) {  // (the Imports page lists only what came in lately: a filter by this file's folder would hide it, and the page just changes)
      const here = state.items.find(i => i.file_id === item.file_id);
      if (!here) { location.hash = `#/library?folder=${encodeURIComponent(item.folder)}&file=${item.file_id}`; return; }  // the Library shows every file
      state.current = here; remember(); drawTable(); drawDetail();
      return;
    }
    // the file you pick is shown whatever was set before: the folders, the filters and the search above the list (an author, a year...) would hide it
    if (state.virtual) { setMode(false); treeOfMode(); }  // (it is found by where it is on the disk)
    state.folders = new Set([item.folder]); state.facets.clear(); state.ticked.clear(); state.search = ""; searchInput.value = "";
    state.tab = "folders"; pickHint.hidden = false; treeBox.hidden = false; filterBox.hidden = true; tabs.replaceChildren(...tabButtons());
    const parts = item.folder.split("/"); for (let i = 1; i < parts.length; i++) state.open.add(parts.slice(0, i).join("/") + "|");
    wanted = item.file_id; endFind();
    shell.classList.remove("panel-open");  // (so the choice is a step of its own)
    changed();
  };
  const runFind = async () => {
    // one request at a time: typing 13 letters used to queue 13 searches on the server, and the answer you wanted came last
    if (findBusy) { findAgain = true; return; }
    const text = findBox.value.trim(), mine = ++findSeq;
    if (!text) { endFind(); return; }
    let data;
    finding.hidden = false; findBusy = true;
    try { data = await api("/api/browse/find", { params: { q: text, limit: 30 } }); } catch (e) { findBusy = false; fill(findList, el("p", { class: "hint err" }, e.message)); findList.hidden = false; finding.hidden = true; return; }
    findBusy = false;
    if (findAgain) { findAgain = false; runFind(); return; }  // the box changed meanwhile: ask for what it says now (the spinner stays)
    if (mine !== findSeq) return;
    finding.hidden = true;
    fill(findList, data.items.length ? data.items.map(item => el("button", { type: "button", class: "found", title: item.folder || "(top folder)", onclick: () => openFound(item) },
        dot(item.level), el("span", { class: "fn" }, item.name), el("small", { class: "hint" }, item.album && item.album !== item.name ? item.album : ""), el("small", { class: "hint dir" }, item.folder)))
      : el("p", { class: "hint" }, "No file looks like that."),
      data.count > data.items.length ? el("p", { class: "hint" }, `${data.count - data.items.length} more: type more letters`) : null);
    findList.hidden = false;
    state.treeFilter = state.virtual ? null : new Set(data.folders || []); treeToggled.clear();  // the folders hide the ones with no match (they are folders of the disk)
    if (state.tab !== "folders") { state.tab = "folders"; pickHint.hidden = false; treeBox.hidden = false; filterBox.hidden = true; tabs.replaceChildren(...tabButtons()); }
    drawTree(tree);
  };
  findBox.addEventListener("input", () => { clearFind.hidden = !findBox.value; clearTimeout(findTimer); findTimer = setTimeout(runFind, 200); });
  findBox.addEventListener("keydown", e => {
    const buttons = [...findList.querySelectorAll("button.found")];
    if (e.key === "Enter") {  // as the search at the top of every page: the Library lists every file that matches (a pick in the list below is an arrow, then Enter)
      e.preventDefault();
      const text = findBox.value.trim();
      if (text) { endFind(); location.hash = "#/library?q=" + encodeURIComponent(text); }
    }
    else if (e.key === "ArrowDown" && buttons.length) { e.preventDefault(); buttons[0].focus(); }
    else if (e.key === "Escape") endFind();
  });
  findList.addEventListener("keydown", e => {
    const buttons = [...findList.querySelectorAll("button.found")], at = buttons.indexOf(document.activeElement);
    if (e.key === "ArrowDown" && at < buttons.length - 1) { e.preventDefault(); buttons[at + 1].focus(); }
    else if (e.key === "ArrowUp") { e.preventDefault(); (at > 0 ? buttons[at - 1] : findBox).focus(); }
    else if (e.key === "Escape") { findBox.focus(); endFind(); }
  });

  drawTree(tree); drawFilters(found.groups);
  // on a phone the folders and filters are a drawer that slides in over the files (a button opens it, a cross or "Show the files" closes it)
  // Opening the drawer and closing it are steps of the history too: from the files, Back shows the folders again.
  const setPanel = open => {
    if (shell.classList.contains("panel-open") === open) return;
    shell.classList.toggle("panel-open", open);
    history.pushState({ drawer: open, sheet: false }, "", location.hash || "#/library");
  };
  // (the Imports page) the window of time the files came in: the list and every count are of those files
  function windowBox() {
    const pick = el("select", { "aria-label": "files added", onchange: async () => {
      state.scope = pick.value; state.ticked.clear(); state.folders.clear(); otherFolders.clear(); remember(true); treeOfMode();  // (other files, other folders)
      found = await api("/api/browse/facets", { params: { scope: state.scope !== "any time" ? state.scope : "" } });
      drawFilters(found.groups); load(false);
    } }, ...(state.scope.startsWith("run:") ? [el("option", { value: state.scope, selected: true }, "the run you picked")] : []),
      ...scopes.map(v => el("option", { value: v, selected: v === state.scope }, v === "to check" ? "imported files in the _unsorted folder (waiting for your check)" : v === "any time" ? "any time" : "imported from the folders in the " + v)));
    return el("div", { class: "row" }, el("label", {}, "Show ", pick), el("span", { class: "hint" }, state.scope === "to check" ? "What the watch imported and nobody accepted yet." : "Only the files that came in this window are listed and counted."));
  }
  if (scoped) drawOrder();
  libraryShellNode = shell = el("div", { class: "lib", onclick: e => { if (e.target === shell) setPanel(false); } },
    el("div", { class: "panel lib-side" },
      el("div", { class: "lib-side-top" },  // stays at the top of the panel while the folders scroll under it
        el("div", { class: "lib-side-head" }, el("strong", {}, "Folders and filters"),
          el("button", { type: "button", class: "sheet-close", "aria-label": "close", onclick: () => setPanel(false) }, "\u00d7")),
        scoped ? null : el("div", { class: "find-wrap" }, findBox, finding, clearFind), findList, tabs),
      pickHint, treeBox, filterBox,
      el("div", { class: "lib-side-foot" }, el("button", { type: "button", class: "primary", onclick: () => setPanel(false) }, "Show the files"))),
    el("div", { class: "lib-main" }, scoped ? windowBox() : null, searchForm, chips, checkNote, scoped ? el("div", { class: "lib-status" }, status, el("label", { class: "hint" }, "Sort ", orderBox)) : status, barMark, bar, detail, table, more));
  render(...header(page.title || "Library", page.subtitle || "Your folders, coloured by what they need: green confirmed, cyan auto matched, orange medium match, red doubtful or no album. Pick folders or filters to see their files."), ...(page.top ? [page.top] : []), shell, ...(page.bottom ? [page.bottom] : []));
  document.addEventListener("keydown", onListKey);  // (the same: it takes itself off when another page replaces this one)
  document.addEventListener("keydown", onCardKey);  // (once the page is there: it takes itself off when another page replaces it)
  await load(false);
}
