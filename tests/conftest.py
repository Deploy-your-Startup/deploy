"""Run the checks with the collections projects install, not with those Ansible
bundles or a developer keeps in ~/.ansible."""
import os
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
COLLECTIONS = ROOT / ".collections"


def pytest_configure(config):
    # xdist workers inherit this environment from the controller process.
    if hasattr(config, "workerinput"):
        return
    os.environ["ANSIBLE_COLLECTIONS_PATH"] = str(COLLECTIONS)
    requirements = ROOT / "requirements.yml"
    installed = COLLECTIONS / "requirements.yml"
    if installed.is_file() and installed.read_bytes() == requirements.read_bytes():
        return
    shutil.rmtree(COLLECTIONS, ignore_errors=True)
    subprocess.run([
        str(Path(sys.executable).parent / "ansible-galaxy"), "collection", "install",
        "-r", str(requirements), "-p", str(COLLECTIONS),
    ], check=True)
    shutil.copyfile(requirements, installed)
