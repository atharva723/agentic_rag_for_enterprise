// Your account: the devices you are signed in on, and deleting your account (with a copy of your data first).

let me = null; // {id, email, role, aal} from /api/me
const dialog = $("delete-dialog");

const say = (id, text, tone = "") => Object.assign($(id), { textContent: text, className: `form-note ${tone}`.trim(), hidden: !text });

// "Chrome on Windows", from the browser's own description of itself.
function deviceName(agent = "") {
  const browser = [["Edg/", "Edge"], ["OPR/", "Opera"], ["Firefox/", "Firefox"], ["Chrome/", "Chrome"], ["Safari/", "Safari"]].find(([mark]) => agent.includes(mark))?.[1];
  const system = [["Windows", "Windows"], ["Android", "Android"], ["iPhone", "iPhone"], ["iPad", "iPad"], ["Mac OS", "Mac"], ["Linux", "Linux"]].find(([mark]) => agent.includes(mark))?.[1];
  return [browser ?? "Unknown browser", system].filter(Boolean).join(" on ");
}

function deviceRow(session) {
  const name = el("strong", deviceName(session.device ?? ""));
  if (session.current) name.append(el("span", "This device", { className: "status ok" }));
  const detail = el("small", [`Last used ${friendlyDate(session.last_seen)}`, session.ip].filter(Boolean).join(" · "));
  const text = el("div");
  text.append(name, detail);
  const out = el("button", "Sign out", { type: "button", className: "mini-btn" });
  out.setAttribute("aria-label", `Sign out ${deviceName(session.device ?? "")}, last used ${friendlyDate(session.last_seen)}`);
  out.addEventListener("click", async () => {
    if (session.current) return Auth.signOut();
    const reply = await call(`/api/me/sessions/${session.id}`, { method: "DELETE" });
    if (!reply.ok && reply.status !== 404) return say("note", problem(reply), "bad");
    say("note", "That device is signed out.", "good");
    refreshDevices();
  });
  const item = el("li");
  item.append(text, out);
  return item;
}

async function refreshDevices() {
  const reply = await call("/api/me/sessions");
  if (!reply.ok) return $("devices").replaceChildren(el("li", problem(reply)));
  $("devices").replaceChildren(...reply.body.items.map(deviceRow));
}

$("sign-out-all").addEventListener("click", async () => {
  if (!confirm("Sign out on every device, including this one?")) return;
  const reply = await call("/api/me/sessions", { method: "DELETE" });
  if (!reply.ok) return say("note", problem(reply), "bad");
  Auth.signOut();
});

// ---- delete the account ----

$("delete-open").addEventListener("click", async () => {
  say("delete-note", "");
  $("delete-password").value = "";
  dialog.showModal();
  // An admin needs the second step before the account can be deleted.
  if (me.role === "admin" && me.aal !== "aal2") {
    $("delete-form").hidden = true;
    const result = await Auth.twoStep($("delete-step"));
    $("delete-form").hidden = false;
    if (result.error) return say("delete-note", result.error, "bad");
    me.aal = "aal2";
  }
  $("download").focus();
});
$("delete-close").addEventListener("click", () => dialog.close());
$("delete-cancel").addEventListener("click", () => dialog.close());
dialog.addEventListener("close", () => $("delete-step").replaceChildren());

$("download").addEventListener("click", async () => {
  if (isBusy("#download")) return;
  setBusy("#download", true);
  say("delete-note", "Preparing your data…");
  const reply = await call("/api/me/export");
  setBusy("#download", false);
  if (!reply.ok) return say("delete-note", problem(reply), "bad");
  const url = URL.createObjectURL(new Blob([JSON.stringify(reply.body, null, 2)], { type: "application/json" }));
  el("a", "", { href: url, download: "my-it-support-data.json" }).click();
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
  say("delete-note", "Saved to your downloads folder.", "good");
});

$("delete-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (isBusy("#delete-confirm")) return;
  setBusy("#delete-confirm", true);
  say("delete-note", "Deleting…");
  const options = { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ password: $("delete-password").value }) };
  const reply = await call("/api/me/delete", options, 60_000);
  setBusy("#delete-confirm", false);
  if (!reply.ok) return say("delete-note", problem(reply), "bad");
  Auth.deleted();
});

(async function start() {
  const blocked = await Auth.init();
  const show = (title, text) => {
    $("gate-title").textContent = title;
    $("gate-text").textContent = text;
    $("gate-actions").hidden = false;
  };
  if (blocked) return show(blocked.title, blocked.text);
  if (!(await Auth.user())) return Auth.toLogin();
  Auth.watch();
  const reply = await call("/api/me");
  if (!reply.ok) return show("Your account", problem(reply));
  me = reply.body;
  $("who").textContent = `${me.email} · ${me.role === "user" ? "Employee" : me.role === "admin" ? "Admin" : "IT staff"}`;
  document.body.classList.remove("gated");
  await refreshDevices();
})();
