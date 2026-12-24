import asyncio
import re
import sqlite3
import threading
from contextlib import closing
from urllib.parse import urlsplit

import pytest
from fastapi.testclient import TestClient

from app import main as app_main
from app.api.admin import MAX_UPLOAD_BYTES
from app.api.streaming import stream
from app.config import ROOT, get_settings
from app.main import app

client = TestClient(app)
ADMIN = {"X-Admin-Key": "secret"}
UI = ROOT / "ui"
LOCAL_LINK = re.compile(r'(?:href|src)="(?!https?:|//|#|data:|mailto:)([^"#?]+)')  # a page, script, style or image on this site
STAFF = ("overview", "sessions", "kb", "studio", "evals", "health")  # the menu pages: each is ui/staff/<name>/ with an index.html and <name>.js
CHAT_VIEW = "sessions/view"  # one chat in full: a page of its own, under Sessions in the menu
STAFF_PAGES = {**{name: f"{name}.js" for name in STAFF}, CHAT_VIEW: "view.js"}  # each staff page and its own script
FOLDERS = ("landing", "login", "chat", *(f"staff/{name}" for name in STAFF_PAGES))  # every page is a folder of ui/ with an index.html in it


def address(folder: str) -> str:
    """The web address of a page folder: the landing page is the front page."""
    return "/" if folder == "landing" else f"/{folder}/"


def page_html(folder: str) -> str:
    return (UI / folder / "index.html").read_text(encoding="utf-8")


def our_scripts() -> list:
    """The scripts we wrote: the library in shared/vendor/ is not ours."""
    return sorted(path for path in UI.rglob("*.js") if "vendor" not in path.parts)


@pytest.fixture(autouse=True)
def isolated_settings(monkeypatch, tmp_path):
    settings = get_settings()
    monkeypatch.setattr(settings, "admin_api_key", "secret")
    monkeypatch.setattr(settings, "audit_db", tmp_path / "audit.db")
    monkeypatch.setattr(settings, "upload_dir", tmp_path / "uploads")


def test_health():
    assert client.get("/api/health").json() == {"status": "ok"}


def test_the_front_page_is_served_at_the_root():
    assert "<title>" in client.get("/").text


STAFF_ROUTE = "/api/staff/evals/status"  # any staff route does: they all ask for the same key


def test_admin_routes_need_the_right_key():
    assert client.get(STAFF_ROUTE).status_code == 401
    assert client.get(STAFF_ROUTE, headers={"X-Admin-Key": "wrong"}).status_code == 401
    assert client.get(STAFF_ROUTE, headers=ADMIN).status_code == 200


def test_admin_routes_are_off_when_no_key_is_set_and_say_so(monkeypatch):
    monkeypatch.setattr(get_settings(), "admin_api_key", "")
    for headers in ({}, {"X-Admin-Key": ""}, {"X-Admin-Key": "anything"}):  # an empty key must never match an empty header
        res = client.get(STAFF_ROUTE, headers=headers)
        assert res.status_code == 403 and "ADMIN_API_KEY" in res.json()["detail"]
    assert client.post("/api/ingest", files={"file": ("a.md", b"# A")}).status_code == 403


def test_a_request_too_big_to_be_an_upload_is_refused_before_anyone_is_asked_who_they_are():
    too_big = b"x" * (app_main.MAX_BODY_BYTES + 1)
    assert client.post("/api/ingest", files={"file": ("big.pdf", too_big)}).status_code == 413  # no key: still 413, not 401
    assert client.post("/api/conversations", content=too_big, headers={"Content-Type": "application/json"}).status_code == 413
    assert client.post("/api/ingest", content=iter([too_big[: 1 << 20]] * 12), headers={"Content-Type": "multipart/form-data; boundary=x"}).status_code == 413  # no length given


def test_the_developer_notes_are_not_served_however_their_address_is_spelled():
    assert list(UI.rglob("*.md"))  # there is something to hide
    for note in UI.rglob("*.md"):
        assert client.get(f"/{note.relative_to(UI).as_posix()}").status_code == 404, note
    for spelling in ("README.MD", "README.md.", "README.md%20", "README.md::$DATA"):  # Windows opens the same file for these
        assert client.get(f"/staff/{spelling}").status_code == 404, spelling


def test_the_page_files_are_served_and_always_rechecked_by_the_browser():
    for path in ("/", "/chat/", "/chat/chat.js", "/shared/base.css"):
        res = client.get(path)
        assert res.status_code == 200, path
        assert res.headers["cache-control"] == "no-cache", path  # an updated page must not run an old, cached script


def test_every_page_is_served_and_every_file_the_pages_load_exists():
    """The pages link to each other and load scripts, styles and images by address from the root of the site. One missing file breaks a page,
    and a link that is not from the root (a relative one) would break the day a page moves to another folder."""
    assert sorted(path.parent.relative_to(UI).as_posix() for path in UI.rglob("index.html")) == sorted(FOLDERS)  # a new page must be added to the list above
    for folder in FOLDERS:
        assert client.get(address(folder)).status_code == 200, folder
        for target in LOCAL_LINK.findall(page_html(folder)):
            assert target.startswith("/"), f"{folder} links to {target}: use an address from the root"
            assert client.get(target).status_code == 200, f"{folder} links to {target}"


def test_the_front_page_has_no_index_html_of_its_own_at_the_top_of_ui():
    """"/" shows ui/landing/ (app/main.py), so no page file sits loose at the top of ui/: each one is in the folder of its page."""
    assert not [path.name for path in UI.iterdir() if path.is_file() and path.suffix in {".html", ".js", ".css"}]


def test_the_old_page_addresses_go_to_the_new_ones_and_keep_their_query():
    """A bookmark, or a confirmation email sent before the pages went into folders, still lands on the right page. The query string is kept
    (the browser keeps the part after #), so "executions.html?id=5" still opens execution 5."""
    questions = "/staff/sessions/?show=questions"  # where Executions and Failures went
    moved = {
        "index.html": "/", "chat.html": "/chat/", "login.html": "/login/", "overview.html": "/staff/overview/", "sessions.html": "/staff/sessions/",
        "kb.html": "/staff/kb/", "evals.html": "/staff/evals/", "health.html": "/staff/health/",
        "executions.html": questions, "failures.html": questions, "staff/executions/": questions, "staff/failures/": questions, "staff/executions": questions,
    }
    for old, new in moved.items():
        res = client.get(f"/{old}", follow_redirects=False)
        assert res.status_code == 307 and res.headers["location"] == new, old
        assert client.get(new).status_code == 200, new  # and the new address is a real page
    for old, query, new in (
        ("executions.html", "id=5", f"{questions}&id=5"),
        ("login.html", "reason=expired", "/login/?reason=expired"),
        ("staff/failures/", "kind=responses", f"{questions}&kind=responses"),
    ):
        assert client.get(f"/{old}?{query}", follow_redirects=False).headers["location"] == new
    assert client.get("/style.css").status_code == 404  # only the pages moved: an old stylesheet address is not kept


def test_the_old_addresses_carry_the_same_headers_as_the_pages():
    res = client.get("/chat.html", follow_redirects=False)
    assert res.headers["cache-control"] == "no-cache" and "content-security-policy" in res.headers


def test_a_page_address_without_its_slash_goes_to_the_folder():
    for folder in FOLDERS[1:]:
        res = client.get(f"/{folder}", follow_redirects=False)
        assert res.status_code in (301, 307) and res.headers["location"].endswith(address(folder)), folder


STAFF_SHARED = ["/shared/common.js", "/shared/staff.js", "/staff/portal.js"]  # what every staff page loads before its own script


def test_sign_in_pages_load_the_library_then_auth_then_their_own_script_and_staff_pages_do_not_load_auth():
    """auth.js needs the library, and a page script needs auth.js the moment it starts, so the order matters. The staff pages use the
    admin key: if they loaded auth.js, a wrong key (401) would send a staff member to the login page."""
    library = ["/shared/vendor/supabase.js", "/shared/common.js", "/shared/auth.js"]
    for folder, own in (("chat", ["/shared/staff.js", "/chat/chat.js"]), ("login", ["/login/login.js"])):
        scripts = re.findall(r'<script src="([^"]+)"', page_html(folder))
        assert scripts == [*library, *own], folder
    for name in STAFF_PAGES:
        assert "auth.js" not in page_html(f"staff/{name}"), name


def test_a_normal_user_is_asked_for_the_admin_key_before_any_staff_page_opens():
    """The staff pages start hidden behind a "Staff only" card, so typing an address shows nothing either. Every link to one on a page that
    loads staff.js carries data-staff, so a click asks for the key on the spot. (The landing page's footer link has no script: the page asks
    for the key itself.)"""
    for name, own in STAFF_PAGES.items():
        html = page_html(f"staff/{name}")
        assert re.search(r'<body class="[^"]*\bgated\b', html), f"{name} must start hidden"
        scripts = re.findall(r'<script src="([^"]+)"', html)
        assert scripts[:2] == STAFF_SHARED[:2] and scripts[-1] == f"/staff/{name}/{own}", name  # the page script asks staff.js the moment it starts
        assert scripts == [*STAFF_SHARED, f"/staff/{name}/{own}"], name  # the portal pages share portal.js
    for folder in ("chat", *(f"staff/{name}" for name in STAFF_PAGES)):
        html = page_html(folder)
        links = re.findall(r'<a\b[^>]*\bhref="/staff/[^"]*"[^>]*>', html)
        assert links and all("data-staff" in link for link in links), f"{folder} has a link to a staff page that does not ask for the key"
        assert '<script src="/shared/staff.js">' in html, folder


def test_every_staff_page_has_the_same_menu_and_marks_only_itself():
    menus = {}
    for name in STAFF_PAGES:
        nav = re.search(r'<nav class="page-nav".*?</nav>', page_html(f"staff/{name}"), re.S).group()
        links = re.findall(r'<a href="([^"]+)"([^>]*)>([^<]+)</a>', nav)
        menus[name] = [(href, label) for href, _, label in links]
        current = "sessions" if name == CHAT_VIEW else name
        assert [href for href, attrs, _ in links if 'aria-current="page"' in attrs] == [f"/staff/{current}/"], name
    assert len({tuple(menu) for menu in menus.values()}) == 1
    assert [label for _, label in menus["kb"]] == ["Overview", "Sessions", "Knowledge Base", "Agent Studio", "Evaluation", "Health"]
    assert [href for href, _ in menus["kb"]] == [f"/staff/{name}/" for name in STAFF]  # the menu is in the order of the pages


def test_the_picture_of_a_person_in_a_staff_header_does_not_navigate():
    for name in STAFF_PAGES:
        assert not re.search(r'<a\b[^>]*class="avatar"', page_html(f"staff/{name}")), name


def test_every_element_a_staff_page_script_asks_for_is_on_that_page_and_the_key_is_typed_into_the_shared_box_only():
    """A script that asks for an id its page does not have stops at that line, and the page stays empty. Pages and scripts change
    separately, so this is where a renamed or removed element gets noticed. No staff page has an admin key field of its own: the
    key is typed into the box of staff.js only."""
    asks = re.compile(r'\$\("([\w-]+)"\)|\b(?:setBusy|isBusy)\("#([\w-]+)"')
    for name, own in STAFF_PAGES.items():
        html = page_html(f"staff/{name}")
        ids = set(re.findall(r'\bid="([^"]+)"', html))
        for script in (UI / "shared" / "staff.js", UI / "staff" / name / own):
            wanted = {by_id or by_selector for by_id, by_selector in asks.findall(script.read_text(encoding="utf-8"))}
            assert wanted <= ids, f"{script.name} asks for {sorted(wanted - ids)}, which {name} does not have"
        assert 'type="password"' not in html, name


def test_every_staff_route_a_page_script_asks_for_exists_and_every_page_a_script_links_to_is_there():
    """The page scripts are checked in a browser, so a mistyped route or page name would only show as an empty page. A route that does not
    exist is a 404, and one that does is a 401 without the key (the key is checked before anything runs, so no service is touched)."""
    asked = set()
    for name, own in STAFF_PAGES.items():
        asked |= set(re.findall(r"portal\.get\(\s*[`\"']([a-z]+)", (UI / "staff" / name / own).read_text(encoding="utf-8")))
    assert asked == {"overview", "health", "sessions", "executions", "failures", "users", "kb", "agent", "evals"}  # every page asks for its own data
    for route in sorted(asked):
        assert client.get(f"/api/staff/{route}").status_code == 401, route
    for script in our_scripts():
        text = script.read_text(encoding="utf-8")
        assert not re.search(r"\b[a-z]+\.html\b", text), f"{script.name} links to a page by its old address"
        for folder in re.findall(r"""["'`]/((?:staff/[a-z]+|chat|login))/""", text):
            assert (UI / folder / "index.html").exists(), f"{script.name} links to /{folder}/, which is not there"


def test_a_table_row_that_looks_clickable_opens_when_clicked_anywhere_on_it():
    """A row with the `clickable` class shows a pointer over its whole width, so a click must open it anywhere, not only on the button inside it
    (the button is for the keyboard). The Evaluation rows once opened from the button alone."""
    for script in our_scripts():
        text = script.read_text(encoding="utf-8")
        if 'classList.add("clickable")' in text or 'className: "clickable"' in text:
            assert 'tr.addEventListener("click"' in text, script.name


def test_the_filter_menus_of_the_list_pages_only_offer_what_the_server_accepts():
    """A menu value or outcome button the server refuses would leave the list empty with an error. The empty choice means "no filter": the page
    leaves that parameter out. These routes only read the audit file."""
    html = page_html("staff/sessions")
    menu = re.search(r'<select[^>]*id="f-days".*?</select>', html, re.S).group()
    days = [value for value in re.findall(r'<option value="([^"]*)"', menu) if value != "custom"]  # "custom" sends dates instead
    outcomes = [value for value in re.findall(r'data-outcome="([^"]*)"', html) if value]
    assert days and outcomes
    for route in ("sessions", "executions", "failures"):
        for value in days:
            assert client.get(f"/api/staff/{route}", params={"days": value}, headers=ADMIN).status_code == 200, f"{route}: days={value}"
    for route in ("sessions", "executions"):
        for value in outcomes:
            assert client.get(f"/api/staff/{route}", params={"outcome": value}, headers=ADMIN).status_code == 200, f"{route}: outcome={value}"
    script = (UI / "staff" / "sessions" / "sessions.js").read_text(encoding="utf-8")
    kinds = re.search(r"const FAILURE_KINDS = \{(.*?)\};", script).group(1)
    for outcome, kind in re.findall(r'(\w+): "(\w*)"', kinds):
        assert outcome in outcomes + ["problem"], outcome
        params = {"kind": kind} if kind else {}
        assert client.get("/api/staff/failures", params=params, headers=ADMIN).status_code == 200, f"kind={kind}"
    for source in [*UI.rglob("index.html"), *our_scripts()]:  # a link that opens the Sessions page with an outcome chosen
        for outcome in re.findall(r"outcome(?:=|: \")(\w+)", source.read_text(encoding="utf-8")):
            assert outcome in outcomes, f"{source.name}: outcome={outcome}"


def test_no_page_loads_two_scripts_that_declare_the_same_name():
    """The scripts of one page share one global space. A second `function send` silently replaces the first (the Knowledge Base script had one), so a helper
    added to common.js could break a page that still looked fine."""
    top_level = re.compile(r"^(?:async\s+)?function\*?\s+(\w+)|^(?:const|let|var|class)\s+(\w+)", re.MULTILINE)
    for folder in FOLDERS:
        declared = {}
        for src in re.findall(r'<script src="([^"]+)"', page_html(folder)):
            if "/vendor/" in src:
                continue
            for fn, var in top_level.findall((UI / src.lstrip("/")).read_text(encoding="utf-8")):
                declared.setdefault(fn or var, []).append(src)
        assert not {name: files for name, files in declared.items() if len(files) > 1}, folder


def test_every_page_loads_the_stylesheets_of_its_area_and_its_own():
    """base.css first, then the area's file, then the page's own file when it has one: the same order the rules had in the one big file they came from,
    so a page-only rule that overrides a shared one still wins. Nothing else is loaded, and nothing is loaded twice."""
    expected = {"landing": ["/landing/landing.css"], "login": ["/shared/base.css", "/login/login.css"], "chat": ["/shared/base.css", "/chat/chat.css"]}
    for name, script in STAFF_PAGES.items():
        css = script.replace(".js", ".css")
        own = [f"/staff/{name}/{css}"] if (UI / "staff" / name / css).exists() else []
        expected[f"staff/{name}"] = ["/shared/base.css", "/staff/staff.css", *own]
    for folder in FOLDERS:
        sheets = re.findall(r'<link rel="stylesheet" href="(/[^"]+)"', page_html(folder))
        assert sheets == expected[folder], folder
    assert {path.relative_to(UI).as_posix() for path in UI.rglob("*.css")} == {sheet.lstrip("/") for sheets in expected.values() for sheet in sheets}  # no stylesheet is left unused


def policy_of(response):
    """The Content-Security-Policy as {directive: value}."""
    parts = (part.strip().partition(" ") for part in response.headers["content-security-policy"].split(";"))
    return {name: value for name, _, value in parts}


def test_every_page_file_carries_the_security_headers_and_a_strict_content_security_policy():
    for path in ("/", "/chat/", "/login/", "/chat/chat.js", "/shared/base.css"):
        res = client.get(path)
        policy = policy_of(res)
        assert policy["default-src"] == "'self'" and policy["script-src"] == "'self'", path  # no inline script, no eval, no other site
        assert policy["frame-ancestors"] == "'none'" and policy["object-src"] == "'none'" and policy["base-uri"] == "'self'", path
        assert "'unsafe-inline'" not in policy["script-src"] and "'unsafe-eval'" not in res.headers["content-security-policy"], path
        assert res.headers["x-content-type-options"] == "nosniff" and res.headers["x-frame-options"] == "DENY", path
        assert res.headers["referrer-policy"] == "no-referrer" and "camera=()" in res.headers["permissions-policy"], path


def test_the_policy_lets_the_sign_in_talk_to_the_supabase_project_and_nothing_else(monkeypatch):
    settings = get_settings()
    for configured, expected in (
        ("https://abc.supabase.co/", "'self' https://abc.supabase.co"),
        ("http://127.0.0.1:54321", "'self' http://127.0.0.1:54321"),
        ("", "'self'"),  # accounts switched off: only our own server
        ("https://abc.supabase.co; script-src *", "'self'"),  # a damaged setting must not be able to add rules
        ("javascript:alert(1)", "'self'"),
    ):
        monkeypatch.setattr(settings, "supabase_url", configured)
        assert policy_of(client.get("/login/"))["connect-src"] == expected, configured


def test_the_page_policy_does_not_break_the_api_docs():
    """FastAPI's /docs page loads its script from a CDN, so the page policy is only for the files in ui/."""
    assert client.get("/docs").status_code == 200 and "content-security-policy" not in client.get("/docs").headers


def test_the_pages_obey_their_own_content_security_policy():
    """The policy lets a page run only scripts from its own files and load only its own files and Google Fonts. These checks fail when a
    page or script would break under it, so a change that the browser would block is found here and not by a person."""
    allowed_hosts = {"fonts.googleapis.com", "fonts.gstatic.com"}
    for folder in FOLDERS:
        html = page_html(folder)
        assert not re.search(r"<script(?![^>]*\ssrc=)", html), f"{folder} has an inline script"
        assert not re.search(r"\son[a-z]+\s*=", html, re.I), f"{folder} has an inline event handler"
        assert "<style" not in html and "javascript:" not in html, f"{folder} has a <style> block or a javascript: link"
        for url in re.findall(r'<(?:link|script|img)\b[^>]*\b(?:src|href)="(https?://[^"]+)"', html):
            assert urlsplit(url).netloc in allowed_hosts, f"{folder} loads {url}, which the policy does not allow"
    for script in our_scripts():  # our own scripts. The library in shared/vendor/ is not ours
        found = re.search(r"\.(?:inner|outer)HTML\b|insertAdjacentHTML|document\.write|\beval\(|new Function\(", script.read_text(encoding="utf-8"))
        assert not found, f"{script.name} uses {found.group()}: text from answers and the web must only go in with textContent"


def test_start_up_warms_the_knowledge_base_in_the_background(monkeypatch):
    warmed = threading.Event()
    monkeypatch.setattr("app.main.store.warm_up", warmed.set)
    with TestClient(app) as started:  # entering the block runs the start-up steps
        assert started.get("/api/health").status_code == 200
        assert warmed.wait(timeout=5)


def test_a_warm_up_problem_is_only_a_warning(monkeypatch, caplog):
    def refuse():
        raise RuntimeError("no index yet")

    monkeypatch.setattr("app.main.store.warm_up", refuse)
    app_main.warm_up()  # must not raise
    assert "Warm-up skipped: no index yet" in caplog.text


def test_start_up_trims_the_audit_log_before_the_first_request(monkeypatch):
    trimmed = []
    monkeypatch.setattr("app.main.audit.prune", lambda: trimmed.append(True) or 0)
    monkeypatch.setattr("app.main.store.warm_up", lambda: None)
    with TestClient(app):  # entering the block runs the start-up steps
        assert trimmed == [True]


def test_shutting_down_waits_for_an_answer_that_is_still_being_made(monkeypatch):
    """A page that closes does not stop its answer, but the process ends right after the shut-down step. So that step has to wait for the
    answer to finish and save, or a restart loses it."""
    monkeypatch.setattr("app.main.store.warm_up", lambda: None)
    monkeypatch.setattr("app.main.audit.prune", lambda: 0)
    release, saved = threading.Event(), []

    def job(emit):
        assert release.wait(5)
        saved.append("the answer was saved")
        return {}

    async def an_answer_whose_page_has_gone():
        stream(job)

    with TestClient(app):  # leaving the block runs the shut-down steps
        asyncio.run(an_answer_whose_page_has_gone())
        threading.Timer(0.3, release.set).start()
    assert saved == ["the answer was saved"]


def test_upload_saves_the_file_and_ingests_it(monkeypatch, tmp_path):
    monkeypatch.setattr("app.api.admin.ingest_file", lambda path: 3)
    res = client.post("/api/ingest", headers=ADMIN, files={"file": ("vpn.md", b"# VPN")})
    assert res.json() == {"file": "vpn.md", "chunks": 3}
    assert (tmp_path / "uploads" / "vpn.md").exists()


def test_upload_rejects_unsupported_types():
    res = client.post("/api/ingest", headers=ADMIN, files={"file": ("tool.exe", b"x")})
    assert res.status_code == 400


def test_an_unreadable_upload_is_a_clear_422_and_leaves_no_file(monkeypatch, tmp_path):
    def refuse(path):
        raise ValueError("No readable text found in blank.md")

    monkeypatch.setattr("app.api.admin.ingest_file", refuse)
    res = client.post("/api/ingest", headers=ADMIN, files={"file": ("blank.md", b" ")})
    assert res.status_code == 422
    assert "No readable text" in res.json()["detail"]
    assert not (tmp_path / "uploads" / "blank.md").exists()


def test_a_failed_re_upload_keeps_the_copy_that_was_there(monkeypatch, tmp_path):
    def read(path):
        if path.read_bytes() == b"broken":
            raise ValueError("Could not read vpn.md")
        return 3

    monkeypatch.setattr("app.api.admin.ingest_file", read)
    assert client.post("/api/ingest", headers=ADMIN, files={"file": ("vpn.md", b"good")}).status_code == 200
    assert client.post("/api/ingest", headers=ADMIN, files={"file": ("vpn.md", b"broken")}).status_code == 422
    assert [path.name for path in (tmp_path / "uploads").iterdir()] == ["vpn.md"]  # no half-made copy is left behind
    assert (tmp_path / "uploads" / "vpn.md").read_bytes() == b"good"


def audit_uploads():
    with closing(sqlite3.connect(get_settings().audit_db)) as con:
        con.row_factory = sqlite3.Row
        return [dict(row) for row in con.execute("SELECT * FROM ingest_log ORDER BY id")]


def test_a_good_upload_is_logged_with_its_size_and_chunks(monkeypatch):
    monkeypatch.setattr("app.api.admin.ingest_file", lambda path: 3)
    client.post("/api/ingest", headers=ADMIN, files={"file": ("vpn.md", b"# VPN")})
    (row,) = audit_uploads()
    assert (row["file_name"], row["status"], row["size_bytes"], row["chunks"], row["error"]) == ("vpn.md", "ok", 5, 3, None)
    assert row["duration_ms"] is not None


def test_every_way_an_upload_can_fail_is_logged_with_the_reason(monkeypatch):
    def unreadable(path):
        raise ValueError("No readable text found in blank.md")

    def knowledge_base_down(path):
        raise RuntimeError("PINECONE_API_KEY is missing")

    monkeypatch.setattr("app.api.admin.ingest_file", unreadable)
    assert client.post("/api/ingest", headers=ADMIN, files={"file": ("tool.exe", b"x")}).status_code == 400
    assert client.post("/api/ingest", headers=ADMIN, files={"file": ("big.pdf", b"x" * (MAX_UPLOAD_BYTES + 1))}).status_code == 413
    assert client.post("/api/ingest", headers=ADMIN, files={"file": ("blank.md", b" ")}).status_code == 422
    monkeypatch.setattr("app.api.admin.ingest_file", knowledge_base_down)
    quiet = TestClient(app, raise_server_exceptions=False)
    assert quiet.post("/api/ingest", headers=ADMIN, files={"file": ("vpn.md", b"# VPN")}).status_code == 500  # the page gets a plain 500...
    rows = audit_uploads()
    assert [(row["file_name"], row["status"]) for row in rows] == [("tool.exe", "rejected"), ("big.pdf", "rejected"), ("blank.md", "failed"), ("vpn.md", "failed")]
    assert rows[0]["error"] == "Unsupported file type" and "10 MB" in rows[1]["error"] and rows[1]["size_bytes"] is None
    assert "No readable text" in rows[2]["error"] and rows[3]["error"] == "RuntimeError: PINECONE_API_KEY is missing"  # ...and staff get the reason


def test_a_refused_key_logs_nothing_and_a_problem_with_the_audit_file_changes_nothing_for_the_uploader(monkeypatch):
    monkeypatch.setattr("app.api.admin.ingest_file", lambda path: 3)
    assert client.post("/api/ingest", files={"file": ("vpn.md", b"# VPN")}).status_code == 401
    assert not get_settings().audit_db.exists()  # refused before anything was read

    def locked(*args, **kwargs):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr("app.audit.write_ingest", locked)
    res = client.post("/api/ingest", headers=ADMIN, files={"file": ("vpn.md", b"# VPN")})
    assert res.status_code == 200 and res.json() == {"file": "vpn.md", "chunks": 3}


def test_the_open_chat_route_is_gone_so_every_question_needs_a_sign_in():
    """/api/chat took questions from anyone and spent AI tokens on them. Chats now go through /api/conversations, which needs a sign-in."""
    assert client.post("/api/chat", json={"question": "anything"}).status_code in (404, 405)
    assert client.get("/api/chat").status_code == 404
