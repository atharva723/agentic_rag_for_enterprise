// Agent Studio: a map of the agent as it runs now, the path one question took, and editing what each step is told and asks.
// Data: GET /api/staff/agent (app/control/agent_map.py), POST /api/staff/agent/publish and /restore (app/studio.py), and
// GET /api/staff/executions for the paths. See app/api/control.py. The page is hidden until the server accepts the admin key (staff.js).
// Text goes in with textContent only (el() in common.js), so a prompt or a question cannot inject HTML.

const BOX = { width: 168, height: 56, gap: 16, row: 52, left: 56, edge: 16 }; // the map's sizes, in pixels
const ENDS = { __start__: "Question", __end__: "Done" };

let agent = null; // {version, fallback_model, models, nodes, edges, history} from the server
let picked = "route_question"; // the step whose details show
let chosen = new URLSearchParams(location.search).get("run") ?? ""; // the question whose path is wanted (its number), or ""
let path = null; // that question in full, once it is here and has steps
let sending = false; // a publish or restore is on its way
const liveValues = new Map(); // setting name -> the live value
const draft = new Map(); // setting name -> a new value, only where it differs from the live one
let test = null; // {status, draft, result} from GET /api/staff/agent/test
let testing = null; // the timer that asks how a test is going
let tested = { key: "", before: undefined }; // the draft the last test here was started with, and the newest result before it

const LEVELS = {
  agent: "It asks the real agent 10 questions and uses about 30,000 Groq tokens. It takes about 6 minutes.",
  judge: "It asks the real agent 10 questions and an AI judge reads each answer: about 40,000 Groq tokens and 8 minutes.",
  followups: "It asks the real agent 11 follow-up questions: about 35,000 Groq tokens and 7 minutes.",
  search: "",
};

const showNote = (text, tone = "") => Object.assign($("note"), { textContent: text, className: `form-note ${tone}`.trim(), hidden: !text });
const say = (text, tone = "") => Object.assign($("publish-note"), { textContent: text, className: `form-note ${tone}`.trim(), hidden: !text });
const nodeName = (id) => ENDS[id] ?? portal.stepName(id);
const valueOf = (name) => (draft.has(name) ? draft.get(name) : liveValues.get(name));
const settingsOf = (node) => [...node.models, ...node.prompts, ...node.settings];
const edited = (id) => settingsOf(agent.nodes.find((node) => node.id === id)).some((entry) => draft.has(entry.name));
const draftKey = () => JSON.stringify([...draft].sort());
const running = () => test?.status.state === "running";
const testIsCurrent = () => Boolean(draft.size && test?.result && tested.key === draftKey() && test.result.id !== tested.before);

// Which row each step sits in and in what order, worked out from the arrows, so a new step finds its own place. An arrow that closes a
// loop (a retry) is set aside; every other step sits one row below the lowest step that leads to it. Returns { rows: [[id]], back: Set }.
function arrange(edges) {
  const next = (id) => edges.filter((edge) => edge.from === id).map((edge) => edge.to);
  const back = new Set(); // "from>to"
  const seen = new Set();
  const open = new Set();
  const order = [];
  const walk = (id) => {
    seen.add(id);
    open.add(id);
    for (const to of next(id)) {
      if (open.has(to)) back.add(`${id}>${to}`);
      else if (!seen.has(to)) walk(to);
    }
    open.delete(id);
    order.unshift(id); // so every step comes before the ones it leads to
  };
  walk("__start__");
  const row = new Map(order.map((id) => [id, 0]));
  for (const id of order) for (const to of next(id)) if (!back.has(`${id}>${to}`)) row.set(to, Math.max(row.get(to), row.get(id) + 1));
  const rows = [];
  for (const id of order) (rows[row.get(id)] ??= []).push(id);
  // both ends of a long way back go on the left, so its line has room to go round
  const far = new Set([...back].map((key) => key.split(">")).filter(([from, to]) => row.get(from) - row.get(to) > 1).flat());
  for (const ids of rows) ids.sort((a, b) => far.has(b) - far.has(a));
  return { rows, back };
}

// What a question went through: the arrows it took ("from>to"), the turns at which it was at each step, and the steps that failed.
function trail(run) {
  const steps = run?.steps ?? [];
  const ids = steps.map((step) => step.step);
  const finished = !["busy", "error"].includes(run?.outcome);
  const all = ids.length ? ["__start__", ...ids, ...(finished ? ["__end__"] : [])] : [];
  const visits = new Map();
  ids.forEach((id, i) => visits.set(id, [...(visits.get(id) ?? []), i + 1]));
  return { used: new Set(all.slice(1).map((to, i) => `${all[i]}>${to}`)), visits, failed: new Set(steps.filter((step) => step.failed).map((step) => step.step)) };
}

// Where each step goes on the canvas, each row centred.
function positions(rows) {
  const wide = (count) => count * BOX.width + (count - 1) * BOX.gap;
  const full = wide(Math.max(...rows.map((ids) => ids.length)));
  const at = new Map();
  rows.forEach((ids, row) =>
    ids.forEach((id, i) => at.set(id, { x: BOX.left + (full - wide(ids.length)) / 2 + i * (BOX.width + BOX.gap), y: BOX.edge + row * (BOX.height + BOX.row) })),
  );
  return { at, width: BOX.left + full + BOX.edge, height: 2 * BOX.edge + rows.length * (BOX.height + BOX.row) - BOX.row };
}

// The line of one arrow, and where its words go. `two` = there is also an arrow the other way, so the two run side by side.
function route(edge, at, back, two) {
  const a = at.get(edge.from);
  const b = at.get(edge.to);
  const half = BOX.width / 2;
  const down = b.y > a.y;
  const far = Math.abs(b.y - a.y) > BOX.height + BOX.row; // passes other rows
  if (far && back.has(`${edge.from}>${edge.to}`)) {
    const out = Math.min(a.x, b.x) - 40; // round the left side
    const [y1, y2] = [a.y + BOX.height / 2, b.y + BOX.height / 2];
    return { d: `M${a.x},${y1} C${out},${y1} ${out},${y2} ${b.x},${y2}` };
  }
  const shift = two ? (down ? 18 : -18) : 0;
  const [x1, x2] = [a.x + half + shift, b.x + half + shift];
  const [y1, y2] = down ? [a.y + BOX.height, b.y] : [a.y, b.y + BOX.height];
  const label = { x: x2 + (shift < 0 ? -7 : 7), y: y2 - 10, "text-anchor": shift < 0 ? "end" : "start" };
  if (far) {
    // go down through the nearest space between the steps of the rows in between, so the line does not hide behind one
    const inTheWay = [...at.values()].filter((p) => p.y > a.y && p.y < b.y).map((p) => [p.x - BOX.gap / 2, p.x + BOX.width + BOX.gap / 2]);
    const free = inTheWay.flat().filter((x) => !inTheWay.some(([from, to]) => x > from && x < to));
    const x = free.sort((m, n) => Math.abs(m - x1) - Math.abs(n - x1))[0] ?? x1;
    const r = BOX.row;
    return { d: `M${x1},${y1} C${x1},${y1 + r} ${x},${y1} ${x},${y1 + r} L${x},${y2 - r} C${x},${y2} ${x2},${y2 - r} ${x2},${y2}`, label };
  }
  const bend = (y2 - y1) / 2;
  return { d: `M${x1},${y1} C${x1},${y1 + bend} ${x2},${y2 - bend} ${x2},${y2}`, label };
}

const svg = (tag, attributes = {}) => {
  const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [name, value] of Object.entries(attributes)) node.setAttribute(name, value);
  return node;
};

// The arrow heads: one per line colour.
function tips() {
  const defs = svg("defs");
  for (const kind of ["plain", "loop", "used"]) {
    const marker = svg("marker", { id: `tip-${kind}`, viewBox: "0 0 10 10", refX: 9, refY: 5, markerWidth: 7, markerHeight: 7, markerUnits: "userSpaceOnUse", orient: "auto" });
    marker.append(svg("path", { d: "M0,0 L10,5 L0,10 z", class: `tip ${kind}` }));
    defs.append(marker);
  }
  return defs;
}

function box(id, place, turns, failed) {
  const isStep = !(id in ENDS);
  const node = el(isStep ? "button" : "div", "", { className: `node${isStep ? "" : " end"}${turns ? " visited" : ""}${failed ? " failed" : ""}` });
  node.append(el("span", nodeName(id)));
  if (turns) {
    const badge = el("span", "", { className: "order" });
    badge.append(el("span", failed ? ", failed at turn " : ", turn ", { className: "sr-only" }), turns.join(", "));
    node.append(badge);
  }
  Object.assign(node.style, { left: `${place.x}px`, top: `${place.y}px`, width: `${BOX.width}px`, height: `${BOX.height}px` });
  if (!isStep) return node;
  node.type = "button";
  node.dataset.id = id;
  node.setAttribute("aria-pressed", String(id === picked));
  node.addEventListener("click", () => {
    picked = id;
    for (const other of $("map").querySelectorAll("button")) other.setAttribute("aria-pressed", String(other.dataset.id === id));
    showStep();
    $("step").scrollIntoView({ block: "nearest" }); // under the map on a narrow screen
  });
  return node;
}

function drawMap() {
  const { rows, back } = arrange(agent.edges);
  const { at, width, height } = positions(rows);
  const { used, visits, failed } = trail(path);
  const art = svg("svg", { class: "map-lines", width, height, "aria-hidden": "true" }); // the arrows are also in words, under "Goes to"
  const words = [];
  art.append(tips());
  const key = (edge) => `${edge.from}>${edge.to}`;
  for (const edge of [...agent.edges].sort((a, b) => used.has(key(a)) - used.has(key(b)))) { // the path is drawn on top
    const two = agent.edges.some((other) => other.from === edge.to && other.to === edge.from);
    const { d, label } = route(edge, at, back, two);
    const loop = back.has(key(edge));
    const look = `line${edge.conditional ? " choice" : ""}${loop ? " loop" : ""}${used.has(key(edge)) ? " used" : ""}`;
    art.append(svg("path", { d, class: look, "marker-end": `url(#tip-${used.has(key(edge)) ? "used" : loop ? "loop" : "plain"})` }));
    if (edge.when && label) {
      const text = svg("text", label);
      text.textContent = edge.when;
      words.push(text);
    }
  }
  art.append(...words); // over every line
  const map = el("div", "", { className: `map${visits.size ? " tracing" : ""}` });
  Object.assign(map.style, { width: `${width}px`, height: `${height}px` });
  map.append(art, ...rows.flat().map((id) => box(id, at.get(id), visits.get(id), failed.has(id))));
  $("map").replaceChildren(map);
  $("map").scrollLeft = (width - $("map").clientWidth) / 2; // on a narrow screen, start in the middle, where the flow starts
  showDraft();
}

// The count of unpublished changes, the buttons, which steps on the map have one, and what the test panel says about them.
function showDraft() {
  $("draft-count").textContent = draft.size ? plural(draft.size, "unpublished change") : "No unpublished changes";
  for (const id of ["publish", "discard"]) $(id).setAttribute("aria-disabled", String(!draft.size || sending));
  $("test").setAttribute("aria-disabled", String(!draft.size || sending || running()));
  showHint();
  showResult();
  for (const button of $("map").querySelectorAll("button")) {
    button.classList.toggle("edited", edited(button.dataset.id));
    if (edited(button.dataset.id)) button.setAttribute("aria-description", "Has unpublished changes");
    else button.removeAttribute("aria-description");
  }
}

function change(name, value) {
  if (value === liveValues.get(name)) draft.delete(name);
  else draft.set(name, value);
  say("");
  showDraft();
}

const option = (id, text) => el("option", text, { value: String(id) });

function field(title, control) {
  const wrap = el("div", "", { className: "s-field" });
  wrap.append(el("label", title, { htmlFor: control.id }), control);
  return wrap;
}

function modelField(entry) {
  const select = el("select", "", { className: "field", id: entry.name.replace(":", "-") });
  select.append(option("fast", `${agent.models.fast} (small)`), option("answer", `${agent.models.answer} (big)`));
  select.value = valueOf(entry.name);
  select.addEventListener("change", () => change(entry.name, select.value));
  return field(entry.title, select);
}

function numberField(entry) {
  const input = el("input", "", { className: "field", type: "number", id: entry.name, min: entry.min, max: entry.max, step: 1, value: valueOf(entry.name) });
  input.addEventListener("input", () => change(entry.name, Number.isInteger(input.valueAsNumber) ? input.valueAsNumber : liveValues.get(entry.name)));
  input.addEventListener("change", () => (input.value = valueOf(entry.name))); // left empty: show what will be used
  return field(`${entry.title} (${entry.min} to ${entry.max})`, input);
}

// A prompt with its safety lines and its {blanks} marked.
function promptText(entry) {
  const escaped = entry.locked.map((line) => line.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
  const parts = entry.text.split(new RegExp(`(${[...escaped, "\\{\\w+\\}"].join("|")})`, "g")); // the odd parts are the marked ones
  const block = el("p", "", { className: "prompt" });
  block.append(...parts.map((part, i) => (i % 2 ? el("mark", part, { className: entry.locked.includes(part) ? "locked" : "blank" }) : part)));
  return block;
}

// One prompt: its text with an Edit button, or, once edited, a box to type in, with what it must keep under it.
function promptField(step, entry) {
  const wrap = el("div", "", { className: "s-prompt" });
  const must = [...entry.blanks.map((name) => [`{${name}}`, "blank"]), ...entry.locked.map((line) => [line, "locked"])];
  const reader = () => {
    const edit = el("button", "Edit", { type: "button", className: "mini-btn" });
    edit.setAttribute("aria-label", `Edit: ${step}, ${entry.title}`);
    edit.addEventListener("click", () => {
      wrap.replaceChildren(...editor());
      wrap.querySelector("textarea").focus();
    });
    return [promptText(entry), edit];
  };
  const editor = () => {
    const area = el("textarea", "", { className: "field prompt-edit", value: valueOf(entry.name), rows: 12 });
    area.setAttribute("aria-label", `${step}: ${entry.title}`);
    const missing = el("p", "", { className: "form-note bad" });
    missing.setAttribute("role", "status");
    const checkKept = () => {
      const lost = must.filter(([part]) => !area.value.includes(part)).map(([part]) => `"${part}"`);
      missing.textContent = lost.length ? `Publish will refuse this: it lost ${lost.join(", ")}` : "";
    };
    area.addEventListener("input", () => {
      change(entry.name, area.value.trim());
      checkKept();
    });
    checkKept();
    const keep = el("p", must.length ? "Keep: " : "", { className: "keep" });
    keep.append(...must.flatMap(([part, look]) => [el("mark", part, { className: look }), " "]));
    const undo = el("button", "Undo my edit", { type: "button", className: "mini-btn" });
    undo.addEventListener("click", () => {
      change(entry.name, liveValues.get(entry.name));
      wrap.replaceChildren(...reader());
      wrap.querySelector("button").focus(); // the button that was pressed is gone
    });
    return [area, keep, missing, undo];
  };
  wrap.replaceChildren(...(draft.has(entry.name) ? editor() : reader()));
  return wrap;
}

function showStep() {
  const node = agent.nodes.find((entry) => entry.id === picked);
  if (!node) return $("step").replaceChildren();
  const goes = el("ul", "", { className: "plain-steps" });
  goes.append(...agent.edges.filter((edge) => edge.from === picked).map((edge) => el("li", `${nodeName(edge.to)}${edge.when ? ` (if ${edge.when})` : ""}`)));
  const models = node.models.length
    ? [...node.models.map(modelField), el("p", "Small: cheaper, with shorter replies. Big: better judgement. Each has its own daily limit.", { className: "muted-line" })]
    : [el("p", "No AI in this step.", { className: "muted-line" })];
  $("step").replaceChildren(
    el("h2", nodeName(picked)),
    el("p", node.does),
    ...models,
    ...node.settings.map(numberField),
    portal.section("Goes to", goes),
    ...node.prompts.map((entry) => portal.section(entry.title, promptField(nodeName(picked), entry))),
  );
}

function diffBlock(changed) {
  const block = el("pre", "", { className: "diff" });
  const lines = changed.diff.filter((line) => !line.startsWith("@@"));
  // a space after the + or -, so a prompt line that is itself a "- " bullet still reads
  block.append(...lines.map((line) => el("span", `${line[0]} ${line.slice(1)}\n`, { className: line.startsWith("+") ? "add" : line.startsWith("-") ? "del" : "" })));
  return portal.section(changed.label, block);
}

function versionItem(number, title, changes) {
  const item = el("li", "", { className: "version" });
  const head = el("div", "", { className: "v-head" });
  head.append(el("b", title));
  if (number === agent.version) head.append(el("span", "Live", { className: "status ok" }));
  else {
    const back = el("button", "Restore", { type: "button", className: "mini-btn" });
    back.setAttribute("aria-label", `Restore ${title}`);
    back.addEventListener("click", () => restoreVersion(number));
    head.append(back);
  }
  item.append(head);
  if (changes.length) {
    const more = el("details");
    more.append(el("summary", `Changed: ${changes.map((entry) => entry.label).join(", ")}`), ...changes.map(diffBlock));
    item.append(more);
  }
  return item;
}

function showVersions() {
  const items = agent.history.map((entry) => versionItem(entry.version, `Version ${entry.version}, ${friendlyDate(entry.created_at)}`, entry.changes));
  $("versions").replaceChildren(...items, versionItem(0, "Original, as written in the code", []));
}

// Publish or restore. The server makes a new version or says in plain words why not.
async function send(action, body) {
  sending = true;
  showDraft();
  say(action === "publish" ? "Publishing…" : "Restoring…");
  const reply = await portal.post(`agent/${action}`, body);
  sending = false;
  if (!reply.ok) {
    showDraft();
    return say(reply.status === 401 ? "" : problem(reply), "bad");
  }
  draft.clear();
  await openPage();
  say(`Version ${reply.body.version} is live.`, "good");
}

function restoreVersion(number) {
  const what = number ? `version ${number}` : "the original";
  if (!sending && confirm(`Make ${what} live again? It answers every new question from now on.${draft.size ? " Your unpublished changes will be dropped." : ""}`)) {
    send("restore", { base: agent.version, version: number });
  }
}

function publish() {
  if (!draft.size || sending) return;
  const { result } = test ?? {};
  const proof = testIsCurrent()
    ? `The test of this draft: ${result.passed} of ${result.questions} passed${result.published?.worse.length ? `, ${result.published.worse.length} got worse` : ""}.`
    : "This draft has not been tested.";
  if (confirm(`Publish ${plural(draft.size, "change")}? Every new question uses them at once. You can restore an earlier version at any time.\n\n${proof}`)) {
    send("publish", { base: agent.version, changes: Object.fromEntries(draft) });
  }
}

// ---- testing the draft ----

// What the chosen check would miss of the changes made.
function showHint() {
  const level = $("test-level").value;
  const notes = [];
  if (!draft.size) notes.push("Change something first.");
  if (level === "search" && draft.size && !draft.has("top_k")) notes.push("The search check cannot test these changes: it only measures the results per search.");
  if (level !== "followups" && (draft.has("FOLLOW_UP") || draft.has("memory_turns"))) notes.push("Only the follow-up check asks follow-up questions, so choose it to test those changes.");
  if (draft.has("fallback_model")) notes.push("No check tests the switch to the other model: it only acts when a limit is hit.");
  $("test-hint").textContent = notes.join(" ");
}

const failedIds = (ids) => (ids.length ? ids.join(", ") : "none");

// The newest draft test beside the published settings: how many questions passed in each, and which got worse or better.
function showResult() {
  const result = test?.result;
  if (!result) return $("test-result").replaceChildren();
  const published = result.published;
  const lines = [["Tested", result.tested.join(", ")]];
  if (result.kind === "retrieval") {
    const scores = (s) => `Recall ${portal.score(s.recall)}, Precision ${portal.score(s.precision)}, MRR ${portal.score(s.mrr)}`;
    lines.push(["Draft", scores(result.scores)]);
    if (published) lines.push(["Published", scores(published.scores)]);
  } else {
    lines.push(["Draft", `${result.passed} of ${result.questions} passed`]);
    if (published) lines.push(["Published", `${published.passed} of ${published.compared} passed (the same questions)`]);
    lines.push(["Failed in the draft", failedIds(result.failed)]);
    const tokens = Object.values(result.scores.tokens ?? {}).reduce((sum, n) => sum + n, 0);
    if (tokens) lines.push(["Tokens used", portal.number(tokens)]);
  }
  const head = el("p", `Last draft test, ${friendlyDate(result.started_at)}${result.stopped ? " (stopped early)" : ""}`, { className: "test-head" });
  const blocks = [head, portal.facts(lines)];
  if (result.stopped) blocks.push(el("p", result.stopped, { className: "form-note bad" }));
  if (published) {
    const verdict = published.worse.length ? `Got worse: ${published.worse.join(", ")}.` : "No question got worse.";
    const better = published.better.length ? ` Got better: ${published.better.join(", ")}.` : "";
    blocks.push(el("p", verdict + better, { className: `form-note ${published.worse.length ? "bad" : "good"}` }));
    blocks.push(el("p", `Compared with a run of ${published.version ? `version ${published.version}` : "the original settings"}, ${friendlyDate(published.started_at)}.`, { className: "muted-line" }));
  } else {
    blocks.push(el("p", "Nothing to compare with yet: run the same check on the Evaluation page.", { className: "muted-line" }));
  }
  if (!testIsCurrent()) blocks.push(el("p", "This result is not for your current draft.", { className: "muted-line" }));
  const link = el("a", "Open on the Evaluation page", { href: "/staff/evals/", className: "strip-link" });
  link.setAttribute("data-staff", "");
  blocks.push(link);
  $("test-result").replaceChildren(...blocks);
}

function showTest(body) {
  test = body;
  const { state, done, total, current, message } = body.status;
  const bar = state === "running" ? [portal.bars([{ name: body.draft ? "Testing" : "Another run", share: total ? done / total : 0, value: total ? `${done} of ${total}` : "" }])] : [];
  const words = body.draft
    ? `${current ? `Asking ${current}. ` : "Starting. "}The run keeps going if you leave this page.`
    : "An evaluation is already running. A draft can be tested when it ends.";
  $("test-progress").replaceChildren(...bar, ...(bar.length ? [el("p", words, { className: "muted-line" })] : []));
  if (body.draft && state === "failed") showTestNote(`The test did not finish. ${message}`.trim(), "bad");
  else if (state !== "idle") showTestNote("");
  showDraft();
}

const showTestNote = (text, tone = "") => Object.assign($("test-note"), { textContent: text, className: `form-note ${tone}`.trim(), hidden: !text });

// Asks how a test is going, again and again until it ends.
async function watchTest() {
  clearTimeout(testing);
  const reply = await portal.get("agent/test");
  if (reply.status === 401) return; // the key was refused: the page is locked, and asks for it again
  if (!reply.ok) {
    testing = setTimeout(watchTest, 6000); // a hiccup: try again a little later
    return;
  }
  showTest(reply.body);
  if (running()) testing = setTimeout(watchTest, 3000);
}

async function testDraft() {
  if (!draft.size || sending || running()) return;
  const level = $("test-level").value;
  if (LEVELS[level] && !confirm(`Test this draft?\n\n${LEVELS[level]} The free plan gives 200,000 tokens a day for each model, and the chat shares them.`)) return;
  $("test").setAttribute("aria-disabled", "true");
  showTestNote("Starting…");
  const key = draftKey();
  const reply = await portal.post("agent/test", { base: agent.version, changes: Object.fromEntries(draft), level });
  if (!reply.ok) {
    showTestNote(reply.status === 401 ? "" : problem(reply), "bad");
    return showDraft();
  }
  tested = { key, before: test?.result?.id };
  showTestNote("");
  showTest({ status: reply.body, draft: true, result: test?.result ?? null });
  watchTest();
}

async function listQuestions() {
  const reply = await portal.get("executions", { days: 30, limit: 20, tz: portal.zone() });
  if (!reply.ok) return;
  $("run").replaceChildren(option("", "None"), ...reply.body.items.map((item) => option(item.id, `${friendlyDate(item.created_at)} · ${item.question.slice(0, 80)}`)));
}

async function showPath() {
  if (!/^\d{1,15}$/.test(chosen)) chosen = "";
  const wanted = chosen;
  if (wanted && ![...$("run").options].some((entry) => entry.value === wanted)) $("run").append(option(wanted, `Question ${wanted}`));
  $("run").value = wanted;
  const reply = wanted ? await portal.get(`executions/${wanted}`) : null;
  if (wanted !== chosen || reply?.status === 401) return; // another question was picked meanwhile, or the page is locked
  path = reply?.ok && reply.body.steps?.length ? reply.body : null;
  let note = "";
  if (reply && !reply.ok) note = problem(reply);
  else if (reply && !path) note = "The steps of this question were not recorded, so there is no path to show.";
  else if (path) {
    const by = path.config_version ? `version ${path.config_version}` : "the original settings";
    note = `Answered with ${by}. Path: ${path.steps.map((step) => nodeName(step.step)).join(" → ")}.`;
  }
  $("path-note").textContent = note;
  drawMap();
}

// What the server says is live, kept beside the unpublished changes. A change that is now the live value is no longer a change.
function take(body) {
  agent = body;
  liveValues.clear();
  liveValues.set("fallback_model", agent.fallback_model);
  for (const entry of agent.nodes.flatMap(settingsOf)) liveValues.set(entry.name, "text" in entry ? entry.text.trim() : entry.value);
  for (const [name, value] of draft) if (value === liveValues.get(name)) draft.delete(name);
  $("live-title").textContent = agent.version ? `Live now: version ${agent.version}` : "Live now: the original, as written in the code";
  Object.assign($("fallback"), { checked: valueOf("fallback_model"), disabled: false });
}

async function openPage() {
  if (isBusy("#refresh")) return;
  setBusy("#refresh", true);
  if (!agent) $("map").replaceChildren(portal.skeleton(6));
  const [reply] = await Promise.all([portal.get("agent"), listQuestions()]);
  setBusy("#refresh", false);
  if (reply.status === 401) return; // the key was refused: the page is locked, and asks for it again
  showNote(reply.ok ? "" : problem(reply), "bad");
  if (!reply.ok) {
    if (!agent) $("map").replaceChildren();
    return;
  }
  take(reply.body);
  showStep();
  showVersions();
  showDraft();
  await Promise.all([showPath(), watchTest()]);
}

$("run").addEventListener("change", () => {
  chosen = $("run").value;
  if (agent) showPath();
});
$("fallback").addEventListener("change", () => change("fallback_model", $("fallback").checked));
$("publish").addEventListener("click", publish);
$("test").addEventListener("click", testDraft);
$("test-level").addEventListener("change", showHint);
$("discard").addEventListener("click", () => {
  if (!draft.size || sending || !confirm(`Drop ${plural(draft.size, "unpublished change")}?`)) return;
  draft.clear();
  $("fallback").checked = valueOf("fallback_model");
  showStep();
  showDraft();
  say("");
});
window.addEventListener("beforeunload", (event) => draft.size && event.preventDefault()); // leaving would lose the changes
$("refresh").addEventListener("click", () => {
  say("");
  openPage();
});
$("lock-btn").addEventListener("click", () => staff.lock("The Staff Portal is locked. Enter the admin key to open it again."));
staff.guard(openPage); // the page stays hidden until the server accepts the admin key, and loads itself each time it opens
