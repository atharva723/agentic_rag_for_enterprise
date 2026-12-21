// Failures: the questions that went wrong, and why. A failed response got no answer (the AI service was busy, or something broke). A failed
// retrieval was answered, but no good evidence was found, so the answer says it is not confirmed. A question opens its full path on the
// Executions page.
// Data: GET /api/staff/failures. See app/control/failures.py.
// The page is hidden until the server accepts the admin key (staff.js). Text from questions and errors goes in with textContent only.

const PAGE_SIZE = 25;
const REASON_NAMES = { busy: "AI busy (rate limit)", unconfirmed: "Not confirmed" }; // an error is named by its kind: ValueError, KeyError...
const REASON_TONES = { busy: "warn", error: "bad", unconfirmed: "warn" }; // the colour of each bar
const BUSY_TEXT = "The AI service refused the request (a rate limit), so no answer was made.";

let nextCursor = null; // what the next page continues after, or null at the end of the list
let ticket = 0; // counts the searches, so the answer to an older one is dropped
let typing = null; // waits for a pause in typing before searching

const showNote = (text, tone = "") => Object.assign($("note"), { textContent: text, className: `form-note ${tone}`.trim(), hidden: !text }); // no text, no gap on the page
const noun = (n, one, many) => `${portal.number(n)} ${n === 1 ? one : many}`;

// The Overview's cards link here with ?kind=responses or ?kind=retrievals.
const asked = new URLSearchParams(location.search).get("kind");
if (["responses", "retrievals"].includes(asked)) $("f-kind").value = asked;

// ---- the list ----

const filtersNow = () => ({ days: $("f-days").value, kind: $("f-kind").value, user: $("f-user").value.trim(), tz: portal.zone() });
const filtering = () => Boolean($("f-kind").value || $("f-user").value.trim() || $("f-days").value !== "30");

function filterUser(id) {
  $("f-user").value = id;
  loadList();
}

// What happened to one question, in words: its kind, then the reason and whatever the log recorded about the way it went wrong.
function whyBlock(item) {
  const box = el("div", "", { className: "why" });
  const line = (text, className = "why-text") => box.append(el("p", text, { className }));
  box.append(portal.pill(item.kind));
  if (item.kind === "unconfirmed") {
    line("No good evidence was found, so the answer says it is not confirmed.");
    const tried = [];
    if (item.web_searched != null) tried.push(item.web_searched ? "The web was searched too." : "The web was not searched.");
    if (item.rewrites) tried.push(`The search was rewritten ${plural(item.rewrites, "time")}.`);
    if (tried.length) line(tried.join(" "));
    return box;
  }
  if (item.kind === "busy") line(BUSY_TEXT);
  line(item.error || "No reason was recorded.", "why-text mono"); // the words of the error, only for staff
  if (item.step) line(`Stopped at: ${portal.stepName(item.step)}.`);
  return box;
}

function makeRow(item) {
  const link = el("a", "", { className: "link-cell", href: `executions.html?id=${item.id}` });
  link.setAttribute("data-staff", ""); // staff.js asks for the admin key first when the tab has none
  link.append(el("span", item.question, { className: "clamp" }));
  const sub = el("div", "", { className: "q-sub" });
  if (item.user_id) sub.append(portal.userChip(item.user_id, filterUser));
  if (item.web) sub.append(el("span", "web search on"));
  const question = el("td", "", { className: "q-cell" });
  question.append(link, sub);
  const why = el("td");
  why.append(whyBlock(item));
  const tr = el("tr");
  tr.append(el("td", friendlyDate(item.created_at), { className: "when" }), question, why);
  return tr;
}

// "3 failed responses (1 AI busy · 2 errors) · 2 failed retrievals": every kind, whatever the kind filter says.
function showSummary({ busy, error, unconfirmed }) {
  const responses = busy + error;
  $("summary").textContent = responses + unconfirmed
    ? `${noun(responses, "failed response", "failed responses")} (${portal.number(busy)} AI busy · ${noun(error, "error", "errors")}) · ${noun(unconfirmed, "failed retrieval", "failed retrievals")}`
    : "Nothing failed in this period.";
}

function showReasons(reasons, total) {
  $("reasons-panel").hidden = reasons.length === 0;
  const rows = reasons.map((entry) => ({
    name: entry.kind !== "error" ? REASON_NAMES[entry.kind] : entry.reason === "unknown" ? "Error, no kind recorded" : entry.reason,
    share: entry.count / total,
    value: `${portal.number(entry.count)} · ${portal.percent(entry.count, total)}`,
    tone: REASON_TONES[entry.kind],
  }));
  const bars = portal.bars(rows);
  bars.classList.add("reasons"); // wider names, and an error's kind keeps its capitals
  $("reasons").replaceChildren(bars);
}

function showCounts(total) {
  const shown = $("failed").children.length;
  $("showing").replaceChildren(...(total ? ["Showing ", el("b", String(shown)), " of ", el("b", portal.number(total)), ` ${total === 1 ? "failure" : "failures"}`] : ["Showing 0 failures"]));
  $("empty").hidden = total > 0;
  $("empty-title").textContent = filtering() ? "No matching failures" : "No failures";
  $("empty-text").textContent = filtering() ? "Try a different period, or clear the filters." : "No question in this period failed or was left unconfirmed.";
}

// Loads the first page of the failures that match the filters, or (more = true) the page after the one shown.
async function loadList(more = false) {
  const mine = ++ticket;
  setBusy("#refresh", true);
  setBusy("#more", true);
  $("table-card").setAttribute("aria-busy", "true");
  const reply = await portal.get("failures", { ...filtersNow(), limit: PAGE_SIZE, before: more ? nextCursor : "" });
  if (mine !== ticket) return; // a newer search has started: this answer is out of date
  setBusy("#refresh", false);
  setBusy("#more", false);
  $("table-card").removeAttribute("aria-busy");
  if (!reply.ok) {
    if (reply.status !== 401) showNote(problem(reply), "bad"); // a 401 has locked the page, which asks for the key again
    return;
  }
  const { items, total, next, counts, reasons, truncated } = reply.body;
  const rows = items.map(makeRow);
  if (more) $("failed").append(...rows);
  else $("failed").replaceChildren(...rows);
  nextCursor = next;
  $("more").hidden = next == null;
  showNote(truncated ? "This period holds more failures than the page reads, so it shows only the newest ones." : "", truncated ? "bad" : "");
  showSummary(counts);
  showReasons(reasons, total);
  showCounts(total);
}

// ---- wiring ----

for (const id of ["f-days", "f-kind"]) $(id).addEventListener("change", () => loadList());
$("f-user").addEventListener("input", () => {
  clearTimeout(typing);
  typing = setTimeout(() => loadList(), 300);
});
$("clear").addEventListener("click", () => {
  $("f-user").value = $("f-kind").value = "";
  $("f-days").value = "30";
  loadList();
});
$("refresh").addEventListener("click", () => !isBusy("#refresh") && loadList());
$("more").addEventListener("click", () => nextCursor != null && !isBusy("#more") && loadList(true));
$("lock-btn").addEventListener("click", () => staff.lock("The Staff Portal is locked. Enter the admin key to open it again."));

// The page stays hidden until the server accepts the admin key, and loads itself each time it opens.
staff.guard(() => loadList());
