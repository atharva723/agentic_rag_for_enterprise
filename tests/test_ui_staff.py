"""The staff gate (ui/shared/staff.js) runs in a browser, so these checks run the same file under Node.js.
They are skipped when Node.js is not installed. The server side of staff access is tested in test_access.py and test_api.py."""
import shutil
import subprocess
from pathlib import Path

import pytest

TESTS = Path(__file__).parent


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is not installed")
def test_the_gate_lets_in_only_staff_after_two_step_sign_in_or_with_the_emergency_key():
    """Not signed in goes to the login page, an employee stays out, staff enter a code first, only admins see Users, and a wrong
    emergency key never signs anyone out."""
    run = subprocess.run(["node", str(TESTS / "ui_staff_check.js")], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert run.returncode == 0, run.stdout + run.stderr
