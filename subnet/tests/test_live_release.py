"""scripts/live.sh: the only way to change the code of the live testnet validator and miners.
Runs the real script in a throwaway git repo with a stub `docker` that records its calls."""

import io
import json
import os
import shutil
import subprocess
import tarfile
import time
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "live.sh"
COMPOSE = "services: {a: {image: x}}\n#    image: quantsnare-subnet:live\n"
GIT_ENV = {f"GIT_{who}_{what}": v for who in ("AUTHOR", "COMMITTER")
           for what, v in (("NAME", "t"), ("EMAIL", "t@example.invalid"))}
STUB = """#!/usr/bin/env bash
echo "$*" >> "$STUB_DIR/calls"
case "$1 ${2:-}" in
  build*) cat > "$STUB_DIR/context.tar" ;;
  compose*) case "$*" in *" -f - "*) cat > "$STUB_DIR/compose.yml" ;; esac ;;
  "image inspect") grep -q -- "-t $3 " "$STUB_DIR/calls" ;;
esac
"""


class Live:
    def __init__(self, root: Path, stub: Path):
        self.root, self.stub = root, stub

    def git(self, *args):
        return subprocess.run(["git", *args], cwd=self.root, env={**os.environ, **GIT_ENV},
                              check=True, capture_output=True, text=True).stdout.strip()

    def run(self, *args):
        env = {**os.environ, "PATH": f"{self.stub}:{os.environ['PATH']}", "STUB_DIR": str(self.stub)}
        return subprocess.run(["bash", str(self.root / "subnet/scripts/live.sh"), *args],
                              env=env, capture_output=True, text=True, check=False)

    def release(self, *args):
        res = self.run("release", *args)
        assert res.returncode == 0, res.stderr
        return res.stdout.split("built release ")[1].split(";")[0]

    def calls(self):
        f = self.stub / "calls"
        return f.read_text().splitlines() if f.exists() else []

    def context(self):
        with tarfile.open(fileobj=io.BytesIO((self.stub / "context.tar").read_bytes())) as tar:
            return {m.name: tar.extractfile(m).read().decode() for m in tar if m.isfile()}

    def started(self, seconds_ago):
        (self.root / ".wallets/testnet/qs-owner-state.json").write_text(
            json.dumps({"ema": {}, "last_round_started_at": time.time() - seconds_ago}))

    @property
    def pack(self):
        return self.root / "subnet/quantsnare/_withheld/__init__.py"

    @property
    def mounted(self):
        return self.root / ".wallets/live/withheld"


@pytest.fixture
def live(tmp_path):
    if not (shutil.which("git") and shutil.which("bash")):
        pytest.skip("needs git and bash")
    root, stub = tmp_path / "app", tmp_path / "bin"
    for d in (root / "subnet/scripts", root / "subnet/quantsnare/_withheld/__pycache__",
              root / ".wallets/testnet", stub):
        d.mkdir(parents=True)
    shutil.copy(SCRIPT, root / "subnet/scripts/live.sh")
    (stub / "docker").write_text(STUB)
    (stub / "docker").chmod(0o755)
    (root / ".gitignore").write_text(".wallets/\nsubnet/quantsnare/_withheld/\n")
    (root / "docker-compose.yml").write_text(COMPOSE)
    (root / "subnet/quantsnare/code.py").write_text("v1\n")
    lv = Live(root, stub)
    lv.pack.write_text("pack v1\n")
    (lv.pack.parent / "__pycache__/x.pyc").write_text("junk")
    lv.started(3600)
    lv.git("init", "-q")
    lv.git("add", "-A")
    lv.git("commit", "-qm", "one")
    return lv


def test_a_release_is_built_from_the_commit_not_the_working_tree(live):
    (live.root / "subnet/quantsnare/code.py").write_text("half-finished\n")
    (live.root / "subnet/quantsnare/new.py").write_text("untracked\n")
    res = live.run("release")
    assert res.returncode == 0, res.stderr
    assert "WARNING: uncommitted changes, NOT in this release" in res.stderr
    assert "code.py" in res.stderr and "new.py" in res.stderr
    files = live.context()
    assert files["quantsnare/code.py"] == "v1\n" and "quantsnare/new.py" not in files
    head = live.git("rev-parse", "HEAD")
    build = next(c for c in live.calls() if c.startswith("build"))
    assert f"GIT_COMMIT={head}" in build and f"org.opencontainers.image.revision={head}" in build


def test_the_withheld_pack_never_enters_the_build_context(live):
    name = live.release()
    assert not [f for f in live.context() if "_withheld" in f]
    kept = live.root / f".wallets/live/releases/{name}/withheld"
    assert [p.name for p in kept.rglob("*")] == ["__init__.py"]  # no __pycache__
    assert live.git("status", "--porcelain") == ""


def test_a_release_changes_nothing_live(live):
    name = live.release()
    assert not [c for c in live.calls() if c.startswith(("tag", "compose"))]
    assert f"-t quantsnare-subnet:live-{name} " in " ".join(live.calls())
    assert not live.mounted.exists()


def test_a_release_without_the_pack_is_refused(live):
    live.pack.unlink()
    res = live.run("release")
    assert res.returncode != 0 and "no withheld pack" in res.stderr and not live.calls()


def test_deploy_and_roll_back_move_the_image_and_the_pack_together(live):
    first = live.release()
    (live.root / "subnet/quantsnare/code.py").write_text("v2\n")
    live.git("commit", "-qam", "two")
    live.pack.write_text("pack v2\n")
    (live.pack.parent / "extra.py").write_text("x\n")
    second = live.release()
    for name, files in ((second, {"__init__.py": "pack v2\n", "extra.py": "x\n"}),
                        (first, {"__init__.py": "pack v1\n"})):
        res = live.run("deploy", name)
        assert res.returncode == 0, res.stderr
        assert {p.name: p.read_text() for p in live.mounted.iterdir()} == files
        tag, up = [c for c in live.calls() if c.startswith("tag") or " up " in c][-2:]
        assert tag == f"tag quantsnare-subnet:live-{name} quantsnare-subnet:live"
        assert up == ("compose -p app --project-directory . -f - --profile testnet up -d "
                      "--no-build validator-testnet miners-testnet")
    log = (live.root / ".wallets/live/deployments.log").read_text().split()
    assert log[1::2] == [second, first]


def test_a_pack_edit_alone_makes_a_new_release(live):
    first = live.release()
    live.pack.write_text("pack v2\n")
    assert live.release() != first
    assert (live.root / f".wallets/live/releases/{first}/withheld/__init__.py").read_text() == (
        "pack v1\n")


def _refused(live, why, *args):
    res = live.run("deploy", *args)
    assert res.returncode != 0 and why in res.stderr
    assert not [c for c in live.calls() if c.startswith(("tag", "compose"))]
    assert not live.mounted.exists()


def test_deploy_refuses_to_start_a_validator_without_its_state_file(live):
    name = live.release()
    (live.root / ".wallets/testnet/qs-owner-state.json").unlink()
    _refused(live, "state file", name, "--force")


def test_deploy_refuses_during_a_round_unless_forced(live):
    name = live.release()
    live.started(60)
    _refused(live, "a round started", name)
    assert live.run("deploy", name, "--force").returncode == 0


def test_deploy_refuses_an_unknown_release(live):
    _refused(live, "no image", "0123456789ab-00000000")


def test_a_named_commit_is_released_whole_while_others_edit_the_folder(live):
    """Code and docker-compose.yml both come from the commit, not from HEAD or the folder."""
    wanted = live.git("rev-parse", "HEAD")
    (live.root / "subnet/quantsnare/code.py").write_text("v2\n")
    (live.root / "docker-compose.yml").write_text(COMPOSE + "# committed later\n")
    live.git("commit", "-qam", "two")
    (live.root / "subnet/quantsnare/code.py").write_text("half-finished\n")
    (live.root / "docker-compose.yml").write_text("half-finished\n")
    name = live.release(wanted[:10])
    assert name.startswith(wanted[:12]) and live.context()["quantsnare/code.py"] == "v1\n"
    res = live.run("deploy", name)
    assert res.returncode == 0, res.stderr
    assert (live.stub / "compose.yml").read_text().strip() == COMPOSE.strip()


def test_a_commit_from_before_releases_is_refused(live):
    (live.root / "docker-compose.yml").write_text("services: {}\n")
    live.git("commit", "-qam", "no live image")
    res = live.run("release")
    assert res.returncode != 0 and "before releases" in res.stderr and not live.calls()
