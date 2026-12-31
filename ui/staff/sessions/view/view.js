// One chat in full: each question with its answer and flags on the left, and the trace of the selected question on the right (the path the agent
// took with the time of each step, its decisions, the evidence it saw, the sources and any error).
// Address: ?id=<chat> (with &q=<execution> to pick a question), or ?run=<execution> to start from one question.
// Data: GET /api/staff/sessions/{id} and GET /api/staff/executions/{id}. See app/control/sessions.py and app/control/runs.py. Answers come from
// the chat's saved messages. The page is hidden until staff.js has checked the sign-in. Text from questions, answers, the web and
// errors goes in with textContent only.

const ROUTES = { kb: "Search the company documents", direct: "Just chat, no search", ticket: "Draft a ticket", my_tickets: "Look up tickets", file: "Read the attached file", document: "Write a document" };
const FLAG_NAMES = { weak_evidence: "Weak evidence", rewritten: "Search rewritten", slow: "Slow answer", web_button: "Web search on" };
const PROBLEMS = ["unconfirmed", "busy", "error"];
const NO_ANSWER = { busy: "No answer: the AI service was busy.", error: "No answer: something broke." };
const FAILED_TEXT = {
  busy: "The AI service refused the request (a rate limit), so no answer was made. The person saw a plain \"busy\" message, and the question did not count against their limit.",
  error: "Something broke while the agent was working. The person saw a plain error message. Only staff can see the reason below.",
};

const asked = new URLSearchParams(location.search);
let chatId = asked.get("id");
let selected = Number(asked.get("q") || asked.get("run")) || null; // the execution whose trace is shown
let items = []; // the questions of the chat
let ticket = 0; // counts the loads, so the answer to an older one is dropped

const showNote = (text, tone = "") => Object.assign($("note"), { textContent: text, className: `form-note ${tone}`.trim(), hidden: !text });
const asList = (value) => (Array.isArray(value) ? value : []);
const asObjects = (value) => asList(value).filter((item) => item && typeof item === "object");
const { section, facts } = portal; // a titled block, and name and value pairs as a list

// ---- the trace of one question ----

// A source as text, or as a link when it is a web page (only http and https are linked).
function sourceNode(source, kind) {
  const text = String(source ?? "");
  if (kind === "web" && /^https?:\/\//i.test(text)) {
    return el("a", text.replace(/^https?:\/\/(www\.)?/i, ""), { href: text, target: "_blank", rel: "noopener noreferrer", title: text });
  }
  return el("b", text || "(unknown source)", { title: text });
}

function button(label, onClick, props = {}) {
  const node = el("button", label, { type: "button", className: "btn", ...props });
  node.addEventListener("click", () => onClick(node));
  return node;
}

async function copy(text, node) {
  const label = node.textContent;
  try {
    await navigator.clipboard.writeText(text);
    node.textContent = "Copied";
    setTimeout(() => (node.textContent = label), 1500);
  } catch {
    showNote(`Copy it from here: ${text}`); // the clipboard is blocked
  }
}

function actionsBlock(run) {
  const box = el("div", "", { className: "row" });
  if (PROBLEMS.includes(run.outcome)) {
    box.append(
      button(run.reviewed ? "Not reviewed after all" : "Mark reviewed", async (node) => {
        node.disabled = true;
        const reply = await portal.review(run.id, !run.reviewed);
        if (reply.ok) return loadChat();
        node.disabled = false;
        if (reply.status !== 401) showNote(problem(reply), "bad");
      }),
    );
  }
  if (run.outcome === "unconfirmed") { // only missing knowledge is fixed by a document
    const add = el("a", "Add document", { className: "btn", href: `/staff/kb/?add=1&for=${encodeURIComponent(run.question.slice(0, 300))}`, title: "Add a document that answers this" });
    box.append(add);
  }
  box.append(button("Copy ID", (node) => copy(String(run.id), node), { title: `Execution ${run.id}` }));
  if (asObjects(run.steps).length) { // no steps recorded, no path to draw
    const map = el("a", "Show on map", { className: "btn", href: `/staff/studio/?run=${run.id}`, title: "See the path of this question on the workflow map" });
    box.append(map);
  }
  return box;
}

function factsBlock(run) {
  const unknown = "Not recorded";
  const used = Object.entries(run.tokens_by_model ?? {});
  const flags = el("span", "", { className: "flags" });
  flags.append(...asList(run.flags).map((flag) => el("span", FLAG_NAMES[flag] ?? flag, { className: "flag" })));
  return section(
    "Facts",
    facts([
      ["Outcome", portal.pill(run.outcome)],
      ["Asked", when.format(new Date(run.created_at))],
      ["Time taken", run.latency_ms == null ? unknown : portal.duration(run.latency_ms)],
      ["Tokens", run.tokens == null ? unknown : `${portal.number(run.tokens)}${used.length ? ` (${used.map(([model, n]) => `${model}: ${portal.number(n)}`).join(", ")})` : ""}`],
      ["Flags", asList(run.flags).length ? flags : null],
      ["Agent settings", run.config_version ? `Version ${run.config_version}` : "Original"],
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
      ["Second search public", decision.also ? yesNo(decision.also_public, "Yes: the web could answer it", "No: it needs company information") : null],
      ["Evidence grade", yesNo(decision.grade == null ? null : decision.grade === "good", "Good enough", decision.also ? "Weak for at least one part" : "Weak")],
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
  return section("Evidence checked", el("p", "What the answer was made from, or what was checked when nothing was confirmed. Only the first words of each piece are kept."), list);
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

function traceBlocks(run) {
  const old = run.recorded ? null : el("p", "This question was asked before detailed recording started, so only its path is kept.", { className: "card-note" });
  return [actionsBlock(run), old, factsBlock(run), errorBlock(run), decisionBlock(run.decision), pathBlock(run), evidenceBlock(run), citationsBlock(run)].filter(Boolean);
}

// ---- the conversation ----

function turn(item, number) {
  const meta = el("button", "", { type: "button", className: "turn-meta", title: "Show the trace of this question" });
  meta.setAttribute("aria-pressed", String(item.id === selected));
  meta.append(el("b", `Question ${number}`), el("span", friendlyDate(item.created_at)), portal.pill(item.outcome));
  meta.append(...asList(item.flags).map((flag) => el("span", FLAG_NAMES[flag] ?? flag, { className: "flag" })));
  if (item.reviewed) meta.append(el("span", "Reviewed", { className: "flag done" }));
  if (item.unverified) meta.append(el("span", "Answer not verified", { className: "flag", title: "Asked before answers were fingerprinted, so the saved message cannot be checked" }));
  const box = el("li", "", { className: `turn${item.id === selected ? " selected" : ""}` });
  const answer = item.answer
    ? el("p", item.answer, { className: "bubble answer" })
    : el("p", NO_ANSWER[item.outcome] ?? "The answer is not available.", { className: "no-answer" });
  box.append(meta, el("p", item.question, { className: "bubble question" }), answer);
  box.addEventListener("click", () => !window.getSelection().toString() && select(item.id)); // not while the person is selecting text to copy
  return box;
}

function drawTurns() {
  $("turns").replaceChildren(...items.map((item, index) => turn(item, index + 1)));
}

async function showTrace() {
  const mine = ++ticket;
  $("trace").replaceChildren(portal.skeleton(8));
  $("trace").setAttribute("aria-busy", "true");
  const reply = await portal.get(`executions/${selected}`);
  if (mine !== ticket) return;
  $("trace").removeAttribute("aria-busy");
  if (!reply.ok) {
    $("trace").replaceChildren();
    if (reply.status !== 401) showNote(reply.status === 404 ? "That question is no longer in the log." : problem(reply), "bad");
    return;
  }
  $("trace").replaceChildren(...traceBlocks(reply.body));
  $("trace").scrollTop = 0;
}

function select(id) {
  if (id === selected) return;
  selected = id;
  history.replaceState(null, "", chatId ? `?id=${encodeURIComponent(chatId)}&q=${id}` : `?run=${id}`);
  drawTurns();
  showTrace();
}

// ---- loading ----

function showHeader(chat) {
  const person = chat.user_id ? portal.userName(chat.user_id, chat.email) : "Unknown person";
  $("title").textContent = chatId ? "Chat" : "Question";
  $("sub").textContent = `${person} · ${plural(chat.questions, "question")} · started ${when.format(new Date(chat.started_at))}`;
  $("copy-chat").hidden = !chatId;
}

// The chat of ?id=, or the single question of ?run= (which has a chat of its own when it was asked in one).
async function readChat() {
  if (!chatId && selected) {
    const reply = await portal.get(`executions/${selected}`);
    if (!reply.ok) return reply;
    chatId = reply.body.conversation_id || null;
    if (!chatId) {
      const run = reply.body;
      return { ok: true, body: { user_id: run.user_id, email: run.email, questions: 1, started_at: run.created_at, items: [{ ...run, answer: null }], answers_problem: "This question was not asked in a saved chat, so there is no answer to show." } };
    }
  }
  return chatId ? portal.get(`sessions/${encodeURIComponent(chatId)}`) : { ok: false, status: 404, body: {} };
}

async function loadChat() {
  setBusy("#refresh", true);
  if (!items.length) {
    $("turns").replaceChildren(el("li", "", { className: "turn" }), el("li", "", { className: "turn" }));
    for (const box of $("turns").children) box.append(portal.skeleton(4));
    $("trace").replaceChildren(portal.skeleton(8));
  }
  const reply = await readChat();
  setBusy("#refresh", false);
  if (!reply.ok) {
    $("turns").replaceChildren();
    $("trace").replaceChildren();
    if (reply.status !== 401) showNote(reply.status === 404 ? "That chat is not in the log." : problem(reply), "bad");
    return;
  }
  const chat = reply.body;
  items = chat.items;
  showHeader(chat);
  showNote(chat.answers_problem ?? "");
  if (chat.truncated) showNote(`Only the first ${portal.number(items.length)} of ${portal.number(chat.questions)} questions are listed.`);
  if (!items.some((item) => item.id === selected)) {
    selected = (items.find((item) => PROBLEMS.includes(item.outcome) && !item.reviewed) ?? items[0])?.id ?? null; // open on what needs a look
  }
  drawTurns();
  if (selected) showTrace();
}

// ---- wiring ----

try {
  const filters = sessionStorage.getItem("rag.sessions");
  if (filters) $("back").href = `/staff/sessions/?${filters}`;
} catch {
  /* blocked storage: the link goes to the whole list */
}
$("copy-chat").addEventListener("click", () => chatId && copy(chatId, $("copy-chat-label")));
$("refresh").addEventListener("click", () => !isBusy("#refresh") && loadChat());
// The page stays hidden until staff.js has checked who is signed in.
staff.guard(() => loadChat());
