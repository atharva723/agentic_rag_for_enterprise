// The landing page's two example players (the hero window and the Decision Path Viewer), things that arrive when first seen, and resting loops out of sight.

// One example for each way a question can end. Fixed texts, not live calls. The steps follow app/agent/graph.py.
const EXAMPLES = [
  {
    tone: "ok",
    q: "How do I connect to the company VPN from home?",
    steps: ["✓ Understood: an IT question", "✓ Company documents: the right sections found", "✓ Checked: the evidence is good"],
    a: "Open the pre-installed NovaConnect VPN client on your company laptop, sign in, and approve the MFA request.",
    src: "Source: NovaConnect VPN Remote Access for Windows 11",
    docs: ["VPN", "Wi-Fi", "Passwords"],
    stamp: "Source shown",
    status: "AGENT_STATUS: GRADING",
    title: "Answered from: company knowledge base",
    text: "The reply cites the VPN guide, and lists it as a source.",
    foot: "Company documents first",
  },
  {
    tone: "web",
    q: "What is the latest Microsoft Teams outage guidance?",
    steps: ["✓ A public topic, so the web is allowed", "✗ Company documents: nothing relevant", "✓ Web: pages found and checked"],
    a: "No company document answers this. Here is what public pages say, with links to each one.",
    src: "Source: public web pages",
    docs: ["Teams", "Outages", "Updates"],
    stamp: "From the web",
    status: "AGENT_STATUS: WEB SEARCH",
    title: "Answered from: public web search",
    text: "The reply starts with a notice that it is not from company documents.",
    foot: "Web only when needed",
  },
  {
    tone: "no",
    q: "What is the admin password for the office router?",
    steps: ["✓ A company matter, so no web search", "✗ Company documents: not enough", "✓ Reworded and searched again: still not enough"],
    a: "I could not confirm this from the company documents, so treat this as general guidance only. Please contact the IT Service Desk.",
    src: "",
    docs: ["Passwords", "Wi-Fi", "Access"],
    stamp: "Not confirmed",
    status: "AGENT_STATUS: FALLBACK",
    title: "Not confirmed",
    text: "The reply says what could not be confirmed. The AI is told never to write out passwords.",
    foot: "No guessing",
  },
];

const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
const $ = (id) => document.getElementById(id);
const el = (tag, className, text = "") => Object.assign(document.createElement(tag), { className, textContent: text });
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

// ---- hero window: a question is typed, documents are searched while the steps tick by, and the answer gets its stamp ----

// The search, drawn: one sheet for each document looked at. When the web is used, a web page waits on top of each. How the sheets
// move at each step is in landing.css (data-tone and data-at on the example).
function sheetRow(example) {
  const shelf = el("div", "hp-shelf");
  const sheet = (name, kind, picked) => {
    const paper = el("span", `sheet ${kind}${picked ? " pick" : ""}`);
    paper.append(el("b", "", name));
    if (picked) paper.append(el("i", "tick"));
    return paper;
  };
  example.docs.forEach((name, n) => {
    const slot = el("span", "slot");
    slot.style.setProperty("--n", n);
    slot.append(sheet(name, "", example.tone === "ok" && n === 0));
    if (example.tone === "web") slot.append(sheet("Web page", "www", n === 0));
    shelf.append(slot);
  });
  shelf.append(el("i", "scan"));
  return shelf;
}

// Each example is laid out in full in the same grid cell, its parts hidden until their turn, so the window never changes height.
function layOut(example) {
  const box = el("div", "hp-ex");
  box.dataset.tone = example.tone;
  box.dataset.at = 0;
  const you = el("div", "row you");
  const question = el("p", "");
  // one span a letter: the words are in place from the start, and typing only shows them, so nothing moves
  const letters = [...example.q].map((letter) => el("span", "", letter));
  question.append(...letters);
  you.append(el("span", "who", "You"), question);
  const steps = el("ol", "hp-steps");
  const lines = example.steps.map((text) => el("li", text.startsWith("✗") ? "bad" : "", text));
  steps.append(...lines);
  const reply = el("div", "row ai");
  const body = el("div", "");
  const answer = el("p", "", example.a);
  const meta = el("div", "ai-meta");
  if (example.src) meta.append(el("span", "chip", example.src));
  meta.append(el("span", `stamp ${example.tone}`, example.stamp));
  body.append(answer, meta);
  reply.append(el("span", "who", "Copilot"), body);
  const search = el("div", "hp-search");
  search.append(steps, sheetRow(example));
  box.append(you, search, reply);
  $("hp-body").append(box);
  return { box, letters, parts: [...lines, answer, meta] };
}

const views = EXAMPLES.map(layOut);
let heroRun = 0;
let current = 0;
let paused = false;
let heroSeen = true;
const held = () => paused || !heroSeen || document.hidden;

// Waits ms, then for as long as the visitor has paused or cannot see the window. False when another example was started meanwhile.
async function beat(ms, run) {
  do {
    await sleep(ms);
    ms = 200;
  } while (run === heroRun && held());
  return run === heroRun;
}

async function playHero(i) {
  const run = ++heroRun;
  current = i;
  const { q, a, stamp } = EXAMPLES[i];
  const { box, letters, parts } = views[i];
  const type = (n) =>
    letters.forEach((letter, k) => {
      letter.classList.toggle("later", k >= n);
      letter.classList.toggle("cursor", k === n - 1 && n < letters.length);
    });
  views.forEach((view, n) => view.box.classList.toggle("on", n === i));
  document.querySelectorAll("#hp-dots button").forEach((b, n) => b.setAttribute("aria-current", String(n === i)));
  $("hp-sr").textContent = `Example ${i + 1} of ${EXAMPLES.length}. Question: ${q} ${stamp}. Answer: ${a}`;
  const steps = EXAMPLES[i].steps.length;
  if (reduceMotion) {
    type(letters.length);
    parts.forEach((part) => part.classList.remove("later"));
    box.dataset.at = steps;
    return;
  }
  type(0);
  parts.forEach((part) => part.classList.add("later"));
  box.dataset.at = 0;
  for (let n = 1; n <= letters.length; n++) {
    if (!(await beat(24, run))) return;
    type(n);
  }
  for (const [k, part] of parts.entries()) {
    if (!(await beat(k < steps ? 800 : 450, run))) return; // a step waits longer, so its sheets can finish moving
    part.classList.remove("later");
    box.dataset.at = Math.min(k + 1, steps);
  }
  if (await beat(4500, run)) playHero((current + 1) % EXAMPLES.length);
}

const pauseButton = $("hp-pause");
function setPaused(value) {
  paused = value;
  pauseButton.textContent = paused ? "Play" : "Pause";
}
pauseButton.hidden = reduceMotion;
pauseButton.addEventListener("click", () => setPaused(!paused));

EXAMPLES.forEach((example, n) => {
  const dot = el("button", example.tone);
  dot.type = "button";
  dot.setAttribute("aria-label", `Show example ${n + 1} of ${EXAMPLES.length}: ${example.stamp}`);
  // Picking an example starts it from the top, and ends a pause.
  dot.addEventListener("click", () => {
    setPaused(false);
    playHero(n);
  });
  $("hp-dots").append(dot);
});
playHero(0);

// ---- Decision Path Viewer: the same three examples, stepped through by hand ----

let index = 0;

function show() {
  const example = EXAMPLES[index];
  $("lcd-status").textContent = example.status;
  $("lcd-question").textContent = `"${example.q}"`;
  $("lcd-steps").replaceChildren(
    ...example.steps.map((line, i) => {
      const p = el("p", "", line);
      p.style.animationDelay = `${i * 0.2}s`;
      return p;
    }),
  );
  $("lcd-result").dataset.tone = example.tone;
  $("lcd-result-title").textContent = example.title;
  $("lcd-result-text").textContent = example.text;
  $("lcd-foot").textContent = example.foot;
}

const step = (by) => {
  index = (index + by + EXAMPLES.length) % EXAMPLES.length;
  show();
  // the screen redraws from the top, like a handheld's. Reading offsetWidth lets the same animation start again
  const screen = document.querySelector(".lcd-screen");
  screen.classList.remove("redraw");
  void screen.offsetWidth;
  screen.classList.add("redraw");
};
$("prev-flow").addEventListener("click", () => step(-1));
$("next-flow").addEventListener("click", () => step(1));
show();

// ---- the first time they are seen: the lower stickers slap on, and the knowledge-base screen powers on ----

// Only this script hides them, so they still show if it does not run.
if ("IntersectionObserver" in window && !reduceMotion) {
  const crt = document.querySelector(".crt");
  crt.querySelectorAll(".crt-glass p").forEach((line, n) => line.style.setProperty("--n", n));
  const arrive = new IntersectionObserver(
    (entries) =>
      entries.forEach(({ isIntersecting, target }) => {
        if (!isIntersecting) return;
        target.classList.replace("wait", "arrived");
        arrive.unobserve(target);
      }),
    { threshold: 0.4 },
  );
  for (const node of [...document.querySelectorAll(".l-section:not(.l-hero) .sticker, .l-cta .sticker"), crt]) {
    node.classList.add("wait");
    arrive.observe(node);
  }
}

// ---- out of sight, out of motion ----

if ("IntersectionObserver" in window) {
  new IntersectionObserver(([entry]) => (heroSeen = entry.isIntersecting)).observe($("hp-win"));
  // Floating stickers and blinking lights rest while their section is off screen (.still in landing.css).
  const rest = new IntersectionObserver((entries) => entries.forEach((entry) => entry.target.classList.toggle("still", !entry.isIntersecting)));
  document.querySelectorAll(".l-section, .l-cta").forEach((section) => rest.observe(section));
}
