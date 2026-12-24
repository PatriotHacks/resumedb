"""Phase 8E: what is installed is written down exactly, with hashes, and CI installs nothing else."""
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
LOCKS = {name: (ROOT / "locks" / f"{name}.txt").read_text() for name in ("requirements", "requirements-dev", "requirements-audit")}
CI = (ROOT / ".github/workflows/ci.yml").read_text()


def pins(text):
    return {m[0].lower().replace("_", "-"): m[1] for m in re.findall(r"^([\w.-]+)==([^\s;\\]+)", text, re.M)}


@pytest.mark.parametrize("name", LOCKS)
def test_every_locked_package_has_an_exact_version_and_hashes(name):
    entries = re.split(r"^(?=[A-Za-z])", re.sub(r"^#.*\n", "", LOCKS[name], flags=re.M), flags=re.M)[1:]
    assert entries and all(re.match(r"[\w.-]+==\S+", e) and "--hash=sha256:" in e for e in entries)


def test_locks_hold_the_tested_versions_and_every_requirement():
    tested = pins((ROOT / "constraints.txt").read_text())
    assert pins(LOCKS["requirements-dev"]) == tested                                 # else: scripts/lock.sh
    assert pins(LOCKS["requirements"]).items() <= tested.items()
    for name in LOCKS:
        wanted = re.findall(r"^([a-z][\w.-]*)", (ROOT / f"{name}.txt").read_text(), re.M)
        assert wanted and set(wanted) <= set(pins(LOCKS[name]))


def test_ci_installs_only_locked_files_on_a_fixed_system():
    installs = re.findall(r"\bpip install[^&\n]*", CI)
    assert installs and all(re.search(r"--require-hashes -r locks/[\w-]+\.txt", i) for i in installs)
    assert set(re.findall(r"runs-on: (\S+)", CI)) == {"ubuntu-24.04"}
    assert all(re.fullmatch(r"[\w./-]+@[0-9a-f]{40}", use) for use in re.findall(r"uses: (\S+)", CI))
