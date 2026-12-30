// Checks the staff gate (ui/shared/staff.js) by running the real file under Node, with a tiny stand-in for the page: who gets in, who is sent
// to sign in, how an employee asks for access, when the second step is asked for, and the emergency key. Run by tests/test_ui_staff.py.
// Exits with an error on a failed check.
const fs = require("fs");
const path = require("path");
const vm = require("vm");
const assert = require("assert");

const element = () => ({
  textContent: "", hidden: false, attrs: {}, listeners: {}, added: [], removed: false,
  before() {},
  prepend(node) { this.added.push(node); },
  remove() { this.removed = true; },
  setAttribute(name, value) { this.attrs[name] = value; },
  getAttribute(name) { return this.attrs[name] ?? null; },
  addEventListener(type, fn) { this.listeners[type] = fn; },
});

// One page as staff.js sees it. `me` is what /api/me answers (null = not signed in), `request` an employee's request for access.
function page({ me = null, key = "", request = null } = {}) {
  const seen = { opened: 0, toLogin: 0, twoStep: 0, signOut: 0, reload: 0, fetched: [], calls: [] };
  const elements = Object.fromEntries(["gate", "gate-title", "gate-text", "gate-actions", "gate-key", "lock-btn"].map((id) => [id, element()]));
  const users = { hidden: true, textContent: "Users" };
  const classes = new Set(["gated"]);
  const body = { dataset: {}, classList: { add: (c) => classes.add(c), remove: (c) => classes.delete(c), contains: (c) => classes.has(c) } };
  const store = new Map(key ? [["rag.adminKey", key]] : []);
  const sandbox = {
    console, Intl, Response, Headers, AbortSignal,
    document: { body, createElement: element, getElementById: (id) => elements[id], querySelector: () => null, querySelectorAll: () => [users] },
    sessionStorage: { getItem: (k) => store.get(k) ?? null, setItem: (k, v) => store.set(k, v), removeItem: (k) => store.delete(k) },
    location: { reload: () => seen.reload++ },
    Auth: {
      init: async () => null,
      user: async () => (me ? { id: "u1" } : null),
      watch: () => {},
      toLogin: () => seen.toLogin++,
      signOut: () => seen.signOut++,
      twoStep: async () => (seen.twoStep++, {}),
      token: async () => "",
      expired: () => assert.fail("a wrong emergency key must not sign anyone out"),
    },
  };
  vm.createContext(sandbox);
  const source = (name) => fs.readFileSync(path.join(__dirname, "..", "ui", name), "utf8");
  vm.runInContext(source("shared/common.js") + "\n" + source("shared/staff.js") + "\n;globalThis.api = { staff, adminKey };", sandbox);
  sandbox.call = async (url, options = {}) => {
    seen.calls.push(`${options.method ?? "GET"} ${url}`);
    const sent = { status: "pending", requested_at: "2026-12-27T09:00:00Z" };
    const bodies = { "/api/me": me, "/api/me/staff-request": { request: options.method === "POST" ? sent : request }, "/api/admin/users/requests": { items: [{}, {}] } };
    return { ok: true, status: 200, body: bodies[url] };
  };
  sandbox.fetch = async (url, options) => {
    seen.fetched.push({ url, options });
    return new Response("{}", { status: options.headers["X-Admin-Key"] === "the-key" ? 200 : 401 });
  };
  const text = () => elements["gate-text"].textContent;
  const button = () => elements["gate-actions"].added.find((node) => !node.removed);
  return { ...sandbox.api, sandbox, seen, elements, users, body, text, button, gated: () => classes.has("gated"), open: () => sandbox.api.staff.guard(() => seen.opened++) };
}

(async () => {
  let p = page();
  await p.open();
  assert.ok(p.gated() && p.seen.toLogin === 1 && p.seen.opened === 0, "not signed in: off to the login page, nothing shows");

  p = page({ me: { role: "user", aal: "aal1" } });
  await p.open();
  assert.ok(p.gated() && p.seen.opened === 0 && /employee account/.test(p.text()) && p.button(), "an employee stays at the gate and may ask for access");
  await p.button().listeners.click();
  assert.ok(p.seen.calls.includes("POST /api/me/staff-request") && /request was sent/.test(p.text()) && !p.button(), "asking sends one request, then waits");

  p = page({ me: { role: "user", aal: "aal1" }, request: { status: "pending", requested_at: "2026-12-27T09:00:00Z" } });
  await p.open();
  assert.ok(/request was sent/.test(p.text()) && !p.button(), "a waiting request cannot be sent twice");

  p = page({ me: { role: "user", aal: "aal1" }, request: { status: "rejected", again_at: "2999-01-01T00:00:00Z" } });
  await p.open();
  assert.ok(/not approved/.test(p.text()) && !p.button(), "a rejected employee waits before asking again");

  p = page({ me: { role: "user", aal: "aal1" }, request: { status: "rejected", again_at: "2000-01-01T00:00:00Z" } });
  await p.open();
  assert.ok(p.button(), "and may ask again once the wait is over");

  p = page({ me: { role: "staff", aal: "aal1" } });
  await p.open();
  assert.ok(p.seen.twoStep === 0 && !p.gated() && p.seen.opened === 1, "staff need no code");
  assert.ok(p.body.dataset.role === "staff" && p.users.hidden, "staff do not get the Users link");

  p = page({ me: { role: "admin", aal: "aal1" } });
  await p.open();
  assert.ok(p.seen.twoStep === 1 && p.seen.opened === 1, "an admin enters a code before the page opens");

  p = page({ me: { role: "admin", aal: "aal2" } });
  await p.open();
  await new Promise((resolve) => setImmediate(resolve));
  assert.ok(p.seen.twoStep === 0 && !p.users.hidden && p.users.textContent === "Users (2)", "an admin sees how many people are waiting");
  p.elements["lock-btn"].listeners.click();
  assert.strictEqual(p.seen.signOut, 1, "Sign out signs the account out");

  p = page({ key: "the-key" });
  await p.open();
  assert.ok(!p.gated() && p.seen.toLogin === 0 && p.body.dataset.role === "key" && p.users.hidden, "the emergency key opens the page without an account");
  p.elements["lock-btn"].listeners.click();
  assert.ok(p.adminKey.get() === "" && p.seen.reload === 1 && p.seen.signOut === 0, "Sign out forgets the key");

  p = page({ key: "old-key" });
  await p.open();
  assert.ok(p.adminKey.get() === "" && p.seen.toLogin === 1, "a key the server refuses is dropped, and the account is used");
  assert.strictEqual(p.seen.fetched[0].url, "/api/staff/evals/status", "the key is checked on a staff-only route");

  p.sandbox.fetch = async () => { throw new TypeError("Failed to fetch"); };
  assert.strictEqual((await p.staff.check("any")).status, 0, "a failed fetch does not throw");

  p = page({ me: { role: "staff", aal: "aal1" } });
  await p.open();
  p.staff.lock();
  assert.ok(p.gated() && /sign in again/.test(p.text()) && !/key/.test(p.text()), "an account whose access ended is told to sign in again, not to find a key");
  p = page({ key: "the-key" });
  await p.open();
  p.staff.lock();
  p.staff.lock(); // a second refused request
  assert.ok(p.gated() && /emergency key/.test(p.text()) && p.adminKey.get() === "", "a refused emergency key is named, and forgotten");
})().catch((error) => { console.error(error.message); process.exit(1); });
