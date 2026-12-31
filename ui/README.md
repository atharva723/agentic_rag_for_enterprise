# ui/

The web pages: plain HTML, CSS and JavaScript with no build step. FastAPI serves this folder at `/`. The look is a "neo-arcade" design (cream, black outlines, hard shadows).

One folder per page; the folder is the address.

```
landing/   /            front page
login/     /login/      sign in, create account, reset password
account/   /account/    devices, data download, delete account
chat/      /chat/       the chat
staff/     /staff/...   Staff Portal: overview, sessions, tickets, kb, studio, evals, health, users
shared/                 used by several pages
assets/                 pictures
```

## Rules

- Links start from the root (`/shared/common.js`), never relative.
- Load order: shared scripts first, then the page's own; `base.css`, then the area's CSS, then the page's.
- Text is added with `textContent`, never `innerHTML`; no inline scripts or `<style>` blocks (the security policy blocks them, and tests check).
- All scripts of a page share one global space, so don't reuse a name (tests check).
- Adding a staff page: copy `staff/health/`, add the link to every staff menu, add a route in `app/api/control.py`, and add it to `STAFF` in `tests/test_api.py`.
