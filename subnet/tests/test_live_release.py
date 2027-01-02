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
COMPOSE = "services: {a: {image: 'quantsnare-subnet:live-${QS_LIVE_RELEASE:-none}'}}\n"
SERVICES = ("validator-testnet", "miners-testnet")
GIT_ENV = {f"GIT_{who}_{what}": v for who in ("AUTHOR", "COMMITTER")
           for what, v in (("NAME", "t"), ("EMAIL", "t@example.invalid"))}
# Containers are files c/<service>: "image|status|restart count|started". `up` writes them from
# QS_LIVE_RELEASE; `fail-<release>` makes that `up` change one container and then fail (or be
# interrupted, or crash-loop).
STUB = r"""#!/usr/bin/env bash
cd "$STUB_DIR"
echo "$*" >> calls
case "$*" in
  build*) cat > context.tar; while [ "$1" != --iidfile ]; do shift; done; echo sha256:new > "$OLDPWD/$2" ;;
  run*) [ ! -e bad-image ] ;;
  "image inspect "*) grep -q "^tag .* $3\$" calls ;;
  *" config -q"*) [ ! -e bad-compose ] ;;
  *" up "*)
    how=$(cat "fail-$QS_LIVE_RELEASE" 2>/dev/null)
    new="quantsnare-subnet:live-$QS_LIVE_RELEASE|running|0|now"
    echo "$new" > c/miners-testnet
    [ "$how" = error ] && exit 1
    [ "$how" = interrupt ] && { kill -TERM "$PPID"; exit 0; }
    [ "$how" = crash ] && new="${new/running|0/restarting|3}"
    echo "$new" > c/validator-testnet ;;
  "ps "*) for s in validator-testnet miners-testnet; do
      case "$*" in *"service=$s "*) [ ! -e "c/$s" ] || echo "$s" ;; esac; done ;;
  inspect*) cat "c/${!#}" ;;
esac
"""


class Live:
    def __init__(self, root: Path, stub: Path):
        self.root, self.stub = root, stub

    def env(self):
        """No inherited GIT_DIR, and git never looks for a repo above the throwaway one."""
        return {**{k: v for k, v in os.environ.items() if not k.startswith("GIT_")}, **GIT_ENV,
                "GIT_CEILING_DIRECTORIES": str(self.root.parent)}

    def check_throwaway(self):
        top = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=self.root, env=self.env(),
                             capture_output=True, text=True, check=False).stdout.strip()
        assert top and Path(top) == self.root.resolve(), f"refusing to run in {top or 'no repo'}"

    def git(self, *args):
        if args[0] != "init":
            self.check_throwaway()
        return subprocess.run(["git", *args], cwd=self.root, env=self.env(),
                              check=True, capture_output=True, text=True).stdout.strip()

    def run(self, *args):
        self.check_throwaway()
        env = {**self.env(), "PATH": f"{self.stub}:{os.environ['PATH']}", "STUB_DIR": str(self.stub),
               "QS_LIVE_SETTLE_S": "0"}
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
    def home(self):
        return self.root / ".wallets/live"

    def two_releases(self):
        first = self.release()
        (self.root / "subnet/quantsnare/code.py").write_text("v2\n")
        self.git("commit", "-qam", "two")
        return first, self.release()

    def deploy(self, *args):
        res = self.run("deploy", *args)
        assert res.returncode == 0, res.stderr
        return res.stdout

    def running(self):
        return [(self.stub / "c" / s).read_text().split("|")[0].split(":live-")[-1]
                for s in SERVICES]

    def ups(self):
        return [c for c in self.calls() if " up " in c]

    def log(self):
        return [ln.split(maxsplit=1)[1]
                for ln in (self.home / "deployments.log").read_text().splitlines()]


@pytest.fixture
def live(tmp_path):
    if not (shutil.which("git") and shutil.which("bash")):
        pytest.skip("needs git and bash")
    root, stub = tmp_path / "app", tmp_path / "bin"
    for d in (root / "subnet/scripts", root / "subnet/quantsnare/_withheld/__pycache__",
              root / ".wallets/testnet", stub / "c"):
        d.mkdir(parents=True)
    shutil.copy(SCRIPT, root / "subnet/scripts/live.sh")
    (stub / "docker").write_text(STUB)
    (stub / "docker").chmod(0o755)
    (root / ".gitignore").write_text(".wallets/\nsubnet/quantsnare/_withheld/\n/docker-compose.override.yml\n")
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
    assert not [c for c in live.calls() if c.startswith("compose")]
    assert f"tag sha256:new quantsnare-subnet:live-{name}" in live.calls()
    assert [p.name for p in live.home.iterdir()] == ["releases"]
    assert sorted(p.name for p in (live.home / "releases" / name).iterdir()) == [
        "docker-compose.yml", "withheld"]


def test_a_release_never_changes_once_made(live):
    name = live.release()
    calls = len(live.calls())
    res = live.run("release")
    assert res.returncode == 0 and f"{name} already exists" in res.stdout
    assert [c.split()[0] for c in live.calls()[calls:]] == ["image"]  # no build, no new tag


def test_an_image_that_fails_its_check_is_never_a_release(live):
    (live.stub / "bad-image").touch()
    assert live.run("release").returncode != 0
    assert not [c for c in live.calls() if c.startswith("tag")]
    assert not list((live.home / "releases").iterdir())


def test_a_release_without_the_pack_is_refused(live):
    live.pack.unlink()
    res = live.run("release")
    assert res.returncode != 0 and "no withheld pack" in res.stderr and not live.calls()


def test_a_pack_edit_alone_makes_a_new_release(live):
    first = live.release()
    live.pack.write_text("pack v2\n")
    assert live.release() != first
    assert (live.root / f".wallets/live/releases/{first}/withheld/__init__.py").read_text() == (
        "pack v1\n")


def test_a_commit_from_before_releases_is_refused(live):
    (live.root / "docker-compose.yml").write_text("services: {}\n")
    live.git("commit", "-qam", "no live image")
    res = live.run("release")
    assert res.returncode != 0 and "before releases" in res.stderr and not live.calls()


def test_deploy_runs_exactly_one_release_and_roll_back_is_another_deploy(live):
    first, second = live.two_releases()
    for name in (first, second, first):
        out = live.deploy(name)
        assert live.ups()[-1] == (
            f"compose -p app --project-directory . -f .wallets/live/releases/{name}/"
            "docker-compose.yml --profile testnet up -d --no-build validator-testnet miners-testnet")
        assert live.running() == [name, name]
        assert f"deployed release: {name}" in out and "WARNING" not in out
    assert live.log() == [w for n in (first, second, first) for w in (f"deploying {n}", f"done {n}")]


@pytest.mark.parametrize("how", ["error", "interrupt", "crash"])
def test_a_deploy_that_fails_puts_the_previous_release_back(live, how):
    first, second = live.two_releases()
    live.deploy(first)
    (live.stub / f"fail-{second}").write_text(how)
    res = live.run("deploy", second)
    assert res.returncode != 0 and f"{first} is back" in res.stderr
    assert live.running() == [first, first]
    assert (live.home / "current").read_text().strip() == first
    assert live.log()[-2:] == [f"deploying {second}", f"failed {second}, back to {first}"]
    assert live.run("up").returncode == 0 and live.running() == [first, first]  # nothing armed
    assert live.run("deploy", first).returncode == 0  # and the lock is gone


def test_a_failed_first_deploy_says_how_to_go_back(live):
    name = live.release()
    (live.stub / f"fail-{name}").write_text("error")
    res = live.run("deploy", name)
    assert res.returncode != 0 and "no previous release" in res.stderr and "RUNBOOK" in res.stderr
    assert not (live.home / "current").exists() and live.run("up").returncode != 0


def test_status_names_the_deployed_and_the_running_release_and_warns_when_they_differ(live):
    first, second = live.two_releases()
    (live.stub / "c/validator-testnet").write_text("quantsnare-subnet:dev|running|0|now\n")
    out = live.run("status").stdout
    assert "deployed release: none" in out and "quantsnare-subnet:dev (not a release)" in out
    assert "miners-testnet: no container" in out
    live.deploy(first)
    (live.stub / "c/miners-testnet").write_text(f"quantsnare-subnet:live-{second}|exited|2|now\n")
    (live.root / "docker-compose.yml").write_text("not: [valid")  # the folder's file is not read
    out = live.run("status").stdout
    assert f"deployed release: {first}" in out
    assert f"miners-testnet: {second}, exited, 2 restarts" in out
    assert "WARNING: miners-testnet does not run the deployed release" in out
    assert "WARNING: validator-testnet" not in out


def _refused(live, why, *args):
    before = len(live.ups())
    res = live.run("deploy", *args)
    assert res.returncode != 0 and why in res.stderr
    assert len(live.ups()) == before and not (live.home / "current").exists()
    assert not (live.home / "deployments.log").exists()


def test_deploy_checks_everything_before_it_changes_anything(live):
    _refused(live, "no image", "0123456789ab-00000000")
    name = live.release()
    kept = live.home / "releases" / name / "withheld/__init__.py"
    kept.write_text("")
    _refused(live, "damaged", name)
    kept.write_text("pack v1\n")
    (live.stub / "bad-compose").touch()
    _refused(live, "compose file", name)
    (live.stub / "bad-compose").unlink()
    (live.home / "lock").mkdir()
    _refused(live, "another deploy", name)
    (live.home / "lock").rmdir()
    live.started(60)
    _refused(live, "a round started", name)
    (live.root / ".wallets/testnet/qs-owner-state.json").unlink()
    _refused(live, "state file", name, "--force")
    live.started(60)
    live.deploy(name, "--force")


def test_up_and_the_other_commands_use_the_deployed_releases_compose_file(live):
    assert "nothing deployed" in live.run("up").stderr
    wanted = live.git("rev-parse", "HEAD")
    (live.root / "docker-compose.yml").write_text(COMPOSE + "# committed later\n")
    (live.root / "subnet/quantsnare/code.py").write_text("v2\n")
    live.git("commit", "-qam", "two")
    (live.root / "docker-compose.yml").write_text("half-finished\n")
    name = live.release(wanted[:10])
    assert name.startswith(wanted[:12]) and live.context()["quantsnare/code.py"] == "v1\n"
    live.deploy(name)
    file = f".wallets/live/releases/{name}/docker-compose.yml"
    assert (live.root / file).read_text() == COMPOSE
    prefix = f"compose -p app --project-directory . -f {file} --profile testnet "
    for args, want in ((["up"], "up -d --no-build validator-testnet miners-testnet"),
                       (["stop", "validator-testnet"], "stop validator-testnet"),
                       (["logs", "--tail", "5", "miners-testnet"], "logs --tail 5 miners-testnet"),
                       (["run", "--rm", "validator-testnet", "true"],
                        "run --rm validator-testnet true")):
        assert live.run(*args).returncode == 0
        assert live.calls()[-1] == prefix + want


def test_deploy_blocks_the_plain_compose_command_even_with_an_old_compose_file(live):
    """Compose merges docker-compose.override.yml into whatever docker-compose.yml is checked out."""
    yaml = pytest.importorskip("yaml")
    name = live.release()
    live.deploy(name)

    class Loader(yaml.SafeLoader):
        pass

    Loader.add_constructor("!reset", lambda *_: "reset")
    text = (live.root / "docker-compose.override.yml").read_text()
    services = yaml.load(text, Loader)["services"]
    assert set(services) == set(SERVICES)
    for svc in services.values():
        assert svc == {"image": "quantsnare-subnet:use-subnet-scripts-live.sh", "build": "reset",
                       "pull_policy": "never", "profiles": ["testnet"],
                       # else compose first reconciles a changed network, removing the containers
                       "networks": "reset", "network_mode": "none", "volumes": "reset"}
    assert live.git("status", "--porcelain") == ""
    (live.root / "docker-compose.override.yml").write_text("services: {}  # mine\n")
    res = live.run("deploy", name)
    assert res.returncode != 0 and "docker-compose.override.yml" in res.stderr
