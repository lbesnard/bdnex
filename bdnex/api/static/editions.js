// The editions of an album: the original and its reprints (a2005, b2016...), each with its own cover, publisher, ISBN, page count and weight. A file is
// one of them. The dialog shows the file's cover beside every edition's, the one the cover looks like, and lets you choose by hand or by cover.
// The covers of the editions that are not on disk yet are downloaded in the background (a task: it reaches the site, so it needs changes to be on) and
// the dialog fills in as they arrive. Uses `el`, `api`, `cover`, `render`, `canChange`, `toast`, `label` of app.js.

const EDITION_POLL_MS = 3000;

function editionLine(f, a) {
  // under a file in the album's card: which edition it is, and the button to look at them
  if (!a.editions || a.editions.length < 2 || f.id == null) return null;
  const chosen = a.editions.find(e => e.id === String(f.edition || ""));
  return el("div", { class: "row edition-line" },
    el("span", { class: "tag" + (chosen ? " ok" : "") }, chosen ? `edition ${chosen.name}` : "edition: not chosen"),
    el("button", { type: "button", title: `${a.editions.length} editions of this album: compare their covers with the file's`, onclick: () => editionDialog(f.id, a.id) },
      canChange() ? "Choose the edition…" : "See the editions…"));
}

// The Library card's line for a file: which edition it is, and the way to the choice (nothing when the album has one edition).
function editionRow(item, info, again) {
  if (!info || info.count < 2) return null;
  const onDone = () => { if (again) again(); };
  return el("div", { class: "row edition-line" },
    el("span", { class: "tag" + (info.chosen ? " ok" : "") }, info.chosen ? `edition ${info.chosen}` : "edition: not chosen"),
    el("button", { type: "button", title: `${info.count} editions of this album: compare their covers with the file's`, onclick: () => editionDialog(item.file_id, item.album_id, onDone) },
      canChange() ? "Choose the edition…" : "See the editions…"));
}

async function editionDialog(fileId, albumId, onClose) {
  const dialog = $("#dialog");
  let timer = 0, asked = false, last = null;
  let pick;  // what the buttons chose and Save has not written yet: undefined = nothing, null = no edition, else the edition's number
  const stop = () => { clearTimeout(timer); timer = 0; };
  dialog.addEventListener("close", () => { stop(); if (onClose) onClose(); }, { once: true });
  const post = async (path, body) => {
    try {
      const got = await api(path, { method: "POST", body: body || {} });
      if (got && got.queued && !got.missing) followQueued(got.queued, "the change of edition");  // (`missing`: the covers being downloaded, a job of its own)
      return got;
    }
    catch (e) { toast(e.message); return null; }
  };
  const show = data => {  // the dialog from what the server said; a choice not saved yet is shown as chosen
    if (!dialog.open) return;
    const by = data.suggestion ? data.suggestion.id : null;
    const now = pick === undefined ? (data.editions.find(e => e.chosen) || {}).id || null : pick;  // the edition shown as the file's
    const changed = pick !== undefined && pick !== ((data.editions.find(e => e.chosen) || {}).id || null);
    const select = id => { pick = id; show(last); };
    const cards = data.editions.map(e => el("figure", { class: "edition" + (e.id === now ? " chosen" : "") + (e.id === by ? " best" : "") },
      cover(e.has_cover ? `/api/albums/${albumId}/editions/${e.id}/cover?width=200` : null, e.name),
      el("figcaption", {}, el("strong", {}, e.name), e.original ? el("span", { class: "tag" }, "original") : null,
        e.id === now ? el("span", { class: "tag ok" }, changed ? "selected" : "chosen") : null, e.id === by ? el("span", { class: "tag ok" }, "looks like the file") : null,
        el("div", { class: "hint" }, [e.publisher, e.printed || e.date].filter(Boolean).join(" · ")),
        el("div", { class: "hint" }, [e.pages ? `${e.pages} pages` : null, e.weight, e.format].filter(Boolean).join(" · ")),
        e.isbn ? el("div", { class: "hint" }, "ISBN " + e.isbn) : null,
        e.pages_agree === true ? el("div", { class: "hint ok" }, `as many pages as the file (${data.file.pages})`) : null,
        e.pages_agree === false ? el("div", { class: "hint" }, `the file has ${data.file.pages} pages`) : null,
        e.score != null ? el("div", { class: "hint" }, `cover ${e.score.toFixed(0)}%`) : (e.has_cover ? null : el("div", { class: "hint" }, "cover not downloaded yet")),
        canChange() && e.id !== now ? el("button", { type: "button", class: e.id === by ? "primary" : "", onclick: () => select(e.id) }, "This is it") : null)));
    const save = async () => {
      if (!await post(`/api/files/${fileId}/edition`, { edition: pick })) return;
      toast(pick ? "Edition saved" : "No edition chosen");
      dialog.close();  // (the page behind reads the file again when it closes)
    };
    dialog.replaceChildren(el("button", { class: "d-close", "aria-label": "close", onclick: () => dialog.close() }, "×"),
      el("div", { style: "padding:18px" }, el("h2", { style: "margin-top:0" }, `Which edition is ${data.file.name}?`),
        data.album ? el("p", { class: "hint" }, label(data.album), " — ", data.editions.length, " editions. The covers of the editions are compared with the first page of the file.") : null,
        el("div", { class: "row", style: "margin:8px 0" },
          canChange() ? el("button", { type: "button", disabled: !by, title: by ? "Select the edition the cover looks like (then Save)" : "No edition stands out yet: download the covers, or choose by hand",
            onclick: () => select(by) }, "Match by cover") : null,
          canChange() && now ? el("button", { type: "button", onclick: () => select(null) }, "Not chosen (the original's facts)") : null,
          data.missing ? (canChange()
            ? el("span", { class: "hint", role: "status" }, el("span", { class: "spin small", "aria-hidden": "true" }), ` ${data.missing} cover(s) downloading…`)  // (a spinner, as the other dialogs show a wait)
            : el("span", { class: "hint" }, `${data.missing} cover(s) not downloaded: turn on api.allow_changes to fetch them`)) : null),
        el("div", { class: "editions" },
          el("figure", { class: "edition mine" }, cover(`/api/files/${fileId}/cover`, "file"), el("figcaption", {}, el("strong", {}, "The file"), el("div", { class: "hint" }, `${data.file.pages ?? "?"} pages`))),
          cards),
        canChange() ? el("div", { class: "row d-actions", style: "justify-content:flex-end" },
          el("button", { type: "button", onclick: () => dialog.close() }, changed ? "Cancel" : "Close"),
          el("button", { type: "button", class: "primary", disabled: !changed, onclick: save }, "Save")) : null));
  };
  const draw = async () => {
    let data;
    try { data = await api(`/api/files/${fileId}/editions`); } catch (e) { alert(e.message); return; }
    if (!dialog.open) return;
    last = data;
    if (data.missing && !asked && canChange()) {  // the covers still to download: one task, in the background
      asked = true;
      const queued = await post(`/api/files/${fileId}/editions/covers`);
      if (queued && queued.queued) toast(`Downloading ${queued.missing} cover(s) in the background`);
    }
    show(data);
    stop();
    if (data.missing && canChange()) timer = setTimeout(draw, EDITION_POLL_MS);  // the covers arrive one by one: look again (a choice not saved is kept)
  };
  dialog.replaceChildren(el("div", { style: "padding:18px" }, "Looking at the editions…"));
  if (!dialog.open) dialog.showModal();
  draw();
}
