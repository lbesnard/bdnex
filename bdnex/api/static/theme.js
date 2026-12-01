"use strict";
// Day / night. No choice = follow the system (the CSS media query); a choice is kept in this browser and set on <html> before the page is
// drawn (this file is loaded in the head, so there is no flash of the other theme). The button cycles: system, day, night.
(function () {
  const KEY = "bdnex.theme", root = document.documentElement;
  // drawn, not glyphs: the half-moon and sun characters differ in size from one font to the next
  const PATHS = {
    auto: ["M12 3a9 9 0 1 0 0 18a9 9 0 0 0 0-18z", "M12 3v18a9 9 0 0 0 0-18z|fill"],
    light: ["M12 8a4 4 0 1 0 0 8a4 4 0 0 0 0-8z", "M12 2v3M12 19v3M2 12h3M19 12h3M4.9 4.9l2.1 2.1M17 17l2.1 2.1M4.9 19.1L7 17M17 7l2.1-2.1"],
    dark: ["M20 14.5A8.5 8.5 0 1 1 9.5 4a7 7 0 0 0 10.5 10.5z"],
  };
  const NS = "http://www.w3.org/2000/svg";
  const icon = mode => {
    const svg = document.createElementNS(NS, "svg");
    for (const [k, v] of Object.entries({ viewBox: "0 0 24 24", width: "20", height: "20", fill: "none", stroke: "currentColor", "stroke-width": "2", "stroke-linecap": "round", "stroke-linejoin": "round", "aria-hidden": "true" })) svg.setAttribute(k, v);
    for (const d of PATHS[mode]) { const path = document.createElementNS(NS, "path"); path.setAttribute("d", d.split("|")[0]); if (d.endsWith("|fill")) path.setAttribute("fill", "currentColor"); svg.append(path); }
    return svg;
  };
  const TITLES = { auto: "Theme: follows the system (click for day)", light: "Theme: day (click for night)", dark: "Theme: night (click for the system's)" };
  const ORDER = ["auto", "light", "dark"];
  const read = () => { try { const v = localStorage.getItem(KEY); return ORDER.includes(v) ? v : "auto"; } catch (e) { return "auto"; } };
  const apply = mode => { if (mode === "auto") root.removeAttribute("data-theme"); else root.setAttribute("data-theme", mode); };
  apply(read());
  document.addEventListener("DOMContentLoaded", () => {
    const btn = document.getElementById("theme-toggle");
    if (!btn) return;
    const draw = () => { const m = read(); btn.replaceChildren(icon(m)); btn.title = TITLES[m]; btn.setAttribute("aria-label", TITLES[m]); };
    btn.addEventListener("click", () => {
      const next = ORDER[(ORDER.indexOf(read()) + 1) % ORDER.length];
      try { if (next === "auto") localStorage.removeItem(KEY); else localStorage.setItem(KEY, next); } catch (e) { /* private mode: it lasts until the page closes */ }
      apply(next); draw();
    });
    draw();
  });
})();
