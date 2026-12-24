// Checks the staff portal helpers (ui/staff/portal.js) by running the real file under Node, with a tiny stand-in for the page's elements:
// how a staff route is called (and what a refused key does), the number and time formats, and the bars, chart and table row it draws.
// Run by tests/test_ui_portal.py. Exits with an error message when a check fails.
process.env.TZ = "America/Los_Angeles"; // a zone behind UTC: a date read as UTC would show the day before
const fs = require("fs");
const path = require("path");
const vm = require("vm");
const assert = require("assert");

class FakeElement {
  constructor(tag) {
    Object.assign(this, { tag, children: [], style: {}, attrs: {}, className: "", textContent: "", listeners: {} });
  }
  append(...items) { this.children.push(...items); }
  setAttribute(name, value) { this.attrs[name] = String(value); }
  addEventListener(type, handler) { this.listeners[type] = handler; }
}
const texts = new Map();
const locked = [];
const sandbox = {
  console, Intl, Date, URLSearchParams,
  Node: FakeElement, // facts() tells an element from text with `instanceof Node`
  document: { createElement: (tag) => new FakeElement(tag) },
  sessionStorage: { getItem: (k) => texts.get(k) ?? null, setItem: (k, v) => texts.set(k, v), removeItem: (k) => texts.delete(k) },
  staff: { lock: (text) => locked.push(text) },
};
vm.createContext(sandbox);
const source = (name) => fs.readFileSync(path.join(__dirname, "..", "ui", name), "utf8");
vm.runInContext(source("shared/common.js") + "\n" + source("staff/portal.js") + "\n;globalThis.api = { portal, adminKey };", sandbox);
const { portal, adminKey } = sandbox.api;

const plain = (x) => JSON.parse(JSON.stringify(x ?? null)); // objects made in the sandbox have their own Object.prototype
const same = (actual, expected, message) => assert.deepStrictEqual(plain(actual), plain(expected), message);
const textOf = (node) => (typeof node === "string" ? node : (node.textContent ?? "") + node.children.map(textOf).join(""));
const named = (node, tag) => node.children.filter((child) => child.tag === tag);

(async () => {
  // ---- calling a staff route ----
  const calls = [];
  let reply = { ok: true, status: 200, body: { fine: true } };
  sandbox.call = async (url, options, timeout) => (calls.push({ url, options, timeout }), reply);
  adminKey.set("the-key");
  same(await portal.get("overview", { days: 30, tz: 330, nothing: null, empty: "", zero: 0 }), reply);
  assert.strictEqual(calls[0].url, "/api/staff/overview?days=30&tz=330&zero=0", "empty and missing filters are left out, a zero is kept");
  assert.strictEqual(calls[0].options.headers["X-Admin-Key"], "the-key", "the admin key goes with every call");
  await portal.get("executions/7");
  assert.strictEqual(calls[1].url, "/api/staff/executions/7");
  assert.strictEqual(locked.length, 0, "a good reply does not lock the page");
  for (const status of [403, 404, 422, 500, 0]) {
    reply = { ok: false, status, body: {} };
    same(await portal.get("overview"), reply, "the reply comes back as it is");
  }
  assert.strictEqual(locked.length, 0, "only a refused key locks the page");
  reply = { ok: false, status: 401, body: { detail: "Invalid admin key" } };
  same(await portal.get("overview"), reply);
  assert.strictEqual(locked.length, 1, "a key the server refuses locks the page again");
  assert.match(locked[0], /admin key/i);

  // ---- numbers and times ----
  assert.deepStrictEqual(["–", "–", "–"], [portal.duration(null), portal.duration(undefined), portal.duration(NaN)]);
  const durations = [[0, "0 ms"], [850, "850 ms"], [1000, "1.0 s"], [6300, "6.3 s"], [10_000, "10 s"], [48_400, "48 s"], [60_000, "1 min 0 s"], [125_000, "2 min 5 s"], [119_600, "2 min 0 s"]];
  for (const [ms, text] of durations) assert.strictEqual(portal.duration(ms), text, `${ms} ms`);
  assert.strictEqual(portal.number(1234567), (1234567).toLocaleString());
  assert.deepStrictEqual(["–", "–"], [portal.number(null), portal.number(undefined)]);
  assert.deepStrictEqual([portal.percent(1, 4), portal.percent(1, 3), portal.percent(0, 5), portal.percent(5, 0)], ["25%", "33%", "0%", "–"]);
  assert.strictEqual(portal.short("abcdef12-3456-4789-8abc-def012345678"), "abcdef12");
  assert.deepStrictEqual([portal.sourceName("private_kb"), portal.sourceName("none"), portal.sourceName("mystery")], ["Company docs", "No answer", "mystery"]);
  assert.deepStrictEqual(["search_web", "generate_answer", "a_step_we_do_not_know", 5].map(portal.stepName), ["Search the web", "Write the answer", "a_step_we_do_not_know", "5"], "a step the page has no words for is shown by its own name");
  if (new Date(2026, 11, 31).getTimezoneOffset() === 480) {
    assert.ok(portal.dayName("2026-12-31").includes("31"), "a day from the server is read as that local date, not as UTC midnight (which is the evening before here)");
    assert.ok(portal.zone() < 0, "a zone behind UTC is sent as minutes WEST of it, so the server counts the viewer's own day");
  }

  // ---- outcome badges ----
  const outcomes = [["company_docs", "ok", "Company docs"], ["web", "ok", "Web"], ["chat", "ok", "Chat only"], ["answered", "ok", "Answered"], ["unconfirmed", "unconfirmed", "Not confirmed"], ["busy", "busy", "AI busy"], ["error", "error", "Error"], ["something new", "error", "Error"]];
  for (const [outcome, look, label] of outcomes) {
    const badge = portal.pill(outcome);
    assert.deepStrictEqual([badge.className, textOf(badge)], [`status ${look}`, label], outcome);
  }
  assert.deepStrictEqual(
    [portal.viewUrl({ id: 7, conversation_id: "c 1" }), portal.viewUrl({ id: 7, conversation_id: null })],
    ["/staff/sessions/view/?id=c%201&q=7", "/staff/sessions/view/?run=7"],
    "a question opens in its chat, or alone when it has none",
  );

  // ---- marking a question as reviewed ----
  calls.length = 0;
  reply = { ok: true, status: 200, body: {} };
  await portal.review(7, true);
  assert.deepStrictEqual([calls[0].url, calls[0].options.method, calls[0].options.body], ["/api/staff/executions/7/review", "POST", '{"reviewed":true}']);
  assert.strictEqual(calls[0].options.headers["X-Admin-Key"], "the-key");
  const lockedBefore = locked.length;
  reply = { ok: false, status: 401, body: {} };
  await portal.review(7, false);
  assert.strictEqual(locked.length, lockedBefore + 1, "a refused key locks the page here too");

  // ---- skeletons ----
  const rows = portal.skeletonRows(3, 2);
  same(rows.map((tr) => [tr.attrs["aria-hidden"], tr.children.length, tr.children[0].children[0].className]), [["true", 3, "skel"], ["true", 3, "skel"]]);
  const waiting = portal.skeleton(2);
  assert.deepStrictEqual([waiting.children[0].className, waiting.children[0].textContent, waiting.children.length], ["sr-only", "Loading…", 3], "a screen reader hears that it is loading");

  // ---- bars ----
  const list = portal.bars([{ name: "Half", share: 0.5, value: "5 · 50%", tone: "kb" }, { name: "Over", share: 2, value: "x" }, { name: "Under", share: -1, value: "y", tone: "web" }]);
  assert.strictEqual(list.className, "hbars");
  const fills = list.children.map((line) => line.children[1].children[0]);
  assert.deepStrictEqual(fills.map((fill) => fill.style.width), ["50%", "100%", "0%"], "a bar is never longer than its track or shorter than nothing");
  assert.deepStrictEqual(fills.map((fill) => fill.className), ["fill kb", "fill", "fill web"]);
  assert.deepStrictEqual(list.children.map((line) => [textOf(line.children[0]), textOf(line.children[2])]), [["Half", "5 · 50%"], ["Over", "x"], ["Under", "y"]]);

  // ---- the chart ----
  const days = [
    { date: "2026-12-08", ok: 4, unconfirmed: 1, failed: 1 },
    { date: "2026-12-09", ok: 0, unconfirmed: 0, failed: 0 },
    { date: "2026-12-10", ok: 2, unconfirmed: 0, failed: 0 },
  ];
  const columns = (box) => box.children[1].children;
  const stacks = (box) => columns(box).map((column) => column.children[0]);
  let box = portal.chart(days);
  assert.deepStrictEqual(stacks(box).map((stack) => stack.style.height), ["100%", "0%", "40%"], "the busiest day is as tall as the chart, the rest in proportion");
  assert.deepStrictEqual(stacks(box).map((stack) => stack.style.minHeight ?? null), ["2px", null, "2px"], "a quiet day still shows, an empty one does not");
  assert.deepStrictEqual(stacks(box)[0].children.map((part) => [part.className, part.style.flexGrow]), [["seg fail", "1"], ["seg unsure", "1"], ["seg ok", "3"]], "failed on top, then not confirmed, then confirmed");
  assert.ok(columns(box)[0].title.includes("3 confirmed, 1 not confirmed, 1 failed"), "each day says what it holds");
  assert.deepStrictEqual(box.children[0].children.map(textOf), ["5", "", "0"], "the scale shows the top value and zero (no half of an odd number)");
  assert.match(box.children[1].attrs["aria-label"], /^Questions per day, .*Busiest day: .*5\.$/);
  assert.strictEqual(box.children[2].attrs["aria-hidden"], "true", "the axis labels repeat what the chart says, so a screen reader skips them");
  assert.strictEqual(box.children[2].children.length, 3);
  assert.deepStrictEqual(columns(box).map((column) => column.tag), ["div", "div", "div"], "with no link, a day is not clickable");
  box = portal.chart(days, { link: (date) => `/x?day=${date}` });
  assert.deepStrictEqual(columns(box).map((column) => [column.tag, column.href ?? null]), [["a", "/x?day=2026-12-08"], ["div", null], ["a", "/x?day=2026-12-10"]], "only a day with questions opens");
  box = portal.chart(days.map((day) => ({ ...day, ok: 0, unconfirmed: 0, failed: 0 })));
  assert.match(box.children[1].attrs["aria-label"], /Nothing yet\.$/);
  assert.deepStrictEqual(stacks(box).map((stack) => stack.style.height), ["0%", "0%", "0%"], "an empty period draws no bars");

  // ---- a table row ----
  const item = { id: 7, created_at: "2026-12-09T10:00:00+00:00", question: "How do I reset my password?", outcome: "busy", latency_ms: 2500, tokens: 1234, user_id: "abcdef12-3456-4789-8abc-def012345678", web: true };
  const open = () => new FakeElement("a");
  const asked = [];
  let tr = portal.row(item, { open, filterUser: (value) => asked.push(value) });
  const cells = named(tr, "td");
  assert.strictEqual(cells.length, 5);
  const control = cells[1].children[0];
  assert.deepStrictEqual([control.tag, control.children[0].className, control.children[0].textContent], ["a", "clamp", "How do I reset my password?"], "the question goes inside the link that opens it");
  const sub = cells[1].children[1];
  const [chip, web] = sub.children;
  assert.deepStrictEqual([chip.tag, chip.textContent, web.textContent], ["button", "user abcdef12", "web search on"]);
  chip.listeners.click();
  same(asked, ["abcdef12-3456-4789-8abc-def012345678"], "without an email the chip filters by the whole user id");
  assert.deepStrictEqual([cells[2].children[0].className, cells[2].children.length, textOf(cells[3]), textOf(cells[4]), cells[4].className], ["status busy", 1, "2.5 s", (1234).toLocaleString(), "mono-cell right"]);
  tr = portal.row({ ...item, email: "a@example.com", reviewed: true }, { open, filterUser: (value) => asked.push(value) });
  const emailed = named(tr, "td")[1].children[1].children[0];
  assert.strictEqual(emailed.textContent, "a@example.com", "a person shows by email when it is known");
  emailed.listeners.click();
  assert.strictEqual(asked.at(-1), "a@example.com");
  assert.strictEqual(textOf(named(tr, "td")[2].children[1]), "Reviewed");
  tr = portal.row({ ...item, user_id: null, web: false, tokens: null, latency_ms: null }, { open });
  assert.strictEqual(named(tr, "td")[1].children[1].children.length, 0, "no user and no web search: nothing under the question");
  assert.deepStrictEqual([textOf(named(tr, "td")[3]), textOf(named(tr, "td")[4])], ["–", "–"], "what was not recorded shows as a dash");
  assert.strictEqual(portal.row(item, { open }).children[1].children[1].children[0].tag, "span", "on the Overview the person is text, not a button");

  // ---- a person's chip ----
  const picked = [];
  const chipButton = portal.userChip("abcdef12-3456-4789-8abc-def012345678", (id) => picked.push(id));
  assert.deepStrictEqual([chipButton.tag, chipButton.className, chipButton.textContent, chipButton.type, chipButton.title], ["button", "chip-link", "user abcdef12", "button", "Show only this user's questions"]);
  chipButton.listeners.click();
  same(picked, ["abcdef12-3456-4789-8abc-def012345678"], "the chip hands over the whole id, not the short one");
  assert.strictEqual(portal.userChip("abcdef12-3456-4789-8abc-def012345678", () => {}, "Show only this person's chats").title, "Show only this person's chats", "a page says what the chip does for it");
  const plainChip = portal.userChip("abcdef12-3456-4789-8abc-def012345678");
  assert.deepStrictEqual([plainChip.tag, plainChip.textContent, Object.keys(plainChip.listeners).length], ["span", "user abcdef12", 0], "with nothing to filter, it is only text");

  // ---- a detail window: a titled block, and name and value pairs ----
  const block = portal.section("Facts", new FakeElement("p"), new FakeElement("dl"));
  assert.deepStrictEqual([block.tag, block.className, block.children[0].tag, textOf(block.children[0]), block.children.length], ["div", "d-section", "h3", "Facts", 3]);
  const inner = new FakeElement("span");
  const pairs = portal.facts([["Time", "6 s"], ["Nothing", null], ["Empty", ""], ["Zero", 0], ["Element", inner], ["Missing", undefined]]);
  assert.deepStrictEqual([pairs.tag, pairs.className], ["dl", "kv"]);
  assert.deepStrictEqual(pairs.children.map((child) => [child.tag, textOf(child)]), [["dt", "Time"], ["dd", "6 s"], ["dt", "Zero"], ["dd", "0"], ["dt", "Element"], ["dd", ""]], "a pair with no value is left out, and a zero is a value");
  assert.strictEqual(pairs.children[5].children[0], inner, "an element goes in as it is");
  assert.strictEqual(portal.facts([["x", "<img src=x onerror=alert(1)>"]]).children[1].children[0], "<img src=x onerror=alert(1)>", "text stays text, never markup");

  // ---- service health: dots, words, the summary, the strip, a System Health row ----
  assert.deepStrictEqual(["ok", "warn", "bad", "off"].map(portal.dot), ["ok", "warn", "bad", "off"]);
  assert.deepStrictEqual([portal.dot("something new"), portal.dot(undefined)], ["bad", "bad"], "a status this page does not know is a problem, never fine");
  assert.deepStrictEqual(["ok", "warn", "bad", "off", "???"].map(portal.stateWord), ["OK", "Needs attention", "Problem", "Not set up", "Problem"]);

  const svc = (status, extra = {}) => ({ id: status, name: `Name ${status}`, short: `Short ${status}`, status, detail: `Detail ${status}`, notes: [], ms: 120, ...extra });
  same(portal.summary([]), { tone: "off", text: "No services were checked" });
  same(portal.summary([svc("ok"), svc("ok")]), { tone: "ok", text: "All 2 services are working" });
  same(portal.summary([svc("ok"), svc("bad")]), { tone: "bad", text: "1 service has a problem" });
  same(portal.summary([svc("bad"), svc("bad"), svc("ok")]), { tone: "bad", text: "2 services have a problem" });
  same(portal.summary([svc("warn"), svc("ok")]), { tone: "warn", text: "1 service needs attention" });
  same(portal.summary([svc("warn"), svc("warn")]), { tone: "warn", text: "2 services need attention" });
  same(portal.summary([svc("off"), svc("ok")]), { tone: "warn", text: "1 not set up" });
  same(portal.summary([svc("bad"), svc("warn"), svc("off"), svc("ok")]), { tone: "bad", text: "1 service has a problem · 1 service needs attention · 1 not set up" });
  same(portal.summary([svc("mystery"), svc("ok")]), { tone: "bad", text: "1 service has a problem" }, "an unknown status counts as a problem");

  const line = portal.strip([svc("ok", { short: "AI model", name: "Groq", detail: "Both models are ready" }), svc("off"), svc("mystery")]);
  assert.strictEqual(line.className, "strip-list");
  assert.deepStrictEqual(line.children.map((item) => item.children[0].className), ["status-dot ok", "status-dot off", "status-dot bad"], "an unknown status shows as a problem");
  assert.ok(line.children.every((item) => item.children[0].attrs["aria-hidden"] === "true"), "the dot is decoration: the state is also in words");
  assert.deepStrictEqual(line.children.map(textOf), ["AI model: ok", "Short off: not set up", "Short mystery: problem"]);
  assert.ok(line.children.every((item) => item.children[2].className === "sr-only"), "the state in words is for a screen reader");
  assert.strictEqual(line.children[0].title, "Groq: Both models are ready", "hovering a service shows what the check found");

  const full = portal.service(svc("warn", { name: "Pinecone", detail: "The index is not ready yet", notes: ["186 chunks", "dimension 384"], ms: 1600 }));
  assert.deepStrictEqual([full.tag, full.className], ["li", "health-item warn"]);
  const [mark, name, state, detail, notes] = full.children;
  assert.deepStrictEqual([mark.className, mark.attrs["aria-hidden"]], ["status-dot warn", "true"]);
  assert.deepStrictEqual([name.textContent, name.className], ["Pinecone", "h-name"]);
  assert.deepStrictEqual([state.textContent, state.className], ["Needs attention · 1.6 s", "h-state"], "the state in words, then how long the check took");
  assert.deepStrictEqual([detail.textContent, detail.className], ["The index is not ready yet", "h-detail"]);
  assert.deepStrictEqual([notes.textContent, notes.className], ["186 chunks · dimension 384", "h-notes"]);
  const bare = portal.service(svc("off", { ms: null, notes: undefined }));
  assert.strictEqual(bare.children.length, 4, "no notes: no notes line");
  assert.strictEqual(bare.children[2].textContent, "Not set up", "a check that took no time shows no time");
  assert.strictEqual(portal.service(svc("off", { ms: 0 })).children[2].textContent, "Not set up", "a service that is off was not asked, so there is no time to show");
  assert.strictEqual(portal.service(svc("ok", { notes: [] })).children.length, 4);
  const odd = portal.service(svc("bad", { name: "<i>x</i>", detail: "<img src=x onerror=alert(1)>" }));
  assert.deepStrictEqual([odd.children[1].textContent, odd.children[3].textContent, odd.children[3].children.length], ["<i>x</i>", "<img src=x onerror=alert(1)>", 0], "text from the server is text, never markup");

  // ---- "5 minutes ago" ----
  const now = Date.parse("2026-12-10T12:00:00Z");
  const before = (seconds) => portal.ago(new Date(now - seconds * 1000).toISOString(), now);
  const agos = [[0, "just now"], [59, "just now"], [-30, "just now"], [-7200, "just now"], [60, "1 minute ago"], [89, "1 minute ago"], [90, "2 minutes ago"], [3569, "59 minutes ago"],
    [3570, "1 hour ago"], [5400, "2 hours ago"], [80_000, "22 hours ago"], [86_400, "1 day ago"], [212_800, "2 days ago"]];
  for (const [seconds, text] of agos) assert.strictEqual(before(seconds), text, `${seconds} s ago`);
  assert.strictEqual(portal.ago("not a date", now), "–");

  // ---- the evaluation helpers ----
  assert.deepStrictEqual([0.9091, 1, 0, null, undefined, "0.9", NaN].map((value) => portal.score(value)), ["0.91", "1.00", "0.00", "–", "–", "–", "–"], "a missing number is a dash");
  assert.strictEqual(portal.score(4.5, 1), "4.5");
  same(portal.delta(0.9, 0.88), { text: "▲ 0.02", tone: "good" }, "float noise (0.9 - 0.88) is rounded away");
  same(portal.delta(0.68, 0.7), { text: "▼ 0.02", tone: "bad" });
  same(portal.delta(0.5, 0.5), { text: "no change", tone: "flat" });
  same(portal.delta(0.5004, 0.5), { text: "no change", tone: "flat" }, "a change that rounds to nothing is no change");
  same(portal.delta(4.3, 4, 1), { text: "▲ 0.3", tone: "good" }, "the digits can be chosen");
  assert.deepStrictEqual([portal.delta(null, 0.5), portal.delta(0.5, undefined), portal.delta("0.5", 0.4), portal.delta(NaN, 1)], [null, null, null, null], "no number to compare, no change shown");

  const points = [{ at: "2026-06-01T10:00:00Z", value: 0.5 }, { at: "2026-06-02T10:00:00Z", value: null }, { at: "2026-06-03T10:00:00Z", value: 0.75 }, { at: "2026-06-04T10:00:00Z", value: 1 }];
  const trendBox = portal.trend(points, { name: "Recall" });
  assert.deepStrictEqual([trendBox.className, trendBox.attrs.role], ["trend", "img"]);
  assert.deepStrictEqual(trendBox.children.map((bar) => bar.className), ["point", "point empty", "point", "point"], "a run without the number shows as an empty slot, so the runs still line up");
  assert.deepStrictEqual(trendBox.children.map((bar) => bar.children[0].style.height), ["50%", undefined, "75%", "100%"], "a full bar is a 1.0");
  assert.strictEqual(trendBox.attrs["aria-label"], "Recall over 3 runs: 0.50 at first, 1.00 now.", "the chart is also told in words");
  assert.ok(trendBox.children[0].title.endsWith(": 0.50") && trendBox.children[1].title.endsWith(": not recorded"), "each bar says what it holds");
  const outside = portal.trend([{ at: "2026-06-01T10:00:00Z", value: 1.5 }, { at: "2026-06-02T10:00:00Z", value: -0.2 }], { name: "Odd" });
  assert.deepStrictEqual(outside.children.map((bar) => bar.children[0].style.height), ["100%", "0%"], "a bar stays inside its box");
  const marks = portal.trend([{ at: "2026-06-01T10:00:00Z", value: 4 }], { name: "Faithfulness", top: 5, format: (value) => `${value}/5` });
  assert.deepStrictEqual([marks.children[0].children[0].style.height, marks.attrs["aria-label"]], ["80%", "Faithfulness over 1 run: 4/5 at first, 4/5 now."], "the judge's marks are out of 5");
  for (const none of [[], [{ at: "2026-06-01T10:00:00Z", value: null }]]) assert.strictEqual(portal.trend(none, { name: "Recall" }).attrs["aria-label"], "Recall: no runs yet.");
  const gaps = portal.trend([{ at: "2026-06-01T10:00:00Z", value: undefined }, { at: "2026-06-02T10:00:00Z", value: NaN }, { at: "2026-06-03T10:00:00Z", value: 0.5 }], { name: "Recall" });
  assert.strictEqual(gaps.attrs["aria-label"], "Recall over 1 run: 0.50 at first, 0.50 now.", "a value that is not a number is not a run");

  // ---- the Agent Studio's map: where the steps go, and the path one question took ----
  const studio = source("staff/studio/studio.js");
  new vm.Script(studio); // the whole file parses: the two functions below are cut out of it, so they alone would not show a broken page
  const [arrange, trail] = ["arrange", "trail"].map((name) => vm.runInContext(`(${studio.match(new RegExp(`^function ${name}\\b[\\s\\S]*?^}`, "m"))[0]})`, sandbox));
  const flow = "__start__>route_question route_question>answer_direct route_question>retrieve_kb retrieve_kb>grade_evidence grade_evidence>fallback_answer grade_evidence>generate_answer grade_evidence>rewrite_query grade_evidence>search_web search_web>grade_evidence rewrite_query>retrieve_kb answer_direct>__end__ generate_answer>__end__ fallback_answer>__end__";
  const layout = arrange(flow.split(" ").map((pair) => ({ from: pair.split(">")[0], to: pair.split(">")[1] }))); // the arrows of app/agent/graph.py
  same(layout.rows, [["__start__"], ["route_question"], ["retrieve_kb", "answer_direct"], ["grade_evidence"], ["rewrite_query", "search_web", "generate_answer", "fallback_answer"], ["__end__"]]);
  same([...layout.back].sort(), ["rewrite_query>retrieve_kb", "search_web>grade_evidence"], "the two retries");

  const took = (names) => names.split(" ").map((step) => ({ step }));
  const answered = trail({ outcome: "company_docs", steps: took("route_question retrieve_kb grade_evidence rewrite_query retrieve_kb grade_evidence generate_answer") });
  assert.ok(["__start__>route_question", "rewrite_query>retrieve_kb", "generate_answer>__end__"].every((arrow) => answered.used.has(arrow)));
  same(answered.visits.get("retrieve_kb"), [2, 5], "a step visited twice keeps both turns");
  const broke = trail({ outcome: "error", steps: [...took("route_question"), { step: "retrieve_kb", failed: true }] });
  same([...broke.used], ["__start__>route_question", "route_question>retrieve_kb"], "a failed question never reaches the end");
  same([...broke.failed], ["retrieve_kb"]);
  same([...trail(null).used], []);
})().catch((error) => { console.error(error.stack || error.message); process.exit(1); });
