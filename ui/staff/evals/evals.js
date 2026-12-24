// Evaluation: how well the assistant does on a fixed list of questions, run after run. Every run of the evaluation tool (`python -m evals`) is saved and
// copied to the Supabase table eval_runs, so this page can show whether a change made the assistant better or worse. The button starts a run: the server
// runs the tool as a process of its own (see app/control/evalruns.py), and the page follows it until it ends.
// Data: GET /api/staff/evals (the runs, and the run in progress), GET /api/staff/evals/status (asked every few seconds while a run goes),
// GET /api/staff/evals/<id> (one run with its questions), POST /api/staff/evals/run.
// The page is hidden until the server accepts the admin key (staff.js). Text from answers goes in with textContent only.

const { section, facts } = portal;

const LEVELS = {
  search: {
    about: "Searches the knowledge base with each company question as it was typed, and scores Recall, Precision and MRR. It uses no AI tokens and takes about a minute.",
    confirm: "",
  },
  agent: {
    about: "Asks the real agent 10 questions and checks the path it took, the sources it cited and the facts in each answer. It takes about 6 minutes.",
    confirm:
      "Run the agent check?\n\nIt asks the real agent 10 questions and uses about 30,000 Groq tokens. The free plan gives 200,000 a day for each model, and the chat shares them. It takes about 6 minutes.",
  },
  judge: {
    about: "The agent check, and an AI judge also reads each answer that came from evidence and scores its faithfulness, relevance and correctness. It takes about 8 minutes.",
    confirm:
      "Run the agent check with the AI judge?\n\nIt asks the real agent 10 questions, then the judge reads each answer next to its evidence. It uses about 40,000 Groq tokens. The free plan gives 200,000 a day for each model, and the chat shares them. It takes about 8 minutes.",
  },
};
const KIND_NAMES = { retrieval: "Search check", agent: "Agent check" };
const CRITERIA = ["faithfulness", "relevance", "correctness"]; // what the AI judge scores, each from 1 to 5
const POLL_MS = 3000; // how often to ask how a run is going
const TREND_RUNS = 30; // the most runs one trend shows

let runs = []; // the runs the server listed, newest first
let ticket = 0; // counts the loads, so the answer to an older one is dropped
let watching = null; // the timer that asks how the run is going
let running = false; // was a run going when the page last asked?
const sheet = $("detail");

const showNote = (id, text, tone = "") => Object.assign($(id), { textContent: text, className: `form-note ${tone}`.trim(), hidden: !text }); // no text, no gap on the page
const capital = (word) => word[0].toUpperCase() + word.slice(1);
const marks = (value) => `${portal.score(value, 1)} / 5`;
const percentOf = (part, whole) => (whole ? (part / whole) * 100 : null);

// ---- what a run is ----

const isDraft = (run) => Array.isArray(run.config?.draft) && run.config.draft.length > 0; // a test of unpublished Agent Studio changes
const published = () => runs.filter((run) => !isDraft(run)); // the cards and trends show how the assistant is doing, not what a draft would do
const judged = (run) => run.scores?.judge?.judged > 0;
const kindName = (run) => (run.kind === "agent" && run.scores?.judge ? "Agent check + AI judge" : (KIND_NAMES[run.kind] ?? String(run.kind)));
const passed = (run) => percentOf(run.scores?.passed, run.scores?.questions); // the share of questions that broke no rule, in percent
const tokensOf = (run) => Object.values(run.scores?.tokens ?? {}).reduce((sum, n) => sum + (Number.isFinite(n) ? n : 0), 0);
const seconds = (run) => (Number.isFinite(run.seconds) ? portal.duration(run.seconds * 1000) : "–");

function headline(run) {
  const s = run.scores ?? {};
  if (run.kind === "retrieval") return `Recall ${portal.score(s.recall)} · Precision ${portal.score(s.precision)} · MRR ${portal.score(s.mrr)}`;
  const parts = [`${s.passed ?? "–"} of ${s.questions ?? "–"} passed`];
  if (judged(run)) parts.push(`faithful ${portal.score(s.judge.faithfulness, 1)}`, `relevant ${portal.score(s.judge.relevance, 1)}`, `correct ${portal.score(s.judge.correctness, 1)}`);
  return parts.join(" · ");
}

function badge(text, tone) {
  const mark = el("span", "", { className: `status ${tone}` });
  mark.append(el("i"), text);
  return mark;
}

// ---- the numbers at the top ----

// Said instead of four empty cards when a check has never run.
function noRunYet(title, level) {
  const run = el("button", "", { type: "button", className: "btn" });
  run.append(icon("play_arrow", "ms-sm"), el("span", "Run it now"));
  run.addEventListener("click", () => {
    $("level").value = level;
    showHint();
    startRun();
  });
  const box = el("div", "", { className: "no-run" });
  box.append(el("strong", title), run);
  return box;
}

// A card: a name, the number, and a line under it. The line is text and elements.
function kpi(label, value, ...sub) {
  const line = el("span", "", { className: "sub" });
  line.append(...sub);
  const card = el("div", "", { className: "kpi" });
  card.append(el("span", label, { className: "label" }), el("b", value, { className: "value" }), line);
  return card;
}

// "▲ 0.03 since the run before". `before` is undefined when there was no run before, and null when that run did not have the number.
function since(now, before, digits = 2, unit = "") {
  if (before === undefined) return ["first run"];
  const moved = portal.delta(now, before, digits);
  return moved ? [el("span", moved.text + unit, { className: `delta ${moved.tone}` }), " since the run before"] : ["no earlier number to compare"];
}
const from = (run, pick) => (run ? (pick(run) ?? null) : undefined);

function showSearch() {
  const [now, before] = published().filter((run) => run.kind === "retrieval");
  if (!now) {
    $("search-when").textContent = "Does the search find the right documents?";
    $("search-kpis").replaceChildren(noRunYet("No search check yet", "search"));
    return;
  }
  const s = now.scores ?? {};
  const k = s.k ?? now.config?.top_k;
  $("search-when").textContent = `Latest run ${portal.ago(now.started_at)} · took ${seconds(now)}`;
  $("search-kpis").replaceChildren(
    kpi(`Recall@${k}`, portal.score(s.recall), ...since(s.recall, from(before, (run) => run.scores?.recall))),
    kpi(`Precision@${k}`, portal.score(s.precision), ...since(s.precision, from(before, (run) => run.scores?.precision))),
    kpi("MRR", portal.score(s.mrr), ...since(s.mrr, from(before, (run) => run.scores?.mrr))),
    kpi("Questions scored", portal.number(s.questions), `the first ${plural(k, "chunk")} of each search`),
  );
}

function showAgent() {
  const list = published().filter((run) => run.kind === "agent");
  const [now, before] = list;
  const [markedNow, markedBefore] = list.filter(judged); // the AI judge is optional, so its numbers come from the latest run that used it
  const needJudge = (name) => kpi(name, "–", "Run the agent check with the AI judge");
  if (!now) {
    $("agent-when").textContent = "Does the whole agent answer well?";
    $("agent-kpis").replaceChildren(noRunYet("No agent check yet", "agent"));
    return;
  }
  const s = now.scores ?? {};
  $("agent-when").textContent = `Latest run ${portal.ago(now.started_at)} · ${plural(s.questions ?? 0, "question")} · took ${seconds(now)} · AI judge ${judged(now) ? "on" : "off"}`;
  const cards = [kpi("Passed all checks", `${s.passed ?? "–"} / ${s.questions ?? "–"}`, ...since(passed(now), from(before, passed), 0, " points"))];
  for (const name of CRITERIA) {
    if (!markedNow) {
      cards.push(needJudge(capital(name)));
      continue;
    }
    const j = markedNow.scores.judge;
    const sub = since(j[name], markedBefore ? (markedBefore.scores.judge[name] ?? null) : undefined, 1);
    if (name === "faithfulness" && j.hallucinated) sub.push(" · ", el("span", `${plural(j.hallucinated, "answer")} may be made up`, { className: "delta bad" }));
    if (markedNow !== now) sub.push(` · from the run ${portal.ago(markedNow.started_at)}`);
    cards.push(kpi(capital(name), marks(j[name]), ...sub));
  }
  $("agent-kpis").replaceChildren(...cards);
}

// ---- progress over time ----

// Each trend is one number over the runs that have it. Judge marks are out of 5, and the share of questions passed is in percent.
const TRENDS = [
  { name: "Recall", kind: "retrieval", pick: (run) => run.scores?.recall },
  { name: "Precision", kind: "retrieval", pick: (run) => run.scores?.precision },
  { name: "MRR", kind: "retrieval", pick: (run) => run.scores?.mrr },
  { name: "Passed all checks", kind: "agent", pick: passed, top: 100, digits: 0, format: (value) => `${Math.round(value)}%` },
  ...CRITERIA.map((name) => ({ name: capital(name), kind: "agent", pick: (run) => run.scores?.judge?.[name], top: 5, digits: 1, format: marks })),
];

function showTrends() {
  const cards = TRENDS.map((spec) => {
    const points = published()
      .filter((run) => run.kind === spec.kind)
      .map((run) => ({ at: run.started_at, value: spec.pick(run) }))
      .filter((point) => Number.isFinite(point.value))
      .reverse() // the oldest on the left
      .slice(-TREND_RUNS);
    if (points.length < 2) return null; // one bar is not a trend
    const format = spec.format ?? ((value) => portal.score(value));
    const latest = points.at(-1);
    const moved = portal.delta(latest.value, points.at(-2).value, spec.digits ?? 2);
    const head = el("div", "", { className: "trend-head" });
    head.append(el("span", spec.name, { className: "label" }), el("b", format(latest.value), { className: "value" }));
    const foot = el("div", "", { className: "trend-foot" });
    foot.append(el("span", plural(points.length, "run")), moved ? el("span", `${moved.text} since the run before`, { className: `delta ${moved.tone}` }) : "");
    const card = el("div", "", { className: "trend-card" });
    card.append(head, portal.trend(points, { name: spec.name, top: spec.top, format }), foot);
    return card;
  }).filter(Boolean);
  $("trends").replaceChildren(...cards);
  $("no-trends").hidden = cards.length > 0;
}

// ---- the list of runs ----

function makeRow(run) {
  const open = el("button", "", { type: "button", className: "link-cell" });
  open.append(el("span", kindName(run), { className: "clamp" }));
  open.addEventListener("click", () => openRun(run.id));
  const sub = el("div", "", { className: "q-sub" });
  if (run.note) sub.append(el("span", run.note));
  if (isDraft(run)) sub.append(el("span", "not published", { className: "tag", title: "A test of unpublished Agent Studio changes: it is not counted in the scores above" }));
  if (run.synced === false) sub.append(el("span", "only on this computer", { className: "tag", title: "It is not in the history in Supabase yet. Press Sync now to copy it." }));
  const label = el("td", "", { className: "q-cell" });
  label.append(open, sub);
  const state = el("td");
  state.append(run.stopped ? badge("Stopped early", "error") : badge("Finished", "ok"));
  const tokens = tokensOf(run);
  const tr = el("tr", "", { className: "clickable" });
  tr.append(
    el("td", friendlyDate(run.started_at), { className: "when" }),
    label,
    el("td", headline(run), { className: "mono-cell" }),
    el("td", portal.number(run.scores?.questions), { className: "mono-cell right" }),
    el("td", seconds(run), { className: "mono-cell right" }),
    el("td", tokens ? portal.number(tokens) : "–", { className: "mono-cell right" }),
    state,
  );
  tr.addEventListener("click", (event) => !event.target.closest("button, a") && openRun(run.id)); // the row opens it too (the button is for the keyboard)
  return tr;
}

function showRuns() {
  const kind = $("f-kind").value;
  const shown = runs.filter((run) => !kind || run.kind === kind);
  $("runs").replaceChildren(...shown.map(makeRow));
  $("empty").hidden = shown.length > 0;
  $("empty-title").textContent = runs.length ? "No runs of this kind" : "No evaluation runs yet";
  $("empty-text").textContent = runs.length ? "Choose another kind, or run one." : "Press Run evaluation above. Each run is saved and shows up here.";
  $("showing").textContent = shown.length === runs.length ? `${plural(runs.length, "run")}` : `${shown.length} of ${plural(runs.length, "run")}`;
}

// ---- one run ----

const tone = (share) => (share >= 0.85 ? "good" : share >= 0.6 ? "warn" : "bad"); // green, amber, red
const bar = (name, share, value) => ({ name, share: Number.isFinite(share) ? share : 0, value, tone: tone(share) });

function scoreRows(run) {
  const s = run.scores ?? {};
  if (run.kind === "retrieval") {
    return [bar(`Recall@${s.k}`, s.recall, portal.score(s.recall)), bar(`Precision@${s.k}`, s.precision, portal.score(s.precision)), bar("MRR", s.mrr, portal.score(s.mrr))];
  }
  const of = (count, whole) => bar("", whole ? count / whole : NaN, `${count ?? "–"} / ${whole ?? "–"}`);
  const rows = [
    { ...of(s.passed, s.questions), name: "Passed all" },
    { ...of(s.right_path, s.questions), name: "Right path" },
    { ...of(s.clean, s.questions), name: "Clean" },
  ];
  if (s.kb_questions) rows.push({ ...of(s.right_files, s.kb_questions), name: "Right files" }, { ...of(s.facts_present, s.kb_questions), name: "Facts present" });
  if (judged(run)) for (const name of CRITERIA) rows.push(bar(capital(name), s.judge[name] / 5, marks(s.judge[name])));
  return rows;
}

function questionCell(question, id, ...more) {
  const cell = el("td", "", { className: "q-cell" });
  cell.append(el("span", question, { className: "clamp-3" }), el("div", id, { className: "q-sub" }), ...more);
  return cell;
}

// What one search returned, best first: each file once ("file ×2" when several chunks came from it), a ✓ in front of a file that was expected,
// and in red each expected file that did not come back.
function retrievalRow(item) {
  const counts = new Map();
  for (const name of item.retrieved) counts.set(name, (counts.get(name) ?? 0) + 1);
  const list = el("div", "", { className: "files" });
  for (const [name, n] of counts) list.append(el("div", `${item.expected_files.includes(name) ? "✓ " : ""}${name}${n > 1 ? ` ×${n}` : ""}`, { className: item.expected_files.includes(name) ? "hit" : "" }));
  for (const name of item.expected_files.filter((file) => !counts.has(file))) list.append(el("div", `✗ ${name} (not found)`, { className: "miss" }));
  const found = el("td", "", { className: "mono-cell" });
  found.append(list);
  const tr = el("tr", "", { className: item.recall < 1 ? "look" : "" });
  tr.append(
    questionCell(item.question, item.id),
    found,
    el("td", portal.score(item.recall), { className: "mono-cell right" }),
    el("td", portal.score(item.precision), { className: "mono-cell right" }),
    el("td", item.rank ? `#${item.rank}` : "none", { className: "mono-cell right" }),
  );
  return tr;
}

const tick = (good, text, why = "") => el("div", `${good ? "✓" : "✗"} ${text}`, { className: good ? "" : "miss", title: why });

// What the answer said, the path it took and what the judge thought, folded away until it is asked for.
function answerDetails(item) {
  const more = el("details", "", { className: "answer" });
  more.append(el("summary", "Answer and path"));
  for (const turn of item.history ?? []) more.append(el("p", `Earlier in the chat — ${turn.question} → ${turn.answer}`, { className: "muted-line" }));
  if (item.judge) more.append(el("p", `AI judge: ${item.judge.reason || "no reason given"}`, { className: "muted-line" }));
  more.append(el("p", item.answer || "(no answer)", { className: "answer-text" }));
  const steps = el("ol", "", { className: "plain-steps" });
  steps.append(...(item.trace ?? []).map((line) => el("li", line)));
  more.append(steps);
  return more;
}

function agentRow(item) {
  const looks = !item.ok || item.judge?.hallucinated;
  const right = item.path_ok ? portal.sourceName(item.path) : `${portal.sourceName(item.path)} (should be ${portal.sourceName(item.expected_path)})`;
  const checks = el("td");
  if (item.expected_files.length) checks.append(tick(item.files_ok, "files", `expected: ${item.expected_files.join(", ")} · cited: ${item.cited.join(", ") || "nothing"}`));
  checks.append(tick(!item.missing.length, "facts", item.missing.length ? `missing: ${item.missing.join(", ")}` : ""), tick(!item.leaks.length, "clean", item.leaks.join(", ")));
  const judge = el("td", "", { className: "mono-cell" });
  if (item.judge) judge.append(`F${item.judge.faithfulness} R${item.judge.relevance} C${item.judge.correctness}`, item.judge.hallucinated ? el("div", "may be made up", { className: "miss" }) : "");
  else judge.append("–");
  const tr = el("tr", "", { className: looks ? "look" : "" });
  tr.append(
    questionCell(item.question, item.id, answerDetails(item)),
    el("td", right, { className: `mono-cell${item.path_ok ? "" : " miss"}` }),
    checks,
    judge,
    el("td", portal.number(item.tokens), { className: "mono-cell right" }),
  );
  return tr;
}

// A stored question that is damaged (a hand-edited file) shows as one plain line and never stops the others from showing.
function safeRow(build, item) {
  try {
    return build(item);
  } catch {
    const tr = el("tr");
    tr.append(el("td", `${item?.id ?? "?"}: this entry could not be shown.`, { colSpan: 6 }));
    return tr;
  }
}

// The questions of a run as a table inside the window. A row with a red edge is one to look at.
function questionsTable(run) {
  const retrieval = run.kind === "retrieval";
  const heads = retrieval ? ["Question", "What the search found, best first", "Recall", "Precision", "First right"] : ["Question", "Path", "Checks", "AI judge", "Tokens"];
  const head = el("tr");
  head.append(...heads.map((name) => el("th", name, { scope: "col", className: ["Recall", "Precision", "First right", "Tokens"].includes(name) ? "right" : "" })));
  const thead = el("thead");
  thead.append(head);
  const body = el("tbody");
  body.append(...run.cases.map((item) => safeRow(retrieval ? retrievalRow : agentRow, item)));
  const table = el("table", "", { className: "docs runs evals-cases" });
  table.append(thead, body);
  const scroll = el("div", "", { className: "table-scroll" });
  scroll.append(table);
  const card = el("div", "", { className: "table-card" });
  card.append(scroll);
  return card;
}

function detailBlocks(run, listed) {
  const c = run.config ?? {};
  const keptIn = listed?.synced === false ? "This computer only: not in Supabase yet" : listed?.synced === true ? "Supabase" : "This computer";
  const blocks = [
    section(
      "Run",
      facts([
        ["Kind", kindName(run)],
        ["Started", friendlyDate(run.started_at)],
        ["Took", seconds(run)],
        ["Label", run.note],
        ["Kept in", keptIn],
      ]),
    ),
  ];
  if (run.stopped) blocks.push(section("It stopped early", el("p", run.stopped, { className: "d-error" }), facts([["Not run", (run.not_run ?? []).join(", ")]])));
  const scores = portal.bars(scoreRows(run));
  scores.classList.add("scores"); // the numbers at the end all take the same room, so the bars start and end in line
  blocks.push(section("Scores", scores));
  const lookAt = run.cases.filter((item) => (run.kind === "retrieval" ? item.recall < 1 : !item.ok || item.judge?.hallucinated)).map((item) => item.id);
  blocks.push(section("Questions to look at", el("p", lookAt.length ? lookAt.join(", ") : "None: every question did what it should.")));
  blocks.push(
    section(
      "Settings that decide the quality",
      facts([
        ["Embedding model", c.embedding_model],
        ["Chunks per search (top_k)", c.top_k],
        ["Chunks in the knowledge base", c.chunks],
        ["Answer model", c.groq_model],
        ["Fast model", c.groq_fast_model],
        ["Judge model", c.judge_model],
        ["Index and namespace", c.index ? `${c.index} / ${c.namespace}` : ""],
        ["Search rewrites allowed", c.max_retries],
        ["Agent Studio version", c.settings_version ?? "Original"],
        ["Tested, not published", c.draft?.join(", ")],
      ]),
    ),
  );
  const tokens = Object.entries(run.scores?.tokens ?? {});
  if (tokens.length) blocks.push(section("Tokens used", facts(tokens.map(([model, n]) => [model, portal.number(n)]))));
  blocks.push(section(`Questions (${run.cases.length})`, questionsTable(run)));
  return blocks;
}

async function openRun(id) {
  const reply = await portal.get(`evals/${encodeURIComponent(id)}`);
  if (reply.status === 401) return sheet.close(); // the key was refused: the page is locked, and nothing may stay on screen
  if (!reply.ok) return showNote("note", reply.status === 404 ? "That run is no longer there." : problem(reply), "bad");
  const run = reply.body;
  $("detail-title").textContent = `${kindName(run)} · ${friendlyDate(run.started_at)}`;
  $("detail-body").replaceChildren(...detailBlocks(run, runs.find((item) => item.id === id)));
  $("detail-body").scrollTop = 0;
  if (!sheet.open) sheet.showModal();
}

// ---- starting a run and following it ----

// The state of the run in progress, or how the last one ended: { state: "idle" | "running" | "done" | "failed", kind, judge, done, total, current, message, run_id }.
function showStatus(now) {
  const going = now.state === "running";
  running = going;
  setBusy("#run", going);
  $("progress").hidden = !going;
  if (going) {
    const what = now.kind === "agent" ? (now.judge ? "Agent check with the AI judge" : "Agent check") : "Search check";
    const share = now.total ? now.done / now.total : 0;
    $("progress-bars").replaceChildren(portal.bars([{ name: what, share, value: now.total ? `${now.done} of ${now.total}` : "" }]));
    $("progress-text").textContent = now.total
      ? `Asking question ${Math.min(now.done + 1, now.total)} of ${now.total}${now.current ? ` (${now.current})` : ""}. A run keeps going if you leave this page.`
      : `${now.message || "Starting…"} The search model takes a moment to load.`;
    showNote("run-note", "");
  } else if (now.state === "done") {
    showNote("run-note", "The run finished. It is the newest one in the list below.", "good");
  } else if (now.state === "failed") {
    showNote("run-note", `The run did not finish. ${now.message || ""}`.trim(), "bad");
  } else {
    showNote("run-note", "");
  }
}

// Asks how the run is going, again and again until it ends, and then loads the list so the new run shows up.
async function watch() {
  clearTimeout(watching);
  const reply = await portal.get("evals/status");
  if (reply.status === 401) return; // the key was refused: the page is locked, and asks for it again
  if (!reply.ok) {
    watching = setTimeout(watch, POLL_MS * 2); // a hiccup: try again a little later
    return;
  }
  const was = running;
  showStatus(reply.body);
  if (reply.body.state === "running") watching = setTimeout(watch, POLL_MS);
  else if (was) loadList();
}

async function startRun() {
  if (isBusy("#run")) return;
  const level = $("level").value;
  if (LEVELS[level].confirm && !confirm(LEVELS[level].confirm)) return;
  setBusy("#run", true);
  showNote("run-note", "Starting…");
  const reply = await call("/api/staff/evals/run", { method: "POST", headers: { ...adminHeaders(), "Content-Type": "application/json" }, body: JSON.stringify({ level }) }, 30_000);
  if (reply.status === 401) return staff.lock("The admin key was not accepted. Enter it again to carry on.");
  if (reply.ok) {
    showStatus(reply.body);
    watch();
    return;
  }
  showNote("run-note", problem(reply), "bad");
  if (reply.status === 409) watch(); // one is going already: show how far it is
  else setBusy("#run", false);
}

// ---- the page ----

let loaded = false; // the skeletons show only until the first answer arrives

function showSkeletons() {
  for (const id of ["search-kpis", "agent-kpis"]) {
    const cards = Array.from({ length: 4 }, () => {
      const card = el("div", "", { className: "kpi" });
      card.append(portal.skeleton(3));
      return card;
    });
    $(id).replaceChildren(...cards);
  }
  $("trends").replaceChildren(portal.skeleton(4));
  $("runs").replaceChildren(...portal.skeletonRows(7, 3));
}

async function loadList() {
  const mine = ++ticket;
  setBusy("#refresh", true);
  if (!loaded) showSkeletons();
  const reply = await portal.get("evals");
  if (mine !== ticket) return; // a newer load has started: this answer is out of date
  setBusy("#refresh", false);
  if (!reply.ok) {
    if (!loaded) for (const id of ["search-kpis", "agent-kpis", "trends", "runs"]) $(id).replaceChildren();
    if (reply.status !== 401) showNote("note", problem(reply), "bad"); // a 401 has locked the page, which asks for the key again
    return;
  }
  loaded = true;
  const { items, notice, source, status, unsynced } = reply.body;
  runs = items;
  $("where").textContent = source === "supabase" ? "History is saved in Supabase and on this computer." : "History is saved on this computer.";
  showNote("note", notice || "");
  $("sync").hidden = !unsynced;
  showSearch();
  showAgent();
  showTrends();
  showRuns();
  showStatus(status);
  if (status.state === "running") watch();
}

// Copies the runs that are only on this computer to Supabase.
async function syncRuns() {
  if (isBusy("#sync")) return;
  setBusy("#sync", true);
  showNote("note", "Copying…");
  const reply = await call("/api/staff/evals/sync", { method: "POST", headers: adminHeaders() }, 120_000);
  setBusy("#sync", false);
  if (reply.status === 401) return staff.lock("The admin key was not accepted. Enter it again to carry on.");
  if (!reply.ok) return showNote("note", problem(reply), "bad");
  await loadList();
  showNote("note", reply.body.message, reply.body.ok ? "good" : "bad");
}

const showHint = () => ($("level-hint").textContent = LEVELS[$("level").value].about);

$("level").addEventListener("change", showHint);
$("run").addEventListener("click", startRun);
$("sync").addEventListener("click", syncRuns);
$("f-kind").addEventListener("change", showRuns);
$("refresh").addEventListener("click", () => !isBusy("#refresh") && loadList());
$("lock-btn").addEventListener("click", () => staff.lock("The Staff Portal is locked. Enter the admin key to open it again."));
$("detail-close").addEventListener("click", () => sheet.close());
sheet.addEventListener("click", (event) => event.target === sheet && sheet.close()); // a click on the dimmed page behind it

// The page stays hidden until the server accepts the admin key, and loads itself each time it opens.
staff.guard(() => {
  showHint();
  loadList();
});
