// Overview: is the assistant working, and where is it failing? Every number comes from GET /api/staff/overview (see app/control/runs.py), and
// the strip of services from GET /api/staff/health (see app/control/system.py).
// The page is hidden until the server accepts the admin key (staff.js).

const TONES = { private_kb: "kb", web_search: "web", fallback: "warn", direct: "chat" }; // the bar colour of each way of answering

let rangeDays = 30;
let loaded = false; // the skeletons show only until the first numbers arrive

const showNote = (text, tone = "") => Object.assign($("note"), { textContent: text, className: `form-note ${tone}`.trim(), hidden: !text }); // no text, no gap on the page
const emptyLine = (text) => el("p", text, { className: "muted-line" });
// The Sessions page showing questions, with these filters, for the period picked here
const questionsUrl = (filters) => `/staff/sessions/?${new URLSearchParams({ show: "questions", ...filters })}`;

function showSkeletons() {
  $("kpis").classList.add("loading");
  for (const id of ["usage-chart", "source-bars", "usage-bars"]) $(id).replaceChildren(portal.skeleton(5));
  $("recent-rows").replaceChildren(...portal.skeletonRows(5));
}

function showKpis(report) {
  const { questions, confirmed, busy, error, today } = report.totals;
  $("kpis").classList.remove("loading");
  $("kpi-questions").textContent = portal.number(questions);
  $("kpi-questions-sub").textContent = `${portal.number(today)} today`;
  $("kpi-answered").textContent = questions ? `${Math.floor((confirmed * 100) / questions)}%` : "–"; // rounded down: any failure keeps it under 100%
  $("kpi-answered-sub").textContent = `${portal.number(confirmed)} of ${portal.number(questions)} questions`;
  $("kpi-failed").textContent = portal.number(busy + error); // no answer at all: the AI service said no, or something broke
  $("kpi-failed-sub").textContent = `${portal.number(busy)} AI busy · ${portal.number(error)} ${error === 1 ? "error" : "errors"}`;
  $("kpi-retrievals").textContent = portal.number(report.sources.fallback); // an answer, but no good evidence found for it
  $("kpi-retrievals-sub").textContent = "answered “not confirmed”";
  $("card-failed").href = questionsUrl({ outcome: "failed", days: rangeDays });
  $("card-retrievals").href = questionsUrl({ outcome: "unconfirmed", days: rangeDays });
}

function showChart(report) {
  $("usage-chart").replaceChildren(portal.chart(report.days, { link: (date) => questionsUrl({ start: date, end: date }) }));
}

function showSources(report) {
  const answered = report.totals.ok;
  $("source-bars").replaceChildren(
    answered
      ? portal.bars(
          Object.entries(report.sources).map(([key, count]) => ({
            name: portal.sourceName(key),
            share: count / answered,
            value: `${portal.number(count)} · ${portal.percent(count, answered)}`,
            tone: TONES[key],
          })),
        )
      : emptyLine("No answered questions in this period."),
  );
}

// Groq tokens of the last 24 hours against the free plan's limit, and how long answers took.
function showUsage({ usage, latency }) {
  const rows = usage.models.map(({ model, tokens }) => ({
    name: model.split("/").at(-1),
    share: usage.limit ? tokens / usage.limit : 0,
    value: usage.limit ? `${portal.number(tokens)} of ${portal.number(usage.limit)}` : portal.number(tokens),
    tone: usage.limit && tokens >= usage.limit * 0.8 ? "warn" : "kb",
  }));
  const slowest = latency.slowest_id == null ? null : el("a", portal.duration(latency.slowest_ms), { className: "chip-link", href: `/staff/sessions/view/?run=${latency.slowest_id}` });
  slowest?.setAttribute("data-staff", "");
  const speed = portal.facts([
    ["Average answer", latency.average_ms == null ? "–" : portal.duration(latency.average_ms)],
    ["Slowest", slowest ?? "–"],
  ]);
  $("usage-bars").replaceChildren(rows.length ? portal.bars(rows) : emptyLine("No tokens used in the last 24 hours."), speed);
}

function showRecent(report) {
  const open = (item) => {
    const link = el("a", "", { className: "link-cell", href: portal.viewUrl(item) });
    link.setAttribute("data-staff", "");
    return link;
  };
  $("recent-rows").replaceChildren(...report.recent.map((item) => portal.row(item, { open })));
  $("recent-empty").hidden = report.recent.length > 0;
}

// The strip under the title: one dot for each service the assistant depends on, and one sentence about them all. `services` is null when
// the check could not be read at all.
function showHealth(services, failure = "") {
  const { tone, text } = services ? portal.summary(services) : { tone: "bad", text: failure || "The services could not be checked" };
  $("strip-dot").className = `status-dot ${tone}`;
  $("strip-text").textContent = text;
  $("strip-list").replaceChildren(...(services ? [portal.strip(services)] : []));
}

async function refreshHealth() {
  const reply = await portal.get("health");
  if (reply.ok) showHealth(reply.body.services);
  else if (reply.status !== 401) showHealth(null, problem(reply)); // a 401 has locked the page, which asks for the key again
}

function showReport(report) {
  const { days } = report;
  $("period-text").textContent = `${portal.dayName(days[0].date)} to ${portal.dayName(days.at(-1).date)}`;
  showNote(report.range.truncated ? "This period holds more questions than the report reads, so the numbers cover only the newest ones." : "", report.range.truncated ? "bad" : "");
  showKpis(report);
  showChart(report);
  showSources(report);
  showUsage(report);
  showRecent(report);
}

async function refreshOverview() {
  if (isBusy("#refresh")) return;
  setBusy("#refresh", true);
  if (!loaded) showSkeletons();
  const reply = await portal.get("overview", { days: rangeDays, tz: portal.zone() });
  setBusy("#refresh", false);
  if (reply.ok) {
    loaded = true;
    showReport(reply.body);
  } else {
    if (!loaded) {
      $("kpis").classList.remove("loading");
      for (const id of ["usage-chart", "source-bars", "usage-bars", "recent-rows"]) $(id).replaceChildren();
    }
    if (reply.status !== 401) showNote(problem(reply), "bad"); // a 401 has locked the page, which asks for the key again
  }
}

$("range").addEventListener("change", (event) => {
  rangeDays = Number(event.target.value);
  loaded = false;
  refreshOverview();
});
$("refresh").addEventListener("click", () => {
  refreshHealth();
  refreshOverview();
});
$("lock-btn").addEventListener("click", () => staff.lock("The Staff Portal is locked. Enter the admin key to open it again."));

// The page stays hidden until the server accepts the admin key, and loads itself each time it opens. The services are checked alongside the
// numbers, not before them: a slow service must not hold the numbers back.
staff.guard(() => {
  refreshHealth();
  refreshOverview();
});
