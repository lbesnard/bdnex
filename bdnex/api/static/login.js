"use strict";
// The login form: no framework. A right login sets the session cookie, then the page loads.
const form = document.getElementById("form"), msg = document.getElementById("msg");
const go = form.querySelector("button[type=submit]"), label = go.textContent;
// A slow server (a phone on a weak link, a proxy) must not look broken: the button spins and says what it does until the page loads.
const waiting = on => { go.classList.toggle("spinning", on); go.disabled = on; go.textContent = on ? "Logging in…" : label; };
form.addEventListener("submit", async e => {
  e.preventDefault(); msg.textContent = ""; waiting(true);
  try {
    const res = await fetch("/api/login", { method: "POST", headers: { "Content-Type": "application/json", "X-Requested-With": "bdnex" },
      body: JSON.stringify({ username: document.getElementById("user").value, password: document.getElementById("pass").value,
        remember: document.getElementById("remember").checked }) });
    if (res.ok) {
      // A browser that does not keep the cookie would show this form again with no word: say it.
      const check = await fetch("/api/stats", { headers: { "X-Bdnex-Page": "1" } });
      if (check.ok) { location.replace("/"); return; }  // the button keeps spinning while the page loads
      msg.textContent = "The password is right, but this browser did not keep the login (cookies blocked?).";
      waiting(false); return;
    }
    let detail = res.statusText;
    try { detail = (await res.json()).detail || detail; } catch (err) { /* not JSON */ }
    msg.textContent = detail; waiting(false);
  } catch (err) { msg.textContent = "The server did not answer."; waiting(false); }
});

// The eye shows the password while it is pressed on, so a phone's keyboard typo can be seen.
const eye = document.getElementById("show-pass"), pass = document.getElementById("pass");
eye.addEventListener("click", () => {
  const show = pass.type === "password";
  pass.type = show ? "text" : "password";
  eye.setAttribute("aria-pressed", String(show));
  eye.title = eye.ariaLabel = show ? "Hide the password" : "Show the password";
});
