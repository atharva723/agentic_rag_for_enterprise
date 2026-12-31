// Staff Tickets: everyone's tickets, and one ticket in full with the changes staff make to it.
// GET /api/staff/tickets and /api/staff/tickets/{number}, POST the same number to change it (see app/api/actions.py).
// The page is hidden until staff.js has checked the sign-in. Text goes in with textContent only.

const STATUS = { open: ["Open", "busy"], in_progress: ["In progress", "processing"], resolved: ["Resolved", "ok"], closed: ["Closed", ""] };
const PRIORITY_LOOK = { P1: "error", P2: "busy", P3: "ok", P4: "ok" };
const WHO = { me: "One person", team: "A team", many: "Many people", site: "A whole store or office" };
const sheet = $("detail");
let ticket = 0; // counts loads: an answer to an older one is dropped

function badge(words, look) {
  const pill = el("span", "", { className: `status ${look}`.trim() });
  pill.append(el("i"), words);
  return pill;
}

const statusBadge = (status) => badge(...(STATUS[status] ?? [status, ""]));
const person = (id, email) => (id ? email || `user ${portal.short(id)}` : "a removed account");

function cell(node, className = "") {
  const td = el("td", "", { className });
  td.append(node);
  return td;
}

function row(item) {
  const open = el("button", "", { type: "button", className: "link-cell" });
  open.append(el("span", item.title, { className: "clamp" }));
  open.addEventListener("click", () => openTicket(item.number));
  const sub = el("div", "", { className: "q-sub" });
  sub.append(el("span", person(item.owner, item.email)));
  const problem = cell(open, "q-cell");
  problem.append(sub);
  const tr = el("tr", "", { className: "clickable" });
  tr.append(
    el("td", `T-${item.number}`, { className: "mono-cell" }),
    problem,
    cell(badge(item.priority, PRIORITY_LOOK[item.priority] ?? "")),
    cell(statusBadge(item.status)),
    el("td", friendlyDate(item.updated_at), { className: "when" }),
  );
  tr.addEventListener("click", (event) => !event.target.closest("button, a") && openTicket(item.number));
  return tr;
}

function showNote(text) {
  $("note").textContent = text;
  $("note").className = "form-note bad";
  $("note").hidden = !text;
}

async function loadTickets() {
  const mine = ++ticket;
  setBusy("#refresh", true);
  $("tickets").replaceChildren(...portal.skeletonRows(5, 4));
  $("empty").hidden = true;
  const reply = await portal.get("tickets", { status: $("f-status").value });
  if (mine !== ticket) return;
  setBusy("#refresh", false);
  showNote(reply.ok || reply.status === 401 ? "" : problem(reply)); // a 401 has locked the page
  const items = reply.ok ? reply.body.items : [];
  $("tickets").replaceChildren(...items.map(row));
  $("empty").hidden = !reply.ok || items.length > 0;
}

// ---- one ticket ----

function history(events) {
  const list = el("ol", "", { className: "plain-steps" });
  list.append(...events.map((event) => el("li", `${friendlyDate(event.at)} · ${person(event.author, event.email)} (${event.role}) · ${event.text}`)));
  return list;
}

// Status, priority and a reply. Only what changed is sent.
function changeForm(item) {
  const pick = (id, label, options, value) => {
    const select = el("select", "", { id, className: "field" });
    select.append(...options.map(([v, text]) => el("option", text, { value: v })));
    select.value = value;
    const wrap = el("label", `${label} `);
    wrap.append(select);
    return [wrap, select];
  };
  const [statusWrap, status] = pick("set-status", "Status", Object.entries(STATUS).map(([v, [text]]) => [v, text]), item.status);
  const [priorityWrap, priority] = pick("set-priority", "Priority", ["P1", "P2", "P3", "P4"].map((p) => [p, p]), item.priority);
  const comment = el("textarea", "", { className: "field", rows: 3, maxLength: 2000, placeholder: "Reply or note (the person can read it)" });
  comment.setAttribute("aria-label", "Reply or note");
  const note = el("p", "", { className: "form-note" });
  note.setAttribute("role", "status");
  const save = el("button", "Save", { type: "submit", className: "btn btn-primary" });
  const form = el("form", "", { className: "ticket-change" });
  form.append(statusWrap, priorityWrap, comment, note, save);
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const change = {
      ...(status.value !== item.status && { status: status.value }),
      ...(priority.value !== item.priority && { priority: priority.value }),
      ...(comment.value.trim() && { comment: comment.value.trim() }),
    };
    if (!Object.keys(change).length || save.getAttribute("aria-disabled") === "true") return;
    save.setAttribute("aria-disabled", "true");
    note.textContent = "Saving…";
    const reply = await portal.post(`tickets/${item.number}`, change);
    save.setAttribute("aria-disabled", "false");
    if (reply.status === 401) return sheet.close();
    if (!reply.ok) return Object.assign(note, { textContent: problem(reply), className: "form-note bad" });
    show(reply.body);
    loadTickets();
  });
  return form;
}

function show(item) {
  $("detail-title").textContent = `T-${item.number} · ${item.title}`;
  $("detail-body").replaceChildren(
    portal.section(
      "Ticket",
      portal.facts([
        ["Raised by", person(item.owner, item.email)],
        ["Priority", item.priority],
        ["Status", STATUS[item.status]?.[0] ?? item.status],
        ["Category", item.category],
        ["Affected", WHO[item.affected] ?? item.affected],
        ["Another way to work", item.workaround ? "Yes" : "No"],
        ["Security or lost device", item.security ? "Yes" : ""],
        ["Raised", friendlyDate(item.created_at)],
      ]),
    ),
    portal.section("Description", el("p", item.description, { className: "ticket-text" })),
    portal.section("History", history(item.events)),
    portal.section("Change", changeForm(item)),
  );
}

async function openTicket(number) {
  $("detail-title").textContent = `T-${number}`;
  $("detail-body").replaceChildren(portal.skeleton(6));
  if (!sheet.open) sheet.showModal();
  const reply = await portal.get(`tickets/${number}`);
  if (reply.status === 401) return sheet.close(); // the page is locked, and nothing may stay on screen
  if (!reply.ok) return $("detail-body").replaceChildren(el("p", problem(reply), { className: "form-note bad" }));
  show(reply.body);
}

$("refresh").addEventListener("click", loadTickets);
$("f-status").addEventListener("change", loadTickets);
$("detail-close").addEventListener("click", () => sheet.close());
sheet.addEventListener("click", (event) => event.target === sheet && sheet.close()); // a click on the dimmed page behind it

staff.guard(loadTickets);
