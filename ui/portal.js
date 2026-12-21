// Shared by the staff portal pages (Overview, Executions, Sessions, Failures, Knowledge Base, Evaluation, System Health): reading the staff routes, and
// showing numbers, bars, statuses, the per-day chart, the evaluation trends and the health of the services.
// Needs common.js and staff.js. Text goes in with textContent (el() in common.js), never innerHTML, so a question or a web page cannot inject HTML.
// Everything is inside `portal`, so the page scripts can use their own names (the scripts of one page share one global space).

const portal = (() => {
  const SOURCES = { private_kb: "Company docs", web_search: "Web search", fallback: "Not confirmed", direct: "Chat only", none: "No answer" };
  const STATUSES = { ok: "Answered", busy: "AI busy", error: "Failed", unconfirmed: "Not confirmed" }; // "unconfirmed" is the Failures page's: an answer with no good evidence behind it
  const STEPS = {
    route_question: "Understand the question",
    retrieve_kb: "Search the company documents",
    search_web: "Search the web",
    grade_evidence: "Check the evidence",
    rewrite_query: "Rewrite the search",
    generate_answer: "Write the answer",
    answer_direct: "Reply in chat",
    fallback_answer: "Answer, not confirmed",
  }; // the steps of the agent's graph (app/agent/graph.py), as the audit log names them

  // GET /api/staff/<path> with the admin key. A key the server no longer accepts locks the page again (staff.js asks for it, then the page
  // loads itself again). It never throws: a failure comes back as { ok: false, status, body }, like call().
  async function get(path, params = {}) {
    const query = new URLSearchParams(Object.entries(params).filter(([, value]) => value !== "" && value != null)).toString();
    const reply = await call(`/api/staff/${path}${query ? `?${query}` : ""}`, { headers: adminHeaders() }, 30_000);
    if (reply.status === 401) staff.lock("The admin key was not accepted. Enter it again to carry on.");
    return reply;
  }

  // The viewer's time zone as minutes east of UTC, so the server counts a "day" as the viewer's own day.
  const zone = () => -new Date().getTimezoneOffset();

  const number = (n) => (Number.isFinite(n) ? n.toLocaleString() : "–");
  const percent = (part, whole) => (whole ? `${Math.round((part / whole) * 100)}%` : "–");
  const short = (id) => String(id).slice(0, 8);
  const sourceName = (key) => SOURCES[key] ?? String(key);
  const stepName = (step) => STEPS[step] ?? String(step);

  // 850 ms, 6.3 s, 48 s, 2 min 5 s
  function duration(ms) {
    if (!Number.isFinite(ms)) return "–";
    if (ms < 1000) return `${Math.round(ms)} ms`;
    if (ms < 10_000) return `${(ms / 1000).toFixed(1)} s`;
    const seconds = Math.round(ms / 1000);
    return seconds < 60 ? `${seconds} s` : `${Math.floor(seconds / 60)} min ${seconds % 60} s`;
  }

  // A day as "Dec 9". The server sends days as YYYY-MM-DD, which belong to the viewer's zone, so they are read as local dates.
  const dayName = (iso) => new Date(`${iso}T00:00:00`).toLocaleDateString([], { month: "short", day: "numeric" });

  function pill(status) {
    const known = status in STATUSES ? status : "error";
    const badge = el("span", "", { className: `status ${known}` });
    badge.append(el("i"), STATUSES[known]);
    return badge;
  }

  // A person's short id. With onFilter(id) it is a button that does that (the title says what it will do), without it plain text.
  function userChip(id, onFilter, title = "Show only this user's questions") {
    if (!onFilter) return el("span", `user ${short(id)}`);
    const chip = el("button", `user ${short(id)}`, { type: "button", className: "chip-link", title });
    chip.addEventListener("click", () => onFilter(id));
    return chip;
  }

  // One execution as a table row: when, question, path, status, time taken, tokens. open(item) makes the empty control that opens it (a link
  // on the Overview, a button on the Executions page) and the row puts the question in it, cut to three lines. filterUser(id), when given,
  // turns the user's short id into a button that filters by that user.
  function row(item, { open, filterUser }) {
    const sub = el("div", "", { className: "q-sub" });
    if (item.user_id) sub.append(userChip(item.user_id, filterUser));
    if (item.web) sub.append(el("span", "web search on"));
    const control = open(item);
    control.append(el("span", item.question, { className: "clamp" }));
    const question = el("td", "", { className: "q-cell" });
    question.append(control, sub);
    const status = el("td");
    status.append(pill(item.status));
    const tr = el("tr");
    tr.append(
      el("td", friendlyDate(item.created_at), { className: "when" }),
      question,
      el("td", sourceName(item.source_used), { className: "mono-cell" }),
      status,
      el("td", duration(item.latency_ms), { className: "mono-cell" }),
      el("td", item.tokens == null ? "–" : number(item.tokens), { className: "mono-cell right" }),
    );
    return tr;
  }

  // A titled block of a detail window.
  function section(title, ...nodes) {
    const box = el("div", "", { className: "d-section" });
    box.append(el("h3", title), ...nodes);
    return box;
  }

  // Name and value pairs as a list. A pair with no value is left out, and a value is text or an element.
  function facts(pairs) {
    const list = el("dl", "", { className: "kv" });
    for (const [name, value] of pairs) {
      if (value == null || value === "") continue;
      const entry = el("dd");
      entry.append(value instanceof Node ? value : String(value));
      list.append(el("dt", name), entry);
    }
    return list;
  }

  // Horizontal bars. rows: [{ name, share (0 to 1), value (the text at the end), tone: "kb" | "web" | "warn" | "bad" | "chat" | "good" }].
  function bars(rows) {
    const list = el("div", "", { className: "hbars" });
    for (const entry of rows) {
      const fill = el("i", "", { className: `fill ${entry.tone ?? ""}`.trim() });
      fill.style.width = `${Math.round(Math.min(Math.max(entry.share, 0), 1) * 100)}%`;
      const track = el("span", "", { className: "track" });
      track.append(fill);
      const line = el("div", "", { className: "hbar" });
      line.append(el("span", entry.name, { className: "name", title: entry.name }), track, el("span", entry.value, { className: "num" }));
      list.append(line);
    }
    return list;
  }

  // One column per day: answered at the bottom, failed (busy or error) on top. days: [{ date, ok, failed }]
  function chart(days) {
    const total = (day) => day.ok + day.failed;
    const top = Math.max(1, ...days.map(total));
    const busiest = days.reduce((best, day) => (total(day) > total(best) ? day : best), days[0]);
    const columns = el("div", "", { className: "chart" });
    columns.setAttribute("role", "img");
    columns.setAttribute(
      "aria-label",
      `Questions per day, ${dayName(days[0].date)} to ${dayName(days.at(-1).date)}. ${total(busiest) ? `Busiest day: ${dayName(busiest.date)}, ${number(total(busiest))}.` : "Nothing yet."}`,
    );
    for (const day of days) {
      const column = el("div", "", { className: "col", title: `${dayName(day.date)}: ${number(day.ok)} answered, ${number(day.failed)} failed` });
      const stack = el("div", "", { className: "stack" });
      stack.style.height = `${(total(day) / top) * 100}%`;
      if (total(day)) stack.style.minHeight = "2px"; // a quiet day still shows
      const failed = el("i", "", { className: "seg fail" });
      failed.style.flexGrow = String(day.failed);
      const answered = el("i", "", { className: "seg ok" });
      answered.style.flexGrow = String(day.ok);
      stack.append(failed, answered);
      column.append(stack);
      columns.append(column);
    }
    const middle = days[Math.floor(days.length / 2)];
    const axis = el("div", "", { className: "chart-axis" });
    axis.setAttribute("aria-hidden", "true");
    axis.append(el("span", dayName(days[0].date)), el("span", dayName(middle.date)), el("span", dayName(days.at(-1).date)));
    const box = el("div");
    box.append(columns, axis);
    return box;
  }

  // ---- service health (the Overview's strip and the System Health page) ----

  const STATES = { ok: "OK", warn: "Needs attention", bad: "Problem", off: "Not set up" };

  // The status a dot shows. A status this page does not know is a problem, never "fine".
  const dot = (status) => (status in STATES ? status : "bad");
  const stateWord = (status) => STATES[dot(status)];

  // One sentence for a whole list of services, and the tone of its dot: "All 5 services are working", "1 service has a problem · 1 not set up".
  function summary(services) {
    if (!services.length) return { tone: "off", text: "No services were checked" };
    const count = (status) => services.filter((entry) => dot(entry.status) === status).length;
    const [bad, warn, off] = [count("bad"), count("warn"), count("off")];
    if (!bad && !warn && !off) return { tone: "ok", text: `All ${services.length} services are working` };
    const parts = [];
    if (bad) parts.push(`${plural(bad, "service")} ${bad === 1 ? "has" : "have"} a problem`);
    if (warn) parts.push(`${plural(warn, "service")} ${warn === 1 ? "needs" : "need"} attention`);
    if (off) parts.push(`${off} not set up`);
    return { tone: bad ? "bad" : "warn", text: parts.join(" · ") };
  }

  // One small line of dots: a dot and a short name for each service. The state is also in words, for a screen reader and for the tooltip.
  function strip(services) {
    const list = el("ul", "", { className: "strip-list" });
    for (const entry of services) {
      const mark = el("span", "", { className: `status-dot ${dot(entry.status)}` });
      mark.setAttribute("aria-hidden", "true");
      const item = el("li", "", { title: `${entry.name}: ${entry.detail}` });
      item.append(mark, entry.short, el("span", `: ${stateWord(entry.status).toLowerCase()}`, { className: "sr-only" }));
      list.append(item);
    }
    return list;
  }

  // One service for the System Health page: a dot, its name, its state in words and how long the check took, then what it found and its notes.
  function service(entry) {
    const status = dot(entry.status);
    const mark = el("span", "", { className: `status-dot ${status}` });
    mark.setAttribute("aria-hidden", "true");
    const timing = entry.ms > 0 ? ` · ${duration(entry.ms)}` : ""; // a check that made no call (a service that is off) has no time to show
    const item = el("li", "", { className: `health-item ${status}` });
    item.append(mark, el("b", entry.name, { className: "h-name" }), el("span", stateWord(entry.status) + timing, { className: "h-state" }), el("span", entry.detail, { className: "h-detail" }));
    if (entry.notes?.length) item.append(el("span", entry.notes.join(" · "), { className: "h-notes" }));
    return item;
  }

  // "just now", "5 minutes ago", "3 hours ago", "2 days ago". `now` can be given, so a check can fix it.
  function ago(iso, now = Date.now()) {
    const seconds = Math.round((now - new Date(iso).getTime()) / 1000);
    if (!Number.isFinite(seconds)) return "–";
    if (seconds < 60) return "just now"; // a clock that is a little behind shows a negative number: that is also "just now"
    const minutes = Math.round(seconds / 60);
    if (minutes < 60) return `${plural(minutes, "minute")} ago`;
    const hours = Math.round(minutes / 60);
    return hours < 24 ? `${plural(hours, "hour")} ago` : `${plural(Math.round(hours / 24), "day")} ago`;
  }

  // ---- evaluation (the Evaluation page) ----

  // 0.9091 -> "0.91". A number the run did not record is a dash.
  const score = (value, digits = 2) => (typeof value === "number" && Number.isFinite(value) ? value.toFixed(digits) : "–");

  // How a number moved since the run before it: { text: "▲ 0.03" | "▼ 0.05" | "no change", tone: "good" | "bad" | "flat" }, or null when either number is
  // missing. Every number on the Evaluation page is "higher is better", so up is good.
  function delta(now, before, digits = 2) {
    if (![now, before].every((n) => typeof n === "number" && Number.isFinite(n))) return null;
    const change = Number((now - before).toFixed(digits)); // so 0.9 - 0.88 is 0.02 and not 0.020000000000000018
    if (change === 0) return { text: "no change", tone: "flat" };
    return change > 0 ? { text: `▲ ${change.toFixed(digits)}`, tone: "good" } : { text: `▼ ${Math.abs(change).toFixed(digits)}`, tone: "bad" };
  }

  // One number over the runs as small bars, the oldest on the left. points: [{ at, value }], where value is a number or null (that run did not have it).
  // `top` is the value a full bar stands for (1 for a score, 5 for the judge's marks), and format(value) is how a value reads.
  function trend(points, { name, top = 1, format = (value) => score(value) }) {
    const known = points.filter((point) => Number.isFinite(point.value));
    const box = el("div", "", { className: "trend" });
    box.setAttribute("role", "img");
    box.setAttribute(
      "aria-label",
      known.length ? `${name} over ${plural(known.length, "run")}: ${format(known[0].value)} at first, ${format(known.at(-1).value)} now.` : `${name}: no runs yet.`,
    );
    for (const point of points) {
      const has = Number.isFinite(point.value);
      const bar = el("span", "", { className: has ? "point" : "point empty", title: `${friendlyDate(point.at)}: ${has ? format(point.value) : "not recorded"}` });
      const fill = el("i");
      if (has) fill.style.height = `${Math.round(Math.min(Math.max(point.value / top, 0), 1) * 100)}%`;
      bar.append(fill);
      box.append(bar);
    }
    return box;
  }

  return { get, zone, number, percent, short, duration, dayName, sourceName, stepName, pill, userChip, row, section, facts, bars, chart, dot, stateWord, summary, strip, service, ago, score, delta, trend };
})();
