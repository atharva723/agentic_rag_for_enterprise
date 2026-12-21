// Sessions: the chats people had with the assistant, newest first. A click opens one: its questions in order, each with how it went and a link
// to its full path on the Executions page. The audit log keeps questions and how they went, never answers, so no answer is shown here.
// Data: GET /api/staff/sessions (the list) and GET /api/staff/sessions/{id} (one chat). See app/control/sessions.py.
// The page is hidden until the server accepts the admin key (staff.js). Text from questions goes in with textContent only.

const PAGE_SIZE = 25;
const { section, facts } = portal; // a titled block of the window, and name and value pairs as a list

let nextCursor = null; // what the next page continues after, or null at the end of the list
let ticket = 0; // counts the searches, so the answer to an older one is dropped
let typing = null; // waits for a pause in typing before searching
let linkedId = new URLSearchParams(location.search).get("id"); // a chat to open when the page opens (the Executions page links here)
const sheet = $("detail");

const showNote = (text, tone = "") => Object.assign($("note"), { textContent: text, className: `form-note ${tone}`.trim(), hidden: !text }); // no text, no gap on the page
const noun = (n, one, many) => `${portal.number(n)} ${n === 1 ? one : many}`;

// ---- the list ----

const filtersNow = () => ({ days: $("f-days").value, user: $("f-user").value.trim(), tz: portal.zone() });
const filtering = () => Boolean($("f-user").value.trim() || $("f-days").value !== "30");

function filterUser(id) {
  $("f-user").value = id;
  loadList();
}

function makeRow(item) {
  const open = el("button", "", { type: "button", className: "link-cell" });
  open.append(el("span", item.title, { className: "clamp" }));
  open.addEventListener("click", () => openChat(item.id));
  const chat = el("td", "", { className: "q-cell" });
  chat.append(open, el("div", `chat ${portal.short(item.id)}`, { className: "q-sub" }));
  const person = el("td");
  person.append(item.user_id ? portal.userChip(item.user_id, filterUser, "Show only this person's chats") : "–");
  const tr = el("tr", "", { className: "clickable" });
  tr.append(
    chat,
    person,
    el("td", portal.number(item.questions), { className: "mono-cell right" }),
    el("td", portal.number(item.failed), { className: `mono-cell right${item.failed ? " bad" : ""}` }), // a failed question is a reason to look
    el("td", friendlyDate(item.started_at), { className: "when" }),
    el("td", friendlyDate(item.last_at), { className: "when" }),
  );
  tr.addEventListener("click", (event) => !event.target.closest("button, a") && openChat(item.id)); // the row opens it too (the button is for the keyboard)
  return tr;
}

// "12 chats · 4 people · 57 questions · 6 failed": everything the filters match, not only the rows shown.
function showSummary({ sessions, people, questions, failed }) {
  $("summary").textContent = sessions
    ? [noun(sessions, "chat", "chats"), noun(people, "person", "people"), noun(questions, "question", "questions"), `${portal.number(failed)} failed`].join(" · ")
    : filtering() ? "No chats match." : "No chats yet.";
}

function showCounts(total) {
  const shown = $("chats").children.length;
  $("showing").replaceChildren(...(total ? ["Showing ", el("b", String(shown)), " of ", el("b", portal.number(total)), ` ${total === 1 ? "chat" : "chats"}`] : ["Showing 0 chats"]));
  $("empty").hidden = total > 0;
  $("empty-title").textContent = filtering() ? "No matching chats" : "No chats yet";
  $("empty-text").textContent = filtering() ? "Try a different period, or clear the filters." : "When someone asks the assistant something in a saved chat, the chat shows up here.";
}

// Loads the first page of the chats that match the filters, or (more = true) the page after the one shown.
async function loadList(more = false) {
  const mine = ++ticket;
  setBusy("#refresh", true);
  setBusy("#more", true);
  $("table-card").setAttribute("aria-busy", "true");
  const reply = await portal.get("sessions", { ...filtersNow(), limit: PAGE_SIZE, before: more ? nextCursor : "" });
  if (mine !== ticket) return; // a newer search has started: this answer is out of date
  setBusy("#refresh", false);
  setBusy("#more", false);
  $("table-card").removeAttribute("aria-busy");
  if (!reply.ok) {
    if (reply.status !== 401) showNote(problem(reply), "bad"); // a 401 has locked the page, which asks for the key again
    return;
  }
  const { items, totals, next } = reply.body;
  const rows = items.map(makeRow);
  if (more) $("chats").append(...rows);
  else $("chats").replaceChildren(...rows);
  nextCursor = next;
  $("more").hidden = next == null;
  showNote("");
  showSummary(totals);
  showCounts(totals.sessions);
}

// ---- one chat ----

function detailBlocks(chat) {
  const person = el("span");
  if (chat.user_id) {
    const only = el("button", "Show only this person's chats", { type: "button", className: "chip-link", title: "Filter the list by this person" });
    only.addEventListener("click", () => {
      sheet.close();
      filterUser(chat.user_id);
    });
    person.append(el("span", chat.user_id, { className: "mono-wrap" }), " ", only);
  } else {
    person.append("Unknown (asked before accounts)");
  }
  const summary = section(
    "Facts",
    facts([
      ["Person", person],
      ["Chat", el("span", chat.id, { className: "mono-wrap" })],
      ["Started", when.format(new Date(chat.started_at))],
      ["Last question", when.format(new Date(chat.last_at))],
      ["Questions", `${portal.number(chat.questions)} · ${portal.number(chat.questions - chat.failed)} answered · ${portal.number(chat.failed)} failed`],
    ]),
  );

  // The questions as the Executions list draws them, each opening its full path there. The person is the same in every row, so it is left out.
  const open = (item) => {
    const link = el("a", "", { className: "link-cell", href: `executions.html?id=${item.id}` });
    link.setAttribute("data-staff", ""); // staff.js asks for the admin key first when the tab has none
    return link;
  };
  const head = el("tr");
  head.append(...["Time", "Question", "Path", "Status", "Time taken", "Tokens"].map((name) => el("th", name, { scope: "col", className: name === "Tokens" ? "right" : "" })));
  const thead = el("thead");
  thead.append(head);
  const tbody = el("tbody");
  tbody.append(...chat.items.map((item) => portal.row({ ...item, user_id: null }, { open })));
  const table = el("table", "", { className: "docs runs" });
  table.append(thead, tbody);
  const scroll = el("div", "", { className: "table-scroll" });
  scroll.append(table);
  const card = el("div", "", { className: "table-card" });
  card.append(scroll);
  const note = chat.truncated ? el("p", `Only the first ${portal.number(chat.items.length)} of ${portal.number(chat.questions)} questions are listed.`, { className: "card-note" }) : null;
  const talk = section("The conversation", el("p", "The questions in the order they were asked. Open one to see the path it took. The answers are not kept."), ...(note ? [note] : []), card);
  return [summary, talk];
}

async function openChat(id) {
  const reply = await portal.get(`sessions/${encodeURIComponent(id)}`);
  if (reply.status === 401) return sheet.close(); // the key was refused: the page is locked, and nothing of the log may stay on screen
  if (!reply.ok) return showNote(reply.status === 404 ? "That chat is no longer in the log." : problem(reply), "bad");
  $("detail-title").textContent = `Chat ${portal.short(reply.body.id)}`;
  $("detail-body").replaceChildren(...detailBlocks(reply.body));
  $("detail-body").scrollTop = 0;
  if (!sheet.open) sheet.showModal();
  history.replaceState(null, "", `?id=${encodeURIComponent(reply.body.id)}`);
}

// ---- wiring ----

$("f-days").addEventListener("change", () => loadList());
$("f-user").addEventListener("input", () => {
  clearTimeout(typing);
  typing = setTimeout(() => loadList(), 300);
});
$("clear").addEventListener("click", () => {
  $("f-user").value = "";
  $("f-days").value = "30";
  loadList();
});
$("refresh").addEventListener("click", () => !isBusy("#refresh") && loadList());
$("more").addEventListener("click", () => nextCursor != null && !isBusy("#more") && loadList(true));
$("lock-btn").addEventListener("click", () => staff.lock("The Staff Portal is locked. Enter the admin key to open it again."));
$("detail-close").addEventListener("click", () => sheet.close());
sheet.addEventListener("click", (event) => event.target === sheet && sheet.close()); // a click on the dimmed page behind it
sheet.addEventListener("close", () => history.replaceState(null, "", location.pathname));

// The page stays hidden until the server accepts the admin key, then loads the list (and opens the chat the address names, once).
staff.guard(async () => {
  await loadList();
  const id = linkedId;
  linkedId = null;
  if (id) openChat(id);
});
