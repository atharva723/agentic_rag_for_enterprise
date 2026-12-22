"""The staff gate (ui/shared/staff.js) runs in a browser, so these checks run the same file under Node.js.
They are skipped when Node.js is not installed. The server side of the admin key is tested in test_api.py."""
import shutil
import subprocess
from pathlib import Path

import pytest

TESTS = Path(__file__).parent


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is not installed")
def test_the_page_checks_an_admin_key_without_signing_anyone_out_and_asks_only_on_a_plain_click():
    """A wrong key must not be read as an ended sign-in (on the chat page that would log the person out). A plain click on a staff link asks
    for the key and opens the page only once it is accepted. A new-tab click, or a key already saved in this tab, just opens the link."""
    run = subprocess.run(["node", str(TESTS / "ui_staff_check.js")], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert run.returncode == 0, run.stdout + run.stderr
