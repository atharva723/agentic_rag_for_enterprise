// Executions: every question the assistant was asked, newest first, with filters on top. A click opens one in full: the path it took with the
// time of each step, the router's decision, the evidence the grader saw, the sources and any error.
// Data: GET /api/staff/executions (the list) and GET /api/staff/executions/{id} (one). See app/control/runs.py.
// The page is hidden until the server accepts the admin key (staff.js). Text from questions, the web and errors goes in with textContent only.

const PAGE_SIZE = 25;
const ROUTES = { kb: "Search the company documents", direct: "Just chat, no search" };
const FAILED_TEXT = {
  busy: "The AI service refused the request (a rate limit), so no answer was made. The person saw a plain \"busy\" message, and the question did not count against their limit.",
  error: "Something broke while the agent was working. The person saw a plain error message. Only staff can see the reason below.",
};

let nextCursor = null; // the id the next page continues after, or null at the end of the list
let ticket = 0; // counts the searches, so the answer to an older one is dropped
let typing = null; // waits for a pause in typing before searching
let linkedId = new URLSearchParams(location.search).get("id"); // an execution to open when the page opens (the Overview links here)
const sheet = $("detail");

const showNote = (text, tone = "") => Object.assign($("note"), { textContent: text, className: `form-note ${tone}`.trim(), hidden: !text }); // no text, no gap on the page
const asList = (value) => (Array.isArray(value) ? value : []);
const asObjects = (value) => asList(value).filter((item) => item && typeof item === "object");

// ---- the list ----

const filtersNow = () => ({ days: $("f-days").value, status: $("f-status").value, source: $("f-source").value, user: $("f-user").value.trim(), q: $("f-text").value.trim(), tz: portal.zone() });
const filtering = () => Boolean($("f-text").value.trim() || $("f-user").value.trim() || $("f-status").value || $("f-source").value || $("f-days").value !== "30");

function makeRow(item) {
  const open = () => {
    const button = el("button", "", { type: "button", className: "link-cell" });
    button.addEventListener("click", () => openRun(item.id));
    return button;
  };
  const filterUser = (id) => {
    $("f-user").value = id;
    loadList();
  };
  const tr = portal.row(item, { open, filterUser });
  tr.classList.add("clickable");
  tr.addEventListener("click", (event) => !event.target.closest("button, a") && openRun(item.id)); // the row opens it too (the button is for the keyboard)
  return tr;
}

function showCounts(total) {
  const shown = $("runs").children.length;
  $("showing").replaceChildren(...(total ? ["Showing ", el("b", String(shown)), " of ", el("b", portal.number(total)), ` ${total === 1 ? "execution" : "executions"}`] : ["Showing 0 executions"]));
  $("empty").hidden = total > 0;
  $("empty-title").textContent = filtering() ? "No matching executions" : "No questions yet";
  $("empty-text").textContent = filtering() ? "Try a different search, or clear the filters." : "When someone asks the assistant something, it shows up here.";
}

// Loads the first page of the executions that match the filters, or (more = true) the page after the one shown.
async function loadList(more = false) {
  const mine = ++ticket;
  setBusy("#refresh", true);
  setBusy("#more", true);
  $("table-card").setAttribute("aria-busy", "true");
  const reply = await portal.get("executions", { ...filtersNow(), limit: PAGE_SIZE, before: more ? nextCursor : "" });
  if (mine !== ticket) return; // a newer search has started: this answer is out of date
  setBusy("#refresh", false);
  setBusy("#more", false);
  $("table-card").removeAttribute("aria-busy");
  if (!reply.ok) {
    if (reply.status !== 401) showNote(problem(reply), "bad"); // a 401 has locked the page, which asks for the key again
    return;
  }
  const { items, total, next } = reply.body;
  const rows = items.map(makeRow);
  if (more) $("runs").append(...rows);
  else $("runs").replaceChildren(...rows);
  nextCursor = next;
  $("more").hidden = next == null;
  showNote("");
  showCounts(total);
}

// ---- one execution in full ----

const { section, facts } = portal; // a titled block of the window, and name and value pairs as a list

// A source as text, or as a link when it is a web page (only http and https are linked).
function sourceNode(source, kind) {
  const text = String(source ?? "");
  if (kind === "web" && /^https?:\/\//i.test(text)) {
    return el("a", text.replace(/^https?:\/\/(www\.)?/i, ""), { href: text, target: "_blank", rel: "noopener noreferrer", title: text });
  }
  return el("b", text || "(unknown source)", { title: text });
}

function headBlock(run) {
  const meta = el("div", "", { className: "d-meta" });
  meta.append(portal.pill(run.status), el("span", portal.sourceName(run.source_used)), el("span", when.format(new Date(run.created_at))));
  const head = el("div", "", { className: "d-head" });
  head.append(meta, el("blockquote", run.question, { className: "d-question" }));
  return head;
}

function factsBlock(run) {
  const unknown = "Not recorded";
  const used = Object.entries(run.tokens_by_model ?? {});
  const user = el("span");
  if (run.user_id) {
    const only = el("button", "Show only this user", { type: "button", className: "chip-link", title: "Filter the list by this user" });
    only.addEventListener("click", () => {
      $("f-user").value = run.user_id;
      sheet.close();
      loadList();
    });
    user.append(el("span", run.user_id, { className: "mono-wrap" }), " ", only);
  } else {
    user.append("Unknown (asked before accounts)");
  }
  const chat = el("span");
  if (run.conversation_id) {
    const all = el("a", "See the whole chat", { href: `sessions.html?id=${encodeURIComponent(run.conversation_id)}`, className: "chip-link", title: "Open this chat on the Sessions page" });
    all.setAttribute("data-staff", ""); // staff.js asks for the admin key first when the tab has none
    chat.append(el("span", run.conversation_id, { className: "mono-wrap" }), " ", all);
  } else {
    chat.append("Unknown");
  }
  return section(
    "Facts",
    facts([
      ["Time taken", run.latency_ms == null ? unknown : portal.duration(run.latency_ms)],
      ["Tokens", run.tokens == null ? unknown : `${portal.number(run.tokens)}${used.length ? ` (${used.map(([model, n]) => `${model}: ${portal.number(n)}`).join(", ")})` : ""}`],
      ["Web search button", run.recorded ? (run.web ? "On" : "Off") : unknown],
      ["User", user],
      ["Chat", chat],
    ]),
  );
}

function errorBlock(run) {
  if (run.status === "ok" && !run.error) return null;
  const parts = [];
  if (FAILED_TEXT[run.status]) parts.push(el("p", FAILED_TEXT[run.status]));
  if (run.error) parts.push(el("pre", run.error, { className: "d-error" }));
  return parts.length ? section("What went wrong", ...parts) : null;
}

function decisionBlock(decision) {
  if (!decision || !Object.keys(decision).length) return null;
  const yesNo = (value, yes, no) => (value == null ? null : value ? yes : no);
  return section(
    "Decisions",
    facts([
      ["Route", ROUTES[decision.route] ?? decision.route],
      ["Search text", decision.query],
      ["Second search", decision.also],
      ["Restated question", decision.standalone],
      ["Public question", yesNo(decision.public, "Yes: the web could answer it", "No: it needs company information")],
      ["Evidence grade", yesNo(decision.grade == null ? null : decision.grade === "good", "Good enough", "Weak")],
      ["Search rewrites", decision.retries],
    ]),
  );
}

// The steps the agent ran, each with a bar that starts when the step started and lasts as long as it did.
function timeline(steps, latency) {
  const scale = Math.max(Number(latency) || 0, ...steps.map((step) => (Number(step.at) || 0) + (Number(step.ms) || 0)), 1);
  const list = el("ol", "", { className: "timeline" });
  for (const step of steps) {
    const at = Number(step.at) || 0;
    const ms = Number(step.ms) || 0;
    const top = el("div", "", { className: "t-top" });
    top.append(el("b", portal.stepName(step.step)), el("span", step.failed ? `stopped here after ${portal.duration(ms)}` : portal.duration(ms), { className: "t-ms" }));
    const bar = el("i");
    bar.style.marginLeft = `${Math.min((at / scale) * 100, 99)}%`;
    bar.style.width = `${Math.max((ms / scale) * 100, 1)}%`;
    const track = el("div", "", { className: "t-track" });
    track.append(bar);
    const item = el("li", "", { className: step.failed ? "failed" : "" });
    item.append(top, track, ...asList(step.lines).map((line) => el("div", String(line), { className: "t-line" })));
    list.append(item);
  }
  return list;
}

function pathBlock(run) {
  const steps = asObjects(run.steps);
  if (steps.length) return section("Path the agent took", timeline(steps, run.latency_ms));
  const lines = asList(run.trace);
  if (!lines.length) return null;
  const list = el("ol", "", { className: "plain-steps" });
  list.append(...lines.map((line) => el("li", String(line))));
  return section("Path the agent took", el("p", "The time of each step was not recorded for this question."), list);
}

function evidenceBlock(run) {
  const entries = asObjects(run.evidence);
  if (!entries.length) return null;
  const list = el("ul", "", { className: "evidence" });
  for (const entry of entries) {
    const top = el("div", "", { className: "e-top" });
    top.append(sourceNode(entry.source, entry.kind));
    if (Number.isFinite(entry.score)) top.append(el("span", `match ${entry.score.toFixed(2)}`, { className: "e-score" }));
    const item = el("li");
    item.append(top);
    const where = [entry.title, entry.section, entry.date].filter(Boolean).join(" › ");
    if (where) item.append(el("div", where, { className: "e-where" }));
    if (entry.preview) item.append(el("div", String(entry.preview), { className: "e-preview" }));
    list.append(item);
  }
  return section("What the grader saw", el("p", "The evidence behind the final answer, most relevant first. Only the first words of each piece are kept."), list);
}

function citationsBlock(run) {
  const cited = asObjects(run.citations);
  if (!cited.length) return null;
  const list = el("ul", "", { className: "plain-steps" });
  for (const entry of cited) {
    const item = el("li");
    item.append(sourceNode(entry.source, entry.type));
    if (entry.title) item.append(` · ${entry.title}`);
    list.append(item);
  }
  return section("Sources shown to the person", list);
}

function detailBlocks(run) {
  const old = run.recorded ? null : el("p", "This question was asked before detailed recording started, so only its path is kept.", { className: "card-note" });
  return [headBlock(run), old, factsBlock(run), errorBlock(run), decisionBlock(run.decision), pathBlock(run), evidenceBlock(run), citationsBlock(run)].filter(Boolean);
}

async function openRun(id) {
  const reply = await portal.get(`executions/${id}`);
  if (reply.status === 401) return sheet.close(); // the key was refused: the page is locked, and nothing of the log may stay on screen
  if (!reply.ok) return showNote(reply.status === 404 ? "That execution is no longer in the log." : problem(reply), "bad");
  $("detail-title").textContent = `Execution #${reply.body.id}`;
  $("detail-body").replaceChildren(...detailBlocks(reply.body));
  $("detail-body").scrollTop = 0;
  if (!sheet.open) sheet.showModal();
  history.replaceState(null, "", `?id=${reply.body.id}`);
}

// ---- wiring ----

for (const id of ["f-days", "f-status", "f-source"]) $(id).addEventListener("change", () => loadList());
for (const id of ["f-text", "f-user"]) {
  $(id).addEventListener("input", () => {
    clearTimeout(typing);
    typing = setTimeout(() => loadList(), 300);
  });
}
$("clear").addEventListener("click", () => {
  $("f-text").value = $("f-user").value = $("f-status").value = $("f-source").value = "";
  $("f-days").value = "30";
  loadList();
});
$("refresh").addEventListener("click", () => !isBusy("#refresh") && loadList());
$("more").addEventListener("click", () => nextCursor != null && !isBusy("#more") && loadList(true));
$("lock-btn").addEventListener("click", () => staff.lock("The Staff Portal is locked. Enter the admin key to open it again."));
$("detail-close").addEventListener("click", () => sheet.close());
sheet.addEventListener("click", (event) => event.target === sheet && sheet.close()); // a click on the dimmed page behind it
sheet.addEventListener("close", () => history.replaceState(null, "", location.pathname));

// The page stays hidden until the server accepts the admin key, then loads the list (and opens the execution the address names, once).
staff.guard(async () => {
  await loadList();
  const id = Number(linkedId);
  linkedId = null;
  if (Number.isInteger(id) && id > 0) openRun(id);
});
