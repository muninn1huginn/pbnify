import os
import subprocess
import sys
from pathlib import Path

import pytest
from django.conf import settings

PLAYBOOK = settings.ANSIBLE_DIR / "site_node.yml"
ANSIBLE = Path(sys.executable).parent / "ansible-playbook"


@pytest.mark.skipif(not ANSIBLE.exists(), reason="ansible-core not installed (uv sync --group ops)")
def test_site_node_playbook_syntax(tmp_path):
    """The role broke on a YAML colon once and nobody noticed: keep it parsed on every test run."""
    inventory = tmp_path / "inv.yml"
    inventory.write_text("all:\n  hosts:\n    node:\n      ansible_host: 192.0.2.1\n")
    env = {**os.environ, "ANSIBLE_COLLECTIONS_PATH": str(settings.ANSIBLE_DIR / "collections")}
    proc = subprocess.run([str(ANSIBLE), "--syntax-check", "-i", str(inventory), str(PLAYBOOK)],
                          capture_output=True, text=True, env=env, timeout=120)  # fmt: skip
    assert proc.returncode == 0, proc.stdout + proc.stderr
