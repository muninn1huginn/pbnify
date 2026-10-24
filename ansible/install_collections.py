"""Install the collections ansible/requirements.yml pins into ansible/collections (the Dockerfile and CI run it).

Galaxy first, three tries. When Galaxy still cannot hand out the tarballs (it answers 500 for hours at times), the
same versions are installed from their tagged sources on GitHub, which needs no git: a source tree with galaxy.yml
installs as it is.
"""

import io
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
REQUIREMENTS = HERE / "requirements.yml"
TARGET = HERE / "collections"
# the source repositories; a dependency the pins pull in is listed with its version (the one Galaxy resolves to)
REPOS = {
    "ansible.posix": "ansible-collections/ansible.posix",
    "community.general": "ansible-collections/community.general",
}
DEPENDENCIES = {
    "community.library_inventory_filtering_v1": ("ansible-collections/community.library_inventory_filtering", "1.1.5")
}


def galaxy() -> bool:
    cmd = ["ansible-galaxy", "collection", "install", "-r", str(REQUIREMENTS), "-p", str(TARGET)]
    for attempt in range(3):
        if attempt:
            time.sleep(attempt * 10)
        if subprocess.run(cmd).returncode == 0:
            return True
    return False


def github() -> None:
    pins = {
        c["name"]: (REPOS[c["name"]], c["version"]) for c in yaml.safe_load(REQUIREMENTS.read_text())["collections"]
    }
    with tempfile.TemporaryDirectory() as tmp:
        for name, (repo, version) in {**pins, **DEPENDENCIES}.items():
            print(f"{name} {version} from github.com/{repo}", flush=True)
            with urllib.request.urlopen(
                f"https://github.com/{repo}/archive/refs/tags/{version}.tar.gz", timeout=120
            ) as r:
                with tarfile.open(fileobj=io.BytesIO(r.read())) as tar:
                    tar.extractall(tmp, filter="data")
                    src = Path(tmp) / tar.getnames()[0].split("/")[0]
            subprocess.run(
                ["ansible-galaxy", "collection", "install", "--no-deps", "--force", "-p", str(TARGET), str(src)],
                check=True,
            )


if __name__ == "__main__":
    if not galaxy():
        print("Galaxy failed three times: installing the same versions from GitHub", file=sys.stderr, flush=True)
        github()
