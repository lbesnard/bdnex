"use strict";
// The API keys, a panel of the Settings page: make one (it is shown once), see them, revoke one. Only a login or a `full` key gets here.
async function keysPanel() {
  const day = at => new Date(at * 1000).toLocaleDateString([], { dateStyle: "medium" }), box = el("div", {}), made = el("div", { hidden: true, class: "key-made", role: "status" });
  const WORDS = { read: "Read only", change: "Read and change", full: "Everything" };
  let data = await api("/api/keys");
  const again = async () => { data = await api("/api/keys"); draw(); };
  const revoke = async key => {
    if (!(await askYes(`Revoke “${key.name}”? Whatever uses this key stops working at once. It cannot be taken back: you would make a new key.`, "Revoke", true))) return;
    try { await api("/api/keys/" + key.id, { method: "DELETE" }); toast(`✓ “${key.name}” is revoked.`); } catch (e) { alert(e.message); }
    made.hidden = true; made.replaceChildren();
    await again();
  };
  const row = key => el("div", { class: "key-row" },
    el("div", { class: "key-what" }, el("b", {}, key.name), " ", el("span", { class: "tag" + (key.access === "full" ? " warn" : "") }, WORDS[key.access]), key.expired ? el("span", { class: "tag bad" }, "ended") : null,
      el("small", { class: "hint" }, `…${key.hint} · made ${day(key.created)} · ${key.used ? "last used " + day(key.used) : "never used"} · ` + (key.expires ? `${key.expired ? "ended" : "ends"} ${day(key.expires)}` : "no end"))),
    canManage() ? el("button", { type: "button", class: "danger", "aria-label": `Revoke ${key.name}`, onclick: () => revoke(key) }, "Revoke") : null);
  const name = el("input", { type: "text", maxlength: 60, required: true, autocomplete: "off", placeholder: "what will use it: tablet, script…" });
  const access = el("select", {}, data.access.map(a => el("option", { value: a.name }, WORDS[a.name]))), about = el("small", { class: "hint" });
  const tell = () => { about.textContent = data.access.find(a => a.name === access.value).what; };
  access.addEventListener("change", tell); tell();
  const days = el("select", {}, [["", "No end"], ["30", "30 days"], ["90", "90 days"], ["365", "1 year"]].map(([value, text]) => el("option", { value }, text)));
  const make = async e => {
    e.preventDefault();
    let key;
    try { key = await api("/api/keys", { method: "POST", body: { name: name.value, access: access.value, days: days.value ? Number(days.value) : null } }); } catch (err) { alert(err.message); return; }
    name.value = "";
    made.replaceChildren(el("p", {}, el("b", {}, `The key “${key.name}”. `), "Copy it now: it is not shown again."),
      el("div", { class: "row" }, el("code", { class: "key-value" }, key.key), el("button", { type: "button", class: "primary", onclick: () => copyText(key.key, "✓ The key is copied.") }, "Copy")));
    made.hidden = false;
    await again();
  };
  const field = (text, input, ...more) => el("label", { class: "key-field" }, el("span", {}, text), input, ...more);
  const form = el("form", { class: "key-form", onsubmit: make }, field("Name", name), field("It may", access, about), field("Ends after", days), el("button", { type: "submit", class: "primary" }, "Make a key"));
  function draw() { box.replaceChildren(...(data.items.length ? data.items.map(row) : [el("p", { class: "hint" }, "No API key yet.")])); }
  draw();
  return el("details", { class: "panel optsec keys" }, el("summary", {}, "API keys"),
    el("p", { class: "hint" }, ...rich("For a script, a reading app or your reverse proxy, instead of your password. It is sent as `Authorization: Bearer KEY`, or as the password of an app that asks for one (any user name). Each can be revoked alone.")),
    made, box, !data.login ? el("p", { class: "hint warn" }, ...rich("This server has no login, so it lets everybody in and a key would protect nothing: set `api.password` first."))
      : canManage() ? form : el("p", { class: "hint warn" }, ...rich("Making or revoking a key needs `api.allow_changes`.")));
}
