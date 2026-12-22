// Staff access. The staff pages (Overview, Executions, the Knowledge Base) open only for someone who has the admin key, and the server checks the key first.
// - A link marked data-staff (Staff Portal, and the portal's menu) asks for the key on the spot and opens the page once the key is accepted.
// - A staff page calls staff.guard(). It starts hidden (body.gated, with a #gate card in its place) and shows only after the server accepts the key.
// The key stays in this tab's session storage (adminKey in common.js) and goes only to our own server. All this keeps the page away from
// people without the key. The real lock is on the server: uploads and the question log answer 401 without it.

const staff = (() => {
  const STAFF_TEXT = "The Staff Portal is for IT staff. Enter the admin key to open it.";

  let ui = null; // the key dialog, built the first time it is needed
  let waiting = null; // the open dialog's answer: true once the server accepted the key, false if the person backed out
  let settle = null; // resolves `waiting`
  let whenOpen = null; // what a staff page runs each time it opens

  // Asks the server whether this is the admin key, through the cheapest staff-only route (it reads one small file and changes nothing). A plain
  // fetch, not call(): on the chat page call() would take a wrong key's 401 for an ended sign-in and sign the person out.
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
    form.append(el("p", "This part of the app is for IT staff. Enter the admin key to continue. It is kept only in this browser tab."), el("label", "Admin key", { htmlFor: input.id }), input, note, row);
    const bar = el("div", "", { className: "bar-title" });
    bar.append(el("span", "Staff access", { id: "staff-sheet-title" }), close);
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
  function ask(note = "") {
    if (waiting) return waiting;
    ui ??= build();
    ui.input.value = "";
    ui.say(note, note ? "bad" : "");
    ui.sheet.showModal();
    ui.input.focus();
    return (waiting = new Promise((resolve) => (settle = resolve)));
  }

  // ---- for a staff page: hidden until the server accepts the key ----

  function showGate(text = STAFF_TEXT) {
    $("gate-title").textContent = "Staff only";
    $("gate-text").textContent = text;
    $("gate-actions").hidden = false;
    document.body.classList.add("gated");
  }

  function reveal() {
    document.body.classList.remove("gated");
    document.querySelector(".page-nav [aria-current]")?.scrollIntoView({ inline: "center", block: "nearest" }); // on a phone the menu scrolls sideways: show the page we are on
    whenOpen?.();
  }

  async function unlock(note = "") {
    if (await ask(note)) reveal();
  }

  // Forgets the key and hides the page again.
  function lock(text) {
    adminKey.clear();
    showGate(text);
  }

  // The page starts hidden. `open` runs each time it opens: now, or after the key is entered again.
  async function guard(open) {
    whenOpen = open;
    $("gate-key").addEventListener("click", () => unlock());
    const saved = adminKey.get();
    let note = "";
    if (saved) {
      const reply = await check(saved);
      if (reply.ok) return reveal();
      if (reply.status === 401) adminKey.clear(); // a key the server no longer accepts
      note = reply.status === 401 ? "The saved key was not accepted. Enter it again." : problem(reply);
    }
    showGate();
    unlock(note);
  }

  // A plain click on a staff link asks for the key first. A new-tab click opens the page, and the page asks for itself.
  document.addEventListener("click", async (event) => {
    const link = event.target.closest?.("a[data-staff]");
    const plain = event.button === 0 && !(event.metaKey || event.ctrlKey || event.shiftKey || event.altKey);
    if (!link || !plain || event.defaultPrevented || adminKey.get()) return;
    event.preventDefault();
    if (await staff.ask()) location.href = link.href;
  });

  return { ask, check, guard, lock };
})();
