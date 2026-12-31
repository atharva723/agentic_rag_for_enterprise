// Shared by the staff portal pages (Overview, Sessions and one chat, Knowledge Base, Agent Studio, Evaluation, System Health): reading the
// staff routes, and showing numbers, bars, outcomes, the per-day chart, skeletons, the evaluation trends and the health of the services.
// Needs common.js and staff.js. Text goes in with textContent (el() in common.js), never innerHTML, so a question or a web page cannot inject HTML.
// Everything is inside `portal`, so the page scripts can use their own names (the scripts of one page share one global space).

const portal = (() => {
  const SOURCES = { private_kb: "Company docs", web_search: "Web search", fallback: "Not confirmed", direct: "Chat only", action: "Tickets and files", none: "No answer" };
  // How a question ended, the same words on every page: [the words, the look]. "Not confirmed" is amber: an answer with no good evidence.
  const OUTCOMES = {
    company_docs: ["Company docs", "ok"],
    web: ["Web", "ok"],
    chat: ["Chat only", "ok"],
    answered: ["Answered", "ok"],
    unconfirmed: ["Not confirmed", "unconfirmed"],
    busy: ["AI busy", "busy"],
    error: ["Error", "error"],
  };
  const STEPS = {
    route_question: "Understand the question",
    retrieve_kb: "Search the company documents",
    search_web: "Search the web",
    grade_evidence: "Check the evidence",
    rewrite_query: "Rewrite the search",
    generate_answer: "Write the answer",
    answer_direct: "Reply in chat",
    fallback_answer: "Answer, not confirmed",
    draft_ticket: "Draft a ticket",
    show_tickets: "Look up tickets",
    read_file: "Read the attached file",
    write_document: "Write a document",
  }; // the steps of the agent's graph (app/agent/graph.py), as the audit log names them

  // GET /api/staff/<path> as the signed-in staff member (call() adds the sign-in; the emergency key goes along when one is used). A 401
  // locks the page again. It never throws: a failure comes back as { ok: false, status, body }, like call().
  async function get(path, params = {}) {
    const query = new URLSearchParams(Object.entries(params).filter(([, value]) => value !== "" && value != null)).toString();
    const reply = await call(`/api/staff/${path}${query ? `?${query}` : ""}`, { headers: adminHeaders() }, 30_000);
    if (reply.status === 401) staff.lock();
    return reply;
  }

  // POST /api/staff/<path>, like get(): a 401 locks the page.
  async function post(path, body, timeout = 30_000) {
    const headers = { ...adminHeaders(), "Content-Type": "application/json" };
    const reply = await call(`/api/staff/${path}`, { method: "POST", headers, body: JSON.stringify(body) }, timeout);
    if (reply.status === 401) staff.lock();
    return reply;
  }

  // The viewer's time zone as minutes east of UTC, so the server counts a "day" as the viewer's own day.
  const zone = () => -new Date().getTimezoneOffset();

  // Mark a question as reviewed (or take the mark off).
  const review = (id, reviewed) => post(`executions/${id}/review`, { reviewed });

  const number = (n) => (Number.isFinite(n) ? n.toLocaleString() : "–");
  const percent = (part, whole) => (whole ? `${Math.round((part / whole) * 100)}%` : "–");
  const short = (id) => String(id).slice(0, 8);
  const sourceName = (key) => SOURCES[key] ?? String(key);
  const stepName = (step) => STEPS[step] ?? String(step);

  // Where one question opens: the chat view, on that question.
  const viewUrl = (item) => (item.conversation_id ? `/staff/sessions/view/?id=${encodeURIComponent(item.conversation_id)}&q=${item.id}` : `/staff/sessions/view/?run=${item.id}`);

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

  function pill(outcome) {
    const [words, look] = OUTCOMES[outcome] ?? OUTCOMES.error;
    const badge = el("span", "", { className: `status ${look}` });
    badge.append(el("i"), words);
    return badge;
  }

  const userName = (id, email) => email || `user ${short(id)}`;

  // A person, by email when it is known, or else a short id. With onFilter(value) it is a button that does that (the title says what it will
  // do), without it plain text.
  function userChip(id, onFilter, title = "Show only this user's questions", email = null) {
    if (!onFilter) return el("span", userName(id, email));
    const chip = el("button", userName(id, email), { type: "button", className: "chip-link", title });
    chip.addEventListener("click", () => onFilter(email || id));
    return chip;
  }

  // One question as a table row: when, question, outcome, time taken, tokens. open(item) makes the empty link that opens it, and the row puts
  // the question in it, cut to three lines. filterUser(value), when given, turns the person into a button that filters by them.
  function row(item, { open, filterUser }) {
    const sub = el("div", "", { className: "q-sub" });
    if (item.user_id) sub.append(userChip(item.user_id, filterUser, undefined, item.email));
    if (item.web) sub.append(el("span", "web search on"));
    const control = open(item);
    control.append(el("span", item.question, { className: "clamp" }));
    const question = el("td", "", { className: "q-cell" });
    question.append(control, sub);
    const outcome = el("td");
    outcome.append(pill(item.outcome));
    if (item.reviewed) outcome.append(el("span", "Reviewed", { className: "reviewed" }));
    const tr = el("tr");
    tr.append(
      el("td", friendlyDate(item.created_at), { className: "when" }),
      question,
      outcome,
      el("td", duration(item.latency_ms), { className: "mono-cell" }),
      el("td", item.tokens == null ? "–" : number(item.tokens), { className: "mono-cell right" }),
    );
    return tr;
  }

  // ---- skeletons: grey shapes while a page reads, so it does not look empty or broken ----

  const bone = () => {
    const shape = el("span", "", { className: "skel" });
    shape.setAttribute("aria-hidden", "true");
    return shape;
  };

  function skeletonRows(columns, rows = 5) {
    return Array.from({ length: rows }, () => {
      const tr = el("tr", "", { className: "skel-row" });
      tr.setAttribute("aria-hidden", "true");
      tr.append(
        ...Array.from({ length: columns }, () => {
          const cell = el("td");
          cell.append(bone());
          return cell;
        }),
      );
      return tr;
    });
  }

  function skeleton(lines = 3) {
    const box = el("div", "", { className: "skel-box" });
    box.append(el("span", "Loading…", { className: "sr-only" }), ...Array.from({ length: lines }, bone));
    return box;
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

  // One column per day: confirmed answers at the bottom, answers with no good evidence (amber) above, failed (busy or error) on top.
  // days: [{ date, ok, unconfirmed, failed }]. link(date), when given, makes each day with questions a link to that day.
  function chart(days, { link } = {}) {
    const total = (day) => day.ok + day.failed;
    const top = Math.max(1, ...days.map(total));
    const busiest = days.reduce((best, day) => (total(day) > total(best) ? day : best), days[0]);
    const columns = el("div", "", { className: "chart" });
    columns.setAttribute("role", "group");
    columns.setAttribute(
      "aria-label",
      `Questions per day, ${dayName(days[0].date)} to ${dayName(days.at(-1).date)}. ${total(busiest) ? `Busiest day: ${dayName(busiest.date)}, ${number(total(busiest))}.` : "Nothing yet."}`,
    );
    for (const day of days) {
      const unsure = day.unconfirmed ?? 0;
      const words = `${dayName(day.date)}: ${number(day.ok - unsure)} confirmed, ${number(unsure)} not confirmed, ${number(day.failed)} failed`;
      const opens = Boolean(link && total(day));
      const column = el(opens ? "a" : "div", "", { className: "col", title: words });
      if (opens) {
        column.href = link(day.date);
        column.setAttribute("aria-label", words);
      }
      const stack = el("div", "", { className: "stack" });
      stack.style.height = `${(total(day) / top) * 100}%`;
      if (total(day)) stack.style.minHeight = "2px"; // a quiet day still shows
      for (const [name, count] of [["fail", day.failed], ["unsure", unsure], ["ok", day.ok - unsure]]) {
        const part = el("i", "", { className: `seg ${name}` });
        part.style.flexGrow = String(count);
        stack.append(part);
      }
      column.append(stack);
      columns.append(column);
    }
    const scale = el("div", "", { className: "chart-scale" });
    scale.setAttribute("aria-hidden", "true");
    scale.append(el("span", number(top)), el("span", top % 2 ? "" : number(top / 2)), el("span", "0"));
    const middle = days[Math.floor(days.length / 2)];
    const axis = el("div", "", { className: "chart-axis" });
    axis.setAttribute("aria-hidden", "true");
    axis.append(el("span", dayName(days[0].date)), el("span", dayName(middle.date)), el("span", dayName(days.at(-1).date)));
    const box = el("div", "", { className: "chart-box" });
    box.append(scale, columns, axis);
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

  return { get, post, review, zone, number, percent, short, duration, dayName, sourceName, stepName, viewUrl, pill, userName, userChip, row, skeleton, skeletonRows, section, facts, bars, chart, dot, stateWord, summary, strip, service, ago, score, delta, trend };
})();
