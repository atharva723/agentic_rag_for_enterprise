// Login page: sign in or create an account, ask for a password reset link, and choose a new password from that link. Then open the chat (or
// the page the person came from: ?next=).

const REASONS = { expired: "Your sign-in ended. Please sign in again.", deleted: "Your account and all its data were deleted." };
let mode = "in"; // "in" is sign in, "up" is create an account, "reset" is choosing a new password

const note = (text, tone = "") => {
  $("auth-note").textContent = text;
  $("auth-note").className = `form-note ${tone}`.trim();
};

// Only our own staff and account pages, so a crafted link cannot send anyone elsewhere after sign-in.
function destination() {
  const next = new URLSearchParams(location.search).get("next") ?? "";
  return /^\/(staff|account)\//.test(next) ? next : "/chat/";
}

function setMode(next) {
  mode = next;
  const signingIn = next === "in";
  $("tab-in").setAttribute("aria-pressed", String(signingIn));
  $("tab-up").setAttribute("aria-pressed", String(!signingIn));
  $("auth-title").textContent = { in: "Sign in", up: "Create your account", reset: "Choose a new password" }[next];
  $("auth-submit").textContent = { in: "Sign In", up: "Create Account", reset: "Save New Password" }[next];
  $("password-label").textContent = next === "reset" ? "New password" : "Password";
  $("password").autocomplete = signingIn ? "current-password" : "new-password";
  $("password-hint").hidden = signingIn;
  // Only a new password must be long enough. An existing one may be older than that rule.
  if (signingIn) $("password").removeAttribute("minlength");
  else $("password").minLength = 8;
  $("forgot").hidden = !signingIn;
  for (const id of ["tabs", "email", "email-label"]) $(id).hidden = next === "reset";
  $("email").required = next !== "reset";
  $("resend").hidden = true;
  note("");
}

function showBlocked({ title, text }) {
  $("auth-title").textContent = title;
  $("auth-lead").textContent = text;
  $("tabs").hidden = true;
  $("auth-form").hidden = true;
}

// From the link in a reset email. An account with two-step sign-in must enter a code before its password can change.
async function startReset() {
  setMode("reset");
  $("auth-lead").textContent = "You will be signed out on your other devices.";
  $("auth-form").hidden = true;
  const result = await Auth.twoStep(document.querySelector(".auth-card"), { setUp: false });
  if (result.error) return showBlocked({ title: "Cannot reset the password", text: result.error });
  $("auth-form").hidden = false;
  $("password").focus();
}

$("tab-in").addEventListener("click", () => setMode("in"));
$("tab-up").addEventListener("click", () => setMode("up"));

$("forgot").addEventListener("click", async () => {
  if (isBusy("#forgot")) return;
  const email = $("email").value.trim();
  if (!email) {
    note("Type your email first, then press Forgot password.", "bad");
    return $("email").focus();
  }
  setBusy("#forgot", true);
  const result = await Auth.sendReset(email);
  setBusy("#forgot", false);
  note(result.error ?? "If that email has an account, we sent it a link to choose a new password. It can take a minute to arrive.", result.error ? "bad" : "good");
});

$("auth-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (isBusy("#auth-submit")) return;
  const email = $("email").value.trim();
  const password = $("password").value;
  setBusy("#auth-submit", true);
  $("resend").hidden = true;
  note({ in: "Signing in…", up: "Creating your account…", reset: "Saving…" }[mode]);
  const result = await (mode === "reset" ? Auth.newPassword(password) : mode === "in" ? Auth.signIn(email, password) : Auth.signUp(email, password));
  setBusy("#auth-submit", false);

  if (result.error) {
    if (result.code === "user_already_exists") setMode("in");
    note(result.error, "bad");
    $("resend").hidden = result.code !== "email_not_confirmed";
  } else if (result.confirm) {
    note(`Check your email. We sent a link to ${email}. Open it and you will be signed in.`, "good");
    $("resend").hidden = false;
  } else {
    location.replace(mode === "reset" ? "/chat/" : destination());
  }
});

$("resend").addEventListener("click", async () => {
  if (isBusy("#resend")) return;
  setBusy("#resend", true);
  const result = await Auth.resend($("email").value.trim());
  setBusy("#resend", false);
  note(result.error ?? "We sent the email again. It can take a minute to arrive.", result.error ? "bad" : "good");
});

(async function start() {
  const query = new URLSearchParams(location.search);
  const reason = query.get("reason");
  const resetting = query.has("reset");
  const linkFailed = new URLSearchParams(location.hash.slice(1)).has("error_description"); // an email link that did not work
  const blocked = await Auth.init();
  if (blocked) return showBlocked(blocked);
  const signedIn = !linkFailed && Boolean(await Auth.user()); // signed in already, or just arrived from a link in an email
  if (resetting && signedIn) return startReset();
  if (signedIn && !reason) return location.replace(destination());

  if (linkFailed || resetting) {
    history.replaceState(null, "", location.pathname);
    note("That email link is invalid or has expired. Ask for a new one.", "bad");
  } else if (REASONS[reason]) {
    note(REASONS[reason]);
  }
  if (matchMedia("(pointer: fine)").matches) $("email").focus(); // not on a phone: it would open the keyboard before anyone asked
})();
