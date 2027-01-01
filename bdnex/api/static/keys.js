"use strict";
// The API keys, a panel of the Settings page: tick what one may do, make it (it is shown once), see them, revoke one. Only a login, or a key with that right, gets here.
async function keysPanel() {
  const day = at => new Date(at * 1000).toLocaleDateString([], { dateStyle: "medium" }), box = el("div", {}), made = el("div", { hidden: true, class: "key-made", role: "status" });
  const can = mayDo("keys:write");
  const HOW = { read: "Read", write: "Write" }, opds = location.origin + "/opds";
  let data = await api("/api/keys");
  const again = async () => { data = await api("/api/keys"); draw(); };
  const every = data.areas.flatMap(a => a.boxes.map(how => `${a.name}:${how}`));
  const inWords = rights => rights.length === every.length ? ["Everything"] : data.areas.map(a => {
    const has = a.boxes.filter(how => rights.includes(`${a.name}:${how}`));
    return has.length ? a.title + (a.boxes.length > 1 ? `: ${has.map(how => HOW[how].toLowerCase()).join(", ")}` : "") : null;
  }).filter(Boolean);
  const revoke = async key => {
    if (!(await askYes(`Revoke “${key.name}”? Whatever uses this key stops working at once. It cannot be taken back: you would make a new key.`, "Revoke", true))) return;
    try { await api("/api/keys/" + key.id, { method: "DELETE" }); toast(`✓ “${key.name}” is revoked.`); } catch (e) { alert(e.message); }
    made.hidden = true; made.replaceChildren();
    await again();
  };
  const row = key => el("div", { class: "key-row" },
    el("div", { class: "key-what" }, el("b", {}, key.name), key.expired ? el("span", { class: "tag bad" }, "ended") : null,
      el("div", { class: "key-tags" }, inWords(key.rights).map(text => el("span", { class: "tag" + (key.rights.includes("delete:write") && text === "Everything" ? " warn" : "") }, text))),
      el("small", { class: "hint" }, `…${key.hint} · made ${day(key.created)} · ${key.used ? "last used " + day(key.used) : "never used"} · ` + (key.expires ? `${key.expired ? "ended" : "ends"} ${day(key.expires)}` : "no end"))),
    can ? el("button", { type: "button", class: "danger", "aria-label": `Revoke ${key.name}`, onclick: () => revoke(key) }, "Revoke") : null);

  const name = el("input", { type: "text", maxlength: 60, required: true, autocomplete: "off", placeholder: "what will use it: tablet, script…" });
  const days = el("select", {}, [["", "No end"], ["30", "30 days"], ["90", "90 days"], ["365", "1 year"]].map(([value, text]) => el("option", { value }, text)));
  const ticks = new Map(), button = el("button", { type: "submit", class: "primary" }, "Make a key");
  const settle = () => {  // writing needs reading: its box is then ticked and held
    for (const [right, tick] of ticks) {
      const write = right.endsWith(":read") && ticks.get(right.replace(":read", ":write"));
      if (write) { if (write.checked) tick.checked = true; tick.disabled = write.checked; }
    }
    button.disabled = ![...ticks.values()].some(tick => tick.checked);
  };
  const choose = rights => { for (const [right, tick] of ticks) tick.checked = rights.includes(right); settle(); };
  const cell = (area, how) => {
    if (!area.boxes.includes(how)) return el("span", { class: "key-none" });
    const right = `${area.name}:${how}`, tick = el("input", { type: "checkbox", "aria-label": `${area.title}: ${HOW[how].toLowerCase()}`, disabled: !mayDo(right), onchange: settle });
    if (mayDo(right)) ticks.set(right, tick);  // (a key makes no key that may do more than itself)
    return el("label", { class: "tick" }, tick, area.boxes.length > 1 || how === "read" ? HOW[how] : "Allow");
  };
  const grid = el("div", { class: "key-areas", role: "group", "aria-label": "What the key may do" }, data.areas.map(area => el("div", { class: "key-area" },
    el("div", { class: "key-what" }, el("b", {}, area.title), el("small", { class: "hint" }, area.what)), cell(area, "read"), cell(area, "write"))));
  const presets = [["Reading app", ["opds:read"]], ["Read only", every.filter(r => r.endsWith(":read"))], ["Everything", every], ["None", []]];
  const make = async e => {
    e.preventDefault();
    let key;
    try { key = await api("/api/keys", { method: "POST", body: { name: name.value, rights: [...ticks].filter(([, tick]) => tick.checked).map(([right]) => right), days: days.value ? Number(days.value) : null } }); } catch (err) { alert(err.message); return; }
    name.value = "";
    made.replaceChildren(el("p", {}, el("b", {}, `The key “${key.name}”. `), "Copy it now: it is not shown again."),
      el("div", { class: "row" }, el("code", { class: "key-value" }, key.key), el("button", { type: "button", class: "primary", onclick: () => copyText(key.key, "✓ The key is copied.") }, "Copy")));
    made.hidden = false;
    made.scrollIntoView({ block: "nearest" });
    await again();
  };
  const field = (text, input) => el("label", { class: "key-field" }, el("span", {}, text), input);
  const form = el("form", { class: "key-form", onsubmit: make }, el("h3", {}, "New key"), el("div", { class: "key-fields" }, field("Name", name), field("Ends after", days)),
    el("div", { class: "row key-presets" }, el("span", { class: "hint" }, "Tick:"), presets.map(([text, rights]) => el("button", { type: "button", onclick: () => choose(rights) }, text))), grid, button);
  choose(["opds:read"]);
  function draw() { box.replaceChildren(...(data.items.length ? data.items.map(row) : [el("p", { class: "hint" }, "No API key yet.")])); }
  draw();
  return el("details", { class: "panel optsec keys" }, el("summary", {}, "API keys"),
    el("p", { class: "hint" }, ...rich("For a script, a reading app or your reverse proxy, instead of your password. It is sent as `Authorization: Bearer KEY`, or as the password of an app that asks for one. Each can be revoked alone.")),
    el("p", { class: "key-opds" }, el("b", {}, "Reading apps (OPDS): "), "address ", el("code", {}, opds), " ", el("button", { type: "button", onclick: () => copyText(opds) }, "Copy"), el("span", { class: "hint" }, " any user name, and the key as the password")),
    made, box, !data.login ? el("p", { class: "hint warn" }, ...rich("This server has no login, so it lets everybody in and a key would protect nothing: set `api.password` first."))
      : can ? form : el("p", { class: "hint warn" }, ...rich("Making or revoking a key needs `api.allow_changes`.")));
}
