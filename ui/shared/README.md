# shared/

What more than one area of the site uses. Nothing here belongs to a single page.

- `base.css` - the design for the chat, login and staff pages: colours and fonts, and the pieces every page uses (buttons, fields, the header, the "gate" card, the dialog, panels). Every page except the landing page loads it first. It comes with the rules for a small screen that change those pieces. The chat-only, login-only and staff-only styles are in `chat/`, `login/` and `staff/`. The "gate" cards (sign-in before the chat or your account, staff access before a staff page) are in its "Gates" section.
- `common.js` - helpers used by all the pages (server calls, the emergency key, choices saved in this browser). On a page that loads `auth.js`, every call to `/api/...` carries the person's token.
  - `call()` is for an ordinary reply.
  - `stream()` is for a reply that arrives as server-sent events: it hands each `step` event to the page the moment it arrives and returns the final `answer` or `error` in the same `{ok, status, body}` shape as `call()`. Its small event reader copes with text that is cut anywhere (even in the middle of a character), CRLF line endings and keep-alive comments.
- `auth.js` - the only file that talks to Supabase Auth: sign in and up, password reset, two-step sign-in (the QR code and code box), sign out, and the token for each `/api/` call. It turns the service's errors into plain sentences.
- `staff.js` - the gate of the staff pages. Loaded by every staff page.
  - Each staff page calls `staff.guard()`. It starts hidden behind a "Staff only" card and shows only to a signed-in staff or admin account (an admin also enters a two-step code). Not signed in goes to the login page and back. An employee sees **Request staff access**, or where their request stands.
  - It sets `body[data-role]`, so staff do not see admin-only buttons (`.admin-only`), and shows the **Users** menu link to admins.
  - **Use Emergency Key** opens the page with `ADMIN_API_KEY`, if one is set. It is checked with a plain `fetch` on purpose, so a wrong key never signs anyone out.
- `vendor/` - the official Supabase browser library, unmodified, with its version, source and hash in `vendor/README.md`.
