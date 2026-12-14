// The author popup: what you have of one author's work and what you lack. It opens at once from the library's own credits; the author's page on the
// site (their series) is read by a task when it was never read (a spinner shows while it runs), then kept: the next opening is instant.
// Everything from the server goes through textContent (el), never innerHTML.
(() => {
  const STATES = { complete: ["ok", "complete"], missing: ["warn", null], unread: ["", "volumes not read yet"], absent: ["", "not in your library"] };
  const FILTERS = [["all", "All the French series"], ["missing", "Missing volumes"], ["absent", "Not in your library"], ["unread", "Volumes not read yet"], ["every", "Everything the page lists"]];
  const ROLE_WORDS = { Writer: "writer", Penciller: "penciller", Colorist: "colorist", Letterer: "letterer", CoverArtist: "cover", Inker: "inker", Other: "other" };

  async function authorDialog(personId, options = {}) {
    const dialog = $("#dialog");
    const body = el("div", { class: "author-popup" });
    dialog.replaceChildren(...[el("button", { class: "d-close", "aria-label": "close", onclick: () => dialog.close() }, "×"),
      options.back ? el("button", { type: "button", class: "d-back", onclick: options.back }, "‹ back") : null, body].filter(Boolean));
    if (!dialog.open) dialog.showModal();
    let filter = "all", reading = 0;

    const owned = data => Object.entries(data.owned || {}).map(([role, n]) => `${n} as ${ROLE_WORDS[role] || role.toLowerCase()}`).join(" · ");

    async function load() {
      const data = await api(`/api/people/${personId}/author`);
      draw(data);
      return data;
    }

    // Read the page with a task (the site is reached through your page fetcher: seconds), following it until it ends, then draw what came.
    async function read(data, refresh) {
      const me = ++reading;
      draw(data, "Reading their page on the site…");
      try {
        const job = await api("/api/jobs", { method: "POST", body: { command: "author-read", preview: false, queue: true, person: personId, refresh: !!refresh } });
        for (let waited = 0; waited < 900; waited++) {  // (a task ahead of it in the queue may run a while)
          await new Promise(r => setTimeout(r, 1000));
          if (me !== reading || !dialog.open) return;
          const state = await api(`/api/jobs/${job.id}`, { params: { after: "0" } });
          if (state.status === "running" || state.status === "queued") continue;
          const fresh = await api(`/api/people/${personId}/author`);
          if (state.status !== "done" || !fresh.page) {
            const last = (state.output || []).filter(Boolean).slice(-1)[0] || "";
            draw(fresh, null, "Their page could not be read" + (last ? `: ${last}` : "") + ". It stays as it was; try again later.", job.id);
          } else draw(fresh);
          return;
        }
      } catch (err) {
        if (me === reading) draw(data, null, err.message);
      }
    }

    function draw(data, busy, problem, jobId) {
      const page = data.page, summary = data.summary;
      const head = el("div", { class: "author-head" }, el("h2", { style: "margin:0" }, data.name),
        ...(data.url ? [el("a", { href: safeUrl(data.url), target: "_blank", rel: "noopener", class: "hint" }, "page on the site ↗")] : []));
      const facts = [owned(data) ? "You have: " + owned(data) : "None of their albums has a file yet",
        page && page.roles.length ? page.roles.join(", ") : null, page && page.born ? page.born : null, page && page.activity ? `active ${page.activity}` : null].filter(Boolean);
      const children = [head, el("p", { class: "hint" }, facts.join("  ·  "))];  // (a null child would print as "null": everything pushed is a node)
      if (busy) children.push(el("p", { class: "author-busy", role: "status" }, el("span", { class: "spin", "aria-hidden": "true" }), " " + busy));
      if (problem) children.push(el("p", { class: "hint warn" }, problem + " ", jobId ? el("a", { href: "#/tasks?job=" + jobId }, "See the task") : null));
      if (!page && !busy) {
        if (!data.can_read) children.push(el("p", { class: "hint" }, "The library has no id for this author on the site (their name did not come from an album page), so there is no page to read."));
        else if (!canChange()) children.push(el("p", { class: "hint" }, "Their page on the site was not read yet. Turn on `api.allow_changes` and open this again: the page is read once and kept."));
        else children.push(el("button", { type: "button", class: "primary", onclick: () => read(data, false) }, "Read their page on the site"));
      }
      if (page) {
        const sm = summary;
        children.push(el("p", {}, `${sm.series} main series: `, el("b", {}, `${sm.complete} complete`), `, ${sm.missing} with missing volumes (${sm.volumes_missing} in all), ${sm.unread} to read, ${sm.absent} not in your library.`),
          el("div", { class: "row author-tools" },
            el("select", { "aria-label": "which series", onchange: e => { filter = e.target.value; draw(data, busy, problem, jobId); } },
              FILTERS.map(([v, t]) => el("option", { value: v, selected: v === filter }, t))),
            el("span", { class: "hint" }, "page read " + (page.fetched || "?") + " "),
            ...(canChange() && data.can_read ? [el("button", { type: "button", title: "Read their page on the site again", onclick: () => read(data, true) }, "Refresh")] : [])),
          seriesTable(data));
      }
      body.replaceChildren(...children);
    }

    function seriesTable(data) {
      const keep = s => filter === "every" ? true : s.group === "main" && s.child_of == null && s.language === "fr"
        && (filter === "all" || s.state === filter);
      const rows = data.series.filter(keep);
      if (!rows.length) return el("p", { class: "hint" }, "Nothing in this list.");
      const order = { missing: 0, unread: 1, absent: 2, complete: 3 };
      rows.sort((a, b) => order[a.state] - order[b.state] || (b.missing || 0) - (a.missing || 0) || a.name.localeCompare(b.name));
      const out = [];
      for (const s of rows) {
        const [tone, words] = STATES[s.state];
        const detail = el("tr", { class: "author-detail", hidden: true }, el("td", { colspan: 4 }));
        const open = s.library_id != null && s.state !== "absent";
        const name = open
          ? el("button", { type: "button", class: "linklike", "aria-expanded": "false", title: "Show the volumes", onclick: async e => {
              const box = detail.firstChild;
              if (detail.hidden) { box.replaceChildren(await seriesVolumes(s.library_id, () => 0)); detail.hidden = false; e.currentTarget.setAttribute("aria-expanded", "true"); }
              else { detail.hidden = true; e.currentTarget.setAttribute("aria-expanded", "false"); }
            } }, s.name)
          : s.url ? el("a", { href: safeUrl(s.url), target: "_blank", rel: "noopener", title: "The series' page on the site" }, s.name + " ↗") : el("span", {}, s.name);
        out.push(el("tr", {}, el("td", {}, name, ...(s.popular ? [el("span", { class: "hint", title: "Among the author's most collected series" }, " ★")] : []),
            ...(s.child_of ? [el("div", { class: "hint", style: "margin:0" }, `another edition of ${s.child_of}`)] : [])),
          el("td", { class: "hint" }, `${s.from || "?"}${s.to ? "–" + s.to : s.from ? "–" : ""}`),
          el("td", { class: "hint" }, s.roles.map(r => ROLE_WORDS[r] || r.toLowerCase()).join(", ") || "—"),
          el("td", {}, el("span", { class: "tag " + tone }, s.state === "missing" ? `missing ${s.missing}` : words), ...(s.owned ? [el("span", { class: "hint" }, ` ${s.owned} owned`)] : []))), detail);
      }
      return el("div", { class: "scroll" }, el("table", { class: "author-table" },
        el("thead", {}, el("tr", {}, ["Series", "Years", "Role", "You have"].map(h => el("th", {}, h)))), el("tbody", {}, out)));
    }

    try {
      const data = await load();
      // the first opening reads the page on its own: the person clicked to see what is missing (only when the server may change and the author is known)
      if (!data.page && data.can_read && canChange()) await read(data, false);
    } catch (err) {
      body.replaceChildren(el("p", { class: "hint warn" }, err.message));
    }
  }

  window.authorDialog = authorDialog;
})();
