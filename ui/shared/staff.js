// Staff access. A staff page starts hidden (body.gated, with a #gate card in its place) and shows once the person is signed in with a staff
// or admin account (an admin also enters a two-step code). An employee can ask for staff access from the card. This only keeps the page away:
// the real lock is on the server and in the database.
// The emergency admin key (off unless ADMIN_API_KEY is set) is the way in when accounts cannot be used. It stays in this tab only.
// body[data-role="staff"] hides what only an admin may do (.admin-only). The Users menu link (data-users) shows for admin accounts, with the
// number of people waiting for access.

const staff = (() => {
  let ui = null; // the key dialog, built the first time it is needed
  let waiting = null; // the open dialog's answer: true once the server accepted the key, false if the person backed out
  let settle = null; // resolves `waiting`
  let whenOpen = null; // what a staff page runs each time it opens
  let askButton = null; // an employee's "Request staff access" button

  // Asks the server whether this is the emergency key, through the cheapest staff-only route (it reads one small file and changes nothing).
  // A plain fetch, not call(), so a wrong key can never sign the person out of their account.
  async function check(key) {
    try {
      const res = await fetch("/api/staff/evals/status", { headers: { "X-Admin-Key": key }, signal: AbortSignal.timeout?.(15_000) });
      return { ok: res.ok, status: res.status, body: await res.json().catch(() => ({})) };
    } catch {
      return { ok: false, status: 0, body: {} };
    }
  }

  function finish(accepted) {
    const resolve = settle;
    settle = waiting = null;
    if (ui.sheet.open) ui.sheet.close();
    resolve?.(accepted);
  }

  function build() {
    const input = el("input", "", { id: "staff-sheet-key", className: "field", type: "password", placeholder: "Paste the admin key...", required: true, autocomplete: "new-password", spellcheck: false });
    const note = el("p", "", { className: "form-note" });
    note.setAttribute("role", "status");
    const say = (text, tone = "") => Object.assign(note, { textContent: text, className: `form-note ${tone}`.trim() });
    const close = el("button", "", { type: "button" });
    close.setAttribute("aria-label", "Close");
    close.append(icon("close", "ms-xs"));
    const cancel = el("button", "Cancel", { type: "button", className: "btn btn-soft" });
    const submit = el("button", "Unlock", { type: "submit", className: "btn btn-primary" });
    const row = el("div", "", { className: "row" });
    row.append(cancel, submit);
    const form = el("form");
    form.append(el("p", "For emergencies only, when staff accounts cannot be used. The key is kept only in this browser tab."), el("label", "Emergency admin key", { htmlFor: input.id }), input, note, row);
    const bar = el("div", "", { className: "bar-title" });
    bar.append(el("span", "Emergency access", { id: "staff-sheet-title" }), close);
    const sheet = el("dialog", "", { className: "sheet" });
    sheet.setAttribute("aria-labelledby", "staff-sheet-title");
    sheet.append(bar, form);
    document.body.append(sheet);

    let busy = false;
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      const key = input.value.trim();
      if (!key || busy) return;
      busy = true;
      submit.setAttribute("aria-disabled", "true");
      say("Checking the key…");
      const reply = await check(key);
      busy = false;
      submit.setAttribute("aria-disabled", "false");
      if (!settle) return; // the dialog was closed while the server was answering
      if (!reply.ok) {
        say(problem(reply), "bad");
        input.select();
        return;
      }
      adminKey.set(key);
      finish(true);
    });
    cancel.addEventListener("click", () => finish(false));
    close.addEventListener("click", () => finish(false));
    sheet.addEventListener("close", () => finish(false)); // Escape
    return { sheet, input, say };
  }

  // Opens the key dialog. Resolves true once the server has accepted the key (and it is kept for this tab), false if the person backs out.
  function ask() {
    if (waiting) return waiting;
    ui ??= build();
    ui.input.value = "";
    ui.say("");
    ui.sheet.showModal();
    ui.input.focus();
    return (waiting = new Promise((resolve) => (settle = resolve)));
  }

  function showGate(title, text) {
    $("gate-title").textContent = title;
    $("gate-text").textContent = text;
    $("gate-actions").hidden = false;
    document.body.classList.add("gated");
  }

  // role: "admin", "staff" or "key" (the emergency key).
  function reveal(role) {
    document.body.dataset.role = role;
    if (role === "admin") {
      document.querySelectorAll("[data-users]").forEach((link) => (link.hidden = false));
      call("/api/admin/users/requests").then((reply) => reply.ok && waitingCount(reply.body.items?.length));
    }
    document.body.classList.remove("gated");
    document.querySelector(".page-nav [aria-current]")?.scrollIntoView({ inline: "center", block: "nearest" }); // on a phone the menu scrolls sideways: show the page we are on
    whenOpen?.();
  }

  // How many people wait for staff access, beside the Users link.
  function waitingCount(n) {
    document.querySelectorAll("[data-users]").forEach((link) => (link.textContent = n ? `Users (${n})` : "Users"));
  }

  // Forgets the key and hides the page again, with words that fit how the person got in.
  function lock() {
    if (document.body.classList.contains("gated")) return; // several refused requests lock the page once
    const text = adminKey.get() ? "The emergency key was not accepted. Use it again to carry on." : "Your access ended. Reload the page to sign in again.";
    adminKey.clear();
    showGate("Staff only", text);
  }

  // What an employee sees: where their request for staff access stands, and a button to ask when they may.
  function showRequest(request) {
    const waiting = request?.status === "pending";
    const tooSoon = new Date(request?.again_at ?? 0) > new Date();
    showGate(
      "Staff only",
      waiting
        ? `Your request was sent (${friendlyDate(request.requested_at)}). An admin will approve or reject it, so check back later.`
        : tooSoon
          ? `Your request was not approved. You can ask again after ${friendlyDate(request.again_at)}.`
          : "Your account is an employee account. You can ask an admin for staff access.",
    );
    askButton?.remove();
    if (waiting || tooSoon) return;
    askButton = el("button", "Request staff access", { type: "button", className: "btn btn-primary" });
    askButton.addEventListener("click", sendRequest);
    $("gate-actions").prepend(askButton);
  }

  async function sendRequest() {
    if (askButton.getAttribute("aria-disabled") === "true") return;
    askButton.setAttribute("aria-disabled", "true");
    const reply = await call("/api/me/staff-request", { method: "POST" });
    askButton.setAttribute("aria-disabled", "false");
    if (!reply.ok) return showGate("Staff only", problem(reply));
    showRequest(reply.body.request);
  }

  async function byAccount() {
    const blocked = await Auth.init();
    if (blocked) return showGate(blocked.title, blocked.text);
    if (!(await Auth.user())) return Auth.toLogin(); // and back here after signing in
    Auth.watch();
    const reply = await call("/api/me");
    if (!reply.ok) return showGate("Staff only", problem(reply));
    const { role, aal } = reply.body;
    if (role === "user") {
      const mine = await call("/api/me/staff-request");
      return mine.ok ? showRequest(mine.body.request) : showGate("Staff only", problem(mine));
    }
    if (role === "admin" && aal !== "aal2") {
      showGate("Two-step sign-in", "Admin accounts need a code from an authenticator app.");
      const box = el("div");
      $("gate-actions").before(box); // the code form sits above the ways out
      const result = await Auth.twoStep(box);
      if (result.error) return showGate("Two-step sign-in", result.error);
    }
    reveal(role);
  }

  // The page starts hidden. `open` runs each time it opens.
  async function guard(open) {
    whenOpen = open;
    $("gate-key").addEventListener("click", async () => {
      if (await ask()) reveal("key");
    });
    $("lock-btn").addEventListener("click", () => {
      if (!adminKey.get()) return Auth.signOut();
      adminKey.clear();
      location.reload();
    });
    if (adminKey.get() && (await check(adminKey.get())).ok) return reveal("key");
    adminKey.clear(); // a key the server no longer accepts
    await byAccount();
  }

  return { check, guard, lock, waitingCount };
})();
