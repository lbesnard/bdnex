"use strict";
// bdnex web page: no build step, no framework. Everything shown from the server goes through textContent.
const $ = (sel, root = document) => root.querySelector(sel);
const el = (tag, attrs = {}, ...kids) => {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v == null || v === false) continue;
    if (k === "class") node.className = v;
    else if (k === "onclick" && tag === "button") node.addEventListener("click", ev => spinWhile(node, v(ev), attrs.busy));  // an async click shows a spinner on its button, then a green tick
    else if (k === "busy") continue;  // the label a button shows while its action runs
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else node.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat()) if (kid != null && kid !== false) node.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
  return node;
};

// A spinner on a button while what its click started goes on (the handler returned a promise); nothing for a handler that finished at once.
// `busy` (an attribute of the button) is the label shown meanwhile ("Fetching metadata…"). When the action ends well and the button is still
// on screen (a window that stays open), the button shows a green tick for a few seconds. A handler says it did not work by throwing or by
// returning `false` (one that shows its own error and returns nothing would get a tick it did not earn).
function spinWhile(node, result, busy) {
  if (!result || typeof result.then !== "function") return result;
  clearTimeout(node._doneTimer); node.classList.remove("done");
  const label = busy ? node.textContent : null;
  node.classList.add("spinning"); node.setAttribute("aria-busy", "true");
  if (busy) node.textContent = busy;
  const finish = ok => {
    node.classList.remove("spinning"); node.removeAttribute("aria-busy");
    if (label !== null && node.textContent === busy) node.textContent = label;  // unless the handler wrote its own label
    if (ok && node.isConnected && node.getClientRects().length) {
      node.classList.add("done");
      node._doneTimer = setTimeout(() => node.classList.remove("done"), 3500);
    }
  };
  result.then(v => finish(v !== false), () => finish(false));
  return result;
}

// An address from the site's pages or the metadata editor goes into an href only when it is a web address (never `javascript:`)
const safeUrl = u => (typeof u === "string" && /^https?:\/\//i.test(u)) ? u : null;

let token = "";
try { token = sessionStorage.getItem("bdnex-token") || ""; } catch (e) { /* storage may be blocked */ }
const app = { overview: null };
const view = $("#view");

// ------------------------------------------------------------------ talking to the server
let pendingCalls = 0, activityTimer = 0, listTimer = 0;
const calls = new Map();  // what the page is waiting for now: id -> { what, since }; the "Working…" pill lists it when clicked
const WHAT = [[/\/browse\/link\/plan/, "Reading the album page(s) to plan the links"], [/\/browse\/link\/apply/, "Linking the files to their albums"],
  [/\/browse\/decide/, "Confirming or unlinking the ticked files"], [/\/browse\/bulk/, "Saving the changes to the ticked files"],
  [/\/browse\/candidates/, "Looking for the likely albums"], [/\/browse\/tree/, "Loading the folder tree"], [/\/browse\/files/, "Loading the files"],
  [/\/browse\/facets/, "Loading the filters"], [/\/albumlist\/search/, "Searching the album list"], [/\/wishlist/, "Updating the wishlist"], [/\/api\/missing/, "Listing what is missing"], [/\/comicvine\//, "Asking Comic Vine"],
  [/\/albums\/\d+\/edit/, "Saving the album"], [/\/albums\/\d+\/cover|\/files\/\d+\/cover/, "Loading a cover"], [/\/albums/, "Loading the albums"],
  [/\/series/, "Loading the series"], [/\/jobs/, "Talking to the tasks"], [/\/overview/, "Loading the overview"], [/\/login|\/logout/, "Logging in or out"]];
const whatIs = (path, method) => (WHAT.find(([re]) => re.test(path)) || [0, `${method} ${path.split("?")[0]}`])[1];
function drawCalls() {  // the drop-down under the pill: each wait with its seconds so far
  const list = $("#activity-list");
  if (!list || list.hidden) return;
  const now = Date.now(), rows = [...calls.values()];
  list.replaceChildren(...(rows.length ? rows.map(c => el("li", {}, el("span", { class: "spin small", "aria-hidden": "true" }), " ", c.what,
    el("small", { class: "hint" }, ` ${Math.round((now - c.since) / 1000)} s`))) : [el("li", { class: "hint" }, "Nothing now.")]),
    ...(app.overview && app.overview.busy ? [el("li", {}, el("a", { href: "#/tasks" }, "A task is running: open the Tasks page"))] : []));
}
function activity(delta, id, what) {  // a spinner at the top of the page while the server is asked for something that takes more than a moment
  pendingCalls += delta;
  if (delta > 0) calls.set(id, { what, since: Date.now() }); else calls.delete(id);
  clearTimeout(activityTimer);
  const box = $("#activity");
  if (!box) return;
  if (pendingCalls > 0) activityTimer = setTimeout(() => { box.hidden = false; }, 250); else { box.hidden = true; const l = $("#activity-list"); if (l) l.hidden = true; }
  drawCalls();
}
let callId = 0;
async function api(path, options = {}) {
  const id = ++callId;
  activity(1, id, whatIs(path, options.method || "GET"));
  try { return await apiCall(path, options); } finally { activity(-1, id); }
}
$("#activity-pill") && $("#activity-pill").addEventListener("click", () => {
  const list = $("#activity-list"); list.hidden = !list.hidden; drawCalls();
  clearInterval(listTimer); if (!list.hidden) listTimer = setInterval(drawCalls, 500);
  $("#activity-pill").setAttribute("aria-expanded", String(!list.hidden));
});
async function apiCall(path, { params = {}, method = "GET", body, signal } = {}) {
  const url = new URL(path, location.origin);
  for (const [k, v] of Object.entries(params)) if (v !== "" && v !== false && v != null) url.searchParams.set(k, v);
  const headers = { "X-Bdnex-Page": "1" };  // the server then sends no Basic challenge: the page has its own login form
  if (token) headers.Authorization = "Bearer " + token;
  if (method !== "GET") { headers["Content-Type"] = "application/json"; headers["X-Requested-With"] = "bdnex"; }
  const res = await fetch(url, { method, headers, body: body ? JSON.stringify(body) : undefined, signal });
  if (method !== "GET" && res.ok && !path.includes("/undo") && !path.includes("/redo")) setTimeout(() => refreshBadge(), 400);  // a change may have made an undo step
  if (res.status === 401 && res.headers.get("X-Bdnex-Login") === "password") { location.reload(); return new Promise(() => {}); }  // the login form
  if (res.status === 401) { await askToken(); return apiCall(path, { params, method, body }); }
  if (!res.ok) {
    let message = res.statusText;
    try { message = (await res.json()).detail || message; } catch (e) { /* not JSON */ }
    if (Array.isArray(message)) message = message.map(p => [(p.loc || []).filter(x => x !== "body").join("."), p.msg].filter(Boolean).join(": ")).join("; ");  // (a request the server could not read: a list of what is wrong with it)
    throw new Error(message);
  }
  return res.json();
}

function askToken() {
  return new Promise(resolve => {
    const input = el("input", { type: "password", placeholder: "access token", autofocus: true });
    render(el("h1", {}, "Access token"), el("p", { class: "lead" }, "This server asks for a token."),
      el("form", { class: "row", onsubmit: e => {
        e.preventDefault(); token = input.value;
        try { sessionStorage.setItem("bdnex-token", token); } catch (err) { /* ignore */ }
        resolve();
      } }, input, el("button", { class: "primary", type: "submit" }, "Unlock")));
  });
}

// Pictures cannot send the token header, so with a token they are fetched and shown from memory.
function picture(img, path) {
  if (!token) { img.src = path; return; }
  fetch(path, { headers: { Authorization: "Bearer " + token, "X-Bdnex-Page": "1" } })
    .then(r => r.ok ? r.blob() : Promise.reject(new Error(r.statusText)))
    .then(b => { const url = URL.createObjectURL(b); img.addEventListener("load", () => URL.revokeObjectURL(url), { once: true }); img.src = url; })
    .catch(() => img.dispatchEvent(new Event("error")));
}

// A page of a book can take a long time (a PDF or a CBR is opened and the page drawn on the server): while it loads, its frame (a `.pic-frame`) shows a
// spinning wheel over the old picture, dimmed, and a slow answer to an older page never replaces a newer one. `then(ok)` is called when this page is in.
function pageInto(frame, img, path, then) {
  const mine = (img._seq = (img._seq || 0) + 1);
  frame.classList.add("loading");
  const finish = ok => { if (img._seq !== mine) return; frame.classList.remove("loading"); if (then) then(ok); };
  img.addEventListener("load", () => finish(true), { once: true });
  img.addEventListener("error", () => finish(false), { once: true });
  if (!token) { img.src = path; return; }  // (the browser drops the request of an older page when the address changes)
  fetch(path, { headers: { Authorization: "Bearer " + token, "X-Bdnex-Page": "1" } })
    .then(r => r.ok ? r.blob() : Promise.reject(new Error(r.statusText)))
    .then(b => { if (img._seq !== mine) return; const url = URL.createObjectURL(b); img.addEventListener("load", () => URL.revokeObjectURL(url), { once: true }); img.src = url; })
    .catch(() => { if (img._seq === mine) img.dispatchEvent(new Event("error")); });
}

// A horizontal cursor to move quickly to a page: the number follows the cursor as it moves, the page loads when it is let go (a cursor that loaded every
// page it passed would ask the server for hundreds). `go(n)` is what the reader does for a page number.
function pageRange(go) {
  const range = el("input", { type: "range", class: "reader-range", min: "1", max: "1", value: "1", step: "1", disabled: true, "aria-label": "go to a page", title: "Drag to a page; it opens when you let go" });
  const label = el("span", { class: "hint reader-rangenum" });
  range.addEventListener("input", () => { label.textContent = range.value; });
  range.addEventListener("change", () => { label.textContent = ""; go(Number(range.value)); });
  return { range, label, set(page, total) { range.max = String(Math.max(1, total || 1)); range.value = String(page); range.disabled = !total || total < 2; label.textContent = ""; } };
}

// An endless list: when the box that holds a "Show more" button scrolls near the screen, its button is pressed for you (the button stays, for a
// keyboard and for a browser that cannot watch scrolling). The watch starts again each time the box gets a new button, so a short page goes on filling.
function autoLoad(box) {
  if (!("IntersectionObserver" in window)) return;
  const watcher = new IntersectionObserver(entries => {
    if (!entries.some(e => e.isIntersecting)) return;
    const button = box.querySelector("button:not([disabled])");
    if (button) button.click();
  }, { rootMargin: "900px 0px" });
  watcher.observe(box);
  new MutationObserver(() => { watcher.unobserve(box); watcher.observe(box); }).observe(box, { childList: true });
}

// The kind of a file as a small coloured badge with a picture, as file managers do: a zip of pictures (cbz), a rar of pictures (cbr), a PDF, an e-book.
// The colour and the glyph say it at a glance in a long list; the word stays for a screen reader and for a kind that has no picture of its own.
const FORMATS = { cbz: ["\u{1F4E6}", "cbz", "CBZ: a zip archive of pictures"], cbr: ["\u{1F5DC}", "cbr", "CBR: a rar archive of pictures"],
                  pdf: ["\u{1F4D5}", "pdf", "PDF"], epub: ["\u{1F4D6}", "epub", "EPUB"], cb7: ["\u{1F4E6}", "cbz", "CB7: a 7-zip archive of pictures"] };
function formatBadge(format) {
  const kind = String(format || "").toLowerCase().replace(/^\./, "");
  if (!kind) return null;
  const [glyph, css, hint] = FORMATS[kind] || ["\u{1F4C4}", "other", kind.toUpperCase()];
  return el("span", { class: "fmt fmt-" + css, title: hint }, el("span", { "aria-hidden": "true" }, glyph), " " + kind.toUpperCase());
}

// what the AI suggests for a file it linked to nothing: its cover, and your answer (the file's card in the Library, and the Review page). `done(queued)`: after the answer
function aiSuggestion(fileId, s, done) {
  if (!s) return null;
  const problem = el("p", { class: "err" });
  const answer = (path, body) => async () => {
    try {
      const got = await api(path, { method: "POST", body });
      if (got.linked === 0 && !got.queued) { problem.textContent = got.messages.join("; ") || "It was not linked."; return false; }
      await done(got.queued);
    } catch (e) { problem.textContent = e.message; return false; }
  };
  return el("div", { class: "ai-suggestion" }, el("figure", {}, cover(`/api/files/${fileId}/suggestion/cover`, "?")),
    el("div", {}, el("p", {}, "✦ The AI suggests ", el("strong", {}, s.label), ". ", el("span", { class: "hint" }, `${s.score}% likely by its name, ` + (s.cover == null ? "cover not compared" : `cover ${s.cover}% alike`))),
      el("p", { class: "hint" }, "Not linked: compare the two covers. A reprint can have another one."),
      el("div", { class: "row" },
        el("button", { class: "primary", disabled: !canChange(), title: "Link the file to this album: it is confirmed (green)", onclick: answer("/api/browse/link/apply", { source: "bedetheque", links: [{ file_id: fileId, target: s.url }], fetch: true }) }, "Link it"),
        el("button", { disabled: !canChange(), title: "It is not this album: forget the suggestion. The file stays as it is", onclick: answer(`/api/files/${fileId}/suggestion/dismiss`, {}) }, "Not this one"),
        safeUrl(s.url) ? el("a", { class: "btn", href: safeUrl(s.url), target: "_blank", rel: "noopener noreferrer" }, "Its page ↗") : null), problem));
}

function cover(path, fallbackText) {
  const box = el("div", { class: "cover" });
  const img = el("img", { alt: "", loading: "lazy" });
  img.addEventListener("error", () => { img.remove(); box.append(el("span", { class: "ph" }, (fallbackText || "?").slice(0, 2).toUpperCase())); });
  box.append(img);
  if (path) picture(img, path); else img.dispatchEvent(new Event("error"));
  return box;
}

// ------------------------------------------------------------------ small helpers
const label = a => {
  const vol = a.volume != null ? "T" + String(a.volume).padStart(2, "0") : (a.alternate_number || "");
  const title = a.title && a.title !== a.series ? a.title : "";
  return [a.series, vol, title].filter(Boolean).join(" - ") || a.title || "(untitled)";
};
const size = n => n == null ? "" : n > 1073741824 ? (n / 1073741824).toFixed(1) + " GiB" : n > 1048576 ? (n / 1048576).toFixed(1) + " MiB" : Math.ceil(n / 1024) + " KiB";
const canChange = () => !!(app.overview && app.overview.allow_changes);
// with an API key (a reverse proxy can send one) the page may do only what the key's boxes say: `canChange` is the library's, these are the others
const hasRight = right => !!(app.overview && (app.overview.rights || []).includes(right)), mayDo = right => hasRight(right) && (app.overview.changes_on || right.endsWith(":read"));
const canManage = () => mayDo("settings:write"), canDelete = () => mayDo("delete:write");
// `text in backticks` becomes code
const rich = text => String(text ?? "").split("`").map((part, i) => i % 2 ? el("code", {}, part) : part);
const header = (title, lead) => [el("h1", {}, title), lead ? el("p", { class: "lead" }, rich(lead)) : null];
// The latest draw wins: every view's draw takes a number when it starts and gives up if a newer one started while it waited for the server
// (a slow answer for what was typed before, a click on another view, a double click on "Show more").
let drawToken = 0;
const render = (...kids) => view.replaceChildren(...kids.flat(Infinity).filter(k => k != null && k !== false));
const loading = () => render(el("p", { class: "hint" }, "Loading…"));
const failure = e => render(el("div", { class: "panel err" }, e.message));

function searchBox(placeholder, value, onsubmit) {
  const input = el("input", { type: "search", placeholder, value, "aria-label": "search" });
  return el("form", { class: "row", onsubmit: e => { e.preventDefault(); onsubmit(input.value.trim()); } },
    input, el("button", { class: "primary", type: "submit" }, "Search"));
}

// ------------------------------------------------------------------ the views
// A name in a credit, a series, a genre... is a link to the albums that have it: one term of the `bdnex ls` language,
// quoted as a whole so that `Jarry, Nicolas` stays one name.
const ROLE_FIELDS = new Set(["writer", "penciller", "inker", "colorist", "letterer", "coverartist"]);
const exact = (field, value) => '"' + `${field}:=${value}`.replace(/(["\\])/g, "\\$1") + '"';
const albumsWith = (field, value) => "#/albums?q=" + encodeURIComponent(exact(field, value));
function filterLink(field, value, text, hint) {
  return el("a", { href: albumsWith(field, value), title: hint || `All the albums with ${value}`, onclick: () => { const d = $("#dialog"); if (d.open) d.close(); } }, text ?? value);
}

// The series page, opened on this series: the volumes you have and the ones missing (from an album's popup, or the card of a file)
const seriesPageLink = name => el("a", { href: "#/series?name=" + encodeURIComponent(name), class: "series-page-link", title: `${name}: which volumes you have and which are missing`,
  onclick: () => { const d = $("#dialog"); if (d.open) d.close(); } }, "what’s missing?");

// The source's rating of an album (out of 5) and the votes it rests on: the stars and the number, or (`ratingMini`, beside a colour dot) one star with the number under it.
const STARS = r => { const n = Math.min(5, Math.round(r)); return "★".repeat(n) + "☆".repeat(5 - n); };
// Two numbers: the site's rating, and the weighted one (the same pulled toward the library's mean the fewer votes it rests on, so 5.0 from two votes does not beat
// 4.6 from three hundred). Which one is shown, and sorted on, is a choice kept in the browser (`ratingMode`); the tooltip always says both.
const ratingMode = () => localStorage.getItem("bdnex.rating") === "site" ? "site" : "weighted";
const ratingShown = (r, w) => ratingMode() === "weighted" && w > 0 ? w : r;
const ratingSortKey = () => ratingMode() === "weighted" ? "weighted" : "rating";
const votesText = votes => votes ? ` (${votes} vote${votes === 1 ? "" : "s"})` : "";
const ratingTip = (r, votes, w) => !(r > 0) ? "" : w > 0 ? `Weighted ${w.toFixed(1)} (the site's ${r.toFixed(1)}${votes ? ` from ${votes} vote${votes === 1 ? "" : "s"}` : ""}, pulled toward the library's mean the fewer votes it has)` : `The site's rating ${r.toFixed(1)}${votesText(votes)}`;
const ratingText = (r, votes, w) => { const n = ratingShown(r, w); return n > 0 ? `${STARS(n)} ${n.toFixed(1)}` + (n.toFixed(1) === r.toFixed(1) ? votesText(votes) : ` · site ${r.toFixed(1)}${votesText(votes)}`) : ""; };
const ratingMini = (r, votes, flat = false, w) => { const n = ratingShown(r, w); return n > 0 ? el("span", { class: "rating-mini" + (flat ? " flat" : ""), title: ratingTip(r, votes, w) }, el("span", { class: "star", "aria-hidden": "true" }, "★"), el("small", {}, n.toFixed(1))) : null; };
// A one-letter button for a tight header: W (weighted) or B (Bédéthèque's own number); a click switches. `after` redraws what is on the page.
const ratingModeToggle = after => { const letter = () => ratingMode() === "weighted" ? "W" : "B";
  const tip = () => ratingMode() === "weighted" ? "Showing the weighted rating (the Bédéthèque's rating pulled toward the library's mean when few voted). Click for the Bédéthèque's own number." : "Showing the Bédéthèque's own rating. Click for the weighted one.";
  const button = el("button", { type: "button", class: "rating-mode-toggle", "aria-label": "which rating to show and sort by", title: tip(), onclick: e => { e.stopPropagation();
    localStorage.setItem("bdnex.rating", ratingMode() === "weighted" ? "site" : "weighted"); button.textContent = letter(); button.title = tip(); after(); } }, letter()); return button; };
// The little box that picks which one; `after` redraws what is on the page.
const ratingModeSelect = after => { const box = el("select", { class: "rating-mode", "aria-label": "which rating to show and sort by", title: "Which rating to show and sort by. Weighted: the site's rating pulled toward the library's mean when few people voted.",
  onchange: () => { localStorage.setItem("bdnex.rating", box.value); after(); } }, el("option", { value: "weighted" }, "weighted"), el("option", { value: "site" }, "Bédéthèque")); box.value = ratingMode(); return box; };

const REVIEW_CHUNK = 20;
// Copy a text to the clipboard (a plain page on http has no navigator.clipboard: a hidden field and the old command do it)
async function copyText(text, said) {  // `said`: what the toast says (a long text is not repeated)
  try { await navigator.clipboard.writeText(text); }
  catch (e) { const t = el("textarea", { style: "position:fixed;opacity:0" }); t.value = text; document.body.append(t); t.select(); try { document.execCommand("copy"); } catch (x) { /* nothing more to try */ } t.remove(); }
  toast(said || "Copied: " + text);
}
// The copy icon every site has (GitHub's two sheets); a tick shows for a moment once it is copied. SVG is built by hand: `el` makes HTML elements.
const COPY_PATH = "M0 6.75C0 5.784.784 5 1.75 5h1.5a.75.75 0 0 1 0 1.5h-1.5a.25.25 0 0 0-.25.25v7.5c0 .138.112.25.25.25h7.5a.25.25 0 0 0 .25-.25v-1.5a.75.75 0 0 1 1.5 0v1.5A1.75 1.75 0 0 1 9.25 16h-7.5A1.75 1.75 0 0 1 0 14.25Zm5-5C5 .784 5.784 0 6.75 0h7.5C15.216 0 16 .784 16 1.75v7.5A1.75 1.75 0 0 1 14.25 11h-7.5A1.75 1.75 0 0 1 5 9.25Zm1.75-.25a.25.25 0 0 0-.25.25v7.5c0 .138.112.25.25.25h7.5a.25.25 0 0 0 .25-.25v-7.5a.25.25 0 0 0-.25-.25Z";
const DOWNLOAD_PATH = "M2.75 14A1.75 1.75 0 0 1 1 12.25v-2.5a.75.75 0 0 1 1.5 0v2.5c0 .138.112.25.25.25h10.5a.25.25 0 0 0 .25-.25v-2.5a.75.75 0 0 1 1.5 0v2.5A1.75 1.75 0 0 1 13.25 14ZM7.25 7.689V2a.75.75 0 0 1 1.5 0v5.689l1.97-1.969a.749.749 0 1 1 1.06 1.06l-3.25 3.25a.749.749 0 0 1-1.06 0L4.22 6.78a.749.749 0 1 1 1.06-1.06l1.97 1.969Z";
const TICK_PATH = "M13.78 4.22a.75.75 0 0 1 0 1.06l-7.25 7.25a.75.75 0 0 1-1.06 0L2.22 9.28a.751.751 0 0 1 .018-1.042.751.751 0 0 1 1.042-.018L6 10.94l6.72-6.72a.75.75 0 0 1 1.06 0Z";
const svgIcon = d => { const ns = "http://www.w3.org/2000/svg", svg = document.createElementNS(ns, "svg"), path = document.createElementNS(ns, "path");
  svg.setAttribute("viewBox", "0 0 16 16"); svg.setAttribute("width", "14"); svg.setAttribute("height", "14"); svg.setAttribute("aria-hidden", "true"); svg.style.fill = "currentColor";
  path.setAttribute("d", d); svg.append(path); return svg; };
// The file itself, as it is on the disk (`GET /api/files/<id>/download`). With a login cookie a plain link downloads it; with an access token the request must carry it,
// so the file is fetched and handed to the browser from memory.
async function downloadFile(id, name) {
  const path = `/api/files/${id}/download`, link = el("a", { download: name, hidden: true });
  let address = path, blob = null;
  if (token) {
    const got = await fetch(path, { headers: { Authorization: "Bearer " + token, "X-Bdnex-Page": "1" } });
    if (!got.ok) { toast(`Not downloaded: ${got.statusText || got.status}`); return; }
    blob = URL.createObjectURL(await got.blob()); address = blob;
  }
  link.href = address; document.body.append(link); link.click(); link.remove();
  if (blob) setTimeout(() => URL.revokeObjectURL(blob), 60000);
}
const downloadButton = (id, name) => el("button", { type: "button", class: "copy-title download", title: "Download the file as it is", "aria-label": "download " + name,
  onclick: e => { e.stopPropagation(); downloadFile(id, name).catch(err => toast(err.message)); } }, svgIcon(DOWNLOAD_PATH));
// A page torn in two: the mark of an archive that did not open cleanly (`files.corrupted`). One drawing for every view, so a damaged file looks the same
// in the Library (small icons, large icons, list, card), the Files page and the Duplicates cards.
const BROKEN_PATH = "M3 1.5h4.9L6.4 5.6 8.9 8l-2.5 2.5 1.5 4H3ZM9.1 1.5H11l2 2v11H9.1l-1.5-4L10.1 8 7.6 5.6Z";
const BROKEN_HINT = "The archive is damaged: it did not open cleanly. `bdnex repair` rebuilds it (Repair in the Library's actions), and a copy of the original goes to the trash first";
const brokenMark = (hint = BROKEN_HINT) => el("span", { class: "broken-mark", role: "img", "aria-label": "damaged archive", title: hint }, svgIcon(BROKEN_PATH));
// The little button that copies a title or a series name (the wishlist, the Series page). A click on it is only that: not one on the row under it.
const copyButton = (text, what = "title") => {
  const b = el("button", { type: "button", class: "copy-title", title: `Copy the ${what}`, "aria-label": `copy the ${what}` }, svgIcon(COPY_PATH));
  b.onclick = async e => { e.stopPropagation(); await copyText(text); b.replaceChildren(svgIcon(TICK_PATH)); setTimeout(() => b.replaceChildren(svgIcon(COPY_PATH)), 1500); };
  return b;
};

// One run in a list: a link to its page.
const runLine = (j, current) => el("a", { class: "task-run", href: "#/tasks?job=" + j.id, "aria-current": j.id === current ? "page" : null },
  el("b", {}, `#${j.id}`), " ", j.label, " ", el("span", { class: "tag " + (j.status === "done" ? "ok" : j.status === "running" || j.status === "queued" ? "warn" : "bad") }, j.status));

// Runs, newest first: the older ones are read when the end of the list comes into view (or with the button, which is what is watched).
function runList(first, line) {
  const going = j => j.status === "running" || j.status === "queued";
  const shown = new Set(first.items.map(j => j.id));
  let before = Math.min(...first.items.filter(j => !going(j)).map(j => j.id)), reading = false, watcher = null;
  const more = el("button", { type: "button", class: "older-runs" }, "Older runs");
  const read = async () => {
    if (reading || !more.isConnected) return;
    reading = true;
    try {
      const next = await api("/api/jobs", { params: { before } });
      more.before(...next.items.filter(j => !shown.has(j.id)).map(line));
      for (const j of next.items) { shown.add(j.id); before = Math.min(before, j.id); }
      if (!next.more) more.remove();
      else if (watcher) { watcher.unobserve(more); watcher.observe(more); }  // still in view: it says so again
    } catch (e) { more.textContent = "The older runs could not be read: try again"; }
    reading = false;
  };
  more.addEventListener("click", read);
  if (first.more && "IntersectionObserver" in window) {
    watcher = new IntersectionObserver(entries => { if (entries.some(e => e.isIntersecting)) read(); });
    watcher.observe(more);
  }
  return [...first.items.map(line), ...(first.more && Number.isFinite(before) ? [more] : [])];
}

// The page of one task: what it is, its output (and its question), the other runs beside it. Nothing here starts a task.
async function taskPage(id, runs) {
  const box = el("div", { class: "task-log" });
  const token = drawToken;
  const mine = runs.items.find(j => j.id === id) || await api(`/api/jobs/${id}`).catch(() => null);  // an old run: not on the first page of the list
  if (token !== drawToken) return;
  render(...header(mine ? `#${id} ${mine.label}` : `Task #${id}`, ""),
    el("div", { class: "row" }, el("a", { class: "btn", href: "#/tasks" }, "+ New task")),
    el("div", { class: "task-view" }, box, el("div", { class: "panel task-runs" }, el("h3", {}, "Runs"), runs.items.length ? runList(runs, j => runLine(j, id)) : el("span", { class: "hint" }, "No other run."))));
  followJob(id, box);
}

const VIEWS = {
  overview: { name: "Overview", icon: "◧", async draw() {
    const mine = ++drawToken;
    const o = app.overview = await api("/api/overview");
    if (mine !== drawToken) return;
    const tile = (n, text, href, alert) => el("a", { class: "tile" + (alert && n ? " alert" : ""), href: href || "#/overview" }, el("b", {}, n), el("span", {}, text));
    const bars = (data, unit) => {
      const entries = Object.entries(data), max = Math.max(1, ...entries.map(e => e[1]));
      return el("div", { class: "bars" }, entries.map(([k, v]) => el("div", { class: "bar" },
        el("span", {}, k), el("span", {}, el("i", { style: `width:${Math.max(1, Math.round(100 * v / max))}%` })), el("span", {}, `${v}${unit || ""}`))));
    };
    render(...header("Your library", o.collection ? o.collection : "No collection folder is set yet."),
      o.files === 0 || !o.album_list ? el("div", { class: "panel setup" }, el("div", {}, el("b", {}, "Set up your library"),
        el("p", { class: "hint" }, o.album_list ? "Your library has no file yet." : "The album list is not downloaded yet.") ),
        el("button", { type: "button", class: "primary", onclick: firstRun }, "Set up your library…")) : null,
      el("div", { class: "tiles" },
        tile(o.albums, "albums", "#/library"), tile(o.series, "series", "#/series"), tile(o.files, "files", "#/library"),
        tile(o.oneshots, "one-shots", "#/library?facet=Kind%3Aoneshot"),
        tile(o.review, "to review", "#/review", true), tile(o.corrupted, "damaged files", "#/library?facet=Other%3Adamaged", true),
        ...(o.to_check != null ? [tile(o.to_check, "folders to check", "#/library?check=1", true)] : []),
        tile(o.untagged, "files without an album", "#/library?facet=Link%3Ano%20album", true), tile(o.partial, "albums to fetch", "#/tasks", true)),
      el("div", { class: "cols" },
        el("div", { class: "panel" }, el("h3", {}, "Files by format"), bars(o.formats)),
        el("div", { class: "panel" }, el("h3", {}, "Albums by decade"), Object.keys(o.decades).length ? bars(o.decades) : el("p", { class: "hint" }, "No year known yet."))),
      o.sources.length ? [el("h2", {}, "Import sources"), el("div", { class: "panel" }, o.sources.map(s =>
        el("div", { class: "row" }, el("b", {}, s.name), el("span", { class: "tag" }, s.mode), el("span", { class: "hint" }, s.path))))] : null,
      el("p", { class: "hint" }, `${o.with_cover} of ${o.albums} albums have a saved cover.`));
  } },

  library: { name: "Library", icon: "▥", async draw(params) { await drawLibrary(params || new URLSearchParams()); } },

  dupes: { name: "Duplicates", icon: "⧉", async draw() { await drawDupes(); } },

  // (`#/albums?q=…` is the Library with that search: one list for everything, see `route`)
  people: { name: "People", icon: "☺", async draw(q = "", offset = 0, ticked = new Map()) {
    const mine = ++drawToken;
    const data = await api("/api/people", { params: { q, limit: 100, offset } });
    if (mine !== drawToken) return;
    const again = () => VIEWS.people.draw(q, offset, ticked);
    const merge = el("button", { type: "button", class: "primary", disabled: true, onclick: () => mergeDialog([...ticked.values()], () => VIEWS.people.draw(q, offset)) });
    const sync = () => {
      merge.textContent = ticked.size ? `Merge the ${ticked.size} ticked…` : "Merge ticked…";
      merge.disabled = ticked.size < 2 || !canChange();
      merge.title = !canChange() ? "Turn on api.allow_changes to change people" : ticked.size < 2 ? "Tick two or more spellings of one person" : "Make the ticked names one person";
    };
    const rows = data.items.map(p => {
      const box = el("input", { type: "checkbox", "aria-label": "tick " + p.name, onchange: e => { e.target.checked ? ticked.set(p.id, p) : ticked.delete(p.id); sync(); } });
      box.checked = ticked.has(p.id);
      return el("tr", {}, el("td", {}, box),
        el("td", {}, el("a", { href: albumsWith("author", p.name) }, p.name), (p.also || []).length ? el("div", { class: "hint", style: "margin:0" }, "also: ", p.also.join(", ")) : null,
          p.bedetheque_id ? el("button", { type: "button", class: "author-open", title: `${p.name}: what you have of their work and what you lack`, "aria-label": "author page of " + p.name, onclick: () => authorDialog(p.id) }, "☰") : null,
          canChange() ? el("button", { type: "button", title: "Change this name", "aria-label": "rename " + p.name, onclick: () => renameDialog(p, again), style: "margin-left:8px;padding:0 6px;border:0;background:none;cursor:pointer;font-size:1rem" }, "✎") : null,
          canChange() ? el("button", { type: "button", title: "This is several people: split it", "aria-label": "split " + p.name, onclick: () => splitDialog(p, again), style: "margin-left:4px;padding:0 6px;border:0;background:none;cursor:pointer;font-size:1rem" }, "⑂") : null),
        el("td", {}, String(p.albums)),
        el("td", {}, Object.entries(p.roles).flatMap(([role, n], i) => [i ? " · " : "", filterLink(role.toLowerCase() in { writer: 1, penciller: 1, inker: 1, colorist: 1, letterer: 1, coverartist: 1 } ? role.toLowerCase() : "author", p.name, `${role} ${n}`)])));
    });
    sync();
    const to = offset + data.items.length;
    render(...header("People", `${data.count} credited name(s). Each name is one entry: the same person under two spellings is two entries. Tick them and merge, or change a name with ✎.`),
      el("div", { class: "row" }, searchBox("part of a name", q, v => VIEWS.people.draw(v, 0)), merge),
      el("div", { class: "panel scroll", style: "margin-top:12px" }, data.items.length ? el("table", { class: "people-table" }, el("thead", {}, el("tr", {}, ["", "Name", "Albums", "Roles"].map(h => el("th", {}, h)))), el("tbody", {}, rows)) : "Nobody found."),
      el("div", { class: "more" }, el("button", { disabled: offset === 0, onclick: () => VIEWS.people.draw(q, Math.max(0, offset - 100), ticked) }, "‹ Previous"), " ",
        el("button", { disabled: to >= data.count, onclick: () => VIEWS.people.draw(q, to, ticked) }, "Next ›")));
  } },

  series: { name: "Series", icon: "☰", async draw(name = "", onlyMissing = false, openId = null) {
    const mine = ++drawToken;
    let asked = 0;
    const read = async params => {  // the list from the server; nothing when you went elsewhere, or a newer filter was asked for meanwhile
      const turn = ++asked, data = await api("/api/series", { params });
      if (mine !== drawToken) return;
      return turn === asked ? data : undefined;
    };
    // how it is sorted, and which specials you do not care about, are kept for the next visit; the rest starts again
    let ui = { sort: "name", desc: false, noIntegrale: false, noHs: false, noOther: false };
    try { ui = { ...ui, ...JSON.parse(localStorage.getItem("bdnex.series") || "{}") }; } catch (e) {}
    const remember = () => { try { localStorage.setItem("bdnex.series", JSON.stringify(ui)); } catch (e) {} };
    const without = () => [ui.noIntegrale ? "integrale" : null, ui.noHs ? "hs" : null, ui.noOther ? "other" : null].filter(Boolean);
    let genre = "", year = "";
    const list = el("div", { class: "series" }), status = el("p", { class: "hint", role: "status" });
    const search = el("input", { type: "search", placeholder: "words of the series name", value: name, "aria-label": "series name" });
    const pick = (label, options, value, set) => { const x = el("select", { "aria-label": label, onchange: () => { set(x.value); load(); } }, options.map(([v, t]) => el("option", { value: v }, t))); x.value = value; return x; };
    const sortBox = pick("sort by", [["name", "Name"], ["missing", "Albums missing"], ["owned", "Albums you have"], ["complete", "Share you have"], ["year", "Latest year"], ["weighted", "Weighted rating (average of its albums)"], ["rating", "Site rating (average of its albums)"]], ui.sort, v => { ui.sort = v; remember(); });
    const way = el("button", { type: "button", title: "Ascending or descending", onclick: () => { ui.desc = !ui.desc; remember(); way.textContent = ui.desc ? "↓" : "↑"; load(); } }, ui.desc ? "↓" : "↑");
    const genreBox = pick("genre", [["", "All genres"]], "", v => { genre = v; });
    const yearBox = pick("year", [["", "All years"]], "", v => { year = v; });
    const tick = (text, hint, on, set) => el("label", { class: "tick", title: hint }, el("input", { type: "checkbox", checked: on, onchange: e => { set(e.target.checked); load(); } }), " " + text);
    const ticks = el("div", { class: "series-ticks" },
      tick("only incomplete", "Only the series you miss something of", onlyMissing, v => { onlyMissing = v; }),
      tick("exclude intégrales", "An intégrale you do not have is not missing, and none is counted", ui.noIntegrale, v => { ui.noIntegrale = v; remember(); }),
      tick("exclude hors-séries (HS)", "A hors-série you do not have is not missing, and none is counted", ui.noHs, v => { ui.noHs = v; remember(); }),
      tick("exclude other editions (TT, TL, box sets…)", "Luxury and limited printings, box sets, book-club editions, give-aways, magazines, art books: not missing, and not counted", ui.noOther, v => { ui.noOther = v; remember(); }));
    const facets = (box, all, pairs, current) => { box.replaceChildren(el("option", { value: "" }, all), ...pairs.map(([v, n]) => el("option", { value: String(v) }, `${v} (${n})`))); box.value = current; };
    const row = s => {
      const pct = s.known && !s.complete ? Math.round(100 * s.owned / s.known) : 100;
      const body = el("div", {});
      let opened = false;
      const head = el("div", { class: "s-head", onclick: async () => {
        if (opened) { body.replaceChildren(); opened = false; return; }
        opened = true; body.replaceChildren(el("p", { class: "hint" }, "Loading…"));
        try { body.replaceChildren(await seriesVolumes(s.id, () => load(s.id), without())); } catch (e) { body.replaceChildren(el("p", { class: "err" }, e.message)); }
      } }, el("strong", {}, s.name), copyButton(s.name, "series name"),
        el("span", { class: "tag " + (s.complete || (s.known != null && !s.missing.length) ? "ok" : s.known == null ? "" : "warn"), title: s.complete ? "You said this series is complete" : "" },
          s.complete ? "complete (by you)" : s.known == null ? "list unknown" : s.missing.length ? `missing ${s.missing.length}` : "complete"),
        s.rating ? el("span", { class: "rating", title: `The average of the ${s.rated} album${s.rated === 1 ? "" : "s"} of it that the site rated${s.votes ? `, ${s.votes} votes in all` : ""}. ` + ratingTip(s.rating, null, s.weighted) }, ratingText(s.rating, s.votes, s.weighted)) : null,
        el("div", { class: "meter" + (s.missing && s.missing.length ? " partial" : "") }, el("i", { style: `width:${pct}%` })),
        el("span", { class: "hint", style: "margin:0;min-width:64px;text-align:right" }, s.known == null ? `${s.owned}` : `${s.owned} / ${s.known}`));
      return el("div", { class: "panel" }, head, body);
    };
    // every change of a filter reads the list again; only the list is drawn, so the search box keeps the cursor
    async function load(reopen = null) {
      const words = search.value.trim();
      fill(status, el("span", { class: "spin small", "aria-hidden": "true" }), " Loading the series…");
      let data;
      try { data = await read({ name: words, missing: onlyMissing, genre, year: year || null, sort: ui.sort, desc: ui.desc, without: without().join(",") }); }
      catch (e) { if (mine === drawToken) status.textContent = e.message; return; }
      if (!data) return;
      data.items.sort((a, b) => (b.name === words) - (a.name === words));  // the series of that very name first ("Nains" also finds "Les Nains de jardin")
      facets(genreBox, "All genres", data.genres, genre); facets(yearBox, "All years", data.years, year);
      status.textContent = `${data.count} series` + (data.count !== data.total ? ` of ${data.total}` : "");
      list.replaceChildren(...(data.items.length ? data.items.map(row) : [el("p", { class: "hint" }, "No series.")]));
      const heads = list.querySelectorAll(".s-head");
      const at = reopen != null ? data.items.findIndex(s => s.id === reopen)
        : data.items.length === 1 || (data.items.length && data.items[0].name === words) ? 0 : -1;  // a search that finds one, or a link by name, opens it
      if (at >= 0) heads[at].click();
    }
    let typing = 0;
    search.addEventListener("input", () => { clearTimeout(typing); typing = setTimeout(() => load(), 300); });
    const form = el("form", { class: "row wish-filters", onsubmit: e => { e.preventDefault(); clearTimeout(typing); load(); } }, search, el("label", { class: "hint" }, "Sort "), sortBox, way, ratingModeSelect(() => { if (ui.sort === "rating" || ui.sort === "weighted") { ui.sort = ratingSortKey(); sortBox.value = ui.sort; remember(); } load(); }), genreBox, yearBox);
    render(...header("Series", "Click a series to see which volumes you have."), form, ticks, status, list);
    await load(openId);
  } },

  review: { name: "Review", icon: "✓", async draw() {  // (factsTable and compareDialog are below)
    const mine = ++drawToken;
    const data = await api("/api/review");
    if (mine !== drawToken) return;
    const out = [...header("Review matches", "Files whose cover does not look like their album's. Is the match right?")];
    if (!canChange()) out.push(el("p", { class: "hint warn" }, rich("This server is read-only: start it with `api.allow_changes: true` (or `--allow-changes`) to answer here. Meanwhile `bdnex review` does the same in the terminal.")));
    if (!data.items.length) out.push(el("div", { class: "panel" }, "Nothing waits for a review."));
    const list = el("div", { class: "review" });
    // The Library's own dialogs (choose another album, edit, choose the edition) on top of this page, as on the Duplicates page: the same `libraryDialogs`
    let asked = null;  // the card the dialog was opened from
    const status = el("p", { class: "hint", role: "status" });
    const hostState = { items: data.items.map(i => ({ file_id: i.file_id, name: i.path.split("/").pop() })), ticked: new Set(), current: null };
    const follow = (id, text) => { status.className = "hint warn"; status.replaceChildren(`${text}: going on in the background. `, el("a", { href: "#/tasks?job=" + id }, "See the task")); };
    const dialogs = libraryDialogs({ state: hostState, status, reloadAll: () => settled(), drawTable() {}, drawBar() {}, followOperation: follow, followJob: id => follow(id, "Reading the album pages") });
    // after a dialog: when the file is now linked to another album, the card is done (what it asked about no longer applies): it says so and goes
    const settled = async () => {
      if (!asked) return;
      const { item, card } = asked;
      try {
        const now = await api(`/api/browse/file/${item.file_id}`);
        if ((now.album ? now.album.id : null) !== (item.album.id || null)) {
          card.replaceWith(el("div", { class: "panel r-card r-done" }, el("p", { class: "ok" }, "\u2713 ", item.path.split("/").pop(), " is now linked to ", el("strong", {}, now.album ? label(now.album) : "no album"), "."),
            el("a", { href: "#/library?file=" + item.file_id }, "Open it in the Library")));
          refreshBadge();
        }
      } catch (e) { /* the card stays as it was */ }
    };
    const drawCard = item => {
      const card = el("div", { class: "panel r-card" });
      const ask = which => () => { asked = { item, card }; return dialogs[which]([item.file_id]); };
      const editionBox = el("div", { class: "edition-box" });
      const hintBox = el("div", {});
      api(`/api/browse/file/${item.file_id}`).then(d => fill(hintBox, aiSuggestion(item.file_id, d.suggestion, queued => {
        if (queued) { follow(queued, "Saving your answer"); hintBox.replaceChildren(); return; }
        asked = { item, card }; hintBox.replaceChildren(); return settled();
      }))).catch(() => {});
      api(`/api/browse/file/${item.file_id}`).then(d => fill(editionBox, editionRow({ file_id: item.file_id, album_id: item.album.id }, d.editions, () => { asked = { item, card }; settled(); }))).catch(() => {});
      const answer = async action => {
        try { await api(`/api/review/${item.file_id}`, { method: "POST", body: { action } }); card.remove(); refreshBadge(); }
        catch (e) { card.append(el("p", { class: "err" }, e.message)); }
      };
      const open = () => compareDialog(item);  // a click on either picture: both, large, with the file's pages to read
      const zoom = figure => { figure.classList.add("zoomable"); figure.title = "Click to compare closely"; figure.addEventListener("click", open); return figure; };
      card.append(
        el("div", { class: "pair" },
          zoom(el("figure", {}, cover(`/api/files/${item.file_id}/cover`, "file"), el("figcaption", {}, "the file"))),
          zoom(el("figure", {}, cover(item.album.has_cover ? `/api/albums/${item.album.id}/cover` : null, "?"), el("figcaption", {}, item.album.has_cover ? "the album on the site" : "cover not downloaded yet")))),
        el("div", { class: "r-text" }, el("h3", {}, label(item.album)), el("p", { class: "warn" }, item.reason),
          hintBox,
          factsTable(item),
          el("p", { class: "path" }, item.path),
          editionBox,
          (() => {
            const row = el("div", { class: "row r-buttons" });
            setRow(row, [
              el("button", { class: "primary", disabled: !canChange(), onclick: () => answer("keep") }, "Keep the match"),
              el("button", { disabled: !canChange(), onclick: async () => (await askYes("Unlink this file from the album? It stays on disk.", "Unlink", true)) && answer("unlink") }, "Unlink"),
              el("button", { onclick: open }, "Compare closely…"),
              el("button", { disabled: !canChange(), title: "The Library's dialog to choose another album for this file: search, an address, a whole series by volume", onclick: ask("linkDialog") }, item.album.id ? "Match with a different album…" : "Search for its album…"),
              el("button", { disabled: !canChange(), title: "The Library's form for this file: every field, kind, volume", onclick: ask("bulkDialog") }, "Edit…"),
              item.album.id ? el("button", { onclick: () => albumDialog(item.album.id) }, "The album's details") : null,
              safeUrl(item.album.url) ? el("a", { class: "btn", href: safeUrl(item.album.url), target: "_blank", rel: "noopener noreferrer" }, "The album's page ↗") : null],
              i => i.classList && i.classList.contains("primary"));
            return row;
          })()));
      return card;
    };
    // 1,500 cards at once is a page a million pixels tall: twenty at a time, the next ones as you reach the end
    const more = el("div", { class: "more" });
    let shown = 0;
    const next = () => {
      data.items.slice(shown, shown + REVIEW_CHUNK).forEach(item => list.append(drawCard(item)));
      shown += REVIEW_CHUNK;
      fill(more, shown < data.items.length ? el("button", { type: "button", onclick: next }, `Show more (${data.items.length - shown})`) : null);
    };
    if (data.items.length) out.push(el("p", { class: "hint" }, `${data.items.length} match(es) wait for a look.`));
    next();
    autoLoad(more);
    render(...out, status, list, more);
  } },

  // Nothing runs when the page opens: each group of checks has its own button (the one that reads every file on the disk takes a while on a big
  // library), and "Check everything" runs them one after the other. The groups come from the server (`bdnex check --only`).
  health: { name: "Health", icon: "✚", async draw() {
    const mine = ++drawToken;
    const groups = (await api("/api/check/groups")).items;
    if (mine !== drawToken) return;
    const out = [...header("Library health", "Is the library consistent with itself and with the disk? Nothing is checked until you press a button.")];
    const found = new Map();  // the group's name -> the findings of its last run (what "Fix what is safe" is shown for)
    const fixArea = el("div", {});
    const showFix = () => fixArea.replaceChildren(...([...found.values()].flat().some(f => f.fixable) ? [el("p", {}, el("button", { class: "primary", disabled: !canChange(),
      onclick: async () => (await askYes("Settle what is safe: remove empty series, forget missing cover files, dead trash records and temporary files?", "Fix what is safe")) && startJob("check-fix", { preview: false }) }, "Fix what is safe"))] : []));
    const card = f => el("div", { class: "panel finding" },
      el("div", { class: "row" }, el("strong", {}, f.problem), f.fixable ? el("span", { class: "tag ok" }, "can be fixed") : null),
      f.advice ? el("div", { class: "hint" }, rich(f.advice)) : null, f.items.length ? el("ul", {}, f.items.map(i => el("li", {}, i))) : null,
      f.facet ? el("p", {}, el("a", { href: "#/library?facet=" + encodeURIComponent(f.facet) }, "Show them in the Library")) : null);
    const sections = [];
    const section = (title, about, look, extra) => {
      const result = el("div", { class: "findings" }), when = el("span", { class: "hint" });
      const go = async () => {
        when.textContent = "checking…";
        try {
          const items = await look();
          result.replaceChildren(...(items.length ? items.map(card) : [el("div", { class: "panel ok" }, "Nothing to report.")]));
          found.set(title, items); showFix();
          when.textContent = "checked at " + new Date().toLocaleTimeString();
        } catch (err) {
          result.replaceChildren(el("div", { class: "panel err" }, "This check failed: " + err.message));
          when.textContent = "";
          return false;
        }
      };
      sections.push(go);
      return el("div", { class: "panel", style: "margin-bottom:10px" },
        el("div", { class: "row" }, el("strong", {}, title), el("button", { type: "button", onclick: go, busy: "Checking…" }, "Check"), when),
        el("p", { class: "hint" }, about), extra, result);
    };
    const weigh = el("input", { type: "checkbox" });
    for (const g of groups) out.push(section(g.title, g.about, async () => (await api("/api/check", { params: { only: g.name, matches: g.name === "matches" && weigh.checked } })).items,
      g.name === "matches" ? el("label", { class: "tick" }, weigh, " also weigh every match against its album page (slower)") : null));
    out.push(section("The same book twice", "files of one album, identical files, covers that look alike. Compares what the library knows: no file is read.", async () => (await api("/api/duplicates")).items.map(g => ({
      key: "duplicates", problem: g.why, fixable: false, advice: "", facet: "",
      items: g.files.map(f => `${f.format} · ${f.pages ?? "?"} pages · ${size(f.size)}${f.spare ? " · spare" : ""} — ${f.path}`) })), null));
    out.splice(1, 0, el("p", {}, el("button", { type: "button", class: "primary", busy: "Checking everything…", onclick: async () => { for (const go of sections) if (await go() === false) return false; } }, "Check everything")));
    render(...out, fixArea);
  } },

  ai: { name: "AI", icon: "✦", async draw() { await drawAi(); } },
  tasks: { name: "Tasks", icon: "▶", async draw(jobId) {
    const mine = ++drawToken;
    const history = await api("/api/jobs");
    if (mine !== drawToken) return;
    // one task is one page (`#/tasks?job=973`: what every "see the output" link opens): its log and nothing to start; the forms are `#/tasks`
    if (jobId) return taskPage(Number(jobId), history);
    const available = await api("/api/jobs/available");
    if (mine !== drawToken) return;
    app.overview = app.overview || await api("/api/overview");
    const pick = { ids: null };  // the files ticked below; null: nothing searched, so a task on files takes the whole collection
    const watchers = [];         // what changes when the choice of files does (the scope lines, the buttons that need a file)
    const scopeText = () => pick.ids === null ? "the whole collection" : pick.ids.size ? `the ${pick.ids.size} ticked file(s)` : "no file: tick some above";
    const showScope = () => watchers.forEach(w => w());

    // ---------------------------------------------------------------- 1. which files (optional)
    // what to look in (so nobody has to know the field names of `bdnex ls`) and a few filters to switch on; the query they make is shown
    const FIELDS = [["", "anything", "Nains, Uderzo, 1984…"], ["series", "the series", "Les Nains"], ["author", "an author", "Uderzo"], ["title", "the title", "Le trésor de…"],
      ["publisher", "the publisher", "Dargaud"], ["genre", "the genre", "Western"], ["year", "the year", "1990  or  1990..1999"], ["filename", "the file name", "Blueberry"],
      ["path", "the folder", "OneShot"], ["format", "the format", "pdf, cbz or cbr"]];
    const CHIPS = [["tagged:false", "no album", null], ["corrupted:true", "damaged", null], ["review:true", "waiting for a review", null], ["partial:true", "album not fetched", null],
      ["spare:true", "spare versions", null], ["format:pdf", "PDF", "format"], ["format:cbz", "CBZ", "format"], ["format:cbr", "CBR", "format"]];
    const field = el("select", { "aria-label": "what to search in" }, FIELDS.map(([value, text]) => el("option", { value }, text)));
    const query = el("input", { type: "search", "aria-label": "search the files", placeholder: FIELDS[0][2] });
    field.addEventListener("change", () => { query.placeholder = FIELDS.find(f => f[0] === field.value)[2]; query.focus(); });
    const chosen = new Map();  // the filter terms switched on, with their buttons
    const chips = el("div", { class: "row task-chips" }, el("span", { class: "hint" }, "Only the files that are:"), CHIPS.map(([term, text, group]) => {
      const button = el("button", { type: "button", class: "chip", "aria-pressed": "false", onclick: () => {
        const on = !chosen.has(term);
        if (on && group) CHIPS.filter(c => c[2] === group && chosen.has(c[0])).forEach(c => { chosen.get(c[0]).setAttribute("aria-pressed", "false"); chosen.delete(c[0]); });
        on ? chosen.set(term, button) : chosen.delete(term);
        button.setAttribute("aria-pressed", String(on));
      } }, text);
      return button;
    }));
    // the terms of `bdnex ls`: the filters, then what was typed (in the chosen field, or as it is when it already has a `field:value`)
    const termsOf = () => {
      const out = [...chosen.keys()], text = query.value.trim();
      if (text && /\S+:\S/.test(text)) out.push(...text.split(/\s+/));
      else if (text && field.value) out.push(`${field.value}:${text}`);
      else if (text) out.push(...text.split(/\s+/));
      return out;
    };
    const toQuery = terms => terms.map(t => /[\s"'\\]/.test(t) ? `"${t.replace(/(["\\])/g, "\\$1")}"` : t).join(" ");
    const found = el("div", { class: "task-found" });
    const summary = el("p", { class: "hint" });
    const clear = () => { pick.ids = null; query.value = ""; field.value = ""; chosen.forEach(b => b.setAttribute("aria-pressed", "false")); chosen.clear();
      found.replaceChildren(); summary.textContent = ""; showScope(); };
    const listFiles = (data) => {
      const items = data.items;
      pick.ids = new Set(items.map(i => i.file_id));
      const rowBoxes = [];
      const all = el("input", { type: "checkbox", checked: true, "aria-label": "tick every file listed", onchange: () => {
        rowBoxes.forEach(([box, id]) => { box.checked = all.checked; all.checked ? pick.ids.add(id) : pick.ids.delete(id); }); count(); } });
      const count = () => { summary.textContent = `${data.count} file(s) match` + (data.count > items.length ? `; the first ${items.length} are listed: narrow the search for the rest` : "") + `. ${pick.ids.size} ticked.`; showScope(); };
      const rows = items.map(i => {
        const box = el("input", { type: "checkbox", checked: true, "aria-label": "tick " + i.path.split("/").pop(), onchange: () => {
          box.checked ? pick.ids.add(i.file_id) : pick.ids.delete(i.file_id); all.checked = pick.ids.size === items.length; count(); } });
        rowBoxes.push([box, i.file_id]);
        return el("tr", {}, el("td", {}, box), el("td", {}, i.path.split("/").pop()), el("td", {}, i.id ? label(i) : el("span", { class: "hint" }, "no album")), el("td", { class: "hint" }, formatBadge(i.format)));
      });
      found.replaceChildren(items.length ? el("div", { class: "panel scroll task-files" }, el("table", { class: "lib-table" },
        el("thead", {}, el("tr", {}, el("th", {}, all), el("th", {}, "File"), el("th", {}, "Album"), el("th", {}, ""))), el("tbody", {}, rows)))
        : el("p", { class: "hint" }, "No file matches."));
      if (!items.length) pick.ids = new Set();
      count();
    };
    const search = async () => {
      const terms = termsOf();
      if (!terms.length) { clear(); return; }
      found.replaceChildren(el("p", { class: "hint" }, el("span", { class: "spin small", "aria-hidden": "true" }), " Searching for ", el("code", {}, toQuery(terms)), "…"));
      try { const data = await api("/api/files", { params: { q: toQuery(terms), limit: 1000 } }); listFiles(data); summary.prepend("Searched for " + toQuery(terms) + ". "); }
      catch (e) { found.replaceChildren(el("p", { class: "err" }, e.message)); }
    };
    const filesPanel = el("div", { class: "panel task-step" }, el("h2", {}, "1 · Which files?"),
      el("p", { class: "hint" }, "Optional. Say what to look for and where, tick the files, then pick a task below. With no search, a task on files takes the whole collection."),
      el("form", { class: "row task-search", onsubmit: e => { e.preventDefault(); search(); } }, el("label", {}, "Search in ", field), query,
        el("button", { class: "primary", type: "submit" }, "Find the files"), el("button", { type: "button", onclick: clear }, "Clear")),
      chips, summary, found);

    // ---------------------------------------------------------------- 2. which task
    const choose = (...options) => el("select", {}, options.map(([value, text]) => el("option", { value }, text)));
    const run = (command, options) => startJob(command, options);  // no box: the page of the new task opens
    const card = j => {
      const has = name => j.fields.includes(name);
      const onFiles = has("query");
      const folder = el("select", {}, el("option", { value: "" }, "your whole collection"),
        el("option", { value: app.overview.collection || "" }, "the collection folder"), ...(app.overview.sources || []).map(s => el("option", { value: s.path }, "source: " + s.name)));
      const steps = choose(["", "match and read the pages"], ["match", "match only"], ["fetch", "read the pages only"]);
      const files = choose(["", "files as configured"], ["database_only", "touch no file (database only)"], ["no_move", "leave files where they are"]);
      const auto = choose(["", "ask about every match"], ["strong", "ask only when unsure"], ["all", "never ask"]);
      const skipped = el("label", { class: "tick" }, el("input", { type: "checkbox" }), " only the files skipped earlier");
      const formats = choose(["pdf", "PDF files"], ["cbr", "CBR files"], ["pdf,cbr", "PDF and CBR files"]);
      const days = el("input", { type: "number", min: 0, placeholder: "older than (days), or all" });
      // `update`: read every file (the check that archives are whole), only some formats, and go on where a stopped run was
      const everything = el("label", { class: "tick" }, el("input", { type: "checkbox" }), " read every file again, not only the ones that changed (checks the archives)");
      const kinds = choose(["", "all formats"], ["cbz,cbr", "CBZ and CBR files"], ["cbr", "CBR files only"], ["cbz", "CBZ files only"]);
      const lately = choose(["", "whatever was read before"], ["1d", "skip the files read in the last day"], ["7d", "skip the files read in the last 7 days"], ["12h", "skip the files read in the last 12 hours"]);
      const oldDir = el("input", { type: "text", placeholder: "the folder the files used to be in" }), newDir = el("input", { type: "text", placeholder: "the folder they are in now" });
      const again = el("label", { class: "tick" }, el("input", { type: "checkbox" }), j.command === "review-ai" ? " also the files it was already asked about (they are paid for again)" : " measure again the files that have a number already");
      const aiDry = el("label", { class: "tick" }, el("input", { type: "checkbox" }), " dry run: ask the AI and show what it would do, change no match (it is paid for)");
      const komga = j.command.startsWith("komga");
      const only = komga ? choose(["", "books and series"], ["books", "books only"], ["series", "series only"]) : null;
      const withReview = j.command === "komga-push" ? el("label", { class: "tick" }, el("input", { type: "checkbox" }), " also the files whose match waits for a review") : null;
      // a converted original goes to the trash, so the disk holds both until the trash is emptied: this deletes each as soon as its new file is checked
      const erase = ["write", "move", "convert", "repair"].includes(j.command) ? el("label", { class: "tick" }, el("input", { type: "checkbox" }), " Delete each original as soon as its new file has been checked, instead of sending it to the trash. The trash otherwise keeps every original until you empty it, so the disk holds both; this frees the room file by file. There is no taking it back.") : null;
      const where = has("paths") ? el("label", {}, "Where ", folder) : null;
      const extras = [where, has("import") ? [steps, files, auto, skipped] : null, has("formats") ? formats : null, has("older_than") ? days : null,
        has("update") ? [everything, el("label", {}, "Formats ", kinds), el("label", {}, "Resume ", lately)] : null,
        has("relocate") ? [oldDir, newDir] : null, has("again") ? again : null, only ? el("label", {}, "Send ", only) : null, withReview, erase];
      const opts = () => ({ query: onFiles && pick.ids !== null ? ["fileid:" + [...pick.ids].join(",")] : [], paths: has("paths") && folder.value ? [folder.value] : [],
                            copy_files: false, interactive: true,  // a question (a confirmation, a doubtful match) is asked on the page
                            ...(has("import") ? { steps: steps.value ? [steps.value] : [], files: files.value, auto: auto.value, skipped: skipped.querySelector("input").checked } : {}),
                            ...(has("formats") ? { formats: formats.value.split(",") } : {}),
                            ...(has("older_than") && days.value !== "" ? { older_than: Number(days.value) } : {}),
                            ...(has("update") ? { all: everything.querySelector("input").checked, check_formats: kinds.value ? kinds.value.split(",") : [], not_read_for: lately.value } : {}),
                            ...(has("relocate") ? { old: oldDir.value, new: newDir.value } : {}),
                            ...(has("again") ? { again: again.querySelector("input").checked } : {}),
                            ...(has("dry_run") ? { dry_run: aiDry.querySelector("input").checked } : {}),
                            ...(erase && erase.querySelector("input").checked ? { erase_originals: true } : {}), ...(only && only.value ? { only: only.value } : {}), ...(withReview ? { with_review: withReview.querySelector("input").checked } : {}) });
      const scary = j.asks || j.command === "trash-empty";
      const scope = onFiles ? el("p", { class: "hint" }, "On ", el("b", {}, scopeText())) : null;
      if (j.command === "review-ai") extras.unshift(el("p", { class: "hint" }, "Only the files you have not confirmed: no album, red or orange. The preview counts them and says about what it costs, and sends nothing. To choose more, or for its settings: the ",
        el("a", { href: "#/ai" }, "AI page"), "."), aiDry);
      const preview = j.preview ? el("button", { onclick: () => run(j.command, { ...opts(), preview: true }) }, j.writes ? "Preview" : "Run") : null;
      const real = j.writes ? el("button", { class: "danger", disabled: !available.allow_changes || (j.forever && !available.allow_forever),
        onclick: async () => (await askYes(scary ? `“${j.label}” cannot be taken back. Go on?` : `Run “${j.label}”${onFiles ? " on " + scopeText() : ""} for real? It changes your files or your library.`, "Run for real", true)) && run(j.command, { ...opts(), preview: false }) }, "Run for real") : null;
      if (onFiles) watchers.push(() => {
        scope.replaceChildren("On ", el("b", {}, scopeText()));
        const none = pick.ids !== null && pick.ids.size === 0;
        if (preview) preview.disabled = none;
        if (real) real.disabled = none || !available.allow_changes || (j.forever && !available.allow_forever);
      });
      // closed until it is chosen: twenty open forms hid what the page is for
      return el("details", { class: "panel job" }, el("summary", {}, el("b", {}, j.label)), scope, ...extras.flat().filter(Boolean).map(x => el("div", { class: "row" }, x)),
        el("div", { class: "row" }, preview, real));
    };
    const fileJobs = available.items.filter(j => j.fields.includes("query")), rest = available.items.filter(j => !j.fields.includes("query"));
    const tasksPanel = el("div", { class: "panel task-step" }, el("h2", {}, "2 · Which task?"),
      available.allow_changes ? null : el("p", { class: "hint warn" }, rich("Read-only server: previews and checks only. Set `api.allow_changes: true` to run for real.")),
      el("h3", { class: "task-group" }, "On files"), el("p", { class: "hint" }, "They work on the files chosen above (or the whole collection)."),
      el("div", { class: "jobs" }, fileJobs.map(card)),
      el("h3", { class: "task-group" }, "On the library and the collection"), el("p", { class: "hint" }, "Reading new files, checks, the trash, moving the collection."),
      el("div", { class: "jobs" }, rest.map(card)));
    showScope();
    const live = history.items.filter(j => j.status === "running" || j.status === "queued");
    render(...header("Run a task", "The operations of the command line. Choose the files, pick a task, preview it (a preview changes nothing), then run it for real: its page shows the output."),
      live.length ? el("div", { class: "panel task-step" }, el("h2", {}, "Running now"), ...live.map(j => runLine(j))) : null,
      filesPanel, tasksPanel,
      el("h2", {}, "Earlier runs"), el("div", { class: "panel" }, history.items.length ? runList(history, j => runLine(j)) : el("span", { class: "hint" }, "Nothing has run yet.")));
  } },

  trash: { name: "Trash", icon: "✕", async draw() {
    // the size of the file made from a trashed original, with an arrow and a colour that say at a glance whether the conversion grew (red, a PDF drawn page by page can) or shrank (green)
    const madeCell = made => !made ? el("span", { class: "hint" }, "–") : el("span", { class: "chg " + made.tone,
      title: made.percent === 0 ? "the same size as the original" : `${Math.abs(made.percent)}% ${made.percent > 0 ? "bigger" : "smaller"} than the original` },
      size(made.size), " ", made.tone === "bad" || made.tone === "warn" ? "▲" : made.tone === "good" ? "▼" : "≈", ` ${made.percent > 0 ? "+" : made.percent < 0 ? "−" : ""}${Math.abs(made.percent)}%`);
    const mine = ++drawToken;
    const data = await api("/api/trash");
    if (mine !== drawToken) return;
    const restore = async (t, place) => (await askYes(`Put ${t.path} back${place ? " and move it where its album belongs" : ""}?`, "Put it back")) &&
      startJob("trash-restore", { id: t.id, place, preview: false, interactive: true });
    const gone = data.items.filter(t => !t.in_trash).length;
    const figure = (value, text) => el("div", { class: "tile" }, el("b", {}, value), el("span", {}, text));
    // Emptying deletes the files for good: after a question that says how many and how much, as a task (it waits for the others), followed here
    const ticked = new Set(), boxes = [], deleteBar = el("div", { class: "row" });
    const drawBar = () => deleteBar.replaceChildren(el("button", { class: "danger", type: "button", disabled: !ticked.size || !canDelete(), onclick: async () => {
        const total = data.items.filter(t => ticked.has(t.id)).reduce((a, t) => a + (t.size || 0), 0);
        if (!(await askYes(`Delete the ${ticked.size} ticked file(s) (${size(total)}) for good? This cannot be undone.`, "Delete for good", true))) return;
        try {
          const got = await api("/api/trash/delete", { method: "POST", body: { ids: [...ticked] } });
          if (got.queued) { followQueued(got.queued, `deleting the ${ticked.size} ticked file(s) for good`, () => { VIEWS.trash.draw(); }); ticked.clear(); drawBar(); return; }
          toast(`${got.deleted} file(s) deleted, ${size(got.freed)} freed` + (got.problems.length ? `; ${got.problems.join("; ")}` : ""));
        } catch (e) { alert(e.message); }
        VIEWS.trash.draw(); refreshBadge();
      } }, ticked.size ? `Delete the ${ticked.size} ticked for good…` : "Delete the ticked for good…"));
    // The rows in the order they are shown. Click a header to sort (again to turn it round, a third time for the order they were trashed in); "Size now" sorts by the
    // percentage the converted file grew or shrank, not by its size. A row Ctrl/Cmd-click ticks or unticks, Shift-click ticks everything from the last tick to it (as in the Library).
    const sort = { key: "", desc: false };
    let found = null;  // what the search found: the ids of the entries, in order (null: no search, everything is listed)
    const KEYS = { path: t => t.path, reason: t => t.reason, size: t => t.size || 0, made: t => t.made ? t.made.percent : null, trashed: t => t.trashed };
    const byId = new Map(data.items.map(t => [t.id, t]));
    const shown = () => {
      const rows = found ? found.map(id => byId.get(id)).filter(Boolean) : [...data.items];
      if (!sort.key) return rows;
      const value = KEYS[sort.key], sign = sort.desc ? -1 : 1;
      return rows.sort((a, b) => {
        const x = value(a), y = value(b);
        if (x == null || y == null) return x == null && y == null ? 0 : x == null ? 1 : -1;  // (a file with nothing to compare is last, whichever way it is sorted)
        return sign * (typeof x === "string" ? x.localeCompare(y, undefined, { numeric: true }) : x - y);
      });
    };
    let order = [], last = null;  // what is on screen, and the row ticked last (for Shift-click)
    const refreshBoxes = () => { boxes.forEach(([b, t]) => { b.checked = ticked.has(t.id); }); all.checked = !!order.length && order.every(t => ticked.has(t.id)); drawBar(); };
    const tickRow = (index, on, shift) => {
      const from = shift && last != null && order[last] ? Math.min(last, index) : index, to = shift && last != null && order[last] ? Math.max(last, index) : index;
      for (let i = from; i <= to; i++) on ? ticked.add(order[i].id) : ticked.delete(order[i].id);
      last = index; refreshBoxes();
    };
    const tick = (t, index) => { const b = el("input", { type: "checkbox", "aria-label": "tick " + t.path.split("/").pop(), onclick: e => { e.stopPropagation(); tickRow(index, e.target.checked, e.shiftKey); } }); boxes.push([b, t]); return b; };
    const all = el("input", { type: "checkbox", "aria-label": "tick every file listed", onchange: e => { order.forEach(t => e.target.checked ? ticked.add(t.id) : ticked.delete(t.id)); refreshBoxes(); } });
    const sortHead = (key, label, what) => {
      const on = sort.key === key;
      return el("button", { type: "button", class: "sort-head" + (on ? " on" : ""), "aria-sort": on ? (sort.desc ? "descending" : "ascending") : "none",
        title: "Sort by " + what + (on ? (sort.desc ? " (now largest first: click for the order of trashing)" : " (now smallest first: click to turn it round)") : ""),
        onclick: () => { if (!on) { sort.key = key; sort.desc = false; } else if (!sort.desc) sort.desc = true; else { sort.key = ""; sort.desc = false; } drawTable(); } }, label, on ? (sort.desc ? " ▼" : " ▲") : "");
    };
    const tableBox = el("div", { class: "panel scroll" });
    const drawTable = () => {
      boxes.length = 0; order = shown(); last = null;
      const columns = [["path", "Was at", "where it was"], ["reason", "Why", "the reason"], ["size", "Size", "size"], ["made", "Size now", "how much the converted file grew or shrank, in percent"],
        ["trashed", "Trashed", "the date"]];
      tableBox.replaceChildren(order.length ? el("table", { class: "trash-table" }, el("thead", {}, el("tr", {}, el("th", {}, canChange() ? all : ""), ...columns.map(([key, h, what]) => el("th", { title: key === "made" ? "The file made from this one (the converted CBZ, the repaired file) and how its size compares: a red arrow up is a conversion that grew" : "" }, sortHead(key, h, what))), el("th", {}, ""))),
        el("tbody", {}, order.map((t, index) => el("tr", { class: "pick-row", onmousedown: e => { if (e.shiftKey) e.preventDefault(); },  // (a shift-click would select the text between the two rows)
            onclick: e => { if (!canChange() || !(e.shiftKey || e.ctrlKey || e.metaKey) || e.target.closest("button, a, input")) return; tickRow(index, !ticked.has(t.id), e.shiftKey); } },
          el("td", {}, canChange() ? tick(t, index) : ""),
          // the file name first, the folder it was in dimmed under it; a record whose file is not in the trash folder is said here (Restore is off for it)
          el("td", { class: "trash-path", title: t.path }, el("b", {}, t.path.split("/").pop()), el("span", { class: "hint" }, t.path.slice(0, t.path.length - t.path.split("/").pop().length))),
          el("td", {}, t.reason, t.in_trash ? "" : el("div", { class: "tag bad", title: t.trash_path }, "not in the trash folder")),
          el("td", { class: "nw" }, size(t.size)), el("td", { class: "nw" }, madeCell(t.made)), el("td", { title: t.trashed }, (t.trashed || "").slice(0, 16)),
          el("td", { class: "nw" }, canChange() ? el("div", { class: "row" }, el("button", { disabled: !t.in_trash, title: t.in_trash ? "" : "the trashed file is not there", onclick: () => restore(t, false) }, "Restore"),
            el("button", { disabled: !t.in_trash, title: "Put it back and move it where its album belongs", onclick: () => restore(t, true) }, "Restore and place")) : ""))))) : found && data.items.length ? "Nothing in the trash matches this search." : "The trash is empty.");
      refreshBoxes();
    };
    // The search of the Library, over the trash. It is kept in the address, so the page comes back to it after a delete or a restore. A tick of a file the search hides is
    // dropped: what is deleted for good is always on screen.
    const searchInput = el("input", { type: "search", value: new URLSearchParams(location.hash.split("?")[1] || "").get("q") || "", "aria-label": "search the trash",
      placeholder: "Search: file name, title, author, or series:nains year:2010..2015", title: "The same words as in the Library: field:value, ranges, ::regex, ^ to exclude. A file that never had an album is found by its name" });
    const searchNote = el("span", { class: "hint", role: "status" });
    let searches = 0;
    const search = async () => {
      const q = searchInput.value.trim(), turn = ++searches;
      history.replaceState(history.state, "", "#/trash" + (q ? "?q=" + encodeURIComponent(q) : ""));
      let ids = null;
      try { if (q) ids = (await api("/api/trash/search?q=" + encodeURIComponent(q))).ids; }
      catch (e) { if (turn === searches) searchNote.textContent = e.message; return; }
      if (turn !== searches) return;  // (a later search answered first)
      found = ids;
      if (found) { const seen = new Set(found); [...ticked].forEach(id => seen.has(id) || ticked.delete(id)); }
      drawTable();
      searchNote.textContent = found ? `${order.length} of ${data.count} file(s), ${size(order.reduce((a, t) => a + (t.size || 0), 0)) || "0"}` : "";
    };
    const searchForm = el("form", { class: "row trash-search", onsubmit: e => { e.preventDefault(); search(); } }, searchInput, el("button", { type: "submit" }, "Search"), searchNote);
    suggestions(searchForm, searchInput, { scope: () => "trash", pick: query => { searchInput.value = query; search(); } });
    searchInput.addEventListener("input", () => { if (!searchInput.value) search(); });  // (emptied: everything again)
    drawBar();
    const out = el("div", {}), days = el("input", { type: "number", min: 1, value: 30, "aria-label": "days", style: "width:5em" });
    const empty = async older => {
      if (!(await askYes(`Delete ${older ? `the files trashed more than ${older} days ago` : "everything in the trash"} for good? ${older ? "" : `${data.items.length} file(s), ${size(data.items.reduce((a, t) => a + (t.size || 0), 0))}. `}This cannot be undone.`, "Delete for good", true))) return;
      const job = await api("/api/jobs", { method: "POST", body: { command: "trash-empty", queue: true, preview: false, ...(older ? { older_than: older } : {}) } });
      followJob(job.id, out, () => { VIEWS.trash.draw(); refreshBadge(); });
    };
    render(...header("Trash", "Files that were replaced or removed wait here, in " + data.folder + ". Restore one, or delete them for good."),
      el("div", { class: "tiles" }, figure(data.count, data.count === 1 ? "file in the trash" : "files in the trash"),
        figure(data.size ? size(data.size) : "0", "taken by the trash"), figure(data.free == null ? "?" : size(data.free), "free on its disk")),
      app.overview && app.overview.trash_warning ? el("div", { class: "panel disk-low-note", role: "alert" }, "\u25B2 " + trashWarning(app.overview.trash_warning)) : null,
      canDelete() && data.items.length ? el("div", { class: "row" }, el("button", { class: "danger", type: "button", onclick: () => empty(0) }, "Empty the trash…"),
        el("span", { class: "hint" }, "or only what was trashed more than"), days, el("span", { class: "hint" }, "days ago"),
        el("button", { type: "button", onclick: () => empty(Math.max(1, Number(days.value) || 30)) }, "Delete those…")) : null,
      canDelete() && data.items.length ? deleteBar : null, out,
      gone ? el("div", { class: "panel warn" }, `${gone} record(s) point at a file that is not in the trash folder: it was trashed while another collection folder was set, or deleted by hand. Nothing here is lost or changed for those: the record is the only thing left. `, el("code", {}, "bdnex check --fix"), " removes such records.") : null,
      data.items.length ? searchForm : null, tableBox);
    if (searchInput.value && data.items.length) await search(); else drawTable();
  } },

  settings: { name: "Settings", icon: "⚙", async draw() {
    const mine = ++drawToken;
    const data = await api("/api/settings");
    if (mine !== drawToken) return;
    const edit = canManage(), sections = data.sections.map((section, n) => optionSection(section, n === 0, null, data.ai));
    const keys = hasRight("keys:write") ? await keysPanel() : null;
    if (mine !== drawToken) return;
    render(...header("Settings", edit ? `Your configuration file (${data.path}). A change is checked as a whole before it is written; secrets and folders are edited in the file.` : app.overview && app.overview.changes_on ? "Shown from your configuration file. This API key may not change it." : "Shown from your configuration file. Changes need `api.allow_changes`."), keys, ...sections);
  } },
};

// one panel of the Settings page: its options, each with a control, and its own Save (the AI page shows the `ai` one too). `saved()`: after a real change;
// `about`: what the server says of the AI, whose actions are a list of boxes, each with the words it sends
function optionSection(section, open, saved, about) {
  const plain = section.name === "ai" ? AI_WORDS : {};  // the options that are told in plain words: their name, their help, the names of their choices
  const title = o => plain[o.key] ? el("b", { title: o.key }, plain[o.key].name) : el("code", {}, o.key);
  const help = o => plain[o.key] ? plain[o.key].help : o.help;
  const edit = canManage(), actions = section.name === "ai" && about ? Object.fromEntries(about.actions.map(a => [a.key, a])) : {};
  // one control per option; `value()` is what it holds now, in the type the server wants
  const control = o => {
    let input, value;
    const editable = o.editable && edit;
    if (o.kind === "choice") {
      input = el("select", { disabled: !editable }, o.choices.map(c => el("option", { value: JSON.stringify(c) }, ((plain[o.key] || {}).choices || {})[c] || String(c))));
      input.value = JSON.stringify(o.value); value = () => JSON.parse(input.value);
    } else if (o.kind === "bool") {
      input = el("input", { type: "checkbox", disabled: !editable }); input.checked = !!o.value; value = () => input.checked;
    } else if (o.kind === "int" || o.kind === "float") {
      input = el("input", { type: "number", step: o.kind === "int" ? 1 : "any", min: o.min, max: o.max, disabled: !editable, value: o.value ?? "" });
      value = () => input.value === "" ? null : Number(input.value);
    } else if (o.kind === "key") {  // it goes in and never comes out: the page only knows that there is one
      input = el("input", { type: "password", autocomplete: "new-password", disabled: !editable, placeholder: o.set ? "a key is saved: type another to replace it" : "no key saved" });
      const remove = el("input", { type: "checkbox", disabled: !editable }), drop = el("label", { class: "tick", hidden: !o.set }, remove, " remove the saved key");
      const typed = () => input.value.trim();
      return { key: o.key, value: () => typed() || null, changed: () => editable && (typed() !== "" || remove.checked),
        saved: () => { o.set = typed() !== ""; input.value = ""; remove.checked = false; drop.hidden = !o.set; input.placeholder = o.set ? "a key is saved: type another to replace it" : "no key saved"; },
        wrap: el("div", { class: "opt" }, el("label", { class: "optname" }, title(o), o.set ? el("span", { class: "tag" }, "set by you") : null), input, drop, el("small", { class: "hint" }, rich(help(o)))) };
    } else if (o.long) {
      input = el("textarea", { rows: 3, maxlength: 1000, disabled: !editable }); input.value = o.value ?? ""; value = () => input.value.trim();
    } else {
      input = el("input", { type: "text", disabled: !editable, value: o.value ?? "" }); value = () => input.value === "" && o.nullable ? null : input.value;
    }
    const shown = JSON.stringify(o.default), action = actions[o.key];
    if (action) {
      const words = el("pre", { class: "log ai-words", hidden: true }, action.prompt);
      const show = el("button", { type: "button", "aria-expanded": "false", onclick: () => { words.hidden = !words.hidden; show.textContent = words.hidden ? "Show prompt" : "Hide prompt"; show.setAttribute("aria-expanded", String(!words.hidden)); } }, "Show prompt");
      return { action: true, key: o.key, value, changed: () => editable && value() !== o.value, wrap: el("div", { class: "opt" }, el("div", { class: "ai-action", title: o.key },
        el("label", { class: "tick" }, input, el("span", {}, " " + (plain[o.key] ? plain[o.key].name : action.what) + " ", el("small", { class: "hint" }, (plain[o.key] ? plain[o.key].help + " " : "") + `(${o.default ? "on" : "off"} by default)`))), show), words) };
    }
    const wrap = el("div", { class: "opt" }, el("label", { class: "optname" }, title(o), o.yours ? el("span", { class: "tag" }, "set by you") : null, o.restart ? el("span", { class: "tag warn" }, "restart") : null),
      o.kind === "bool" ? el("label", { class: "tick" }, input, " on") : input,
      el("small", { class: "hint" }, rich(help(o)), shown !== undefined && shown !== "null" && shown !== '""' && !plain[o.key] ? ` (default: ${shown.replace(/^"|"$/g, "")})` : ""));
    return { wrap, key: o.key, changed: () => editable && JSON.stringify(value()) !== JSON.stringify(o.value), value };
  };
  const controls = section.options.map(control), out = el("pre", { class: "log", hidden: true });
  const send = async preview => {
    const changes = Object.fromEntries(controls.filter(c => c.changed()).map(c => [c.key, c.value()]));
    out.hidden = false;
    if (!Object.keys(changes).length) { out.textContent = "Nothing changed."; return; }
    try {
      const r = await api("/api/settings", { method: "POST", body: { changes, preview } });
      if (!preview) for (const c of controls) if (c.saved && c.key in changes) c.saved();
      if (!preview && saved) saved();
      out.textContent = r.changes.join("\n") + (preview ? "\n\nNot saved yet." : "\n\nSaved." + (r.restart.length ? ` Restart the server for ${r.restart.join(", ")}.` : " It applies now.") + " The previous file is kept as a .bak.");
    } catch (e) { out.textContent = e.message; }
  };
  for (const c of controls) c.wrap.dataset.key = c.key;
  const wraps = keys => controls.filter(c => keys.includes(c.key)).map(c => c.wrap), grouped = AI_FIRST.concat(AI_GROUPS.flatMap(g => g.keys));
  const body = section.name !== "ai" ? controls.map(c => c.wrap) :
    [wraps(AI_FIRST), el("details", { class: "ai-more" }, el("summary", {}, "More settings (you can leave these as they are)"),
      [AI_GROUPS.map(g => wraps(g.keys).length ? [el("h3", {}, g.name), g.text ? el("p", { class: "hint" }, g.text) : null, wraps(g.keys)] : null), controls.filter(c => !grouped.includes(c.key)).map(c => c.wrap)].flat(Infinity))].flat(Infinity);
  const panel = el("details", { class: "panel optsec", open }, el("summary", {}, section.name === "ai" ? "Settings, for new files and for your library" : section.name),
    section.name === "ai" && location.hash.startsWith("#/settings") ? el("p", { class: "hint" }, "To see how it works, or to check files now: the ", el("a", { href: "#/ai" }, "AI page"), ".") : null,
    body, out,
    edit && section.options.some(o => o.editable) ? el("div", { class: "row" }, el("button", { onclick: () => send(true) }, section.name === "ai" ? "Preview the changes" : "Check the changes"), el("button", { class: "primary", onclick: () => send(false) }, section.name === "ai" ? "Save the settings" : "Save")) : null);
  panel.unsaved = () => controls.some(c => c.changed());
  return panel;
}

// ------------------------------------------------------------------ the AI page: when it runs, its settings (saved), and a check to start now (once)
const splitTerms = text => (text.match(/(?:[^\s"']|"[^"]*"|'[^']*')+/g) || []).map(t => t.replace(/"([^"]*)"|'([^']*)'/g, (m, a, b) => a ?? b));
const AI_NAMES = { claude: "Claude", openai: "OpenAI" };
const AI_KINDS = [["none", "ai.find_missing", "Files with no album"], ["red", "ai.change_doubtful", "Red files (doubtful match)"],
  ["orange", "ai.check_medium", "Orange files (medium match)"], ["cyan", "ai.doubt_strong", "Cyan files (matched automatically)"]];
const AI_WORDS = {
  "ai.provider": { name: "Which AI", help: "Nothing is checked until one is chosen.", choices: { none: "None (off)", ...AI_NAMES } },
  "ai.model": { name: "Model", help: "Leave it empty for the small, cheap one: `claude-haiku-5-5` or `gpt-6-luna`. Else the exact name of another model." },
  "ai.api_key": { name: "API key", help: "You get one from your account at the AI's company (OpenAI: platform.openai.com, Claude: platform.claude.com). It is kept in your configuration file, and never shown again here. The variable `BDNEX_AI_API_KEY`, when it is set, wins." },
  "ai.max_cost": { name: "Spending limit of one run, in dollars", help: "A run is one check you start, or one automatic import. It stops there, and the next one goes on." },
  "ai.hints": { name: "Your advice to the AI (optional)", help: "Added to its instructions, for example: an Intégrale is never a single volume." },
  "ai.after_import": { name: "After each automatic import, check the new files that need it", help: "Of the files that import brought, only the kinds ticked under “Files the AI is allowed to check” (by default no album, red and orange), each file once. It never goes on to the rest of your collection. It spends money by itself, up to the limit above each time." },
  "ai.find_missing": { name: AI_KINDS[0][2], help: "It looks for their album." },
  "ai.change_doubtful": { name: AI_KINDS[1][2], help: "It links them to a better album, or says the one they have is right." },
  "ai.check_medium": { name: AI_KINDS[2][2], help: "The same. The ones it cannot confirm turn red." },
  "ai.doubt_strong": { name: AI_KINDS[3][2], help: "It only turns red the ones that look wrong. Their album stays." },
  "ai.search_again": { name: "Search again with a simpler title", help: "" },
  "ai.search_series": { name: "Search by the series alone, then find the volume in it", help: "" },
  "ai.search_oneshot": { name: "Search among the one-shots alone", help: "" },
  "ai.open_pages": { name: "Open an album's page on Bédéthèque when its cover is missing", help: "bdnex opens it, not the AI." },
  "ai.read_ocr": { name: "Read the title on the first page, on this computer", help: "When the names find nothing. Nothing is sent." },
  "ai.read_picture": { name: "Send a small picture of the first page to the AI", help: "The last resort, to read the title. The only picture that is sent without you asking." },
  "ai.read_cover": { name: "Read a cover when I press the button", help: "For one file, in “Match with a different album…”. Nothing is sent before you press it." },
  "ai.find_cover": { name: "Find the book of a cover on the web when I press the button", help: "The same place, with OpenAI: it recognises the cover, searches the web, and fills in the details with the page each one comes from." },
  "ai.find_model": { name: "Model that finds a cover on the web", help: "Of OpenAI. Leave it empty for `gpt-6.1-terra`: the small model is not good enough at this." },
};
const AI_FIRST = ["ai.provider", "ai.api_key", "ai.max_cost"];  // all that is needed to begin; the rest is folded
const AI_GROUPS = [
  { name: "New files", keys: ["ai.after_import"] },
  { name: "Files the AI is allowed to check", text: "For both: new files and your library. Untick a kind and the AI never checks it. The boxes on the library card only choose among these, for one run.", keys: AI_KINDS.map(k => k[1]) },
  { name: "How it may search", text: "“Show prompt” shows what the AI is told, with the settings as they are saved.", keys: ["ai.search_again", "ai.search_series", "ai.search_oneshot", "ai.open_pages", "ai.read_ocr", "ai.read_picture", "ai.read_cover", "ai.find_cover"] },
  { name: "The model, and your advice", keys: ["ai.model", "ai.find_model", "ai.hints"] },
];

async function drawAi() {
  const mine = ++drawToken;
  const data = await api("/api/settings");
  if (mine !== drawToken) return;
  const section = data.sections.find(s => s.name === "ai"), about = data.ai, on = key => section.options.find(o => o.key === key).value;
  const ready = about.provider !== "none" && !!about.key_place, who = AI_NAMES[about.provider] || about.provider, limit = "$" + on("ai.max_cost");
  const watching = data.sections.some(s => s.options.some(o => o.key === "watch.enabled" && o.value));
  const state = about.provider === "none" ? "The AI is off. Set it up: choose one, type its API key, and save." :
    ready ? `The AI is ready: ${who}, up to ${limit} a run.` : `The AI is not ready: type your ${who} API key below, and save.`;
  const allowed = AI_KINDS.filter(([, key]) => on(key));
  const names = allowed.map(([kind]) => kind === "none" ? "no album" : kind).join(", ") || "none: every kind is off in the settings";
  // (the switch of the new files is on its own card here, and with the others on the Settings page)
  const settingsPanel = optionSection({ ...section, options: section.options.filter(o => o.key !== "ai.after_import") }, !ready || !!document.querySelector(".ai-settings[open]"),
    () => setTimeout(() => { if (location.hash.startsWith("#/ai")) { drawAi(); toast("✓ The settings are saved. They apply now."); } }, 900), about);
  settingsPanel.classList.add("ai-settings");
  const saved = () => {  // a run uses the settings that are saved, not the ones on the screen
    if (!settingsPanel.unsaved()) return true;
    settingsPanel.open = true;
    alert("You changed the settings and did not save them. Save them first, or reload the page to forget the changes.");
    return false;
  };

  // ---- the new files: a switch, saved at once
  const auto = !!on("ai.after_import"), flip = el("input", { type: "checkbox", role: "switch", disabled: !canManage() || (!ready && !auto) }); flip.checked = auto;
  flip.addEventListener("change", async () => {
    const wanted = flip.checked;
    flip.checked = auto;  // (until it is saved)
    if (!saved()) return;
    if (wanted && !(await askYes(`Check the new files after each automatic import? ${who} is asked by itself, up to ${limit} for each import.`, "Turn it on"))) return;
    try { await api("/api/settings", { method: "POST", body: { changes: { "ai.after_import": wanted }, preview: false } }); } catch (e) { alert(e.message); return; }
    if (location.hash.startsWith("#/ai")) await drawAi();
    toast(wanted ? "✓ New files are checked after each automatic import." : "✓ New files are not checked by themselves any more.");
  });
  const allow = text => el("a", { href: "#/ai", onclick: e => {  // (to the boxes of the settings, unfolded)
    e.preventDefault();
    settingsPanel.open = settingsPanel.querySelector(".ai-more").open = true;
    settingsPanel.querySelector('[data-key="ai.find_missing"]').scrollIntoView({ block: "center" });
  } }, text);
  const price = el("li", {}, `Never more than ${limit} for one import.`);
  const newFiles = el("div", { class: "panel ai-auto" }, el("h2", {}, "New files, automatically"),
    el("label", { class: "tick ai-choice" }, flip, el("b", {}, " Check new files after each automatic import")),
    ready ? null : el("p", { class: "hint warn" }, auto ? "It is on, but nothing is checked: set up the AI first." : "Set up the AI first."),
    el("ul", {}, el("li", {}, "Only the new files that need it: ", el("b", {}, names), " (", allow("change"), ")."), el("li", {}, "Each file once. Files imported before you turned it on are not included: use the library card."), price,
      el("li", {}, "The albums it finds are linked, in cyan.")),
    watching || !ready ? null : el("p", { class: "hint warn" }, "The automatic import is off, so only the files you bring with “Import now” are checked. ", el("a", { href: "#/settings" }, "Turn it on in the Settings"), " (watch)."));

  // ---- the files that are there: counted as you choose, then one button for each thing to do
  const whole = el("input", { type: "radio", name: "ai-scope" }), some = el("input", { type: "radio", name: "ai-scope" }); whole.checked = true;
  const search = el("input", { type: "text", placeholder: "for example series:nains, or a word of the file's name", "aria-label": "Search" });
  const again = el("input", { type: "checkbox" }), total = el("p", { class: "ai-total", "aria-live": "polite" });
  const kinds = AI_KINDS.map(([kind, key, name]) => {
    const box = el("input", { type: "checkbox", disabled: !on(key) }), number = el("small", { class: "hint" }, on(key) ? "" : ["not allowed: ", allow("change")]);
    box.checked = !!on(key);
    return { kind, box, number, row: el("label", { class: "tick ai-choice" }, box, el("span", {}, " " + name + " ", number)) };
  });
  const terms = () => whole.checked ? [] : splitTerms(search.value), where = () => whole.checked ? "your whole library" : `the files of “${search.value.trim()}”`;
  const files = n => `${n.toLocaleString("en")} file${n === 1 ? "" : "s"}`;
  const searchRow = el("div", { class: "row" }, search);
  let counts = null, asked = 0, timer = 0;
  const start = async (how, question, yes, danger) => {
    if (!saved() || !(await askYes(question, yes, danger))) return;
    startJob("review-ai", { query: terms(), kinds: kinds.filter(k => k.box.checked).map(k => k.kind), again: again.checked, preview: false, dry_run: how === "dry", apply: how === "apply" });
  };
  const sent = () => `Names of files and albums are sent to ${who}${on("ai.read_picture") ? ", and a small picture of the first page when nothing else finds the album" : ", no picture"}. It stops at ${limit}.`;
  const dry = el("button", { class: "primary", onclick: () => start("dry", `Try it on ${where()}? ${sent()} No match is changed.`, "Try it") }, "Try it first");
  const real = el("button", { onclick: () => start("real", `Check ${where()}? ${sent()} The albums found are linked in cyan.`, "Check and link", true) }, "Check and link");
  const use = el("button", { onclick: () => start("apply", `Link the albums the try found, on ${where()}? The albums found are linked in cyan. Nothing is paid.`, "Link them") }, "Link the answers");
  const useRow = el("div", { class: "ai-do" }, use, el("span", {}, "Free: links only the albums it found when you tried."));
  const sum = () => {
    const chosen = kinds.filter(k => k.box.checked && counts && counts[k.kind]).map(k => counts[k.kind]), add = key => chosen.reduce((n, c) => n + (c[key] || 0), 0);
    const all = add("files"), answered = add("answered"), cost = add("cost");
    if (counts) {
      for (const k of kinds) if (counts[k.kind]) k.number.textContent = files(counts[k.kind].files);
      total.textContent = !all ? "No file to check here." : `${files(all)} to check` + (ready ? `, about $${cost < 0.01 && cost > 0 ? "0.01" : cost.toFixed(2)}` : "") + "." +
        (ready && cost > on("ai.max_cost") ? ` One run stops at ${limit} (about ${files(Math.floor((all - answered) * on("ai.max_cost") / cost))}): press again to go on with the rest.` : "") +
        (answered ? ` ${files(answered)} answered when you tried: not paid for again.` : "");
    }
    dry.disabled = real.disabled = !ready || !canChange() || !counts || !all;
    useRow.hidden = !answered; use.disabled = !canChange();
  };
  const recount = async () => {
    searchRow.hidden = whole.checked;
    const turn = ++asked;
    counts = null; total.textContent = "Counting…"; sum();
    if (some.checked && !search.value.trim()) { total.textContent = "Type a search."; return; }
    try {
      const got = await api("/api/ai/count?" + new URLSearchParams([...terms().map(t => ["q", t]), ["again", again.checked]]));
      if (turn !== asked) return;
      counts = got.kinds; sum();
      if (got.hundred != null) price.textContent = `About $${got.hundred.toFixed(2)} for 100 files. Never more than ${limit} for one import.`;
    } catch (e) { if (turn === asked) total.textContent = e.message; }
  };
  for (const box of [whole, some, again]) box.addEventListener("change", recount);
  search.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(recount, 400); });
  for (const k of kinds) k.box.addEventListener("change", sum);
  const libraryFiles = el("div", { class: "panel ai-run" }, el("h2", {}, "Files already in your library, now"),
    el("p", {}, "The AI goes through them once, then stops. It never does this by itself."),
    el("h3", {}, "Where?"),
    el("label", { class: "tick ai-choice" }, whole, " The whole library"),
    el("label", { class: "tick ai-choice" }, some, " Only a search"), searchRow,
    el("p", { class: "hint" }, "Or tick files in the ", el("a", { href: "#/library" }, "Library"), ", then Actions › Let the AI review the matches."),
    el("h3", {}, "Which ones, this time?"), kinds.map(k => k.row),
    el("label", { class: "tick ai-choice" }, again, " Also the files it already checked"),
    total,
    el("div", { class: "ai-do" }, dry, el("span", {}, "Paid. A dry run: shows the albums it would link, and changes nothing. “Check and link” then does not pay for them again.")),
    useRow,
    el("div", { class: "ai-do" }, real, el("span", {}, "Paid. Links the albums it finds, in cyan, for you to confirm.")),
    el("p", { class: "hint" }, "You follow it, and see the results, on the ", el("a", { href: "#/tasks" }, "Tasks"), " page."),
    ready ? null : el("p", { class: "hint warn" }, "Set up the AI first."),
    canChange() ? null : el("p", { class: "hint warn" }, rich("Read-only server: only counting. Set `api.allow_changes: true` for the rest.")));

  recount();
  render(...header("AI", "It looks for the album of the files bdnex could not match, or is not sure of. You check what it found."),
    el("div", { class: "panel ai-about" }, el("p", { class: ready ? "" : "hint warn" }, el("b", {}, state)),
      el("ul", {}, el("li", {}, el("b", {}, "Cyan"), ": it found the album. Please confirm it."), el("li", {}, el("b", {}, "Red"), ": it is not sure. Choose the album yourself, or answer its ", el("a", { href: "#/library?facet=" + encodeURIComponent("Other:AI suggestion") }, "suggestion"), " when it has one."),
        el("li", {}, "It never touches the files you confirmed (green), and never changes the comic files themselves."))),
    ready ? null : settingsPanel,
    el("div", { class: "ai-when" }, newFiles, libraryFiles),
    ready ? settingsPanel : null,
    el("details", { class: "panel ai-about" }, el("summary", {}, "How it finds an album"),
      el("p", {}, "It only uses Bédéthèque: it chooses among the albums of the list bdnex downloaded, and has no access to the web. It reads names; bdnex compares the covers, on this computer."),
      el("ol", {}, el("li", {}, "The AI reads the name of the file and of the 10 likeliest albums, and says how likely each is."),
        el("li", {}, "bdnex compares the covers of the likeliest ones, and of their other editions, with the first page of the file. When one agrees, clearly better than the others, the file is linked."),
        el("li", {}, "Else the AI searches again: a simpler title, the series alone, or the one-shots alone."),
        el("li", {}, "When the names find nothing, the title is read on the first page. When no cover agrees in the end, the file is red."))),
    el("details", { class: "panel ai-about" }, el("summary", {}, "Help it improve"),
      el("p", {}, "bdnex notes what the AI decided on each file. Your review says if it was right: you confirm the file, or give it another album. There is nothing else to fill in."),
      el("p", {}, "The export puts both in one file, the mistakes first. It holds the names of files and albums; no path, no picture, no key."),
      el("div", { class: "row" }, el("button", { onclick: () => el("a", { href: "/api/ai/export", download: "bdnex-ai-export.json" }).click() }, "Export for improvement"))));
}

// ------------------------------------------------------------------ dialogs and jobs
// ------------------------------------------------------------------ the metadata editor
// the forms colour the fields that your path templates use: changing one changes where `bdnex move` puts the file
const PATH_HINT = "Used by your path templates: changing it changes where bdnex move puts the files";
const pathNote = n => n ? el("p", { class: "hint pathnote" }, el("span", { class: "pathmark" }, "⇆"), " Coloured fields are used by your path templates (", el("a", { href: "#/paths" }, "Paths"), "): changing them changes where the files go.") : null;
const ROLES = ["Writer", "Penciller", "Inker", "Colorist", "Letterer", "CoverArtist", "Editor", "Translator"];
const splitList = text => text.split(";").map(s => s.trim()).filter(Boolean);

// A box of names that suggests the people already in the library as you type (the words in any order: `paolo serp`), as a fuzzy finder does.
// Names are separated by `;` (a name has a comma: `Serpieri, Paolo Eleuteri`), so the word being typed is what follows the last `;`. Choosing one puts
// it there and a `; ` after it, ready for the next. A name that is not in the list is simply typed: it is a new person, and the last line says so.
// Returns the box to put in the form (the input is inside it).
// The Category box: a list of the categories already in the library (with their number of albums) opens when the box is focused; typing narrows it,
// the last line adds what was typed as a new category. A category that differs from an existing one only by its capitals ("manga" for "Manga") gets a
// warning with the existing spelling to click: a free text box made the inconsistent categories this is meant to prevent. The box stays the
// value (Clear and Restore of the forms work on it as before).
function categoryPicker(input) {
  const list = el("ul", { class: "combo-list", role: "listbox", hidden: true });
  const warn = el("small", { class: "hint warn", hidden: true });
  const box = el("div", { class: "combo" }, input, list, warn);
  let known = [], shown = [], at = -1;
  input.setAttribute("autocomplete", "off");
  api("/api/categories").then(got => { known = got.categories || []; check(); }).catch(() => {});
  const same = typed => known.find(c => c.value.toLowerCase() === typed.toLowerCase());
  const close = () => { list.hidden = true; at = -1; };
  const take = value => { input.value = value; close(); input.dispatchEvent(new Event("input", { bubbles: true })); input.focus(); };
  const check = () => {
    const typed = input.value.trim(), twin = typed ? same(typed) : null;
    warn.replaceChildren();
    warn.hidden = !(twin && twin.value !== typed);
    if (!warn.hidden) warn.append(`“${twin.value}” already exists (${twin.albums} album(s)): `, el("button", { type: "button", class: "linkish", onclick: () => take(twin.value) }, `use “${twin.value}”`));
  };
  const draw = () => {
    const typed = input.value.trim(), low = typed.toLowerCase();
    shown = known.filter(c => !typed || c.value.toLowerCase().includes(low)).map(c => ({ name: c.value, hint: `${c.albums} album(s)` }));
    if (typed && !same(typed)) shown.push({ name: typed, hint: "new category", fresh: true });
    list.replaceChildren(...shown.map(c => el("li", { role: "option", class: c.fresh ? "fresh" : "", onmousedown: e => { e.preventDefault(); take(c.name); } },
      el("span", {}, c.fresh ? `Add “${c.name}”` : c.name), el("small", { class: "hint" }, c.hint))));
    list.hidden = !shown.length; at = -1;
  };
  const mark = () => [...list.children].forEach((li, i) => li.classList.toggle("on", i === at));
  input.addEventListener("input", () => { draw(); check(); });
  input.addEventListener("focus", () => { draw(); check(); });
  input.addEventListener("click", draw);
  input.addEventListener("blur", () => setTimeout(close, 120));
  input.addEventListener("keydown", e => {
    if (list.hidden) { if (e.key === "ArrowDown") draw(); return; }
    if (e.key === "ArrowDown") { e.preventDefault(); at = (at + 1) % shown.length; mark(); }
    else if (e.key === "ArrowUp") { e.preventDefault(); at = (at - 1 + shown.length) % shown.length; mark(); }
    else if (e.key === "Enter" && at >= 0) { e.preventDefault(); take(shown[at].name); }
    else if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); close(); }
  });
  return box;
}

function personPicker(input) {
  const list = el("ul", { class: "combo-list", role: "listbox", hidden: true });
  const box = el("div", { class: "combo" }, input, list);
  let shown = [], at = -1, token = 0, timer = null;
  input.setAttribute("autocomplete", "off");
  const word = () => input.value.slice(input.value.lastIndexOf(";") + 1).trim();
  const close = () => { list.hidden = true; at = -1; token += 1; };
  const take = name => {
    const keep = input.value.slice(0, input.value.lastIndexOf(";") + 1).trim();
    input.value = (keep ? keep + " " : "") + name + "; ";
    close(); input.dispatchEvent(new Event("input", { bubbles: true })); input.focus();
  };
  const mark = () => [...list.children].forEach((li, i) => li.classList.toggle("on", i === at));
  const draw = (items, typed) => {
    shown = items.map(p => ({ name: p.name, hint: `${p.albums} album(s)` }));
    if (typed && !items.some(p => p.name.toLowerCase() === typed.toLowerCase())) shown.push({ name: typed, hint: "new person", fresh: true });
    list.replaceChildren(...shown.map((p, i) => el("li", { role: "option", class: p.fresh ? "fresh" : "", onmousedown: e => { e.preventDefault(); take(p.name); } },
      el("span", {}, p.fresh ? `Add “${p.name}”` : p.name), el("small", { class: "hint" }, p.hint))));
    list.hidden = !shown.length; at = -1;
  };
  const ask = () => {
    clearTimeout(timer);
    timer = setTimeout(async () => {
      const mine = ++token, typed = word();
      if (!typed) { close(); return; }  // (nothing typed for this name yet: the most credited people would only be noise)
      try { const got = await api("/api/people", { params: { q: typed, limit: 8 } }); if (mine === token && document.activeElement === input) draw(got.items, typed); } catch (e) { close(); }
    }, 120);
  };
  input.addEventListener("input", ask);
  input.addEventListener("focus", ask);
  input.addEventListener("blur", () => setTimeout(close, 120));
  input.addEventListener("keydown", e => {
    if (list.hidden) { if (e.key === "ArrowDown") ask(); return; }
    if (e.key === "ArrowDown") { e.preventDefault(); at = (at + 1) % shown.length; mark(); }
    else if (e.key === "ArrowUp") { e.preventDefault(); at = (at - 1 + shown.length) % shown.length; mark(); }
    else if (e.key === "Enter" && at >= 0) { e.preventDefault(); take(shown[at].name); }
    else if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); close(); }
  });
  return box;
}

function editForm(a, dialog, note, fileId) {
  // opened from a file that shares its album with others: a new number would change them all, so this file can take an album of its own
  const shared = fileId != null && (a.files || []).length > 1;
  const only = el("input", { type: "checkbox", checked: shared });

  const whole = (text) => text.trim() === "" ? null : /^-?\d+$/.test(text.trim()) ? Number(text.trim()) : text.trim();  // a bad number is sent as text: the server says why
  const inPaths = new Set(a.path_fields || []);  // the fields your path templates use: drawn in colour (what changes where files go)
  const shown = key => a.in_use && key in a.in_use ? a.in_use[key] : a[key];  // collection and cycle: the value in use (yours, else the site's)
  const site = a.site || {};            // what the site says (offline): the Restore button of a field puts it back
  const cleared = new Set(), restored = new Set();
  const field = (key, name, opts = {}) => {
    const input = el(opts.area ? "textarea" : "input", { type: opts.area ? null : "text", rows: opts.area ? 5 : null, inputmode: opts.number ? "numeric" : null,
      value: opts.area ? null : (shown(key) ?? ""), "aria-label": name });
    if (opts.area) input.value = shown(key) ?? "";
    const original = input.value, placeholder = input.placeholder;
    const undoMarks = () => { cleared.delete(key); restored.delete(key); input.classList.remove("emptied", "restoring"); input.placeholder = placeholder; };
    input.addEventListener("input", undoMarks);  // typing is the other choice
    // Clear empties the field on this album (it is saved as none); Restore puts back what the site says and forgets your edit of it. A second press keeps what it had.
    const clear = el("button", { type: "button", class: "tool", title: "Empty this field (it is saved as none)", onclick: () => {
      if (cleared.has(key)) { undoMarks(); input.value = original; clear.textContent = "Clear"; return; }
      undoMarks(); cleared.add(key); input.value = ""; input.classList.add("emptied"); input.placeholder = "(will be cleared)"; clear.textContent = "Keep"; restore && (restore.textContent = "Restore");
    } }, "Clear");
    const restore = key in site ? el("button", { type: "button", class: "tool", title: `Put back what the site says${site[key] ? ": " + String(site[key]).slice(0, 80) : " (nothing)"}`, onclick: () => {
      if (restored.has(key)) { undoMarks(); input.value = original; restore.textContent = "Restore"; return; }
      undoMarks(); restored.add(key); input.value = site[key] ?? ""; input.classList.add("restoring"); restore.textContent = "Keep"; clear.textContent = "Clear";
    } }, "Restore") : null;
    const tools = key === "series" ? null : el("span", { class: "tools" }, clear, restore);  // (the series name is not emptied: Kind is how a one-shot is made)
    return { key, input, wrap: el("label", { class: "f " + (opts.wide ? "wide" : "") + (inPaths.has(key) ? " in-paths" : ""), title: inPaths.has(key) ? PATH_HINT : null }, el("span", {}, name), opts.category ? categoryPicker(input) : input, tools, opts.hint ? el("small", { class: "hint" }, opts.hint) : null), number: opts.number };
  };
  const fields = [
    field("series", "Series", { hint: a.kind === "series" ? "Renames the series for all its albums." : "The series this album joins, when its kind is Series." }),
    field("title", "Title", { wide: true }), field("volume", "Volume", { number: true }), field("alternate_number", "Alternate number"),
    field("publisher", "Publisher"), field("year", "Year", { number: true }), field("month", "Month", { number: true }), field("day", "Day", { number: true }),
    field("pages", "Pages", { number: true }), field("language", "Language"), field("format", "Format"), field("isbn", "ISBN"),
    field("category", "Category", { category: true, hint: "Yours: Manga, Comics, BD… the Paths page can put each category in its own folder." }),
    field("collection", "Collection"), field("cycle", "Cycle"),
    field("subseries", "Subseries", { hint: "A subfolder inside the series, for an extra the site does not list." }),
    field("summary", "Summary", { area: true, wide: true })];
  const genres = el("input", { type: "text", value: (a.genres || []).join("; "), "aria-label": "Genres" });
  const roleRows = el("div", { class: "roles" });
  const addRole = (role = "", names = []) => {
    const r = el("input", { type: "text", value: role, list: "roles", placeholder: "role", "aria-label": "role" });
    const n = el("input", { type: "text", value: names.join("; "), placeholder: "names, separated by ; (Name, First is one name)", "aria-label": "names" });
    const key = { Writer: "writer", Penciller: "artist", Colorist: "colorist" }[role];  // the credits a template can use ($authors, $writer…)
    roleRows.append(el("div", { class: "row role" + (key && inPaths.has(key) ? " in-paths" : ""), title: key && inPaths.has(key) ? PATH_HINT : null }, r, personPicker(n)));
  };
  for (const [role, names] of Object.entries(a.credits || {})) addRole(role, names);
  const roleList = el("datalist", { id: "roles" }, ROLES.map(r => el("option", { value: r })));
  const out = el("pre", { class: "log", hidden: true });
  const seriesBox = (fields.find(f => f.key === "series") || {}).input;
  // the kind is a choice, above the series name, which goes grey for a one-shot (an album with no series): nothing to guess from an empty box
  const kindBox = el("select", { "aria-label": "Kind" }, el("option", { value: "series" }, "Series (the album belongs to a series)"), el("option", { value: "oneshot" }, "One-shot (no series)"));
  kindBox.value = a.kind === "series" ? "series" : "oneshot";
  const syncKind = () => {
    const one = kindBox.value === "oneshot";
    seriesBox.disabled = one;
    seriesBox.placeholder = one ? "(a one-shot has no series)" : "";
    if (!one && !seriesBox.value.trim() && a.kind !== "series") seriesBox.focus();
  };
  kindBox.addEventListener("change", syncKind);
  const asked = () => kindBox.value !== (a.kind === "series" ? "series" : "oneshot") ? kindBox.value : null;  // only a change of kind is sent
  const collect = () => {
    const doc = {};
    for (const f of fields) {
      if (restored.has(f.key)) continue;  // sent as a restore, not as an edit
      doc[f.key] = f.number ? whole(f.input.value) : (f.input.value.trim() === "" ? null : f.input.value.trim());
    }
    if (kindBox.value === "oneshot" || a.kind !== "series" && !asked()) delete doc.series;  // a one-shot has no series to edit
    doc.genres = splitList(genres.value);
    const credits = {};
    for (const row of roleRows.children) {
      const [r, n] = row.querySelectorAll("input"); const role = r.value.trim();
      if (role) credits[role] = splitList(n.value);
    }
    for (const role of Object.keys(a.credits || {})) if (!(role in credits)) credits[role] = [];  // an emptied row removes the role
    doc.credits = credits;
    return doc;
  };
  const send = async preview => {
    out.hidden = false; out.textContent = preview ? "Checking…" : "Saving…";
    try {
      if (kindBox.value === "series" && !seriesBox.value.trim()) { out.textContent = "Type the name of the series, or choose One-shot."; return; }
      if (!await settleJoined([...roleRows.querySelectorAll("input")].filter((_, i) => i % 2 === 1))) { out.textContent = ""; return; }  // (the names boxes, not the roles)
      const r = await api(`/api/albums/${a.id}/edit`, { method: "POST", body: { preview, fields: collect(), kind: asked(), restore: [...restored], only_file: shared && only.checked ? fileId : null } });
      if (!r.changed) { out.textContent = "Nothing differs from what is stored."; return; }
      if (preview) { out.textContent = r.changes.join("\n") + "\n\nNot saved yet."; return; }
      if (shared && only.checked) { dialog.close(); return; }  // this file now has another album: the page draws itself again
      dialog.close();  // saved: the popup goes, as every other Save does; the page behind reads its albums again
      toast("Saved. The files keep their old tags until you write them (Tasks page).");
      route();
    } catch (e) { out.textContent = e.message; }
  };
  return el("form", { class: "edit", onsubmit: e => { e.preventDefault(); send(false); } },
    note ? el("p", { class: "hint ok" }, note) : null,
    pathNote(inPaths.size),
    shared ? el("label", { class: "tick" }, only, ` Only this file: ${a.files.length} files share this album, so a new volume would change them all. Ticked, this file gets an album of its own (a copy: same series, credits and page) and only it changes.`) : null,
    el("div", { class: "fields" }, el("label", { class: "f wide in-paths", title: PATH_HINT }, el("span", {}, "Kind"), kindBox), fields.map(f => f.wrap),
      el("label", { class: "f wide" + (inPaths.has("genres") ? " in-paths" : ""), title: inPaths.has("genres") ? PATH_HINT : null }, el("span", {}, "Genres (separated by ;)"), genres)),
    el("h3", {}, "Credits"), roleRows, roleList, el("button", { type: "button", onclick: () => addRole() }, "Add a role"),
    out, el("div", { class: "row d-actions" }, el("button", { type: "button", onclick: () => send(true) }, "Preview the changes"),
      el("button", { class: "primary", type: "submit" }, "Save"), el("button", { type: "button", onclick: () => albumDialog(a.id) }, "Cancel")));
}

// Waits for a task to end, the one place that does (a change the server queued behind a running task, a task the page started and follows): it looks at the task
// every `every` ms (a number, or a function of how many looks were made) up to `looks` times, and `onLook(job)` sees each look while it goes. `stop()` true
// (the page or dialog was left) gives up. `fail` says what a look the server does not answer does: "stop" (the wait ends), "retry" or "throw".
// Gives the ended task (any status but queued and running), or null when it gave up, could not ask, or the task was not over in time.
async function waitForJob(id, { every = 2000, looks = 3600, onLook = null, stop = null, fail = "stop" } = {}) {
  for (let n = 0; n < looks; n++) {
    if (stop && stop()) return null;
    let job = null;
    try { job = await api(`/api/jobs/${id}`, { params: { after: "0" } }); } catch (e) {
      if (fail === "throw") throw e;
      if (fail === "stop") return null;
    }
    if (job && job.status !== "queued" && job.status !== "running") return job;
    if (job && onLook) onLook(job);
    await new Promise(r => setTimeout(r, typeof every === "function" ? every(n) : every));
  }
  return null;
}
// What was asked of the people page is done at once, or (a task is running) behind the task: then the page waits for it to end.
async function afterChange(done, what, redraw) {
  if (!done.queued) { toast(what + " The files keep their old tags until you write them (Tasks page).", false); refreshBadge(); redraw(); return; }
  toast("A task is running: the change waits for it.");
  const job = await waitForJob(done.queued, { every: 1000, looks: 600, fail: "throw" });
  if (!job) return;
  if (job.status !== "done") { alert((job.lines || []).slice(-3).join("\n") || "The change could not be made."); return; }
  toast(what + " The files keep their old tags until you write them (Tasks page).", false); refreshBadge(); redraw();
}

function renameDialog(person, redraw) {
  const dialog = $("#dialog"), box = el("input", { type: "text", value: person.name, "aria-label": "name", style: "width:100%" }), problem = el("p", { class: "err", role: "alert" });
  const save = async () => {
    const name = box.value.trim();
    if (!name || name === person.name) { dialog.close(); return; }
    problem.textContent = "";
    try {
      const done = await api("/api/people/rename", { method: "POST", body: { id: person.id, name } });
      dialog.close();
      await afterChange(done, done.merged ? `“${person.name}” and “${name}” are one person now.` : `Renamed to “${name}”.`, redraw);
    } catch (e) { problem.textContent = e.message; }
  };
  box.addEventListener("keydown", e => { if (e.key === "Enter") { e.preventDefault(); save(); } });
  dialog.replaceChildren(el("button", { class: "d-close", "aria-label": "close", onclick: () => dialog.close() }, "×"),
    el("div", { style: "padding:18px" }, el("h2", { style: "margin-top:0" }, "Change a name"),
      el("p", { class: "hint" }, `${person.albums} album(s). The old name is remembered, so a later import of “${person.name}” credits the new one. If the new name is already someone else’s, the two become one person.`),
      box, problem, el("div", { class: "row d-actions", style: "justify-content:flex-end" }, el("button", { type: "button", onclick: () => dialog.close() }, "Cancel"), el("button", { type: "button", class: "primary", onclick: save }, "Save"))));
  dialog.showModal(); box.focus(); box.select();
}

function splitDialog(person, redraw) {
  const dialog = $("#dialog"), problem = el("p", { class: "err", role: "alert" });
  const box = el("input", { type: "text", "aria-label": "the people", style: "width:100%", placeholder: "Name, First; Name, First" });
  const save = async () => {
    const names = splitList(box.value);
    if (names.length < 2) { problem.textContent = "Type two names or more, separated by ;"; return; }
    problem.textContent = "";
    try {
      const done = await api("/api/people/split", { method: "POST", body: { id: person.id, names } });
      dialog.close();
      await afterChange(done, `“${person.name}” is ${names.join(" and ")} now.`, redraw);
    } catch (e) { problem.textContent = e.message; }
  };
  box.addEventListener("keydown", e => { if (e.key === "Enter" && !e.defaultPrevented) { e.preventDefault(); save(); } });
  dialog.replaceChildren(el("button", { class: "d-close", "aria-label": "close", onclick: () => dialog.close() }, "×"),
    el("div", { style: "padding:18px 18px 190px" }, el("h2", { style: "margin-top:0" }, `Split “${person.name}” into several people`),  // (room below for the list of suggestions)
      el("p", { class: "hint" }, `${person.albums} album(s). Type who they really are, separated by ; (a name is Last, First): each gets every credit of “${person.name}”, a name that is already a person is that person, and “${person.name}” is remembered, so a later import or edit that has it credits all of them.`),
      personPicker(box), problem, el("div", { class: "row d-actions", style: "justify-content:flex-end" }, el("button", { type: "button", onclick: () => dialog.close() }, "Cancel"), el("button", { type: "button", class: "primary", onclick: save }, "Split"))));
  dialog.showModal(); box.focus();
}

function mergeDialog(people, redraw) {
  const dialog = $("#dialog"), ordered = [...people].sort((a, b) => b.albums - a.albums || a.name.localeCompare(b.name));
  let keep = ordered[0];
  const name = el("input", { type: "text", value: keep.name, "aria-label": "name to keep", style: "width:100%" }), problem = el("p", { class: "err", role: "alert" });
  const radios = ordered.map((p, i) => {
    const radio = el("input", { type: "radio", name: "keep", checked: i === 0, onchange: () => { keep = p; name.value = p.name; } });
    return el("label", { class: "row", style: "gap:8px;margin:4px 0" }, radio, el("span", {}, el("strong", {}, p.name), el("span", { class: "hint", style: "margin:0 0 0 8px" }, `${p.albums} album(s)`)));
  });
  const save = async () => {
    const final = name.value.trim();
    problem.textContent = "";
    try {
      const done = await api("/api/people/merge", { method: "POST", body: { keep_id: keep.id, ids: ordered.filter(p => p.id !== keep.id).map(p => p.id) } });
      if (!done.queued && final && final !== keep.name) await api("/api/people/rename", { method: "POST", body: { id: keep.id, name: final } });
      dialog.close();
      await afterChange(done, `${ordered.length} spellings are “${done.queued ? keep.name : final || keep.name}” now.`, redraw);
    } catch (e) { problem.textContent = e.message; }
  };
  dialog.replaceChildren(el("button", { class: "d-close", "aria-label": "close", onclick: () => dialog.close() }, "×"),
    el("div", { style: "padding:18px" }, el("h2", { style: "margin-top:0" }, `Make ${ordered.length} names one person`),
      el("p", { class: "hint" }, "Their credits, in every album and role, become the chosen one’s. The other names are remembered as spellings of him, so a later import does not bring them back. Undo takes it back."),
      el("p", {}, "Keep:"), ...radios, el("p", { style: "margin-bottom:4px" }, "Written as:"), name, problem,
      el("div", { class: "row d-actions", style: "justify-content:flex-end" }, el("button", { type: "button", onclick: () => dialog.close() }, "Cancel"), el("button", { type: "button", class: "primary", onclick: save }, "Merge"))));
  dialog.showModal();
}

async function albumDialog(id, note) {
  const a = await api("/api/albums/" + id);
  const joined = nodes => nodes.flatMap((n, i) => i ? [", ", n] : [n]);
  const asked = new Set();  // (a name credited in several roles gets its author button once)
  const credits = Object.entries(a.credits || {}).map(([role, names]) => [role, joined(names.map(name => {
    const field = role.toLowerCase();
    const person = (a.people || {})[name], first = person && !asked.has(name);
    asked.add(name);
    return el("span", {}, filterLink("author", name, name, `All the albums ${name} worked on, in any role`),
      ...(first ? [el("button", { type: "button", class: "author-open", title: `${name}: what you have of their work and what you lack`, "aria-label": "author page of " + name,
        onclick: () => authorDialog(person.id, { back: () => albumDialog(id) }) }, "☰")] : []),
      ROLE_FIELDS.has(field) ? el("small", { class: "hint" }, " (", filterLink(field, name, "as " + role.toLowerCase(), `Only the albums where ${name} is ${role.toLowerCase()}`), ")") : null);
  }))]);
  const rows = [["Series", a.series ? [filterLink("series", a.series), " · ", seriesPageLink(a.series)] : null], ["Year", a.year], ["Language", a.language], ["Rating", ratingText(a.rating, a.extra && a.extra.rating_votes, a.weighted) || null],
    ["Publisher", a.publisher ? filterLink("publisher", a.publisher) : null], ["ISBN", a.isbn],
    ["Genres", (a.genres || []).length ? joined(a.genres.map(g => filterLink("genre", g))) : null], ...credits];
  const dialog = $("#dialog");
  const wished = !!(a.marks && a.marks.wanted !== undefined), partial = !!(a.extra && a.extra.partial);
  const writeTags = () => { dialog.close(); startJob("write", { query: ["id:" + id], preview: false, interactive: true }); };
  // the main file's cover beside the album's, and its heart, as on the file's card in the Library; an album with no file has only its own cover
  const again = () => albumDialog(id).catch(e => { dialog.close(); alert(e.message); });
  const main = a.files.find(f => f.row && !f.spare) || a.files.find(f => f.row), row = main && main.row, several = a.files.length > 1;
  const cardOf = item => "#/library?folder=" + encodeURIComponent(item.folder) + "&file=" + item.file_id;
  dialog.replaceChildren(el("button", { class: "d-close", "aria-label": "close", onclick: () => dialog.close() }, "×"),
    el("div", { class: "d-body" + (row ? " two" : "") }, el("div", { class: row ? "pair" : "pair one" }, row ? filePicture(row, again) : null, el("figure", {}, albumPicture(id, a.url, row && row.editions, 400))),
      el("div", {}, el("h2", { style: "margin-top:0" }, label(a), copyButton(label(a)), row && !several ? fileMarks(row) : null), a.url ? el("a", { href: safeUrl(a.url), target: "_blank", rel: "noopener" }, "Open the album page") : null,
        canChange() ? el("div", { class: "row", style: "margin:8px 0" }, el("button", { onclick: () => dialog.replaceChildren(el("button", { class: "d-close", "aria-label": "close", onclick: () => dialog.close() }, "×"), el("div", { style: "padding:18px" }, el("h2", { style: "margin-top:0" }, label(a)), editForm(a, dialog))) }, "Edit"),
          a.files.length ? el("button", { onclick: writeTags, title: "Write this album's values into its files" }, "Write the tags into its files") : null) : null,
        note ? el("p", { class: "hint ok" }, note) : null,
        // an album you only want: say so, and say when its details (authors, genres, summary) are still to be read
        wished ? el("div", { class: "panel setup" }, el("div", {}, el("b", {}, `On your wishlist since ${a.marks.wanted || "?"}`),
          el("p", { class: "hint" }, partial ? "Its details are not read yet: the Wishlist page’s “Fetch missing details” does it." : "You have no file for it yet. A file linked to it takes it off the list by itself.")),
          canChange() ? el("button", { type: "button", busy: "Removing…", onclick: async () => { await api(`/api/wishlist/${id}`, { method: "DELETE" }); dialog.close(); await addressBack(); route(); } }, "Take it off the wishlist") : null) : null,
        el("dl", {}, rows.filter(r => r[1]).flatMap(([k, v]) => [el("dt", {}, k), el("dd", {}, Array.isArray(v) || v instanceof Node ? v : String(v))])),
        a.summary ? el("p", {}, a.summary) : null, el("h3", {}, `Files (${a.files.length})`),
        a.files.map(f => el("div", { class: "d-file" }, el("div", { class: "hint" }, formatBadge(f.format), ` ${size(f.size)} — ${f.path}`, f.id != null ? downloadButton(f.id, f.path.split("/").pop()) : null, f.row && several ? fileMarks(f.row) : null),
          f.row ? linkLine(f.row) : null, editionLine(f, a),
          f.row ? el("div", { class: "row" }, el("button", { type: "button", title: "Read the file's pages here (it only reads)", onclick: () => readerDialog(f.row, again) }, "Read"),
            el("a", { class: "btn", href: cardOf(f.row), title: "The file in the Library: confirm the match, choose a different album, move it to the trash" }, "Open the file's card")) : null,
          f.id != null ? komgaButton(f.id) : null)))));
  if (!dialog.open) dialog.showModal();
  albumAddress(id, dialog);
}

// The album's popup has an address of its own, `#/albums/<id>`: it can be bookmarked or sent, the Back button closes the popup (and Forward opens it again),
// and a pasted address opens it over the albums list. Opening it adds ONE history entry (another album opened from inside it replaces that entry);
// closing it by its own button takes that entry away again. `pushState` does not fire `hashchange`: the list behind the popup is not drawn again.
let albumOpen = null;      // the id of the album whose address is in the bar because the popup is open
let albumPushed = false;   // the popup added a history entry (so closing it must take it away)
let skipRoute = false;     // the next `hashchange` is our own `history.back()`: the page is already as it should be
// After the popup closed, its `history.back()` lands a moment later: redraw the page behind it only once the address is that page's again
// (route() at once would read `#/albums/<id>` and open the Library instead).
function addressBack() {  // (the browser says when the address changed: `hashchange`; one second at most, then the page goes on all the same)
  if (!location.hash.startsWith("#/albums/")) return Promise.resolve();
  return new Promise(done => {
    const end = () => { clearTimeout(limit); window.removeEventListener("hashchange", changed); done(); };
    const changed = () => { if (!location.hash.startsWith("#/albums/")) end(); };
    const limit = setTimeout(end, 1000);
    window.addEventListener("hashchange", changed);
  });
}
function albumAddress(id, dialog) {
  const mine = `#/albums/${id}`;
  if (location.hash !== mine) {
    if (albumPushed) history.replaceState(null, "", mine); else { history.pushState(null, "", mine); albumPushed = true; }
  }
  const first = albumOpen === null;
  albumOpen = String(id);
  if (!first) return;  // (the close listener is added once per opening)
  dialog.addEventListener("close", () => {
    const opened = albumOpen;
    albumOpen = null;
    if (opened !== null && location.hash === `#/albums/${opened}` && albumPushed) {
      albumPushed = false;
      skipRoute = true;
      history.back();
      setTimeout(() => { skipRoute = false; }, 500);  // (no hashchange came: do not swallow a later one)
    } else {
      albumPushed = false;
      if (opened !== null && location.hash === `#/albums/${opened}`) history.replaceState(null, "", "#/library");  // opened from a pasted address: nothing to go back to
    }
  }, { once: true });
}

// The heart of a file (the mark `favorite`): transparent until you press it. `redraw` draws the list again once the server has answered.
// Ctrl / Cmd / Shift held on a click: the click is a selection (the tile or row under the pointer takes it), whatever small button it landed on
const modified = e => e.ctrlKey || e.metaKey || e.shiftKey;
function heart(item, redraw) {
  const on = !!item.favorite;
  return el("button", { type: "button", class: "heart" + (on ? " on" : ""), "aria-pressed": String(on), disabled: !canChange(),
    title: !canChange() ? "Read-only server: `api.allow_changes` lets you mark favorites" : on ? "A favorite: click to take the heart off" : "Mark as a favorite",
    onclick: async e => {
      if (modified(e)) return;
      e.stopPropagation();
      try { const got = await api(`/api/files/${item.file_id}/favorite`, { method: "POST", body: { favorite: !on } }); item.favorite = !on; redraw(); document.dispatchEvent(new CustomEvent("bdnex-heart", { detail: item })); if (got.queued) followQueued(got.queued, "the heart"); } catch (err) { alert(err.message); }
    } }, on ? "♥" : "♡");
}

// Read or half read, as Komga says it: a quiet eye beside the heart. A file not opened yet, or one Komga does not have, shows nothing.
function readEye(item) {
  const r = item.read;
  if (!r || r.state === "unread") return null;
  const title = r.state === "read" ? "Read (Komga)" : r.pages ? `Reading: page ${r.page} of ${r.pages} (Komga)` : "Reading (Komga)";
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", "0 0 24 24"); svg.setAttribute("aria-hidden", "true");
  for (const [tag, attrs] of [["path", { d: "M2 12s3.6-6.5 10-6.5S22 12 22 12s-3.6 6.5-10 6.5S2 12 2 12z" }], ["circle", { cx: 12, cy: 12, r: 3 }]]) {
    const shape = document.createElementNS("http://www.w3.org/2000/svg", tag);
    for (const [k, v] of Object.entries(attrs)) shape.setAttribute(k, v);
    svg.append(shape);
  }
  const eye = el("span", { class: "read-eye " + r.state, role: "img", "aria-label": title, title });
  eye.append(svg);
  return eye;
}

// What a file's card (the Library) and an album's popup both show of a file, so that the two always look and work the same. `item`: a row of the Library.
// A "Read" button over a cover, as Komga does: it shows when the mouse is over the cover; a touch screen has no hover, so there it is a small
// round badge that is always visible (a tap on the cover itself still opens the card). `back`: what closing the reader goes back to.
const readOver = (item, back) => el("button", { type: "button", class: "read-over", title: "Read this file", "aria-label": "Read " + item.name,
  onclick: e => { if (modified(e)) return; e.stopPropagation(); readerDialog(item, back); } }, el("span", { class: "ro-icon", "aria-hidden": "true" }, "\u25B6"), el("span", { class: "ro-text" }, " Read"));
const filePicture = (item, back) => el("figure", { class: "has-read" }, el("div", { class: "thumb" }, cover(`/api/files/${item.file_id}/cover`, "file"), readOver(item, back)), el("figcaption", {}, "the file"));
// The album's picture and what it is: the site's cover, or the one of the edition the file is said to be (`info`: its `editions`) once it is on disk.
function albumPicture(albumId, url, info, width) {
  const edition = info && info.chosen_id && info.chosen_cover, site = /^https?:\/\/(www\.)?bedetheque\.com\//.test(url || "") ? " on Bédéthèque" : "";
  return [cover(!albumId ? null : edition ? `/api/albums/${albumId}/editions/${info.chosen_id}/cover` : `/api/albums/${albumId}/cover` + (width ? `?width=${width}` : ""), "?"),
    el("figcaption", {}, !albumId ? "no album" : edition ? `the album${site}, edition ${info.chosen}` : `the album${site}` + (info && info.chosen ? ` (the ${info.chosen} cover is not downloaded)` : ""))];
}
const linkLine = item => el("p", { class: "hint link-line" }, [item.link ? `link: ${item.link}` : null, item.score != null ? `import score ${item.score.toFixed(0)}` : null,
  item.cover != null ? `cover ${item.cover.toFixed(0)}` : null].filter(Boolean).join(" · "));
function fileMarks(item) {  // the heart (it redraws itself) and the eye
  const box = el("span", { class: "file-marks" }), draw = () => box.replaceChildren(...[heart(item, draw), readEye(item)].filter(Boolean));
  draw();
  return box;
}

// The heart of an album you miss (the Series page, the Missing page): on the wishlist (offline; its details are read afterwards by a task), and off it
// again. `v`: its `url`, `wanted` and, once wanted, `album_id`; `after(wanted)` is told of a change.
function wishHeart(v, after = () => {}) {
  const tip = () => !canChange() ? "Read-only server: `api.allow_changes` lets you use the wishlist" : v.wanted ? "On your wishlist: click to take it off" : "Want it: put it on your wishlist";
  const want = el("button", { type: "button", class: "heart small" + (v.wanted ? " on" : ""), "aria-pressed": String(!!v.wanted), disabled: !canChange(), title: tip(),
    "aria-label": `want ${v.title || "this album"}`,
    onclick: async () => {
      try {
        if (v.wanted) await api(`/api/wishlist/${v.album_id}`, { method: "DELETE" });
        else {
          const got = await api("/api/wishlist", { method: "POST", body: { albums: [v.url], fetch: true } });
          if (got.queued) { want.disabled = true; toast("A task is running: your wish waits behind it."); return; }  // (its album id is not known yet: it cannot be taken back from here)
          if (!got.added.length) { alert(got.messages.join("\n") || "Not added."); return; }
          v.album_id = got.added[0].album_id;
        }
        v.wanted = !v.wanted;
        want.classList.toggle("on", v.wanted); want.setAttribute("aria-pressed", String(v.wanted)); want.textContent = v.wanted ? "♥" : "♡"; want.title = tip();
        after(v.wanted);
      } catch (err) { alert(err.message); }
    } }, v.wanted ? "♥" : "♡");
  return want;
}

async function seriesVolumes(id, redraw, without = []) {  // `without`: the specials you excluded are not shown as missing
  const s = await api("/api/series/" + id);
  const shown = s.volumes.filter(v => v.owned || !(v.special || []).some(k => without.includes(k))), hidden = s.volumes.length - shown.length;
  const tiles = shown.map(v => {
    const text = v.volume != null ? String(v.volume) : "·";
    const tip = `${v.title || ""}${v.owned ? "" : " (missing)"}${v.rating ? " · " + ratingText(v.rating, v.votes, v.weighted) : ""}`;
    if (v.owned && v.album_id) return el("button", { class: "vol", title: tip, onclick: () => albumDialog(v.album_id) }, text);
    const page = el(safeUrl(v.url) ? "a" : "span", { class: "vol missing" + (v.wanted ? " wanted" : ""), title: tip, href: safeUrl(v.url), target: safeUrl(v.url) ? "_blank" : null, rel: safeUrl(v.url) ? "noopener" : null }, text);
    if (!v.url) return page;
    const want = wishHeart(v, wanted => page.classList.toggle("wanted", wanted));
    return el("span", { class: "vol-wrap" }, page, want);
  });
  // you decide when a series is complete (no integrale wanted, a series the site lists more of than exists): nothing is missing from it then
  const done = el("button", { type: "button", disabled: !canChange(), busy: "Saving…",
    title: canChange() ? "" : "Read-only server: `api.allow_changes` lets you change this",
    onclick: async () => {
      const got = await api(`/api/series/${id}/complete`, { method: "POST", body: { complete: !s.complete } });
      if (got.queued) { followQueued(got.queued, "marking the series", redraw); return; }
      redraw();
    } },
    s.complete ? "Not complete after all" : "Mark this series as complete");
  return el("div", {}, el("div", { class: "vols" }, tiles), el("div", { class: "row" }, done), el("p", { class: "legend" }, s.list_known ? "Filled: you have it. Dashed: missing (opens its page). ♡ puts a missing volume on your wishlist." : "The list of volumes is unknown: run `bdnex import --fetch`.",
    hidden ? ` ${hidden} excluded special(s) not shown.` : ""));
}


// What the file says next to what the album says: the fields a wrong match shows in, a different value marked. The file's side is its own tags
// (ComicInfo) and its name; the album's is the stored record.
// The Library on a search in the language of `bdnex ls` (`#/library?q=…`), and a value quoted so that a space or a comma stays in it
const libraryHref = q => "#/library?q=" + encodeURIComponent(q);
const quoted = v => '"' + String(v).replace(/(["\\])/g, "\\$1") + '"';
function factsTable(item) {
  const a = item.album, f = item.file || {}, says = f.says || {};
  const plain = v => String(v ?? "").toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "").replace(/[^a-z0-9]+/g, " ").trim();
  const base = item.path.split("/").pop().replace(/\.[^.]+$/, "");
  // (the file's name stands in for a missing Title tag, but is not compared: "Nains - T01" is never the album's title)
  // the album's series and each name of its credits open the Library on every file of that series / that person, in any role (a name can be a writer in
  // one album and a penciller in another: the search is on the name alone)
  const seriesLink = a.series ? el("span", {}, el("a", { href: libraryHref(`series:=${quoted(a.series)}`), title: "Every file of this series, in the Library" }, a.series), " · ", seriesPageLink(a.series)) : null;
  const authorLinks = (a.credits && a.credits.length) ? a.credits.map(([role, names], i) => el("span", { class: "credit-role" }, i ? " · " : "", role + ": ",
    ...names.flatMap((name, j) => [j ? ", " : "", el("a", { href: libraryHref(`author:=${quoted(name)}`), title: `Every file with ${name} in its credits, whatever the role` }, name)]))) : null;
  const rows = [["Series", says.Series, a.series, false, seriesLink], ["Title", says.Title || base, a.title, !says.Title], ["Volume", says.Number, a.volume], ["Year", says.Year, a.year],
    ["Publisher", says.Publisher, a.publisher], ["Authors", says.Writer, a.authors, false, authorLinks], ["Pages", f.pages, a.pages, true], ["Size", size(f.size), null, true]]
    .filter(([, mine, theirs]) => mine != null && mine !== "" || theirs != null && theirs !== "");
  const differ = (mine, theirs, skip) => !skip && mine != null && mine !== "" && theirs != null && theirs !== "" && plain(mine) !== plain(theirs) && !plain(theirs).includes(plain(mine)) && !plain(mine).includes(plain(theirs));
  return el("div", { class: "facts" },
    el("table", {}, el("thead", {}, el("tr", {}, el("th", {}), el("th", {}, "The file says"), el("th", {}, "The album says"))),
      el("tbody", {}, rows.map(([name, mine, theirs, skip, node]) => el("tr", { class: differ(mine, theirs, skip) ? "differs" : null },
        el("th", {}, name), el("td", {}, mine ?? "·"), el("td", {}, node || (theirs ?? "·")))))),
    a.summary ? el("p", { class: "hint summary" }, a.summary, a.summary.length >= 400 ? "…" : "") : null,
    f.written !== undefined ? syncLine(f) : null);
}

// When the tags of the file were last written and its book in Komga last sent, in UTC; "changed since" when the album was changed after (what the two
// Library filters *tags to write* and *Komga to update* list).
function syncLine(f) {
  const when = v => v ? v.slice(0, 16).replace("T", " ") + " UTC" : "never";
  const part = (label, v, owed) => el("span", { class: owed ? "err" : "" }, `${label}: ${when(v)}` + (owed ? " — the album changed since" : ""));
  return el("p", { class: "hint", style: "margin:4px 0 0" }, part("Tags written", f.written, f.owed && f.owed.tags), " · ", part("Sent to Komga", f.komga, f.owed && f.owed.komga));
}

// A basic reader: the pages of a file one at a time (← → keys, taps on the sides, a swipe), and a grid of the first pages to look at the
// credits at a glance. Read only: it asks the server for `/api/files/{id}/page/{n}` (the same pictures the review comparison reads).
// `back`: what was in the window before (an album's popup): closing the reader draws it again, instead of closing the window.
function readerDialog(file, back) {
  const dialog = $("#dialog");
  let page = 1, total = 0, grid = false, big = false, shown = 12, token_ = 0;
  const headers = () => ({ "X-Bdnex-Page": "1", ...(token ? { Authorization: "Bearer " + token } : {}) });
  const cache = new Map();  // "n@width" -> Promise<{ url }>: the next page is asked for before it is needed
  const load = (n, width) => {
    const key = n + "@" + width;
    if (!cache.has(key)) {
      const asked = fetch(`/api/files/${file.file_id}/page/${n}?width=${width}`, { headers: headers() }).then(async r => {
        if (!r.ok) { let m = r.statusText; try { m = (await r.json()).detail || m; } catch (e) { /* not JSON */ } throw new Error(m); }
        total = Number(r.headers.get("X-Page-Count")) || total;
        return URL.createObjectURL(await r.blob());
      });
      cache.set(key, asked);
      asked.catch(() => cache.delete(key));  // a page that failed (a busy server, a timeout) is asked again the next time, not remembered as failed
      if (cache.size > 40) { const old = cache.keys().next().value; cache.get(old).then(URL.revokeObjectURL, () => 0); cache.delete(old); }
    }
    return cache.get(key);
  };
  const img = el("img", { class: "reader-page", alt: "a page of the file", draggable: "false" });
  const stage = el("div", { class: "reader-stage" }, img), frame = el("div", { class: "pic-frame" }, stage);  // (the frame shows the wheel while a page loads)
  const message = el("p", { class: "err", role: "alert" });
  const number = el("input", { type: "number", min: "1", value: "1", "aria-label": "page number", class: "reader-n",
    onchange: () => go(Number(number.value) || 1) });
  const of = el("span", { class: "hint" });
  const gridBox = el("div", { class: "reader-grid", hidden: true });
  const prev = el("button", { type: "button", "aria-label": "previous page", onclick: () => go(page - 1) }, "◀");
  const next = el("button", { type: "button", "aria-label": "next page", onclick: () => go(page + 1) }, "▶");
  const ranger = pageRange(n => go(n));
  const gridBtn = el("button", { type: "button", title: "The first pages as a grid (G)", onclick: () => { grid = !grid; draw(); } }, "Pages");
  const zoomBtn = el("button", { type: "button", title: "Larger picture, to read small print (Z)", onclick: () => { big = !big; draw(); } }, "Zoom");
  const go = n => { page = Math.max(1, total ? Math.min(total, n) : n); grid = false; draw(); };
  const draw = async () => {
    const mine = ++token_;
    stage.hidden = grid; gridBox.hidden = !grid; number.value = String(page); of.textContent = total ? `of ${total}` : "";
    prev.disabled = page <= 1; next.disabled = !!total && page >= total;
    gridBtn.classList.toggle("on", grid); zoomBtn.classList.toggle("on", big);
    stage.classList.toggle("big", big);
    message.textContent = "";
    ranger.set(page, total);
    if (grid) { frame.classList.remove("loading"); drawGrid(); return; }
    frame.classList.add("loading");  // the wheel, over the page that was there, until the new one is drawn (it can take a long time)
    try {
      const url = await load(page, big ? 1600 : 1000);
      if (mine !== token_) return;
      img.src = url; of.textContent = `of ${total}`; next.disabled = page >= total; stage.scrollTop = 0; ranger.set(page, total);
      await img.decode().catch(() => 0);
      if (mine === token_) frame.classList.remove("loading");
      if (page < total) load(page + 1, big ? 1600 : 1000).catch(() => 0);  // the next one is ready when you turn
    } catch (e) { if (mine === token_) { frame.classList.remove("loading"); message.textContent = e.message; img.removeAttribute("src"); } }
  };
  const drawGrid = () => {
    const last = Math.min(total || shown, shown);
    gridBox.replaceChildren(...Array.from({ length: last }, (_, i) => {
      const thumb = el("img", { alt: `page ${i + 1}`, loading: "lazy" });
      const cell = el("button", { type: "button", class: "reader-thumb pic-frame loading", title: `page ${i + 1}`, onclick: () => go(i + 1) }, thumb, el("small", {}, String(i + 1)));
      load(i + 1, 300).then(u => { thumb.src = u; cell.classList.remove("loading"); }, () => { thumb.remove(); cell.classList.remove("loading"); });
      return cell;
    }), total > last ? el("button", { type: "button", class: "reader-more", onclick: () => { shown += 12; drawGrid(); } }, `Show more (${total - last} left)`) : null);
  };
  // taps on the left or right side turn the page; a swipe does too (a phone)
  let startX = null;
  stage.addEventListener("click", e => { const box = stage.getBoundingClientRect(); (e.clientX - box.left) < box.width / 3 ? go(page - 1) : go(page + 1); });
  stage.addEventListener("touchstart", e => { startX = e.touches[0].clientX; }, { passive: true });
  stage.addEventListener("touchend", e => { if (startX == null) return; const dx = e.changedTouches[0].clientX - startX; startX = null; if (Math.abs(dx) > 60) { e.preventDefault(); go(page + (dx < 0 ? 1 : -1)); } });
  const keys = e => {
    if (e.target === number || e.target === ranger.range) return;  // (a box and a cursor take their own arrows)
    if (e.key === "ArrowLeft") go(page - 1); else if (e.key === "ArrowRight" || e.key === " ") { e.preventDefault(); go(page + 1); }
    else if (e.key === "Home") go(1); else if (e.key === "End" && total) go(total);
    else if (e.key.toLowerCase() === "g") { grid = !grid; draw(); } else if (e.key.toLowerCase() === "z") { big = !big; draw(); }
  };
  dialog.classList.add("reader");
  const tidy = () => {
    dialog.removeEventListener("close", tidy); dialog.removeEventListener("cancel", onEscape);
    token_ += 1; dialog.classList.remove("reader"); for (const p of cache.values()) p.then(URL.revokeObjectURL, () => 0); cache.clear();
  };
  const leave = () => { if (!back) { dialog.close(); return; } tidy(); dialog.replaceChildren(el("p", { class: "hint", style: "padding:18px" }, "Loading…")); back(); };
  const onEscape = e => { if (back && e.target === dialog) { e.preventDefault(); leave(); } };
  dialog.addEventListener("close", tidy); dialog.addEventListener("cancel", onEscape);
  dialog.replaceChildren(el("button", { class: "d-close", "aria-label": back ? "back to the album" : "close", title: back ? "Back to the album" : null, onclick: leave }, "×"),
    el("div", { class: "reader-box", tabindex: "-1", id: "reader-box", onkeydown: keys },
      el("h2", { class: "reader-title" }, file.name || "the file"), message, frame, gridBox,
      el("div", { class: "row d-actions reader-bar" }, prev, number, of, next, ranger.range, ranger.label, gridBtn, zoomBtn)));
  if (!dialog.open) dialog.showModal();
  $("#reader-box").focus();
  load(1, 300).catch(() => 0);
  draw();
}

// Both pictures large, side by side, and the file's pages to read the credits on
function compareDialog(item) {
  const dialog = $("#dialog"), total = (item.file && item.file.pages) || 1;
  let page = 1;
  const mine = el("img", { class: "big", alt: "a page of the file" }), frame = el("div", { class: "pic-frame" }, mine), count = el("span", { class: "hint" });
  const ranger = pageRange(n => { page = Math.min(total, Math.max(1, n)); show(); });
  const show = () => {  // (the wheel is over the page that was there until the new one is in; a slow older page never replaces a newer one)
    pageInto(frame, mine, `/api/files/${item.file_id}/page/${page}?width=1000`);
    count.textContent = `page ${page} of ${total}`; ranger.set(page, total);
  };
  const step = by => () => { page = Math.min(total, Math.max(1, page + by)); show(); };
  const theirs = item.album.has_cover ? el("img", { class: "big", alt: "the album's cover" }) : null;
  if (theirs) picture(theirs, `/api/albums/${item.album.id}/cover`);
  dialog.replaceChildren(el("button", { class: "d-close", "aria-label": "close", onclick: () => dialog.close() }, "×"),
    el("div", { style: "padding:18px", tabindex: "-1", id: "cmp-box", onkeydown: e => { if (e.target === ranger.range) return; if (e.key === "ArrowLeft") step(-1)(); else if (e.key === "ArrowRight") step(1)(); } },
      el("h2", { style: "margin-top:0" }, label(item.album)), el("p", { class: "warn" }, item.reason),
      el("div", { class: "cmp" },
        el("div", {}, frame, el("div", { class: "row" }, el("button", { type: "button", onclick: step(-1) }, "◀"), count, el("button", { type: "button", onclick: step(1) }, "▶"),
          ranger.range, ranger.label, el("small", { class: "hint" }, "the file"))),
        el("div", {}, theirs || el("p", { class: "hint" }, "The album's cover is not downloaded yet."), el("small", { class: "hint" }, "the album on the site"))),
      factsTable(item)));
  show();
  if (!dialog.open) dialog.showModal();
  $("#cmp-box").focus();
}

// A job's question: the same answers, keys and colours as in the terminal (the server sends them).
function labelNodes(text) {  // "[S]kip it" -> S in a key box, "kip it" after
  const out = []; let last = 0;
  for (const m of text.matchAll(/\[(\w)\]/g)) { out.push(text.slice(last, m.index), el("kbd", {}, m[1].toUpperCase())); last = m.index + m[0].length; }
  out.push(text.slice(last)); return out.filter(x => x !== "");
}

function questionCard(jobId, q) {
  const card = el("div", { class: "panel question", role: "group", "aria-label": "A question" }, el("h3", {}, q.message));
  if (q.image) {  // what the terminal draws beside the question: the file's first page, or the two covers of a review
    const img = el("img", { class: "qimg", alt: "the file's first page" }); picture(img, `/api/jobs/${jobId}/image?q=${q.id}`); card.append(img);
  }
  let sent = false;
  const send = async body => {
    if (sent) return; sent = true; card.classList.add("sending");
    try { await api(`/api/jobs/${jobId}/answer`, { method: "POST", body: { question: q.id, ...body } }); }
    catch (e) { sent = false; card.classList.remove("sending"); alert(e.message); }
  };
  if (q.kind === "select") {
    const keys = {};
    for (const c of q.choices) {
      if (c.key) keys[c.key] = c.index;
      const answer = el("button", { class: "ans " + (c.tone || ""), onclick: () => send({ choice: c.index }) }, labelNodes(c.label));
      card.append(c.url && /^https?:\/\//.test(c.url) ? el("div", { class: "withlink" }, answer,
        el("a", { class: "btn", href: safeUrl(c.url), target: "_blank", rel: "noopener noreferrer", title: "Open the album's page on the site" }, "page ↗")) : answer);
    }
    card.onkey = e => { const i = keys[e.key.toLowerCase()]; if (i != null && !e.ctrlKey && !e.metaKey && !e.altKey) { e.preventDefault(); send({ choice: i }); } };
  } else if (q.kind === "search") {
    const box = el("input", { type: "text", placeholder: "type to filter", autofocus: true }), list = el("div", { class: "pick" });
    const draw = () => {
      const words = box.value.toLowerCase().split(/\s+/).filter(Boolean);
      const found = q.choices.filter(c => words.every(w => c.label.toLowerCase().includes(w)));
      list.replaceChildren(...found.slice(0, 60).map(c => el("button", { class: "ans", onclick: () => send({ choice: c.index }) }, c.label)),
        found.length > 60 ? el("p", { class: "hint" }, `${found.length - 60} more: type more words`) : "");
    };
    box.addEventListener("input", draw); draw();
    card.append(box, list, el("button", { onclick: () => send({ choice: null }) }, "Go back"));
  } else if (q.kind === "text") {
    const box = el("input", { type: "text", value: q.default || "", autofocus: true });
    card.append(el("form", { class: "row", onsubmit: e => { e.preventDefault(); send({ text: box.value }); } }, box, el("button", { class: "primary", type: "submit" }, "OK")));
  } else if (q.kind === "checkbox") {
    const boxes = q.choices.map(c => el("input", { type: "checkbox", checked: c.ticked }));
    card.append(...q.choices.map((c, i) => el("label", { class: "tick" }, boxes[i], " ", c.label)),
      el("button", { class: "primary", onclick: () => send({ choices: q.choices.filter((c, i) => boxes[i].checked).map(c => c.index) }) }, "OK"));
  }
  return card;
}

let polling = null;
let following = 0;           // the job being followed now: a follower of an older view (or job) ends itself
let stopFollowKeys = null;   // takes its keyboard listener off the page
async function startJob(command, options, box, onDone) {
  try {
    const job = await api("/api/jobs", { method: "POST", body: { command, queue: true, ...options } });  // another task running: this one waits its turn
    if (!box) { location.hash = "#/tasks?job=" + job.id; return; }  // the Tasks page follows the job it is given
    followJob(job.id, box, onDone);
  } catch (e) { alert(e.message); }
}

async function followJob(id, box, onDone) {  // `onDone(status)`: called once the task is over (done, failed, cancelled)
  box = box || view;
  if (polling) clearTimeout(polling);
  if (stopFollowKeys) stopFollowKeys();
  const me = ++following;
  const status = el("span", { class: "tag warn" }, el("span", { class: "spin small", "aria-hidden": "true" }), " running"), log = el("pre", { class: "log" }), cancel = el("button", { disabled: !canChange() }, "Cancel");
  const copied = (button, text, said) => { button.onclick = async () => { await copyText(text(), said); button.replaceChildren(svgIcon(TICK_PATH)); setTimeout(() => button.replaceChildren(svgIcon(COPY_PATH)), 1500); }; return button; };
  const copyLog = copied(el("button", { type: "button", class: "copy-title", title: "Copy the whole output", "aria-label": "copy the output" }, svgIcon(COPY_PATH)), () => log.textContent, "The output is copied");
  // The files that went wrong, above the output: a long run buries one failed file among hundreds of lines. A block that opens with `● failed`
  // (or damaged, lost, missing, problem) is drawn red and listed here; a click goes to it.
  const problems = el("div", { class: "log-problems" }), found = [];
  let block = null, entry = null;  // the kind of block the lines are in now (until a blank line), and its entry in `found`
  const drawProblems = () => {
    if (!found.length) { problems.replaceChildren(); return; }
    const copyThem = copied(el("button", { type: "button", class: "copy-title", title: "Copy the list of problems", "aria-label": "copy the problems" }, svgIcon(COPY_PATH)),
      () => found.map(f => f.name + (f.reason ? ": " + f.reason : "")).join("\n"), "The problems are copied");
    problems.replaceChildren(el("div", { class: "row" }, el("b", {}, `${found.length} problem${found.length > 1 ? "s" : ""}`), copyThem),
      ...found.map(f => el("button", { type: "button", class: "log-problem " + f.kind, onclick: () => {
        f.line.scrollIntoView({ block: "center" }); f.line.classList.add("flash"); setTimeout(() => f.line.classList.remove("flash"), 1500); } },
        el("b", {}, f.name), f.reason ? el("span", { class: "hint" }, " " + f.reason) : "")));
  };
  const addLines = lines => {
    for (const text of lines) {
      const head = /^(?:\[\d+\/\d+\] )?● (failed|lost|missing|damaged|problem)\b\s*(.*)$/.exec(text);
      if (head) { block = head[1] === "problem" ? "warn" : "bad"; }
      else if (text.trim() === "" || /^(?:\[\d+\/\d+\] )?●|^… /.test(text)) block = null;
      if (!block) { log.append(text + "\n"); entry = null; continue; }
      const line = el("span", { class: "log-" + block + (head ? " head" : "") }, text + "\n");
      log.append(line);
      if (head) { entry = { kind: block, name: head[2], reason: "", line }; found.push(entry); drawProblems(); }
      else if (entry && !entry.reason && text.trim()) { entry.reason = text.trim().replace(/^[•·]\s*/, "").replace(entry.name + ": ", ""); drawProblems(); }  // (the file is named already: not repeated in the reason)
    }
  };
  const asking = el("div", {});
  const inDialog = !!(box.closest && box.closest("dialog"));  // closing a window never stops a task: say so, and where to follow it
  box.replaceChildren(el("div", { class: "row", style: "margin-top:14px" }, el("b", {}, `Job #${id}`), copyLog, status, cancel),
    inDialog ? el("p", { class: "hint" }, "You can close this window: the task keeps running on the server. Follow it any time on ",
      el("a", { href: "#/tasks?job=" + id, onclick: () => box.closest("dialog").close() }, "the Tasks page"), ".") : "", asking, problems, log);  // ("" not null: replaceChildren prints null)
  let shown = 0, onkey = null;
  const stopKeys = () => { if (onkey) document.removeEventListener("keydown", onkey); onkey = null; };
  stopFollowKeys = stopKeys;
  let failures = 0;
  cancel.addEventListener("click", async () => { try { await api(`/api/jobs/${id}/cancel`, { method: "POST" }); } catch (e) { alert(e.message); } });
  let after = 0;
  const tick = async () => {
    if (me !== following) { stopKeys(); return; }
    let job;
    try { job = await api(`/api/jobs/${id}`, { params: { after } }); } catch (e) {
      // a proxy hiccup or a server restart: say it once and ask again (the job goes on whether or not this page watches it)
      if (!failures) log.append(`(${e.message}: trying again)\n`);
      failures += 1;
      if (me === following && failures <= 60) polling = setTimeout(tick, Math.min(10000, 700 * failures));
      return;
    }
    failures = 0;
    if (me !== following) { stopKeys(); return; }
    if (job.lines.length) { addLines(job.lines); log.scrollTop = log.scrollHeight; }
    after = job.next;
    const live = job.status === "running" || job.status === "queued";
    const waitingFor = job.status === "running" && job.question ? job.question : null;
    if ((waitingFor ? waitingFor.id : 0) !== shown) {  // a new question (or none): draw it once, so typing is not lost
      stopKeys(); asking.replaceChildren(); shown = waitingFor ? waitingFor.id : 0;
      if (waitingFor) {
        const card = questionCard(id, waitingFor); asking.append(card);
        if (card.onkey) { onkey = e => { if (!/^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement.tagName)) card.onkey(e); }; document.addEventListener("keydown", onkey); }
      }
    }
    status.textContent = waitingFor ? "waiting for you" : job.status === "queued" ? "queued: waits for the running task" : job.status;
    status.className = "tag " + (job.status === "done" ? "ok" : live ? "warn" : "bad");
    if (live) polling = setTimeout(tick, waitingFor ? 1000 : 700); else { stopKeys(); asking.replaceChildren(); cancel.disabled = true; refreshBadge(); if (onDone) onDone(job.status); }
  };
  tick();
}

// ------------------------------------------------------------------ navigation
const lastedFor = started => { const m = Math.round((Date.now() / 1000 - started) / 60); return m < 1 ? "under a minute" : m < 90 ? `${m} min` : `${(m / 60).toFixed(1)} h`; };
let badgeBusy = false;
async function refreshBadge() {
  if (badgeBusy) return;  // the last one is still on its way (a busy library): another one now would only queue behind it
  badgeBusy = true;
  let overview;
  try { overview = await api("/api/overview"); } catch (e) { return; } finally { badgeBusy = false; }
  const key = o => o && JSON.stringify([o.review, o.trash, !!o.trash_warning, o.busy, (o.running || []).map(j => j.progress), o.allow_changes, o.watch && o.watch.enabled, o.undo && o.undo.id, o.redo && o.redo.id]);
  const before = key(app.overview);
  app.overview = overview;
  if (before !== key(overview)) { drawNav(); drawMode(); }
  drawWaiting();
}
const trashWarning = w => `The disk is nearly full: ${size(w.free)} free. The trash holds ${size(w.size)}.`;
function drawNav() {
  const here = ((location.hash.slice(2).split("?")[0] || "overview").split("/")[0]).replace("albums", "library");
  $("#nav").replaceChildren(el("div", { class: "nav-extras" },
    el("button", { type: "button", class: "nav-extra half", onclick: () => { document.body.classList.remove("nav-open"); history.back(); } }, "← Back"),  // (the bar has no room for them on a phone)
    el("button", { type: "button", class: "nav-extra half", onclick: () => { document.body.classList.remove("nav-open"); history.forward(); } }, "Forward →"),
    el("button", { type: "button", id: "undo-menu", class: "nav-extra half" }, "↶ Undo"),  // (drawUndo says if there is a step; the menu stays open, to take back several)
    el("button", { type: "button", id: "redo-menu", class: "nav-extra half" }, "↷ Redo"),
    el("button", { type: "button", class: "nav-extra", onclick: () => { const t = $("#theme-toggle"); if (t) { t.click(); drawNav(); } } },
      "◐ Theme: " + ({ light: "day", dark: "night" }[(() => { try { return localStorage.getItem("bdnex.theme"); } catch (e) { return null; } })()] || "system")),
    ...(app.overview && app.overview.login_required ? [el("button", { type: "button", class: "nav-extra", onclick: logout }, "⎋ Log out")] : [])),
    ...Object.entries(VIEWS).filter(([id]) => !MENU_VIEWS.includes(id)).map(([id, v]) => el("a", { href: "#/" + id, "aria-current": id === here ? "page" : null },
    el("span", {}, v.icon), v.name, id === "trash" && app.overview && app.overview.trash_warning ? el("span", { class: "disk-low", role: "img", "aria-label": "the disk is nearly full", title: trashWarning(app.overview.trash_warning) }, "\u25B2") : null,
      app.overview && (id === "review" || id === "trash") && app.overview[id] ? el("span", { class: "count" }, app.overview[id]) : null)),
  );  // (on a phone undo, redo, the theme switch and Log out are at the top of this menu: the bar keeps the search)
  drawUndo(app.overview);
}
// A question can wait for hours: say so in the tab title, in a banner on every page, and (if allowed) as a notification.
let notified = "";
function drawWaiting() {
  const w = app.overview && app.overview.waiting;
  document.title = w ? "❓ bdnex: waiting for you" : "bdnex";
  let bar = $("#waiting");
  if (!w) { if (bar) bar.remove(); notified = ""; return; }
  if (!bar) { bar = el("div", { id: "waiting", class: "waiting", role: "status" }); document.body.prepend(bar); }
  bar.replaceChildren(el("span", {}, "A task is waiting for your answer: " + w.message + " "), el("a", { class: "btn", href: "#/tasks?job=" + w.job }, "Answer"));
  const key = w.job + ":" + w.question;
  if (key !== notified && document.hidden && "Notification" in window && Notification.permission === "granted") {
    try { new Notification("bdnex needs you", { body: w.message }); } catch (e) { /* some phones only allow it from a service worker */ }
  }
  notified = key;
}
setInterval(() => { if (!document.hidden || (app.overview && app.overview.busy)) refreshBadge(); }, 4000);

// Undo and redo of the library's own edits (never a comic file: `bdnex undo` takes back a write or a move). The overview says what each would do.
function drawUndo(o) {
  for (const [key, word] of [["undo", "Undo"], ["redo", "Redo"]]) {
    const step = o && o[key];
    for (const button of document.querySelectorAll(`#${key}-top, #${key}-menu`)) {  // the top bar, and the menu of a small screen
      button.hidden = !(o && o.allow_changes);
      button.disabled = !step;
      button.title = step ? `${word}: ${step.label}` : `Nothing to ${word.toLowerCase()}`;
      button.setAttribute("aria-label", button.title);
    }
  }
}
let toastTimer = 0;
// A question in the page, instead of the browser's own confirm() box: the same look as the rest, never blocked by a browser setting, and it
// says what the button does. Resolves true on the button, false on Cancel / Escape. Cancel has the focus: Enter never confirms by accident.
function askYes(text, yes = "Yes", danger = false) {
  return new Promise(resolve => {
    const box = el("dialog", { class: "ask", "aria-label": "Question" }, el("p", { class: "ask-text" }, text),
      el("div", { class: "row ask-actions" }, el("button", { type: "button", class: danger ? "danger" : "primary", onclick: () => box.close("yes") }, yes),
        el("button", { type: "button", autofocus: true, onclick: () => box.close("no") }, "Cancel")));
    box.addEventListener("close", () => { box.remove(); resolve(box.returnValue === "yes"); });
    document.body.append(box);
    box.showModal();
  });
}
// A question with two answers and a way out: `"yes"`, `"no"`, or `null` (Escape: do nothing).
// The first run: an empty library offers its steps (look at the comics folder, the album list, linking the files, reading the album pages), each with a Skip
// and, for the three tasks, a progress bar.
// The same dialog opens from the Overview's "Set up your library" card, so it can be run again.
const FIRST_RUN_KEY = "bdnex.firstrun.skipped";
function jobProgress(job) {
  const lines = job.lines || [];
  for (let i = lines.length - 1; i >= 0; i--) {
    const m = /(\d{1,3})%/.exec(lines[i]);
    if (m) return { percent: Math.min(100, Number(m[1])), text: lines[i].replace(/\[[█░]*\]/, "").replace(/\s+/g, " ").trim() };
  }
  return { percent: null, text: lines.length ? lines[lines.length - 1].trim() : "" };
}
function firstRun() {
  const o = app.overview || {};
  const dialog = el("dialog", { class: "ask firstrun", "aria-label": "Set up your library" });
  const body = el("div", {});
  dialog.append(el("h2", {}, "Set up your library"), body);
  const close = () => { try { localStorage.setItem(FIRST_RUN_KEY, "1"); } catch (e) { /* storage may be blocked */ } dialog.close(); };
  dialog.addEventListener("close", async () => { dialog.remove(); await refreshBadge(); if (!location.hash || location.hash.startsWith("#/overview")) route(); });  // the Overview card follows what was set up
  const steps = [{ title: "1 · Your comics folder", folder: true }];
  if (o.bootstrap) steps.push({
    title: `${steps.length + 1} · Start from bootstrap.tar.gz`,
    text: "There is a bootstrap.tar.gz next to your library: album pages and covers that somebody already downloaded. They are added to what you have, so bdnex does not fetch them again. Your files, matches and edits are not touched.",
    run: "Use it", skip: "Skip", job: { command: "bootstrap", queue: true, preview: false },
  });
  if (!o.album_list) steps.push({
    title: `${steps.length + 1} · The album list`,
    text: "bdnex recognises your files from the list of every Bédéthèque album (about 70 MB, a minute or two). It is downloaded once.",
    run: "Download the album list", skip: "Skip", job: { command: "init", queue: true, preview: false },
  });
  steps.push({
    title: `${steps.length + 1} · Link your comics`,
    text: `Records the files of ${o.collection || "your collection"} in the library and links each one to its album by its name. Only the strong matches are linked; the others wait for you in Review. No comic file is changed.`,
    run: "Import and match", skip: "Skip", job: { command: "import", queue: true, preview: false, steps: ["match"], auto: "all", files: "database_only" },
  }, {
    title: `${steps.length + 2} · Read the album pages`,
    text: "Downloads the page of each linked album: authors, publisher, summary. It reaches the site and can take hours for a big collection; it goes on if you close this window.",
    run: "Fetch the details", skip: "Not now", job: { command: "import", queue: true, preview: false, steps: ["fetch"], auto: "all", files: "database_only" },
  });
  let at = 0;
  const next = () => { at += 1; draw(); };
  const draw = () => {
    if (at >= steps.length) {
      body.replaceChildren(el("p", {}, "That is all. Look at your library, check the doubtful matches, then write the tags and move the files when you are happy."),
        el("div", { class: "row ask-actions" }, el("a", { class: "btn primary", href: "#/library", onclick: close }, "Open the Library"), el("button", { type: "button", onclick: close }, "Close")));
      return;
    }
    const step = steps[at];
    if (step.folder) { drawFolder(step); return; }
    const go = el("button", { type: "button", class: "primary", disabled: !o.allow_changes, onclick: () => start(step) }, step.run);
    body.replaceChildren(el("h3", {}, step.title), el("p", {}, step.text),
      ...(o.allow_changes ? [] : [el("p", { class: "hint" }, "The page is read-only: turn on api.allow_changes (or start bdnex serve with --allow-changes) to run this from here, or use the command line (bdnex init, bdnex import --match --auto=all).")]),
      el("div", { class: "row ask-actions" }, el("button", { type: "button", onclick: next }, step.skip), go));
    go.focus();
  };
  // Nothing to run: it says which folder the next steps will read and whether there is anything in it. The folder itself is set in the
  // configuration file, on purpose not from the page.
  const drawFolder = async step => {
    body.replaceChildren(el("h3", {}, step.title), el("p", { class: "hint" }, "Looking at the folder…"));
    let c;
    try { c = await api("/api/collection"); } catch (e) { c = { error: e.message }; }
    if (!dialog.isConnected || steps[at] !== step) return;
    const good = !c.error && c.exists && c.comics > 0;
    const said = c.error ? `The folder could not be looked at: ${c.error}`
      : !c.path ? "No comics folder is set yet."
      : !c.exists ? "This folder does not exist (or bdnex can not see it)."
      : !c.comics ? "The folder is there, but there is no CBZ, CBR or PDF file in it."
      : `${c.comics.toLocaleString("en")} comic file${c.comics === 1 ? "" : "s"} found.`;
    const primary = el("button", { type: "button", class: "primary", onclick: good ? next : () => drawFolder(step) }, good ? "Continue" : "Check again");
    body.replaceChildren(el("h3", {}, step.title),
      ...(c.path ? [el("p", {}, el("code", {}, c.path))] : []),
      el("p", { class: good ? "folder-state" : "folder-state hint warn" }, said),
      ...(good || c.error ? [] : [el("p", { class: "hint" }, "Set ", el("code", {}, "collection_path"), " in ", el("code", {}, c.config),
        ", then press Check again. In Docker, leave it at /comics and mount your comics folder there in compose.yaml.")]),
      el("div", { class: "row ask-actions" }, ...(good ? [] : [el("button", { type: "button", onclick: next }, "Skip")]), primary));
    primary.focus();
  };
  const start = async step => {
    const bar = el("progress", { max: 100 }), said = el("p", { class: "hint" }, "Starting…"), status = el("p", {});
    body.replaceChildren(el("h3", {}, step.title), bar, said, status);
    let job;
    try { job = await api("/api/jobs", { method: "POST", body: step.job }); } catch (e) { status.textContent = e.message; body.append(el("div", { class: "row ask-actions" }, el("button", { type: "button", onclick: next }, "Skip"))); return; }
    const tick = async () => {
      const show = now => {
        const progress = jobProgress(now);
        if (progress.percent === null) bar.removeAttribute("value"); else bar.value = progress.percent;
        said.textContent = now.status === "queued" ? "Waiting for the task that is running…" : progress.text || "Working…";
      };
      const now = await waitForJob(job.id, { every: 1000, looks: Infinity, onLook: show, fail: "retry", stop: () => !dialog.isConnected });  // (closed: the job goes on without it)
      if (!now) return;
      if (now.status === "done") { bar.value = 100; setTimeout(next, 600); return; }
      status.replaceChildren(`It ${now.status === "cancelled" ? "was cancelled" : "failed"}: `, el("a", { href: "#/tasks?job=" + job.id, onclick: () => dialog.close() }, "see the output"), ".");
      body.append(el("div", { class: "row ask-actions" }, el("button", { type: "button", onclick: next }, "Skip this step")));
    };
    tick();
  };
  dialog.addEventListener("cancel", () => { try { localStorage.setItem(FIRST_RUN_KEY, "1"); } catch (e) { /* storage may be blocked */ } });
  document.body.append(dialog);
  dialog.showModal();
  draw();
}

function askChoice(text, yes, no) {
  return new Promise(resolve => {
    const box = el("dialog", { class: "ask", "aria-label": "Question" }, el("p", { class: "ask-text" }, text),
      el("div", { class: "row ask-actions" }, el("button", { type: "button", class: "primary", autofocus: true, onclick: () => box.close("yes") }, yes),
        el("button", { type: "button", onclick: () => box.close("no") }, no)));
    box.addEventListener("close", () => { box.remove(); resolve(box.returnValue === "yes" || box.returnValue === "no" ? box.returnValue : null); });
    document.body.append(box);
    box.showModal();
  });
}

// Before a form with names is saved: a name with a comma that is nobody's, whose parts are all people (`Moebius, Giraud`), is probably two people typed
// with a comma (a name is `Last, First`, people are separated by `;`). Asks, and rewrites the box when the answer is two people. `false`: the save is
// not to go on (Escape). A failed check never stops a save.
async function settleJoined(boxes) {
  const typed = [...new Set(boxes.flatMap(b => b.value.split(";").map(s => s.trim()).filter(s => s.includes(","))))];
  if (!typed.length) return true;
  let joined;
  try { joined = (await api("/api/people/joined?" + new URLSearchParams(typed.map(name => ["name", name])))).joined; } catch (e) { return true; }
  for (const [name, parts] of Object.entries(joined)) {
    const answer = await askChoice(`“${name}” is nobody yet, but ${parts.map(p => "“" + p + "”").join(" and ")} ${parts.length === 2 ? "are" : "are all"} people of your library. Is it ${parts.length} people written with a comma?`,
      `${parts.length} people: ${parts.join("; ")}`, "One person, as typed");
    if (answer === null) return false;
    if (answer === "yes") for (const b of boxes) b.value = b.value.split(";").map(s => s.trim() === name ? parts.join("; ") : s.trim()).filter(Boolean).join("; ");
  }
  return true;
}
function toast(text, undoable) {
  const box = $("#toast");
  if (!box) return;
  box.replaceChildren(text, ...(undoable ? [" ", el("button", { type: "button", class: "linkish", onclick: () => turn(false) }, "Redo")] : []));
  box.hidden = false;
  clearTimeout(toastTimer); toastTimer = setTimeout(() => { box.hidden = true; }, 6000);
}
// A change that waits behind a running task (the server answers `queued: <job id>` instead of doing it): say so now, and when the task has run it say how it went,
// then `then(job)` (draw the page again). `text` reads "…: done", e.g. "moving 3 files to the trash". The Library, Imports and Duplicates have their own, with a
// status line; this is for the rest, so a queued change is never taken for a done one.
async function followQueued(id, text, then) {
  toast(`A task is running: ${text} waits its turn and is done when it ends (see the Tasks page).`);
  const job = await waitForJob(id);
  if (!job) return;
  {
    const r = job.result || {}, last = String((job.lines || []).slice(-1)[0] || "");
    toast(job.status === "done" ? `✓ ${text}: done` + (r.left_count ? `; ${r.left_count} left: ${(r.left || []).slice(0, 3).join("; ")}` : "") + (r.problems && r.problems.length ? `; ${r.problems.join("; ")}` : "")
      : `${text}: it did not finish (${job.status})${last ? ": " + last : ""}`);
    refreshBadge();
    if (then) await then(job);
  }
}
// A call whose failure nobody caught must not vanish (a button that looks dead): the message is shown.
window.addEventListener("unhandledrejection", e => { const message = e.reason && e.reason.message; if (message) toast(message); });
async function turn(back) {
  try {
    const done = await api(back ? "/api/undo" : "/api/redo", { method: "POST" });
    app.overview = { ...app.overview, undo: done.undo, redo: done.redo };
    drawUndo(app.overview);
    toast(`${back ? "Undone" : "Done again"}: ${done.label} (${done.rows} row(s))`, back);
    refreshBadge(); route();  // what is on the page is read again
  } catch (e) { alert(e.message); return false; }
}
document.addEventListener("click", e => {
  const button = e.target.closest("#undo-top, #redo-top, #undo-menu, #redo-menu");
  if (button && !button.disabled) turn(button.id.startsWith("undo"));
});
// Ctrl-Z / Ctrl-Y outside a text field (inside one, the field keeps its own undo)
document.addEventListener("keydown", e => {
  if (!(e.ctrlKey || e.metaKey) || e.altKey || document.querySelector("dialog[open]") || /^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement && document.activeElement.tagName)) return;
  const key = e.key.toLowerCase();
  if (key === "z" || key === "y") {
    const back = key === "z" && !e.shiftKey, button = $(back ? "#undo-top" : "#redo-top");
    if (button && !button.hidden && !button.disabled) { e.preventDefault(); turn(back); }
  }
});
// The menu at the top right (it replaced the Log out button, which is its last line): back up the library now, when the last copy was made, Settings, Paths, Log out.
const MENU_VIEWS = ["settings", "paths"];  // pages that are in this menu and not in the side bar
let adminCopies = null;  // the line that says when the last copy was made (read when the menu opens, not at every redraw)
let adminRestore = null;  // { pick, go }: the list of copies and its button, filled with that line
let restoreChoice = "";  // the copy picked in the list, kept while the menu is drawn again
let backupState = { phase: "idle", text: "" };  // idle | running | done | failed: the menu is drawn from it (it is redrawn while a copy is made), and so is the icon
let backupTimer = 0;
function setBackup(phase, text = "") {
  backupState = { phase, text };
  clearTimeout(backupTimer);
  if (phase === "done" || phase === "failed") backupTimer = setTimeout(() => setBackup("idle"), 9000);  // the tick stays a few seconds; the button is free all the time but while it runs
  const top = $("#admin-top");
  if (top) { top.classList.toggle("busy", phase === "running"); top.classList.toggle("done", phase === "done"); top.classList.toggle("bad", phase === "failed"); }
  drawAdmin();
}
let databaseOpen = false;  // the Database part of the menu stays as it is while the menu is drawn again (a copy being made redraws it)
function drawAdmin() {
  const box = $("#admin-items");
  if (!box) return;
  const o = app.overview, shut = () => { const d = $("#admin-menu"); if (d) d.open = false; };
  const phase = backupState.phase;
  adminCopies = el("div", { class: "hint admin-copy" }, "…");
  const label = phase === "running" ? [el("span", { class: "spin", "aria-hidden": "true" }), " Backing up the library…"]
    : phase === "done" ? [el("span", { class: "tick" }, "\u2713"), " " + (backupState.text || "Backup done")]
    : phase === "failed" ? [el("span", { class: "cross" }, "\u2717"), " " + (backupState.text || "The backup did not finish")]
    : ["\u2B07 Back up the library now"];
  // the way back to a copy: always there, grey while there is no copy (or the server is read-only)
  const pick = el("select", { class: "admin-restore-pick", "aria-label": "the copy to restore", disabled: true, onchange: e => { restoreChoice = e.target.value; } }, el("option", { value: "" }, "No copy yet"));
  const go = el("button", { type: "button", class: "admin-restore", disabled: true,
    title: canDelete() ? "Put the library back as the chosen copy has it. The library as it is now is copied first" : "Read-only server: `api.allow_changes` lets you do this",
    onclick: () => restoreBackup(pick.value, pick.options[pick.selectedIndex].textContent) }, "\u2B06 Restore this copy\u2026");
  adminRestore = { pick, go };
  const database = el("details", { class: "admin-sub", ...(databaseOpen ? { open: "" } : {}) }, el("summary", {}, "\u26C1 Database"),
    el("div", { class: "admin-sub-body" }, adminCopies,
      // (the menu stays open: the button is where the wheel, then the tick, are seen)
      el("button", { type: "button", class: "admin-backup " + phase, disabled: phase === "running" || !canChange(), "aria-live": "polite",
        title: canChange() ? "Make a copy of the library file now (checked before it is kept; nothing of the library changes). You can make another one just after" : "Read-only server: `api.allow_changes` lets you do this",
        onclick: () => backupNow() }, ...label),
      el("div", { class: "admin-restore-box" }, pick, go)));
  database.addEventListener("toggle", () => { databaseOpen = database.open; if (database.open) loadCopies(); });
  box.replaceChildren(database,
    el("a", { href: "#/settings", onclick: shut }, "\u2699 Settings"),
    el("a", { href: "#/paths", onclick: shut }, "\u21C6 Paths"),
    ...(o && o.login_required ? [el("button", { type: "button", class: "danger-item", onclick: () => { shut(); logout(); } }, "\u238B Log out")] : []));
  if (databaseOpen) loadCopies();
}
function loadCopies() {
  const line = adminCopies, restore = adminRestore;
  if (!line) return;
  const when = at => new Date(at * 1000).toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
  api("/api/backups").then(b => {
    const last = b.copies[0];
    line.className = "hint admin-copy" + (b.error ? " warn" : "");
    line.replaceChildren(...[last ? `Last copy: ${when(last.at)} (${size(last.size)}); ${b.copies.length} kept in ${b.folder}` : `No copy yet in ${b.folder}`,
      b.error ? el("div", {}, "The last try failed: " + b.error) : null, b.enabled ? null : el("div", {}, "backup.enabled is false: none is made by itself")].filter(Boolean));  // (a null child prints "null")
    if (!restore || !last) return;
    restore.pick.replaceChildren(...b.copies.map(c => el("option", { value: c.name }, `${when(c.at)} (${size(c.size)})`)));
    if (b.copies.some(c => c.name === restoreChoice)) restore.pick.value = restoreChoice;  // else the newest
    restore.pick.disabled = restore.go.disabled = !canDelete();
  }).catch(() => line.replaceChildren("The copies could not be listed"));
}
async function backupNow() {
  if (!canChange()) { toast("Read-only server: `api.allow_changes` lets you do this."); return; }
  if (backupState.phase === "running") return;
  let job;
  try { job = await api("/api/jobs", { method: "POST", body: { command: "backup", queue: true, preview: false } }); } catch (e) { setBackup("failed", e.message); alert(e.message); return; }
  setBackup("running");
  {
    const now = await waitForJob(job.id, { every: n => n < 15 ? 1000 : 3000, looks: 1800 });  // a copy of a big library takes a minute or two: looked at every second at first, then every three
    if (!now) { setBackup("idle"); return; }
    const said = (now.lines || []).map(l => String(l).replace(/\x1b\[[0-9;]*m/g, "").trim()).filter(Boolean).pop();  // what `bdnex backup` said: the copy made, or why none
    const text = (said || "").replace(/^\S+\s+/, "").replace(/^done\s+/, "Copy made: ").replace(/\s*\[[a-z ]+\]\s*$/, "");  // (without its leading mark and the reason in brackets)
    toast(now.status === "done" ? (said || "Backup done.") : `The backup did not finish (${now.status}): ${said || "see the Tasks page"}.`);
    setBackup(now.status === "done" ? "done" : "failed", text);
    loadCopies();
  }
}
async function restoreBackup(name, label) {
  if (!name || !canDelete()) return;
  const menu = $("#admin-menu"); if (menu) menu.open = false;
  if (!(await askYes(`Put the library back as it was in the copy of ${label}?\n\nWhat changed in the library since then (matches, confirmations, edits) is no longer in it. Your comic files are not touched. The library as it is now is copied first, so you can come back.`, "Restore", true))) return;
  let job;
  try { job = await api("/api/jobs", { method: "POST", body: { command: "restore", backup: name, queue: true, preview: false } }); } catch (e) { alert(e.message); return; }
  toast("Restoring the copy… (it waits for the tasks that are running)");
  {
    const now = await waitForJob(job.id, { every: 1500, looks: Infinity });
    if (!now) { alert("The restore could not be followed: see the Tasks page."); return; }
    const said = (now.lines || []).map(l => String(l).replace(/\x1b\[[0-9;]*m/g, "").trim()).filter(Boolean).pop();
    if (now.status !== "done") { alert(`The restore did not finish: ${said || "see the Tasks page"}`); return; }
    alert(said || "The library was restored.");
    location.reload();  // everything on the page was read from the library as it was
  }
}
// a menu left open closes when you press elsewhere
document.addEventListener("click", e => { const d = $("#admin-menu"); if (d && d.open && !d.contains(e.target)) d.open = false; });

async function logout() {
  try { await fetch("/api/logout", { method: "POST", headers: { "X-Requested-With": "bdnex" } }); } catch (e) { /* the page reloads anyway */ }
  location.reload();
}
async function checkUpdate() {
  try {
    const u = await api("/api/update");
    app.update = u;
    const link = $("#update");
    if (link && u && u.newer) { link.textContent = `v${u.newer.version} available`; link.href = u.newer.url; link.title = `A newer bdnex release: v${u.newer.version} (click for what is new)`; link.hidden = false; }
    else if (link) link.hidden = true;
  } catch (e) { /* no answer: the note keeps what it said */ }
}

function notesOf(text) {  // GitHub's release notes (markdown) as plain paragraphs: shown with textContent, never as HTML
  return text.split("\n").map(line => {
    const head = /^#{1,6}\s+(.*)$/.exec(line), plain = line.replace(/\*\*/g, "").replace(/`/g, "");
    return head ? el("h4", {}, head[1].replace(/\*\*/g, "")) : plain.trim() ? el("p", {}, plain.replace(/^\s*[-*]\s+/, "• ")) : null;
  }).filter(Boolean);
}

async function releasesDialog() {
  const dialog = el("dialog", { class: "ask releases", "aria-label": "bdnex releases" });
  const body = el("div", {}, el("p", { class: "hint" }, "Asking GitHub..."));
  dialog.append(el("button", { class: "d-close", "aria-label": "close", onclick: () => dialog.close() }, "×"), el("h2", {}, "bdnex releases"), body);
  dialog.addEventListener("close", () => dialog.remove());
  document.body.append(dialog);
  dialog.showModal();
  let u = null;
  try { u = await api("/api/update"); app.update = u; } catch (e) { /* said below */ }
  const here = (u && u.current) || (app.overview && app.overview.build && app.overview.build.version) || "";
  const all = "https://github.com/lbesnard/bdnex/releases";
  const links = el("p", { class: "row" }, el("a", { href: all, target: "_blank", rel: "noopener noreferrer" }, "All releases on GitHub"), el("a", { href: "https://github.com/lbesnard/bdnex/blob/main/CHANGELOG.md", target: "_blank", rel: "noopener noreferrer" }, "Full changelog"));
  if (!u || !u.enabled || !u.releases.length) {
    body.replaceChildren(el("p", {}, `This is bdnex ${here}.`),
      el("p", { class: "hint" }, !u ? "The server did not answer." : !u.enabled ? "Looking for new releases is off (api.check_updates in the settings)." : "GitHub did not list any release (no network, or a limit): it is asked again within the hour."), links);
    return;
  }
  const status = u.newer ? el("p", {}, el("strong", {}, `v${u.newer.version} is available`), ` (this is ${here}). `, el("a", { href: u.newer.url, target: "_blank", rel: "noopener noreferrer" }, "Open it on GitHub"))
    : el("p", {}, `This is bdnex ${here}: the latest release.`);
  body.replaceChildren(status, ...u.releases.map(r => el("details", { class: "release", open: r.newer },
    el("summary", {}, el("strong", {}, "v" + r.version), r.date ? el("span", { class: "hint" }, " · " + r.date) : null, r.current ? el("span", { class: "tag" }, "you are here") : null, r.newer ? el("span", { class: "tag new" }, "new") : null),
    el("div", { class: "notes" }, ...(r.notes.trim() ? notesOf(r.notes) : [el("p", { class: "hint" }, "No notes.")]), el("p", {}, el("a", { href: r.url, target: "_blank", rel: "noopener noreferrer" }, "On GitHub"))))), links);
}

function drawMode() {
  const o = app.overview;
  if (o && !app.firstRunAsked) {  // an empty library, once per page load, unless it was closed before: the Overview's card opens it again
    app.firstRunAsked = true;
    let skipped = false;
    try { skipped = localStorage.getItem(FIRST_RUN_KEY) === "1"; } catch (e) { /* storage may be blocked */ }
    if (o.files === 0 && !o.busy && !skipped) firstRun();
  }
  if (o && !app.updateAsked) {  // after the page is drawn: a slow or missing answer changes nothing; then again every 10 minutes (the server looks at GitHub once an hour)
    app.updateAsked = true;
    checkUpdate();
    setInterval(checkUpdate, 10 * 60 * 1000);
    for (const id of ["#update", "#build"]) { const a = $(id); if (a) a.addEventListener("click", e => { e.preventDefault(); releasesDialog(); }); }
  }
  const stamp = $("#build");
  if (stamp && o && o.build) { stamp.textContent = o.build.label; stamp.title = o.build.commit ? `bdnex ${o.build.version}, ${o.build.ahead ? o.build.ahead + " commit(s) after it, " : ""}commit ${o.build.commit}${o.build.dirty ? " (with changes not committed)" : ""}` : `bdnex ${o.build.version}`; }
  drawUndo(o);
  drawAdmin();
  $("#mode").replaceChildren(...[o ? el("b", { class: o.allow_changes ? "on" : "" }, o.allow_changes ? "changes allowed" : "read-only") : null,
    o && o.watch && o.watch.enabled ? el("div", { title: "Settings: watch.enabled" }, `watching the sources every ${o.watch.every} min`) : null,
    o && o.busy ? el("div", { class: "busy-note" }, "a job is running" + (o.queued ? `, ${o.queued} waiting` : ""),
      ...(o.running || []).map(j => el("div", { class: "hint" }, el("a", { href: "#/tasks?job=" + j.id }, `#${j.id} ${j.label}`), ` · running for ${lastedFor(j.started)}`, j.asking ? " · waiting for your answer" : "",
        j.progress ? ` · file ${j.progress.replace("/", " of ")}` : j.last ? " · " + j.last.slice(0, 90) : "",
        j.progress ? el("progress", { class: "task-progress", max: Number(j.progress.split("/")[1]), value: Number(j.progress.split("/")[0]),
          "aria-label": `file ${j.progress.replace("/", " of ")}` }) : null))) : null,
    o && "Notification" in window && window.isSecureContext && Notification.permission === "default"
      ? el("div", {}, el("button", { onclick: () => Notification.requestPermission().then(drawMode) }, "Notify me when a question waits")) : null,
    null].filter(Boolean));
}
async function route() {
  if (skipRoute) { skipRoute = false; return; }  // our own history.back() after the album popup closed
  const [path, query] = location.hash.slice(2).split("?");
  const id = (path || "overview").split("/")[0];
  const album = id === "albums" ? (path.split("/")[1] || "") : "";
  if (albumOpen !== null && album !== albumOpen) { albumOpen = null; albumPushed = false; $("#dialog").close(); }  // Back / another address: the popup goes
  const params = new URLSearchParams(query || "");
  if (id === "albums" && !album) {  // the albums page is the Library with a search: `#/albums?q=…` links open it (`#/albums/12`, an album's popup, opens over the Library)
    const q = params.get("q");
    history.replaceState(null, "", "#/library" + (q ? "?q=" + encodeURIComponent(q) : ""));
    return route();
  }
  if (id === "files") {  // the old Files page is gone (the Library lists the same files): its links and bookmarks open the Library
    const q = params.get("q");
    history.replaceState(null, "", "#/library" + (q ? "?q=" + encodeURIComponent(q) : ""));
    return route();
  }
  const entry = VIEWS[id === "albums" ? "library" : id] || VIEWS.overview;
  if ((id === "library" || id === "imports") && typeof libraryRestore === "function" && libraryRestore(params)) { drawNav(); return; }  // Back / Forward inside the Library
  following += 1; if (stopFollowKeys) stopFollowKeys(); drawToken += 1;  // leaving a job's page: its polling and its keys end with it
  drawNav(); loading();
  try {  // a link such as #/albums?q=series:nains or #/series?name=nains opens the view already filtered
    if (id === "albums") {
      // #/albums/12: the album's popup over the list. It does not need the list, so both are asked at once: the popup used to wait for the whole Library
      // (the tree, the filters, the files) to be drawn behind it, seconds on a big library on a small server
      const wanted = /^\d+$/.test(album);
      const early = wanted && albumOpen !== album ? albumDialog(Number(album)) : null;
      if (early) early.catch(() => {});  // (its error is shown below, once the list is in; until then it must not be reported twice)
      await entry.draw(new URLSearchParams());
      if (early) await early;
      else if (wanted && albumOpen !== album) await albumDialog(Number(album));  // (a Save closes the popup and draws the list again: this shows the album again with its new values)
    }
    else if (id === "series") await entry.draw(params.get("name") || "", params.get("missing") === "1");
    else if (id === "people") await entry.draw(params.get("q") || "");
    else if (id === "tasks") await entry.draw(params.get("job"));
    else if (id === "library" || id === "imports") await entry.draw(params);
    else await entry.draw();
  } catch (e) { failure(e); }
  window.scrollTo(0, 0);
  syncSearch(id, params);
}
// The drop-down under the search box: series, albums and people whose name looks like what is typed, from the server's in-memory names (a few ms a key).
// A request waits 120 ms after the last key and an older one is cancelled, so a fast typist sends few and never sees a late answer over a newer one.
// Enter with nothing chosen is the search as before; a query with a field (`series:nains`) or a quote is the query language's, with no suggestions.
// `scope()` (the Imports and Trash pages): only the names of what that page lists, with its file names too; `pick(query)` then puts the choice in that page's own search
// (the box of the top of the page goes to the Library). Without them: every name of the library, and a choice opens its page.
function suggestions(form, box, { scope = null, pick = null } = {}) {
  const list = el("div", { class: "suggest", role: "listbox", "aria-label": "suggestions" });
  list.hidden = true;
  form.append(list);
  let rows = [], at = -1, timer = 0, ctl = null, asked = "";
  const close = () => { clearTimeout(timer); if (ctl) ctl.abort(); ctl = null; asked = ""; list.hidden = true; list.replaceChildren(); rows = []; at = -1; box.setAttribute("aria-expanded", "false"); };
  const mark = n => { at = n; [...list.querySelectorAll(".s-row")].forEach((node, i) => node.classList.toggle("on", i === at)); };
  const open = row => { const href = row.href, query = row.query; close(); if (pick) { pick(query); return; } box.blur(); location.hash = href; };
  const draw = data => {
    rows = [];
    const groups = [["series", "Series", x => `series:=${quoted(x.label)}`, null], ["albums", "Albums", x => `title:=${quoted(x.label)}`, x => "#/albums/" + x.id],
      ["people", "People", x => `author:=${quoted(x.label)}`, null], ["files", "Files", x => `filename:=${quoted(x.label)}`, null]];
    const nodes = [];
    for (const [key, title, query, address] of groups) {
      if (!(data[key] || []).length) continue;
      nodes.push(el("div", { class: "s-head" }, title));
      for (const x of data[key]) {
        const row = { query: query(x), href: (address || (() => libraryHref(query(x))))(x) }, n = rows.length;
        rows.push(row);
        const node = el("a", { class: "s-row", role: "option", href: row.href }, el("span", { class: "s-label" }, x.label), x.note ? el("small", { class: "hint" }, " " + x.note) : null,
          x.missing ? el("span", { class: "s-missing", role: "img", title: "Not in your collection: the library knows this album, but holds no file of it", "aria-label": "missing from the collection" }) : null);
        node.addEventListener("mousedown", e => e.preventDefault());  // (the box keeps the focus: a click is not a blur that closes the list first)
        node.addEventListener("click", e => { e.preventDefault(); open(row); });
        node.addEventListener("mousemove", () => { if (at !== n) mark(n); });
        nodes.push(node);
      }
    }
    list.replaceChildren(...nodes);
    at = -1;
    list.hidden = !rows.length;
    box.setAttribute("aria-expanded", String(!!rows.length));
  };
  const ask = async text => {
    if (ctl) ctl.abort();
    ctl = new AbortController();
    asked = text;
    try {
      const data = await apiCall("/api/suggest", { params: { q: text, scope: scope ? scope() : "" }, signal: ctl.signal });
      if (asked === text && box.value.trim() === text && document.activeElement === box) draw(data);
    } catch (e) { /* cancelled by the next key, or the server said no: the search box simply has no list */ }
  };
  box.setAttribute("aria-autocomplete", "list");
  box.addEventListener("input", () => {
    clearTimeout(timer);
    const text = box.value.trim();
    if (text.length < 2 || /[:"]/.test(text)) { close(); return; }
    timer = setTimeout(() => ask(text), 120);
  });
  box.addEventListener("keydown", e => {
    if (list.hidden || !rows.length) return;
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      mark(e.key === "ArrowDown" ? (at + 1) % rows.length : (at <= 0 ? rows.length - 1 : at - 1));
      const on = list.querySelector(".s-row.on"); if (on) on.scrollIntoView({ block: "nearest" });
    } else if (e.key === "Enter" && at >= 0) { e.preventDefault(); open(rows[at]); }
    else if (e.key === "Escape") close();
  });
  box.addEventListener("blur", () => close());
  form.addEventListener("submit", close);
}
// The search box at the top of every page is the Library's search: Enter opens the Library on that query (`#/library?q=…`), and the box shows the query
// the Library has now (empty on another page). `/` jumps to it, outside a field.
function syncSearch(id, params) {
  const box = $("#global-q");
  if (box && document.activeElement !== box) box.value = (id === "library" || id === "albums") ? (params.get("q") || "") : "";
  showClear();
}
// The little cross in the search box: there only when there is something to clear.
function showClear() { const clear = $("#global-clear"), box = $("#global-q"); if (clear && box) clear.hidden = box.value === ""; }
{
  const form = $("#global-search"), box = $("#global-q");
  form.addEventListener("submit", e => {
    e.preventDefault();
    const q = box.value.trim();
    location.hash = "#/library" + (q ? "?q=" + encodeURIComponent(q) : "");
    box.blur();
  });
  box.addEventListener("keydown", e => { if (e.key === "Escape") box.blur(); });
  box.addEventListener("input", showClear);
  $("#global-clear").addEventListener("click", () => {
    box.value = ""; showClear(); box.focus();
    box.dispatchEvent(new Event("input", { bubbles: true }));  // (the suggestions go away)
    if (/^#\/(library|albums)\?q=/.test(location.hash)) location.hash = "#/library";  // the search the Library shows is cleared too
  });
  suggestions(form, box);
  document.addEventListener("keydown", e => {
    if (e.key !== "/" || e.ctrlKey || e.metaKey || e.altKey || /^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement.tagName) || document.activeElement.isContentEditable) return;
    e.preventDefault(); box.focus(); box.select();
  });
}
window.addEventListener("hashchange", route);
// the browser's own history: the same as its back and forward buttons, for a page opened as an app or on a phone
// the menu on the left slides away to give the page the whole width; the choice is kept
(function sideToggle() {
  const shell = $("#shell"), btn = $("#side-toggle");
  if (!shell || !btn) return;  // an older cached page without the button must not stop the rest of the script
  const set = (hidden) => {
    shell.classList.toggle("collapsed", hidden);
    btn.textContent = hidden ? "\u203a" : "\u2039";
    const label = hidden ? "Show the menu" : "Hide the menu";
    btn.title = label; btn.setAttribute("aria-label", label); btn.setAttribute("aria-expanded", String(!hidden));
  };
  let hidden = false;
  try { hidden = localStorage.getItem("bdnex.sidehidden") === "1"; } catch (e) { /* storage may be blocked */ }
  set(hidden);
  btn.addEventListener("click", () => {
    hidden = !hidden; set(hidden);
    try { localStorage.setItem("bdnex.sidehidden", hidden ? "1" : "0"); } catch (e) { /* ignore */ }
  });
})();
// on a phone the menu is a list that drops down from the top bar
(function navToggle() {
  const btn = $("#nav-toggle");
  if (!btn) return;
  const set = open => { document.body.classList.toggle("nav-open", open); btn.setAttribute("aria-expanded", String(open)); };
  btn.addEventListener("click", () => set(!document.body.classList.contains("nav-open")));
  window.addEventListener("hashchange", () => set(false));
  document.addEventListener("keydown", e => { if (e.key === "Escape") set(false); });
})();
$("#go-back").addEventListener("click", () => history.back());
$("#go-forward").addEventListener("click", () => history.forward());
(async () => {
  try { app.overview = await api("/api/overview"); } catch (e) { /* the view shows it */ }
  // library.js is a second script: on a slow link the first route (#/library) must not run before it has loaded ("drawLibrary is not defined")
  if (document.readyState !== "complete") await new Promise(done => window.addEventListener("load", done, { once: true }));
  drawNav(); drawMode(); route();
})();

// ---------------------------------------------------------------- every table of a page
// Its header stays in view while the rows scroll under it (below whatever already sticks at the top of the window), and Shift + the mouse wheel
// scrolls a wide table sideways, as two fingers on a trackpad do.
(() => {
  const view = document.querySelector("#view");
  if (!view) return;
  const covered = () => {  // how far down the window the sticky bars reach
    let top = 0;
    for (const bar of document.querySelectorAll(".lib-bar, .dup-bar, .side, .work-slot")) {
      const box = bar.getBoundingClientRect();
      if (!box.height || box.width < window.innerWidth / 3 || getComputedStyle(bar).position !== "sticky") continue;
      if (box.top <= 60 && box.bottom > top && box.height < window.innerHeight / 2) top = box.bottom;
    }
    return top;
  };
  let asked = false;
  const place = () => {
    asked = false;
    let top = null;
    for (const table of view.querySelectorAll("table")) {
      const head = table.tHead;
      if (!head || table.closest("dialog")) continue;
      const box = table.getBoundingClientRect();
      if (top === null) top = covered();
      const y = Math.round(Math.min(top - box.top, box.height - head.offsetHeight * 2));
      if (box.height && y > 0) { head.style.setProperty("--head-y", y + "px"); head.classList.add("head-follows"); }
      else if (head.classList.contains("head-follows")) { head.classList.remove("head-follows"); head.style.removeProperty("--head-y"); }
    }
  };
  const later = () => { if (!asked) { asked = true; requestAnimationFrame(place); } };
  window.addEventListener("scroll", later, { passive: true });
  window.addEventListener("resize", later);
  new MutationObserver(later).observe(view, { childList: true, subtree: true });
  document.addEventListener("wheel", e => {
    if (!e.shiftKey || e.ctrlKey || e.defaultPrevented) return;
    for (let box = e.target instanceof Element ? e.target : null; box; box = box.parentElement) {
      if (box.scrollWidth <= box.clientWidth + 1 || !/auto|scroll/.test(getComputedStyle(box).overflowX)) continue;
      if (!box.querySelector("table") && !box.closest("table")) return;
      const step = (e.deltaY || e.deltaX) * (e.deltaMode === 1 ? 32 : e.deltaMode === 2 ? box.clientWidth : 1);
      box.scrollLeft += step; e.preventDefault();
      return;
    }
  }, { passive: false });
})();
