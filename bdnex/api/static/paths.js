"use strict";
// The Paths page: the templates and rules that say where `bdnex move` puts files, with the result shown on your own library before anything is
// saved. Loaded after app.js (el, api, render, header, canChange...). Everything from the server goes through textContent.
(() => {
  const SERIES_BY_CATEGORY = "%ifdef{category,$category,Series}/$series/$series - T$volume:02 - $title";
  const COMICS_ONESHOTS = { match: "kind:oneshot category:comics", template: "Comics/OneShot/$title - $authors/$title - $authors" };

  // `kind:oneshot series:"les nains"` <-> ["kind:oneshot", "series:les nains"]: the terms of `bdnex ls`; a quoted part may hold spaces
  const splitTerms = text => (text.match(/(?:[^\s"']|"[^"]*"|'[^']*')+/g) || []).map(t => t.replace(/"([^"]*)"|'([^']*)'/g, (m, a, b) => a ?? b));
  const joinTerms = terms => terms.map(t => /\s/.test(t) ? t.replace(/^([^:\s]+:)(.*)$/, '$1"$2"') : t).join(" ");

  async function drawPaths() {
    const mine = ++drawToken;
    const saved = await api("/api/paths");
    if (mine !== drawToken) return;
    const state = { series: saved.series, oneshot: saved.oneshot, rules: saved.rules.map(r => ({ match: joinTerms(r.match), template: r.template })) };
    let focused = null, timer = 0, asked = 0;
    const errors = el("div", {}), result = el("div", {}), note = el("p", { class: "hint" });
    const body = () => ({ series: state.series, oneshot: state.oneshot,
      rules: state.rules.map(r => ({ match: splitTerms(r.match), template: r.template })) });

    const field = (label, key, hint) => {
      const input = el("input", { type: "text", value: state[key], spellcheck: "false", "aria-label": label,
        oninput: () => { state[key] = input.value; later(); }, onfocus: () => { focused = input; } });
      return el("label", { class: "f wide" }, el("span", {}, label), input, el("small", { class: "hint" }, hint));
    };
    const insert = text => {  // a variable chip: put it at the cursor of the box that was last used
      const input = focused || document.querySelector(".paths-page input[type=text]");
      if (!input) return;
      const at = input.selectionStart ?? input.value.length;
      input.value = input.value.slice(0, at) + text + input.value.slice(input.selectionEnd ?? at);
      input.focus(); input.setSelectionRange(at + text.length, at + text.length);
      input.dispatchEvent(new Event("input"));
    };
    const rulesBox = el("div", { class: "rules" });
    const drawRules = () => {
      rulesBox.replaceChildren(...(state.rules.length ? state.rules.map((rule, n) => el("div", { class: "rule" },
        el("b", {}, `Rule ${n + 1}`),
        el("label", { class: "f" }, el("span", {}, "when the album matches"), el("input", { type: "text", value: rule.match, spellcheck: "false",
          placeholder: "kind:oneshot category:comics", oninput: e => { rule.match = e.target.value; later(); } })),
        el("label", { class: "f" }, el("span", {}, "put it at"), el("input", { type: "text", value: rule.template, spellcheck: "false",
          placeholder: "Comics/OneShot/$title", onfocus: e => { focused = e.target; }, oninput: e => { rule.template = e.target.value; later(); } })),
        el("div", { class: "row" },
          el("button", { type: "button", disabled: n === 0, title: "Earlier: the first rule that matches wins", onclick: () => { state.rules.splice(n - 1, 0, state.rules.splice(n, 1)[0]); drawRules(); later(); } }, "↑"),
          el("button", { type: "button", disabled: n === state.rules.length - 1, title: "Later", onclick: () => { state.rules.splice(n + 1, 0, state.rules.splice(n, 1)[0]); drawRules(); later(); } }, "↓"),
          el("button", { type: "button", onclick: () => { state.rules.splice(n, 1); drawRules(); later(); } }, "Remove"))))
        : [el("p", { class: "hint" }, "No rule: every album uses the series or the one-shot template.")]));
    };
    const seriesField = field("Series albums", "series", "Where an album of a series goes (the file name included, without .cbz).");
    const oneshotField = field("One-shots", "oneshot", "Where a one-shot goes.");
    const chips = el("div", { class: "chips" }, saved.variables.map(v => el("button", { type: "button", class: "chip", title: `Put $${v} in the box you were typing in`,
      onclick: () => insert("$" + v) }, "$" + v)));

    const drawResult = r => {
      errors.replaceChildren(); result.replaceChildren();
      if (!r.ok) {
        errors.append(el("div", { class: "panel err", role: "alert" }, el("b", {}, "Fix these first"), el("ul", {}, r.errors.map(e => el("li", {}, el("b", {}, e.where + ": "), e.message)))));
        return;
      }
      const lines = [el("p", {}, el("b", {}, `${r.files} file(s)`), r.sampled ? ` (every ${Math.ceil(r.of / r.files)}th of ${r.of}: the shape is the same)` : "",
        ": ", el("b", {}, `${r.moves} would move`), `, ${r.stays} already there`, r.unplaced ? [", ", el("b", { class: "bad" }, `${r.unplaced} cannot be placed`)] : "", ".")];
      if (r.uses_category && r.no_category) {
        lines.push(el("p", { class: "hint warn" }, `${r.no_category} file(s) have no category yet: they use the part of your template that applies without one. `,
          "Set it in the Library: tick the files, ", el("b", {}, "Edit the N ticked…"), ", Category."));
      }
      const table = el("table", { class: "lib-table paths-table" }, el("thead", {}, el("tr", {}, ["Top folder", "Files", "Would move", "Examples"].map(h => el("th", {}, h)))),
        el("tbody", {}, r.folders.map(f => el("tr", {}, el("td", {}, el("b", {}, f.folder)), el("td", {}, String(f.files)), el("td", {}, String(f.moves)),
          el("td", { class: "ex" }, f.examples.length ? f.examples.map(x => el("div", {}, el("span", { class: "hint" }, x.from), " → ", el("code", {}, x.to))) : el("span", { class: "hint" }, "nothing moves"))))));
      result.append(el("div", { class: "panel" }, el("h3", {}, "Where the files would go"), lines, r.folders.length ? table : null,
        r.more_folders ? el("p", { class: "hint" }, `…and ${r.more_folders} more folder(s).`) : null,
        r.unplaced_examples.length ? el("div", {}, el("h4", {}, "Cannot be placed"), el("ul", {}, r.unplaced_examples.map(u => el("li", {}, el("code", {}, u.name), el("span", { class: "hint" }, " " + u.why))))) : null,
        el("p", { class: "hint" }, `Computed offline in ${r.seconds} s: nothing is written or moved.`)));
    };
    const check = async () => {
      const me = ++asked;
      note.textContent = "Working out where the files would go…";
      try {
        const r = await api("/api/paths/preview", { method: "POST", body: body() });
        if (me !== asked) return;
        note.textContent = ""; drawResult(r);
      } catch (e) { if (me === asked) { note.textContent = ""; errors.replaceChildren(el("div", { class: "panel err" }, e.message)); result.replaceChildren(); } }
    };
    function later() { clearTimeout(timer); timer = setTimeout(check, 700); }

    const save = async () => {
      if (!await askYes("Save these paths into your configuration file? No file is moved: `bdnex move` does that, with the new paths. The old file is kept as a .bak.", "Save the paths")) return false;
      try { await api("/api/paths", { method: "POST", body: body() }); note.className = "hint ok"; note.textContent = "Saved. The new paths apply now (bdnex move and the Library's “would go to”)."; }
      catch (e) { note.className = "hint err"; note.textContent = e.message; return false; }
    };
    const exampleButtons = el("div", { class: "row" }, el("span", { class: "hint" }, "Examples:"),
      el("button", { type: "button", title: "Albums with a category go to a folder of that name (Manga, Comics…); the others stay in Series", onclick: () => {
        state.series = SERIES_BY_CATEGORY; seriesField.querySelector("input").value = state.series; later(); } }, "Folder by category"),
      el("button", { type: "button", title: "A rule: one-shots whose category is comics go to Comics/OneShot", onclick: () => {
        state.rules.push({ ...COMICS_ONESHOTS }); drawRules(); later(); } }, "Add: Comics one-shots"));
    drawRules();
    render(...header("Paths", "Where `bdnex move` puts your files. Change a template or a rule and see where every file of your library would go, before saving. Nothing is moved here: the Tasks page runs `move`."),
      el("div", { class: "paths-page" },
        el("div", { class: "panel" }, el("h3", {}, "Templates"), seriesField, oneshotField,
          el("p", { class: "hint" }, "Click a variable to put it in the box you were typing in. ", el("code", {}, "%ifdef{category,$category,Series}"), " is “the category, or Series when there is none”; ",
            "the functions are ", saved.functions.map(f => "%" + f).join(", "), "."), chips, exampleButtons),
        el("div", { class: "panel" }, el("h3", {}, "Rules"),
          el("p", { class: "hint" }, "Other templates for some albums, first match wins. A rule matches with the terms of ", el("code", {}, "bdnex ls"), " (", el("code", {}, "kind:oneshot"), ", ", el("code", {}, "category:manga"), ", ", el("code", {}, "publisher:dargaud"), ", ", el("code", {}, "series:/^(a|b)$/"), "); all the terms must match."),
          rulesBox, el("div", { class: "row" }, el("button", { type: "button", onclick: () => { state.rules.push({ match: "", template: "" }); drawRules(); } }, "Add a rule"))),
        el("div", { class: "row" }, el("button", { type: "button", onclick: check }, "Check now"),
          el("button", { class: "primary", type: "button", disabled: !canChange(), busy: "Saving…", title: canChange() ? "" : "Read-only server: `api.allow_changes` lets you save", onclick: save }, "Save"),
          canChange() ? null : el("span", { class: "hint" }, "Read-only server: you can look, not save.")),
        note, errors, result));
    check();
  }

  // the page goes before Settings in the menu
  const settings = VIEWS.settings;
  delete VIEWS.settings;
  VIEWS.paths = { name: "Paths", icon: "⇆", async draw() { await drawPaths(); } };
  if (settings) VIEWS.settings = settings;
})();
