// Checks the staff gate (ui/shared/staff.js) by running the real file under Node: how a key is checked with the server, and which clicks on a
// staff link ask for the key. Run by tests/test_ui_staff.py. Exits with an error message when a check fails.
const fs = require("fs");
const path = require("path");
const vm = require("vm");
const assert = require("assert");

const store = new Map();
const handlers = {};
let signedOut = false;
const sandbox = {
  console, Intl, Response, Headers, AbortSignal, setTimeout,
  document: { addEventListener: (type, fn) => (handlers[type] = fn) },
  sessionStorage: { getItem: (k) => store.get(k) ?? null, setItem: (k, v) => store.set(k, v), removeItem: (k) => store.delete(k) },
  location: { href: "start" },
  Auth: { token: async () => "the-sign-in-token", expired: () => (signedOut = true) }, // the chat page has this. A wrong admin key must never reach it
};
vm.createContext(sandbox);
const source = (name) => fs.readFileSync(path.join(__dirname, "..", "ui", name), "utf8");
vm.runInContext(source("shared/common.js") + "\n" + source("shared/staff.js") + "\n;globalThis.api = { staff, adminKey };", sandbox);
const { staff, adminKey } = sandbox.api;

const plain = (x) => JSON.parse(JSON.stringify(x ?? null)); // objects made in the sandbox have their own Object.prototype
const same = (actual, expected, message) => assert.deepStrictEqual(plain(actual), plain(expected), message);
const calls = [];
const serverSays = (status, body) => {
  sandbox.fetch = async (url, options) => (calls.push({ url, options }), new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } }));
};

(async () => {
  serverSays(200, []);
  same(await staff.check("the-key"), { ok: true, status: 200, body: [] });
  assert.strictEqual(calls[0].url, "/api/staff/evals/status", "the key is checked on a staff-only route");
  assert.strictEqual(calls[0].options.headers["X-Admin-Key"], "the-key");

  serverSays(401, { detail: "Invalid admin key" });
  same(await staff.check("wrong"), { ok: false, status: 401, body: { detail: "Invalid admin key" } });
  assert.strictEqual(signedOut, false, "a wrong admin key must not sign the person out of their account");
  serverSays(403, { detail: "Staff tools are switched off." });
  same((await staff.check("any")).status, 403);
  sandbox.fetch = async () => { throw new TypeError("Failed to fetch"); };
  same(await staff.check("any"), { ok: false, status: 0, body: {} }, "a failed fetch does not throw");

  const link = { href: "http://localhost/staff/kb/" };
  const clickOn = (target, extra = {}) => ({ button: 0, defaultPrevented: false, target, prevented: false, preventDefault() { this.prevented = true; }, ...extra });
  const onStaffLink = { closest: (selector) => (selector === "a[data-staff]" ? link : null) };
  let asked = 0;
  let answer = true;
  staff.ask = async () => (asked++, answer); // stands in for the dialog

  let event = clickOn(onStaffLink);
  await handlers.click(event);
  assert.ok(event.prevented && asked === 1, "a plain click on a staff link asks for the key first");
  assert.strictEqual(sandbox.location.href, link.href, "and opens the page once the key is accepted");

  sandbox.location.href = "start";
  answer = false;
  await handlers.click(clickOn(onStaffLink));
  assert.strictEqual(sandbox.location.href, "start", "backing out of the dialog stays on the page");

  asked = 0;
  for (const extra of [{ ctrlKey: true }, { metaKey: true }, { shiftKey: true }, { altKey: true }, { button: 1 }, { defaultPrevented: true }]) {
    event = clickOn(onStaffLink, extra);
    await handlers.click(event);
    assert.ok(!event.prevented && asked === 0, `${JSON.stringify(extra)} is left alone: the page asks for the key itself`);
  }
  event = clickOn({ closest: () => null });
  await handlers.click(event);
  assert.ok(!event.prevented && asked === 0, "a click anywhere else is left alone");

  adminKey.set("the-key");
  event = clickOn(onStaffLink);
  await handlers.click(event);
  assert.ok(!event.prevented && asked === 0, "with a key already saved in this tab the link just opens");
})().catch((error) => { console.error(error.message); process.exit(1); });
