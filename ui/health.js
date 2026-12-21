// System Health: are the services the assistant depends on working?
// Data: GET /api/staff/health (the checks, which the server keeps for 30 seconds). See app/control/system.py.
// The page is hidden until the server accepts the admin key (staff.js).
// Text from the server goes in with textContent only (el() in common.js), so nothing a service says can inject HTML.

const showNote = (text, tone = "") => Object.assign($("note"), { textContent: text, className: `form-note ${tone}`.trim(), hidden: !text });

function showHealth(report) {
  const { tone, text } = portal.summary(report.services);
  $("summary-dot").className = `status-dot ${tone}`;
  $("summary-text").textContent = text;
  $("health-list").replaceChildren(...report.services.map(portal.service));
  $("health-when").textContent =
    `Checked at ${new Date(report.checked_at).toLocaleTimeString()}. The server keeps an answer for 30 seconds, so Refresh can show the same one. ` +
    `This server started ${when.format(new Date(report.started_at))} (${portal.ago(report.started_at)}).`;
}

// `fresh` is the Refresh button: the server then checks again (but never more often than every few seconds).
async function refreshHealth(fresh = false) {
  if (isBusy("#refresh")) return;
  setBusy("#refresh", true);
  const reply = await portal.get("health", { fresh: fresh ? "true" : "" });
  setBusy("#refresh", false);
  if (reply.status === 401) return; // the key was refused: the page is locked, and asks for it again
  showNote(reply.ok ? "" : problem(reply), "bad");
  if (reply.ok) {
    showHealth(reply.body);
  } else {
    $("summary-dot").className = "status-dot bad";
    $("summary-text").textContent = "The services could not be checked";
  }
}

$("refresh").addEventListener("click", () => refreshHealth(true));
$("lock-btn").addEventListener("click", () => staff.lock("The Staff Portal is locked. Enter the admin key to open it again."));
staff.guard(() => refreshHealth()); // the page stays hidden until the server accepts the admin key, and loads itself each time it opens
