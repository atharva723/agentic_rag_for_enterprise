# ui/

The web pages. Plain HTML, CSS and JavaScript. No build step. FastAPI serves this folder at `/` and tells the browser to re-check the files each time, so an update shows up at once. The look is the "neo-arcade" design: warm cream surfaces, black outlines, hard offset shadows, and the Space Grotesk, Plus Jakarta Sans and Space Mono fonts (loaded from Google Fonts, as are the Material Symbols icons).

## Where things are

Each page has a folder of its own. The folder is the page's address, and it holds the page (`index.html`), its script and its styles, so everything about one page is in one place.

```
ui/
  landing/       /                     the front page             index.html, landing.css, landing.js, flow.js
  login/         /login/               sign in, create account    index.html, login.js, login.css
  account/       /account/             your devices, delete       index.html, account.js, account.css
  chat/          /chat/                the chat                   index.html, chat.js, chat.css
  staff/                               the Staff Portal
    overview/    /staff/overview/      one folder for each staff page: index.html and its own
    sessions/    /staff/sessions/      script, and its own stylesheet when it has styles that no
      view/      /staff/sessions/view/ other page uses (the chat view, kb, studio and evals do)
    kb/          /staff/kb/            Knowledge Base
    studio/      /staff/studio/        Agent Studio
    evals/       /staff/evals/         Evaluation
    health/      /staff/health/        System Health
    users/       /staff/users/         Users (admins only)
    portal.js, staff.css               shared by all staff pages
  shared/        base.css, common.js, staff.js, auth.js, vendor/    shared by more than one area
  assets/        the sticker images (no README: it holds only pictures)
```

Each area has a short README: [landing/](landing/README.md), [login/](login/README.md), [account/](account/README.md), [chat/](chat/README.md), [staff/](staff/README.md) (with the staff pages) and [shared/](shared/README.md).

## Rules that keep it tidy

- **A page's address is its folder**, with a slash at the end: `/staff/kb/`. The front page is `landing/`, shown at `/` (`app/main.py`). The old addresses (`/overview.html`, `/chat.html`, `/login.html` and so on) go to the new ones and keep their query, so a bookmark or an old confirmation email still works. The old Executions and Failures pages go to the Questions view of Sessions (`/executions.html?id=5` opens that question).
- **Every link starts from the root of the site**: `/shared/common.js`, `/staff/portal.js`, `/assets/pixel-bot.png`, `/staff/sessions/view/?run=5`. Never a link relative to the page, so a page can move without breaking. `tests/test_api.py` checks that each link has this form and that the file is there.
- **A page loads its scripts in this order**: the shared ones first, then its own. The chat, login and account pages load `/shared/vendor/supabase.js`, `common.js` and `auth.js`, then their own. A staff page loads the library, `common.js`, `auth.js`, `staff.js` and `/staff/portal.js`, then its own.
- **A page loads its stylesheets in this order**: `/shared/base.css`, then the file of its area (`chat.css`, `login.css` or `/staff/staff.css`), then its own file when it has one (`view.css`, `kb.css`, `studio.css`, `evals.css`). A later file wins over an earlier one, so a rule that only one page needs can change a shared rule. The landing page loads only its own `landing.css`.
- **Where a style goes**: a rule that more than one area needs is in `shared/base.css`, one that the staff pages share is in `staff/staff.css`, and one that only a single page uses is in that page's own file. A page with only a few styles of its own keeps them in `staff.css`: no new file for a handful of rules.
- **Adding a staff page**: make `staff/<name>/index.html` (copy a small one such as `health/`) and `staff/<name>/<name>.js`, add its link to the menu of every staff page (the menu is the same on all of them), give it a data route in `app/api/control.py`, and add its name to `STAFF` in `tests/test_api.py`. Those tests then check its scripts, its menu, its hidden-until-signed-in start and its links.
- **All the scripts of one page share one global space**, so a new helper must not reuse a name that another script of that page already declares (`pytest` checks this).

## What every page follows

- Text from questions, answers, sources, errors, chat titles and the audit log is added with `textContent`, never `innerHTML`, so a question or a web page cannot inject HTML. A source is made a link only when it is an `http` or `https` address, so a `javascript:` address stays plain text.
- The server sends a Content-Security-Policy with every page file (`app/headers.py`). The pages may run only scripts from their own files, and may talk only to the server and the Supabase project. So there are no inline scripts, `onclick=` handlers or `<style>` blocks in these pages, and a new script, font or image must come from `ui/` (or Google Fonts). Inline `style="..."` attributes are allowed. `tests/test_api.py` checks all of this, so a change the browser would block fails `pytest` first.
- The "Staff only" card hides the staff pages from people who are not staff. It is not the lock: the page files are public like every file in `ui/`, and what protects the knowledge base and the question log is the server and the database, which answer 401 or 403 without the right role. The `.md` files in `ui/` are never served.
- A phone or a tablet works too: at 1280px wide and below the staff menu becomes a row of its own that scrolls sideways when it does not fit (rule in `staff/staff.css`), and the tables and the Agent Studio map scroll sideways inside their card.
