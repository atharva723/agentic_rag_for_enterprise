# shared/

What more than one area of the site uses. Nothing here belongs to a single page.

- `base.css` - the design for the chat, login and staff pages: colours and fonts, and the pieces every page uses (buttons, fields, the header, the "gate" card, the dialog, panels). Every page except the landing page loads it first. It comes with the rules for a small screen that change those pieces. The chat-only, login-only and staff-only styles are in `chat/`, `login/` and `staff/`. The "gate" cards (sign-in before the chat, the admin key before a staff page) are in its "Gates" section.
- `common.js` - helpers used by all the pages (server calls, the admin key, choices saved in this browser). On a page that loads `auth.js`, every call to `/api/...` carries the person's token.
  - `call()` is for an ordinary reply.
  - `stream()` is for a reply that arrives as server-sent events: it hands each `step` event to the page the moment it arrives and returns the final `answer` or `error` in the same `{ok, status, body}` shape as `call()`. Its small event reader copes with text that is cut anywhere (even in the middle of a character), CRLF line endings and keep-alive comments.
- `auth.js` - the only file that talks to Supabase Auth. It asks `/api/config` which project to use, keeps the login, gives `common.js` the token for each `/api/` call, and turns the service's errors into plain sentences. Only the chat and login pages load it. The staff pages use the admin key and need no sign-in.
- `staff.js` - the only file that asks for the admin key. Loaded by the chat page and every staff page.
  - A link marked `data-staff` (the two Staff Portal buttons and the avatar in the chat, and every link in the menu of the staff pages, the avatar and the "Details" link of the health strip) opens a small key dialog on the spot, and goes to the page only after the server accepts the key. If a key is already saved in the tab, the link just opens. A new-tab click opens the page, and the page asks for itself.
  - Each staff page calls `staff.guard()`. It starts hidden behind a "Staff only" card and shows only once the server accepts the key, even when someone types its address. The same dialog opens at once. **Lock** (and a key the server stops accepting) hides it again. When a page opens, its menu link is scrolled into view (on a phone the menu scrolls sideways).
  - A key is checked with `GET /api/staff/evals/status`, a staff-only route that changes nothing. It is a plain `fetch` on purpose: through `call()` on the chat page, a wrong key's 401 would look like an ended sign-in and sign the person out.
- `vendor/` - the official Supabase browser library, unmodified, with its version, source and hash in `vendor/README.md`.
