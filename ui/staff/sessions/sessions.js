// Sessions: what people asked, as whole chats or as single questions, with filters on top. Every filter is kept in the address, so a view can
// be bookmarked and the Overview can link to one. A row opens the chat view (/staff/sessions/view/).
// Data: GET /api/staff/sessions (chats), /api/staff/executions and /api/staff/failures (questions, the second one says why a question went
// wrong), /api/staff/users (who to suggest in the person filter). The page is hidden until the server accepts the admin key (staff.js).
// Text from questions and errors goes in with textContent only.

const PAGE_SIZE = 25;
const COLUMNS = { chats: ["Chat", "Person", "Questions", "To check", "Tokens", "Last question"], questions: ["Time", "Question", "Outcome", "Time taken", "Tokens"] };
const RIGHT = ["Questions", "To check", "Tokens"];
// Problem outcomes are listed by the failures report, which says why: outcome -> its `kind` ("" keeps every kind)
const FAILURE_KINDS = { attention: "attention", problem: "", failed: "responses", unconfirmed: "retrievals", busy: "busy", error: "error" };
const OLD_KINDS = { responses: "failed", retrievals: "unconfirmed" }; // links to the old Failures page
const REASON_NAMES = { busy: "AI busy (rate limit)", unconfirmed: "Not confirmed" }; // an error is named by its kind: ValueError, KeyError...
const BUSY_TEXT = "The AI service refused the request (a rate limit), so no answer was made.";
const FIELDS = { days: "f-days", start: "f-start", end: "f-end", user: "f-user", q: "f-text", tokens: "f-tokens" }; // name in the address -> field

const asked = new URLSearchParams(location.search);
// An old link to one chat or one execution: the chat view shows it now.
if (asked.get("id")) location.replace(`/staff/sessions/view/?${asked.get("show") === "questions" ? "run" : "id"}=${encodeURIComponent(asked.get("id"))}`);

let show = asked.get("show") === "questions" ? "questions" : "chats";
let outcome = asked.get("outcome") ?? OLD_KINDS[asked.get("kind")] ?? "";
let nextCursor = null; // what the next page continues after, or null at the end of the list
let ticket = 0; // counts the searches, so the answer to an older one is dropped
let typing = null; // waits for a pause in typing before searching

for (const [name, id] of Object.entries(FIELDS)) if (asked.has(name)) $(id).value = asked.get(name);
if (asked.has("start") || asked.has("end")) $("f-days").value = "custom";

const showNote = (text, tone = "") => Object.assign($("note"), { textContent: text, className: `form-note ${tone}`.trim(), hidden: !text }); // no text, no gap on the page
const noun = (n, one, many) => `${portal.number(n)} ${n === 1 ? one : many}`;

// ---- the filters ----

function filtersNow() {
  const custom = $("f-days").value === "custom";
  return {
    days: custom ? "" : $("f-days").value,
    start: custom ? $("f-start").value : "",
    end: custom ? $("f-end").value : "",
    user: $("f-user").value.trim(),
    q: $("f-text").value.trim(),
    min_tokens: Math.max(0, Math.floor(Number($("f-tokens").value))) || "",
    tz: portal.zone(),
  };
}

function filtering() {
  const { days, start, end, user, q, min_tokens } = filtersNow();
  return Boolean(outcome || user || q || min_tokens || start || end || (days && days !== "30"));
}

// The filters in the address (and for the "back" link of the chat view).
function syncAddress() {
  const { days, start, end, user, q, min_tokens: tokens } = filtersNow();
  const query = new URLSearchParams(
    Object.entries({ show: show === "questions" ? show : "", outcome, days: days === "30" ? "" : days, start, end, user, q, tokens }).filter(([, value]) => value),
  ).toString();
  history.replaceState(null, "", query ? `?${query}` : location.pathname);
  try {
    sessionStorage.setItem("rag.sessions", query);
  } catch {
    /* blocked storage: the back link just goes to the list */
  }
}

function markChoices() {
  $("show-chats").setAttribute("aria-pressed", String(show === "chats"));
  $("show-questions").setAttribute("aria-pressed", String(show === "questions"));
  for (const chip of $("outcomes").children) chip.setAttribute("aria-pressed", String(chip.dataset.outcome === outcome));
  $("dates").hidden = $("f-days").value !== "custom";
}

function filterUser(value) {
  $("f-user").value = value;
  loadList();
}

async function loadPeople() {
  const reply = await portal.get("users");
  if (!reply.ok) return;
  $("users").replaceChildren(...reply.body.items.map((person) => el("option", "", { value: person.email || person.id, label: plural(person.questions, "question") })));
  $("people-note").textContent = reply.body.problem ? `Emails are not shown. ${reply.body.problem}` : "";
  $("people-note").hidden = !reply.body.problem;
}

// ---- the rows ----

function staffLink(href, text) {
  const link = el("a", "", { className: "link-cell", href });
  link.setAttribute("data-staff", ""); // staff.js asks for the admin key first when the tab has none
  if (text) link.append(el("span", text, { className: "clamp" }));
  return link;
}

// The whole row opens what the link in it opens (the link is for the keyboard).
function openable(tr, link) {
  tr.classList.add("clickable");
  tr.addEventListener("click", (event) => !event.target.closest("button, a") && link.click());
  return tr;
}

function chatRow(item) {
  const link = staffLink(`/staff/sessions/view/?id=${encodeURIComponent(item.id)}`, item.title);
  const chat = el("td", "", { className: "q-cell" });
  chat.append(link);
  const person = el("td");
  person.append(item.user_id ? portal.userChip(item.user_id, filterUser, "Show only this person's chats", item.email) : "–");
  const check = el("td", "", { className: "right" });
  check.append(item.attention ? el("span", `${portal.number(item.attention)} to check`, { className: "status unconfirmed" }) : "–");
  const tr = el("tr");
  tr.append(
    chat,
    person,
    el("td", portal.number(item.questions), { className: "mono-cell right" }),
    check,
    el("td", portal.number(item.tokens ?? 0), { className: "mono-cell right" }),
    el("td", friendlyDate(item.last_at), { className: "when" }),
  );
  return openable(tr, link);
}

// What went wrong with a question, in words, and the button that marks it as reviewed.
function whyBlock(item) {
  const box = el("div", "", { className: "why" });
  const line = (text, className = "why-text") => box.append(el("p", text, { className }));
  if (item.kind === "unconfirmed") {
    const tried = [];
    if (item.web_searched != null) tried.push(item.web_searched ? "The web was searched too." : "The web was not searched.");
    if (item.rewrites) tried.push(`The search was rewritten ${plural(item.rewrites, "time")}.`);
    line(["No good evidence was found.", ...tried].join(" "));
  } else {
    if (item.kind === "busy") line(BUSY_TEXT);
    line(item.error || "No reason was recorded.", "why-text mono"); // the words of the error, only for staff
    if (item.step) line(`Stopped at: ${portal.stepName(item.step)}.`);
  }
  const mark = el("button", item.reviewed ? "Not reviewed after all" : "Mark reviewed", { type: "button", className: "chip-link" });
  mark.addEventListener("click", async () => {
    const reply = await portal.review(item.id, !item.reviewed);
    if (reply.ok) loadList();
    else if (reply.status !== 401) showNote(problem(reply), "bad");
  });
  box.append(mark);
  return box;
}

function questionRow(item) {
  const link = staffLink(portal.viewUrl(item));
  const tr = portal.row(item, { open: () => link, filterUser });
  if (item.kind) tr.children[2].append(whyBlock(item));
  return openable(tr, link);
}

// ---- the list ----

// The address to read for what is shown: chats, problem questions, or all questions.
function read(before) {
  const params = { ...filtersNow(), limit: PAGE_SIZE, before };
  if (show === "chats") return portal.get("sessions", { ...params, outcome });
  if (outcome in FAILURE_KINDS) return portal.get("failures", { ...params, kind: FAILURE_KINDS[outcome] });
  return portal.get("executions", { ...params, outcome });
}

function drawHeads() {
  $("heads").replaceChildren(...COLUMNS[show].map((name) => el("th", name, { scope: "col", className: RIGHT.includes(name) ? "right" : "" })));
}

// One line about everything the filters match, not only the rows shown.
function summaryText(body) {
  if (body.totals) {
    const { sessions, people, questions, failed, attention } = body.totals;
    if (!sessions) return filtering() ? "No chats match." : "No chats yet.";
    return [noun(sessions, "chat", "chats"), noun(people, "person", "people"), noun(questions, "question", "questions"), `${portal.number(failed)} got no answer`, `${portal.number(attention)} to check`].join(" · ");
  }
  if (body.counts) {
    const { busy, error, unconfirmed } = body.counts;
    return `${portal.number(busy)} AI busy · ${noun(error, "error", "errors")} · ${portal.number(unconfirmed)} not confirmed`;
  }
  return body.total ? noun(body.total, "question", "questions") : filtering() ? "No questions match." : "No questions yet.";
}

// The most common reasons, for the problem views.
function reasonsText(reasons = []) {
  const name = (entry) => (entry.kind !== "error" ? REASON_NAMES[entry.kind] : entry.reason === "unknown" ? "Error, no kind recorded" : entry.reason);
  return reasons.length ? `Most common: ${reasons.map((entry) => `${name(entry)} (${portal.number(entry.count)})`).join(" · ")}` : "";
}

function showCounts(total) {
  const shown = $("rows").children.length;
  const [one, many] = show === "chats" ? ["chat", "chats"] : ["question", "questions"];
  $("showing").replaceChildren(...(total ? ["Showing ", el("b", String(shown)), " of ", el("b", portal.number(total)), ` ${total === 1 ? one : many}`] : [`Showing 0 ${many}`]));
  $("empty").hidden = total > 0;
  $("empty-title").textContent = filtering() ? `No matching ${many}` : `No ${many} yet`;
  $("empty-text").textContent = filtering() ? "Try a different period, or clear the filters." : "When someone asks the assistant something, it shows up here.";
}

// Loads the first page of what matches the filters, or (more = true) the page after the one shown.
async function loadList(more = false) {
  const mine = ++ticket;
  markChoices();
  syncAddress();
  setBusy("#refresh", true);
  setBusy("#more", true);
  $("table-card").setAttribute("aria-busy", "true");
  if (!more) {
    drawHeads();
    $("rows").replaceChildren(...portal.skeletonRows(COLUMNS[show].length));
    $("empty").hidden = true;
    $("more").hidden = true;
  }
  const reply = await read(more ? nextCursor : "");
  if (mine !== ticket) return; // a newer search has started: this answer is out of date
  setBusy("#refresh", false);
  setBusy("#more", false);
  $("table-card").removeAttribute("aria-busy");
  if (!reply.ok) {
    if (!more) $("rows").replaceChildren();
    $("summary").textContent = "";
    if (reply.status !== 401) showNote(problem(reply), "bad"); // a 401 has locked the page, which asks for the key again
    return;
  }
  const body = reply.body;
  const rows = body.items.map(show === "chats" ? chatRow : questionRow);
  if (more) $("rows").append(...rows);
  else $("rows").replaceChildren(...rows);
  nextCursor = body.next;
  $("more").hidden = body.next == null;
  showNote(body.truncated ? "This period holds more problems than the page reads, so it shows only the newest ones." : "", body.truncated ? "bad" : "");
  $("summary").textContent = summaryText(body);
  const reasons = reasonsText(body.reasons);
  $("reasons").textContent = reasons;
  $("reasons").hidden = !reasons;
  showCounts(body.totals ? body.totals.sessions : body.total);
}

// ---- wiring ----

for (const id of ["f-days", "f-start", "f-end"]) $(id).addEventListener("change", () => loadList());
for (const id of ["f-user", "f-text", "f-tokens"]) {
  $(id).addEventListener("input", () => {
    clearTimeout(typing);
    typing = setTimeout(() => loadList(), 300);
  });
}
for (const view of ["chats", "questions"]) {
  $(`show-${view}`).addEventListener("click", () => {
    show = view;
    loadList();
  });
}
$("outcomes").addEventListener("click", (event) => {
  const chip = event.target.closest("button");
  if (!chip) return;
  outcome = chip.dataset.outcome;
  loadList();
});
$("clear").addEventListener("click", () => {
  for (const id of Object.values(FIELDS)) $(id).value = "";
  $("f-days").value = "30";
  outcome = "";
  loadList();
});
$("refresh").addEventListener("click", () => !isBusy("#refresh") && loadList());
$("more").addEventListener("click", () => nextCursor != null && !isBusy("#more") && loadList(true));
$("lock-btn").addEventListener("click", () => staff.lock("The Staff Portal is locked. Enter the admin key to open it again."));

// The page stays hidden until the server accepts the admin key, and loads itself each time it opens.
staff.guard(() => {
  loadPeople();
  loadList();
});
