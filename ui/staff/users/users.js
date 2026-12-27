// Users (admins only): requests for staff access to approve or reject, every account with its role, two-step sign-in and signed-in devices,
// and the history of access changes. Data: /api/admin/users (app/api/users.py). The page stays hidden until staff.js has checked who is
// signed in.

const ROLE_NAMES = { user: "Employee", staff: "IT staff", admin: "Admin" };
const ROLE_QUESTIONS = {
  user: (email) => `Remove the staff access of ${email}? They cannot ask again for 7 days.`,
  staff: (email) => `Make ${email} IT staff? Staff can read every person's chats.`,
  admin: (email) => `Make ${email} an admin? Admins manage every account. Be sure that only they know their password.`,
};
const LOGGED = { requested: "asked for staff access", rejected: "was not approved", "made user": "lost staff access", "made staff": "became IT staff", "made admin": "became an admin" };
let myId = null;

const showUsersNote = (text, tone = "") => Object.assign($("note"), { textContent: text, className: `form-note ${tone}`.trim(), hidden: !text });

// One change to one account. `question` is asked first when the change is hard to undo.
async function change(path, options, done, question) {
  if (question && !confirm(question)) return refreshAll();
  showUsersNote("Saving…");
  const reply = await call(`/api/admin/users/${path}`, options, 60_000);
  showUsersNote(reply.ok ? done : problem(reply), reply.ok ? "good" : "bad");
  await refreshAll();
}

const sendJson = (method, body) => ({ method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

function requestCard(request) {
  const who = el("div");
  who.append(el("strong", request.email), el("small", `Asked ${friendlyDate(request.requested_at)} · account made ${friendlyDate(request.created_at)}`));
  const decide = (words, approve, tone, done, question) => {
    const item = el("button", words, { type: "button", className: `btn ${tone}`.trim() });
    item.setAttribute("aria-label", `${words}: ${request.email}`);
    item.addEventListener("click", () => change(`${request.id}/request`, sendJson("POST", { approve }), done, question));
    return item;
  };
  const buttons = el("div", "", { className: "row" });
  buttons.append(
    decide("Reject", false, "", `${request.email} was not approved.`),
    decide("Approve", true, "btn-primary", `${request.email} is now IT staff.`, `Give ${request.email} staff access? Staff can read every person's chats. Check that it is really them first.`),
  );
  const card = el("li", "", { className: "request-card" });
  card.append(who, buttons);
  return card;
}

function historyRow(entry) {
  const by = entry.action === "requested" ? "" : entry.outside ? " · not through the app" : ` · by ${entry.actor ?? "a deleted account"}`;
  return el("li", `${friendlyDate(entry.at)} · ${entry.who ?? "A deleted account"} ${LOGGED[entry.action] ?? entry.action}${by}`);
}

function userRow(user) {
  const mine = user.id === myId;
  const who = el("td", "", { className: "user-cell" });
  who.append(el("strong", user.email ?? "No email"));
  if (mine) who.append(el("span", "You", { className: "reviewed" }));
  if (user.suspended) who.append(el("span", "Suspended", { className: "status error" }));

  const role = el("select", "", { className: "field", disabled: mine, title: mine ? "Another admin can change your role" : "" });
  role.setAttribute("aria-label", `Role of ${user.email}`);
  role.append(...Object.entries(ROLE_NAMES).map(([value, name]) => el("option", name, { value, selected: value === user.role })));
  role.addEventListener("change", () =>
    change(`${user.id}/role`, sendJson("PUT", { role: role.value }), `${user.email} is now ${ROLE_NAMES[role.value]}.`, ROLE_QUESTIONS[role.value](user.email)),
  );
  const roleCell = el("td");
  roleCell.append(role);

  const actions = el("td");
  if (!mine) {
    const button = (words, run, tone = "") => {
      const item = el("button", words, { type: "button", className: `mini-btn ${tone}`.trim() });
      item.setAttribute("aria-label", `${words}: ${user.email}`);
      item.addEventListener("click", run);
      return item;
    };
    actions.append(
      button("Sign out", () => change(`${user.id}/sign-out`, { method: "POST" }, `${user.email} is signed out everywhere.`)),
      button(user.suspended ? "Unsuspend" : "Suspend", () =>
        change(
          `${user.id}/suspend`,
          sendJson("POST", { suspended: !user.suspended }),
          `${user.email} is ${user.suspended ? "active again" : "suspended"}.`,
          user.suspended ? "" : `Suspend ${user.email}? They are signed out and cannot sign in until you unsuspend them.`,
        ),
      ),
    );
    if (user.two_step) {
      actions.append(
        button("Reset two-step", () =>
          change(`${user.id}/reset-two-step`, { method: "POST" }, `${user.email} sets up a new authenticator when they next need one.`, `Remove the authenticator of ${user.email}? Only do this after checking it is really them.`),
        ),
      );
    }
    actions.append(
      button("Delete", () => change(user.id, { method: "DELETE" }, `${user.email} was deleted with all their data.`, `Delete ${user.email} and all their chats and logged questions? This cannot be undone.`), "warn"),
    );
  }
  actions.className = "user-actions";

  const tr = el("tr");
  tr.append(
    who,
    roleCell,
    el("td", user.two_step ? "On" : "Off"),
    el("td", String(user.sessions), { className: "mono-cell" }),
    el("td", user.last_sign_in_at ? friendlyDate(user.last_sign_in_at) : "Never", { className: "when" }),
    actions,
  );
  return tr;
}

async function refreshRequests() {
  const reply = await call("/api/admin/users/requests", {}, 30_000);
  if (!reply.ok) return $("requests").replaceChildren(); // the account list says why
  const { items } = reply.body;
  staff.waitingCount(items.length);
  $("requests").replaceChildren(...(items.length ? items.map(requestCard) : [el("li", "Nobody is waiting.", { className: "muted-line" })]));
}

async function refreshUsers() {
  const reply = await call("/api/admin/users", {}, 30_000);
  if (!reply.ok) {
    $("users").replaceChildren();
    return showUsersNote(problem(reply), "bad");
  }
  $("count").textContent = plural(reply.body.items.length, "account");
  $("users").replaceChildren(...reply.body.items.map(userRow));
}

async function refreshHistory() {
  const reply = await call("/api/admin/users/role-log", {}, 30_000);
  $("role-history").replaceChildren(...(reply.ok ? reply.body.items.map(historyRow) : []));
}

const refreshAll = () => Promise.all([refreshRequests(), refreshUsers(), refreshHistory()]);

$("refresh").addEventListener("click", () => {
  showUsersNote("");
  refreshAll();
});
staff.guard(async () => {
  myId = (await Auth.user())?.id ?? null;
  $("users").replaceChildren(...portal.skeletonRows(6));
  await refreshAll();
});
