"""The staff portal helpers (ui/staff/portal.js) run in a browser, so these checks run the same file under Node.js, with a small stand-in for the
page's elements. They are skipped when Node.js is not installed. The server side of the portal is tested in test_control.py."""
import shutil
import subprocess
from pathlib import Path

import pytest

TESTS = Path(__file__).parent


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is not installed")
def test_the_portal_calls_staff_routes_with_the_key_and_locks_on_a_refused_key_and_draws_numbers_bars_and_rows_correctly():
    """A staff route is called with the admin key and only a refused key (401) locks the page. Times and counts are formatted, a day from
    the server is read as the viewer's own date, bars stay inside their track, the chart scales to its busiest day, and a table row shows a
    dash for whatever was not recorded."""
    run = subprocess.run(["node", str(TESTS / "ui_portal_check.js")], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert run.returncode == 0, run.stdout + run.stderr
