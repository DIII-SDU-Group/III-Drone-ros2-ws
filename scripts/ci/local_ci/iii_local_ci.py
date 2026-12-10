#!/usr/bin/env python3
"""iii-local-ci: pull-based local CI for III-Drone-ros2-ws on the workstation.

A systemd user timer runs `iii-local-ci poll` every two minutes. A poll runs
`git fetch` against `origin` (outbound only, the host's existing git access, no
token), detects new branch heads, queues them, and starts each queued check
as a transient systemd user unit (`iii-local-ci-slot<N>-<time>-<sha>`) running
`iii-local-ci worker`. A worker checks one head in a throw-away container: its
own Docker bridge network, ROS domain 64, its own Gazebo partition, and a
persistent per-slot checkout so builds are incremental. Nothing listens on the
network. See docs/local-ci.md.

Commands:
  iii-local-ci poll                   fetch, queue new heads, start checks (the timer)
  iii-local-ci status [--json]        running and queued checks, each branch's last result
  iii-local-ci run BRANCH [--mode fast|full] [--sha SHA] [--wait]
                                      queue a check of BRANCH now (default: its head)
  iii-local-ci worker ...             one check; started by poll

Layout under $III_LOCAL_CI_HOME (default /home/ffn/iii-infra/ci):
  config.json                  overrides of DEFAULTS below
  status.json, status.txt      status index (one line per branch in the .txt)
  results/<branch>/<sha>/      RESULT (PASS/FAIL), report.json, report.txt,
                               logs/<step>.log, suite/ (per-suite logs, JUnit)
  results/<branch>/LATEST      one-line summary of the branch's newest check
  mirror.git                   bare mirror of origin's branches
  slots/<n>/III-Drone-ros2-ws  persistent checkout of slot n
  state/                       state.json and its lock
  log/iii-local-ci.log         poll and dispatch log (rotated)
"""
from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import fcntl
import fnmatch
import json
import logging
import logging.handlers
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import urllib.parse
from pathlib import Path

CI_HOME = Path(os.environ.get("III_LOCAL_CI_HOME", "/home/ffn/iii-infra/ci"))
INFRA = CI_HOME.parent

DEFAULTS: dict = {
    "remote_url": "git@github.com:DIII-SDU-Group/III-Drone-ros2-ws.git",
    # A slot's first clone borrows objects from the main checkout and then
    # dissociates (N50's make_clone.sh), so it never depends on it later.
    "make_clone": str(INFRA / "lib" / "make_clone.sh"),
    # Branches to check: matching an `include` pattern and no `exclude`
    # pattern (fnmatch on the full branch name).
    "include": ["*"],
    "exclude": ["main", "release", "develop", "dependabot/*", "gh-pages", "*-q"],
    # Branches checked in FULL mode; every other included branch runs FAST.
    "full": ["deployment-infrastructure-redesign", "int-*"],
    # A new head whose commit is older than this is recorded, not checked.
    "max_commit_age_days": 14,
    "slots": 2,
    "cpus": 8,
    "memory": "24g",
    "shm_size": "4g",
    # Half the default CPU weight: interactive and SIM containers win contention.
    "cpu_shares": 512,
    "ros_domain_id": 64,
    "timeout_min": {"fast": 45, "full": 120},
    # First existing directory is the containers' ccache (N50's shared one).
    "ccache_dirs": [str(INFRA / "ccache"), str(CI_HOME / "ccache")],
    "npm_cache_dir": str(CI_HOME / "npm-cache"),
    # SIM semaphore (N50). The suites run no SIM; while every SIM slot is
    # taken, new checks wait up to sim_defer_max_min.
    "sim_slot": str(INFRA / "sim-slot"),
    "sim_defer_max_min": 30,
    "retention": {"runs_per_branch": 10, "max_age_days": 30, "max_total_mb": 10240},
    "images_kept": 3,
    "image_repo": "iii-local-ci-image",
    "unit_prefix": "iii-local-ci-slot",
}

RESULTS = CI_HOME / "results"
STATE_DIR = CI_HOME / "state"
STATE_FILE = STATE_DIR / "state.json"
MIRROR = CI_HOME / "mirror.git"
SLOTS_DIR = CI_HOME / "slots"
LOG_DIR = CI_HOME / "log"
GIT_ENV = {"GIT_SSH_COMMAND": "ssh -o BatchMode=yes", "GIT_TERMINAL_PROMPT": "0"}
CONTAINER_LABEL = "org.iii.purpose=iii-local-ci"

log = logging.getLogger("iii-local-ci")


# ------------------------------------------------------------------ helpers
def load_config() -> dict:
    config = json.loads(json.dumps(DEFAULTS))
    path = CI_HOME / "config.json"
    if path.exists():
        for key, value in json.loads(path.read_text()).items():
            if isinstance(value, dict) and isinstance(config.get(key), dict):
                config[key].update(value)
            else:
                config[key] = value
    return config


def now() -> float:
    return time.time()


def iso(ts: float | None) -> str:
    if not ts:
        return "-"
    return dt.datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S")


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False, prefix=".tmp-") as handle:
        json.dump(data, handle, indent=2, sort_keys=True)
        handle.write("\n")
    os.replace(handle.name, path)


def write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False, prefix=".tmp-") as handle:
        handle.write(text)
    os.replace(handle.name, path)


def branch_dir(branch: str) -> str:
    return urllib.parse.quote(branch, safe="")


def matches(name: str, patterns: list[str]) -> bool:
    return any(fnmatch.fnmatchcase(name, pattern) for pattern in patterns)


def wanted(branch: str, config: dict) -> bool:
    return matches(branch, config["include"]) and not matches(branch, config["exclude"])


def mode_for(branch: str, config: dict) -> str:
    return "full" if matches(branch, config["full"]) else "fast"


def git(*args: str, cwd: Path | None = None, timeout: float = 600) -> str:
    result = subprocess.run(
        ["git", "-c", "submodule.recurse=false", *args], cwd=cwd, env=dict(os.environ, **GIT_ENV),
        timeout=timeout, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed ({result.returncode}): {result.stderr.strip()[-400:]}")
    return result.stdout.strip()


def inside(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def remove_tree(path: Path, root: Path) -> None:
    """Delete `path` only when it lies strictly below `root`."""
    if inside(path, root) and path.resolve() != root.resolve():
        shutil.rmtree(path, ignore_errors=True)


@contextlib.contextmanager
def state_lock():
    """Every read-modify-write of the state happens under this lock."""
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    with open(STATE_DIR / "state.lock", "w") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        state = load_state()
        yield state
        write_json(STATE_FILE, state)


# -------------------------------------------------------------- state model
def empty_state() -> dict:
    return {"version": 2, "seeded": False, "heads": {}, "queue": {}, "running": {}, "last": {},
            "last_fetch": 0.0, "sim_wait_since": None, "note": ""}


def load_state() -> dict:
    if STATE_FILE.exists():
        state = json.loads(STATE_FILE.read_text())
        for key, value in empty_state().items():
            state.setdefault(key, value)
        return state
    return empty_state()


def enqueue(state: dict, branch: str, sha: str, mode: str, reason: str) -> str:
    """Queue `sha` for `branch`. A newer head replaces a queued older one."""
    running = state["running"].get(branch)
    if running and running["sha"] == sha and running["mode"] == mode and reason != "manual":
        return "already running"
    previous = state["queue"].get(branch)
    state["queue"][branch] = {"sha": sha, "mode": mode, "reason": reason, "queued_at": now()}
    if previous and previous["sha"] != sha:
        return f"superseded queued {previous['sha'][:9]}"
    return "queued"


def detect(state: dict, heads: dict[str, tuple[str, float]], config: dict) -> list[str]:
    """Compare fetched heads with the last seen ones and queue new heads.

    `heads` maps branch -> (sha, commit time). The first poll only records the
    heads (a fresh install does not check every existing branch)."""
    events = []
    max_age = config["max_commit_age_days"] * 86400
    for branch, (sha, committed) in sorted(heads.items()):
        seen = state["heads"].get(branch)
        state["heads"][branch] = sha
        if not state["seeded"] or seen == sha or not wanted(branch, config):
            continue
        if max_age and now() - committed > max_age:
            events.append(f"{branch} {sha[:9]}: commit older than {config['max_commit_age_days']} days, not checked")
            continue
        events.append(f"{branch} {sha[:9]}: {enqueue(state, branch, sha, mode_for(branch, config), 'push')}")
    for branch in list(state["heads"]):
        if branch not in heads:
            del state["heads"][branch]
            if state["queue"].pop(branch, None):
                events.append(f"{branch}: deleted on origin, queued check dropped")
    state["seeded"] = True
    return events


def next_run(state: dict) -> tuple[str, dict] | None:
    """FULL before FAST, then oldest first; one check per branch at a time."""
    ready = [(b, q) for b, q in state["queue"].items() if b not in state["running"]]
    if not ready:
        return None
    ready.sort(key=lambda item: (item[1]["mode"] != "full", item[1]["queued_at"]))
    return ready[0]


def free_slot(state: dict, config: dict) -> int | None:
    busy = {run["slot"] for run in state["running"].values()}
    for slot in range(1, int(config["slots"]) + 1):
        if slot not in busy:
            return slot
    return None


def finish(state: dict, branch: str, report: dict) -> str:
    """Move a branch's running check to `last`; returns its summary line."""
    run = state["running"].pop(branch)
    state["last"][branch] = {
        "sha": run["sha"], "mode": run["mode"], "result": report.get("result", "FAIL"),
        "failed": report.get("failed", []), "duration_s": report.get("duration_s"),
        "started_at": run["started_at"], "finished_at": now(), "results_dir": run["results_dir"],
    }
    line = summary_line(branch, state["last"][branch])
    write_text(Path(run["results_dir"]).parent / "LATEST", line + "\n")
    return line


# ----------------------------------------------------------------- status
def summary_line(branch: str, last: dict) -> str:
    failed = ",".join(last.get("failed") or []) or "-"
    return (f"{branch} {last['sha'][:9]} {last['mode'].upper()} {last['result']} "
            f"{int(last.get('duration_s') or 0)}s failed={failed} finished={iso(last.get('finished_at'))}")


def write_status(state: dict) -> None:
    status = {
        "updated_at": iso(now()),
        "last_fetch": iso(state["last_fetch"]),
        "note": state.get("note", ""),
        "running": {b: dict(r, started=iso(r["started_at"])) for b, r in state["running"].items()},
        "queue": {b: dict(q, queued=iso(q["queued_at"])) for b, q in state["queue"].items()},
        "branches": state["last"],
        "results_root": str(RESULTS),
    }
    write_json(CI_HOME / "status.json", status)
    note = state.get("note", "")
    lines = [f"# iii-local-ci {iso(now())}, last fetch {iso(state['last_fetch'])}{(' - ' + note) if note else ''}"]
    for branch, run in sorted(state["running"].items()):
        lines.append(f"RUNNING {branch} {run['sha'][:9]} {run['mode'].upper()} slot={run['slot']} "
                     f"since={iso(run['started_at'])}")
    for branch, queued in sorted(state["queue"].items()):
        lines.append(f"QUEUED {branch} {queued['sha'][:9]} {queued['mode'].upper()} since={iso(queued['queued_at'])}")
    for branch, last in sorted(state["last"].items()):
        lines.append(summary_line(branch, last))
    write_text(CI_HOME / "status.txt", "\n".join(lines) + "\n")


# --------------------------------------------------------------- retention
def prune_results(config: dict) -> None:
    keep = config["retention"]
    runs = []
    for bdir in RESULTS.iterdir() if RESULTS.exists() else []:
        if not bdir.is_dir():
            continue
        branch_runs = sorted((r for r in bdir.iterdir() if r.is_dir()), key=lambda r: r.stat().st_mtime, reverse=True)
        for index, run in enumerate(branch_runs):
            too_old = now() - run.stat().st_mtime > keep["max_age_days"] * 86400
            if index >= keep["runs_per_branch"] or too_old:
                remove_tree(run, RESULTS)
            else:
                runs.append(run)
    sizes = {run: sum(f.stat().st_size for f in run.rglob("*") if f.is_file()) for run in runs}
    total = sum(sizes.values())
    for run in sorted(runs, key=lambda r: r.stat().st_mtime):
        if total <= keep["max_total_mb"] * 1024 * 1024:
            break
        total -= sizes[run]
        remove_tree(run, RESULTS)
    for bdir in RESULTS.iterdir() if RESULTS.exists() else []:
        if bdir.is_dir() and not any(r.is_dir() for r in bdir.iterdir()):
            remove_tree(bdir, RESULTS)


def prune_images(config: dict) -> None:
    """Keep the newest `images_kept` CI images (and any in use)."""
    for repo in (config["image_repo"], f"{config['image_repo']}-base"):
        out = subprocess.run(["docker", "image", "ls", repo, "--format", "{{.Tag}}\t{{.CreatedAt}}"],
                             capture_output=True, text=True).stdout.splitlines()
        tags = sorted((line.split("\t", 1) for line in out if "\t" in line), key=lambda t: t[1], reverse=True)
        in_use = subprocess.run(["docker", "ps", "-a", "--format", "{{.Image}}"], capture_output=True, text=True).stdout
        for tag, _created in tags[int(config["images_kept"]):]:
            ref = f"{repo}:{tag}"
            if ref not in in_use:
                subprocess.run(["docker", "image", "rm", ref], capture_output=True)


# -------------------------------------------------------------------- poll
def fetch_heads(config: dict) -> dict[str, tuple[str, float]]:
    if not (MIRROR / "HEAD").exists():
        MIRROR.mkdir(parents=True, exist_ok=True)
        git("init", "--bare", "-q", str(MIRROR))
        git("remote", "add", "origin", config["remote_url"], cwd=MIRROR)
        git("config", "remote.origin.fetch", "+refs/heads/*:refs/heads/*", cwd=MIRROR)
    git("fetch", "--prune", "--no-tags", "-q", "origin", cwd=MIRROR, timeout=900)
    out = git("for-each-ref", "--format=%(refname:short) %(objectname) %(committerdate:unix)", "refs/heads", cwd=MIRROR)
    heads = {}
    for line in out.splitlines():
        name, sha, committed = line.split()
        heads[name] = (sha, float(committed))
    return heads


def sim_at_capacity(config: dict) -> bool:
    tool = Path(config["sim_slot"])
    if not tool.exists():
        return False
    try:
        out = subprocess.run([str(tool), "--status"], capture_output=True, text=True, timeout=30).stdout
    except (OSError, subprocess.TimeoutExpired):
        return False
    slots = [line for line in out.splitlines() if line.startswith("slot ")]
    return bool(slots) and all(not line.rstrip().endswith("free") for line in slots)


def container_name(config: dict, slot: int) -> str:
    return f"{config['unit_prefix']}{slot}"


def unit_active(unit: str) -> bool:
    result = subprocess.run(["systemctl", "--user", "is-active", "--quiet", f"{unit}.service"])
    return result.returncode == 0


def start_worker(config: dict, slot: int, branch: str, queued: dict, results_dir: Path) -> str:
    """Run the worker as a transient user unit, so it outlives this poll.

    The unit name is unique per check: a finishing worker's own last poll may
    start the slot's next check while its unit is still active."""
    unit = f"{container_name(config, slot)}-{time.strftime('%Y%m%dT%H%M%S')}-{queued['sha'][:7]}"
    timeout_s = config["timeout_min"][queued["mode"]] * 60 + 1800  # suite timeout + checkout/build
    argv = [
        "systemd-run", "--user", "--quiet", "--collect", f"--unit={unit}",
        f"--description=iii-local-ci check of {branch} {queued['sha'][:9]}",
        f"--property=RuntimeMaxSec={timeout_s}", "--property=TimeoutStopSec=60",
        "--property=Nice=10", "--property=IOSchedulingClass=idle",
        f"--setenv=III_LOCAL_CI_HOME={CI_HOME}", f"--setenv=PATH={os.environ.get('PATH', '/usr/bin:/bin')}",
        sys.executable, str(Path(__file__).resolve()), "worker", "--slot", str(slot), "--branch", branch,
        "--sha", queued["sha"], "--mode", queued["mode"], "--results", str(results_dir),
    ]
    result = subprocess.run(argv, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(f"systemd-run failed: {result.stderr.strip()}")
    return unit


def reap_dead(state: dict, config: dict) -> list[str]:
    """Running checks whose unit is gone without reporting (crash, reboot) are failed."""
    events = []
    for branch, run in list(state["running"].items()):
        if unit_active(run.get("unit", "")):
            continue
        if now() - run["started_at"] < 20:  # just started
            continue
        report_path = Path(run["results_dir"]) / "report.json"
        report = json.loads(report_path.read_text()) if report_path.exists() else {
            "result": "FAIL", "failed": ["worker ended without a report"], "duration_s": now() - run["started_at"]}
        events.append("reaped " + finish(state, branch, report))
        kill_container(run["slot"], config)
    return events


def dispatch(state: dict, config: dict) -> list[str]:
    events = []
    while True:
        slot = free_slot(state, config)
        choice = next_run(state)
        if slot is None or choice is None:
            state["note"] = ""
            return events
        if sim_at_capacity(config):
            state["sim_wait_since"] = state["sim_wait_since"] or now()
            if now() - state["sim_wait_since"] < config["sim_defer_max_min"] * 60:
                state["note"] = "waiting: every SIM slot is taken"
                return events
        state["sim_wait_since"] = None
        branch, queued = choice
        results_dir = RESULTS / branch_dir(branch) / queued["sha"]
        remove_tree(results_dir, RESULTS)
        (results_dir / "logs").mkdir(parents=True, exist_ok=True)
        unit = start_worker(config, slot, branch, queued, results_dir)
        del state["queue"][branch]
        state["running"][branch] = {"slot": slot, "unit": unit, "sha": queued["sha"], "mode": queued["mode"],
                                    "reason": queued["reason"], "started_at": now(),
                                    "results_dir": str(results_dir)}
        events.append(f"started {branch} {queued['sha'][:9]} {queued['mode']} on slot {slot} ({queued['reason']})")


def poll(config: dict, fetch: bool = True, requests: list[dict] | None = None) -> None:
    with state_lock() as state:
        events = []
        if fetch:
            try:
                events += detect(state, fetch_heads(config), config)
                state["last_fetch"] = now()
            except (RuntimeError, subprocess.TimeoutExpired) as error:
                log.error("fetch failed: %s", error)
        for request in requests or []:
            branch = request["branch"]
            sha = request.get("sha") or state["heads"].get(branch)
            if not sha:
                log.error("no branch %s on origin; check not queued", branch)
                continue
            mode = request.get("mode") or mode_for(branch, config)
            events.append(f"request {branch} {sha[:9]} {mode}: {enqueue(state, branch, sha, mode, 'manual')}")
        events += reap_dead(state, config)
        try:
            events += dispatch(state, config)
        except RuntimeError as error:
            log.error("%s", error)
        write_status(state)
    for event in events:
        log.info("%s", event)


# ------------------------------------------------------------------ worker
def kill_container(slot: int, config: dict) -> None:
    subprocess.run(["docker", "rm", "-f", container_name(config, slot)], capture_output=True)


class Worker:
    def __init__(self, args) -> None:
        self.config = load_config()
        self.slot = args.slot
        self.branch = args.branch
        self.sha = args.sha
        self.mode = args.mode
        self.results = Path(args.results)
        self.logs = self.results / "logs"
        self.logs.mkdir(parents=True, exist_ok=True)
        self.checkout = SLOTS_DIR / str(self.slot) / "III-Drone-ros2-ws"
        self.steps: list[dict] = []
        self.started = now()
        self.container = container_name(self.config, self.slot)
        self.image: str | None = None
        signal.signal(signal.SIGTERM, self.on_term)

    def on_term(self, *_args) -> None:
        kill_container(self.slot, self.config)
        raise SystemExit(143)

    def step(self, name: str, func) -> bool:
        start = now()
        with open(self.logs / f"{name}.log", "a") as handle:
            try:
                rc = func(handle)
            except (RuntimeError, OSError, subprocess.SubprocessError) as error:
                handle.write(f"\n[iii-local-ci] {name} error: {error}\n")
                rc = 1
        self.steps.append({"name": name, "rc": rc, "seconds": round(now() - start, 1), "log": f"logs/{name}.log"})
        return rc == 0

    def sh(self, handle, argv: list[str], cwd: Path | None = None, timeout: float = 3600) -> int:
        handle.write(f"$ {' '.join(argv)}\n")
        handle.flush()
        return subprocess.run(argv, cwd=cwd, stdout=handle, stderr=subprocess.STDOUT,
                              env=dict(os.environ, **GIT_ENV), timeout=timeout).returncode

    def sh_retry(self, handle, argv: list[str], network: bool, attempts: int = 3, backoff_s: float = 30) -> int:
        """Run a checkout command; one that talks to remotes gets `attempts` tries."""
        rc = 1
        for attempt in range(1, (attempts if network else 1) + 1):
            rc = self.sh(handle, argv, cwd=self.checkout, timeout=1800)
            if rc == 0:
                return 0
            if network and attempt < attempts:
                handle.write(f"[iii-local-ci] attempt {attempt} failed (rc {rc}); retrying in {backoff_s:.0f} s\n")
                handle.flush()
                time.sleep(backoff_s)
        return rc

    # -- steps
    def do_checkout(self, handle) -> int:
        if not (self.checkout / ".git").exists():
            self.checkout.parent.mkdir(parents=True, exist_ok=True)
            maker = Path(self.config["make_clone"])
            argv = [str(maker), str(self.checkout)] if maker.exists() else \
                ["git", "clone", self.config["remote_url"], str(self.checkout)]
            rc = self.sh(handle, argv, timeout=3600)
            if rc and not (self.checkout / ".git").exists():
                return rc
            # A clone whose recursive submodule update failed (a network
            # hiccup) is completed by the update below, with retries.
        for argv, network in (
            (["git", "-c", "submodule.recurse=false", "fetch", "--no-tags", "-q", str(MIRROR),
              "+refs/heads/*:refs/remotes/ci/*"], False),
            (["git", "-c", "submodule.recurse=false", "checkout", "-q", "--force", "--detach", self.sha], False),
            (["git", "-c", "submodule.recurse=false", "clean", "-ffdxq",
              "-e", "/build/", "-e", "/install/", "-e", "/log/", "-e", "/.cache/"], False),
            (["git", "submodule", "sync", "--recursive", "--quiet"], False),
            # Clones and fetches submodules from their remotes (GitHub and the
            # third-party hosts of PX4's nested submodules).
            (["git", "submodule", "update", "--init", "--recursive", "--force", "--jobs", "8"], True),
            (["git", "submodule", "foreach", "--recursive", "--quiet", "git clean -ffdxq"], False),
        ):
            rc = self.sh_retry(handle, argv, network)
            if rc:
                return rc
        handle.write(git("submodule", "status", "--recursive", cwd=self.checkout) + "\n")
        return 0

    def do_lock(self, handle) -> int:
        return self.sh(handle, ["./scripts/git/verify_submodule_lock.sh"], cwd=self.checkout, timeout=600)

    def do_image(self, handle) -> int:
        """The checkout's CI image (Dockerfile.dev + post-create dependencies)."""
        builder = Path(__file__).resolve().parent / "build_ci_image.sh"
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        with open(STATE_DIR / "image.lock", "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)  # two slots never build the same image at once
            handle.write(f"$ {builder} {self.checkout} {self.config['image_repo']}\n")
            handle.flush()
            result = subprocess.run([str(builder), str(self.checkout), self.config["image_repo"]],
                                    stdout=subprocess.PIPE, stderr=handle, text=True, timeout=5400)
        self.image = result.stdout.strip().splitlines()[-1] if result.stdout.strip() else None
        handle.write(f"image: {self.image}\n")
        return result.returncode if self.image else (result.returncode or 1)

    def do_suite(self, handle) -> int:
        suite_dir = self.results / "suite"
        suite_dir.mkdir(parents=True, exist_ok=True)
        network = f"{self.container}-net"
        if subprocess.run(["docker", "network", "inspect", network], capture_output=True).returncode != 0:
            subprocess.run(["docker", "network", "create", "--label", CONTAINER_LABEL, network], capture_output=True)
        ccache = next((Path(d) for d in self.config["ccache_dirs"] if Path(d).is_dir()), None)
        if ccache is None:
            ccache = Path(self.config["ccache_dirs"][-1])
            ccache.mkdir(parents=True, exist_ok=True)
        npm_cache = Path(self.config["npm_cache_dir"])
        npm_cache.mkdir(parents=True, exist_ok=True)
        script = (self.checkout / "scripts/workspace/run_iii_test_suite.sh").read_text()
        if "--report-dir" in script:
            suite_cmd = f"scripts/workspace/run_iii_test_suite.sh --{self.mode} --report-dir /ci-report"
        else:  # a branch from before the FAST/FULL suite: its suite as is
            suite_cmd = "scripts/workspace/run_iii_test_suite.sh"
        if self.mode == "full":
            suite_cmd = "rm -rf build install log && " + suite_cmd
        kill_container(self.slot, self.config)
        argv = [
            "docker", "run", "--rm", "--init", "--name", self.container, "--hostname", self.container,
            "--network", network, "--cpus", str(self.config["cpus"]), "--memory", self.config["memory"],
            "--shm-size", self.config["shm_size"], "--cpu-shares", str(self.config["cpu_shares"]),
            "--user", f"{os.getuid()}:{os.getgid()}", "--entrypoint", "/bin/bash",
            "--label", CONTAINER_LABEL, "--label", f"org.iii.branch={self.branch}",
            "-e", f"ROS_DOMAIN_ID={self.config['ros_domain_id']}", "-e", f"GZ_PARTITION={self.container}",
            "-e", "ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST", "-e", f"III_TEST_JOBS={self.config['cpus']}",
            "-e", "CCACHE_DIR=/ccache", "-e", "CCACHE_BASEDIR=/home/iii/ws", "-e", "CCACHE_NOHASHDIR=true",
            "-e", "CMAKE_C_COMPILER_LAUNCHER=ccache", "-e", "CMAKE_CXX_COMPILER_LAUNCHER=ccache",
            "-e", f"MAKEFLAGS=-j{self.config['cpus']}", "-e", "npm_config_cache=/npm-cache",
            "-e", "III_CI=1",
            "-v", f"{self.checkout}:/home/iii/ws", "-v", f"{ccache}:/ccache", "-v", f"{npm_cache}:/npm-cache",
            "-v", f"{suite_dir}:/ci-report", "-w", "/home/iii/ws",
            self.image, "-lc", suite_cmd,
        ]
        timeout = self.config["timeout_min"][self.mode] * 60
        try:
            return self.sh(handle, argv, timeout=timeout)
        except subprocess.TimeoutExpired:
            handle.write(f"\n[iii-local-ci] suite exceeded {timeout // 60} min; container killed\n")
            kill_container(self.slot, self.config)
            return 124

    def run(self) -> int:
        if self.step("checkout", self.do_checkout):
            self.step("lock", self.do_lock)
            if self.step("image", self.do_image):
                self.step("suite", self.do_suite)
        failed = [s["name"] for s in self.steps if s["rc"] != 0]
        summary_path = self.results / "suite" / "summary.json"
        suites = json.loads(summary_path.read_text())["stages"] if summary_path.exists() else []
        failed += [f"suite:{s['name']}" for s in suites if s["rc"] != 0]
        result = "PASS" if not failed else "FAIL"
        report = {
            "branch": self.branch, "sha": self.sha, "mode": self.mode, "slot": self.slot, "result": result,
            "failed": failed, "started_at": iso(self.started), "finished_at": iso(now()),
            "duration_s": round(now() - self.started, 1), "steps": self.steps, "suites": suites,
            "container": self.container, "image": self.image, "ros_domain_id": self.config["ros_domain_id"],
        }
        write_json(self.results / "report.json", report)
        lines = [f"{result} {self.branch} {self.sha} {self.mode.upper()} {report['duration_s']:.0f}s"]
        lines += [f"  step  {s['name']:<28} rc={s['rc']:<4} {s['seconds']:>8.1f}s  {s['log']}" for s in self.steps]
        lines += [f"  suite {s['name']:<28} rc={s['rc']:<4} {s['seconds']:>8.1f}s  suite/{s['log']}" for s in suites]
        write_text(self.results / "report.txt", "\n".join(lines) + "\n")
        write_text(self.results / "RESULT", result + "\n")
        # Record the result and start what is queued without waiting for the timer.
        with state_lock() as state:
            if state["running"].get(self.branch, {}).get("sha") == self.sha:
                log.info("finished %s", finish(state, self.branch, report))
            write_status(state)
        prune_results(self.config)
        prune_images(self.config)
        poll(self.config, fetch=False)
        return 0 if result == "PASS" else 1


# --------------------------------------------------------------- commands
def cmd_status(args) -> int:
    path = CI_HOME / ("status.json" if args.json else "status.txt")
    if not path.exists():
        print("iii-local-ci: no status yet (has the timer run?)", file=sys.stderr)
        return 1
    print(path.read_text(), end="")
    if not args.json:
        timer = subprocess.run(["systemctl", "--user", "is-active", "iii-local-ci.timer"],
                               capture_output=True, text=True).stdout.strip()
        print(f"# timer: {timer or 'unknown'}")
    return 0


def cmd_run(args, config: dict) -> int:
    requested = now()
    poll(config, fetch=not args.sha, requests=[{"branch": args.branch, "sha": args.sha, "mode": args.mode}])
    print(f"requested {args.mode or mode_for(args.branch, config)} check of {args.branch}"
          f"{' at ' + args.sha if args.sha else ''}; see `iii-local-ci status`")
    if not args.wait:
        return 0
    deadline = now() + args.wait_timeout_min * 60
    while now() < deadline:
        time.sleep(10)
        state = load_state()
        last = state["last"].get(args.branch)
        if args.branch not in state["running"] and args.branch not in state["queue"]:
            if last and last.get("finished_at", 0) >= requested:
                print(summary_line(args.branch, last))
                return 0 if last["result"] == "PASS" else 1
            print("the check is neither queued nor running, and no result arrived", file=sys.stderr)
            return 2
    print("timed out waiting for the check", file=sys.stderr)
    return 2


def setup_logging() -> None:
    handlers: list[logging.Handler] = [logging.StreamHandler(sys.stderr)]
    with contextlib.suppress(OSError):
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        handlers.append(logging.handlers.RotatingFileHandler(LOG_DIR / "iii-local-ci.log",
                                                             maxBytes=5_000_000, backupCount=5))
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", handlers=handlers)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="iii-local-ci", description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("poll", help="fetch, queue new heads, start checks")
    status = sub.add_parser("status", help="show running and queued checks and last results")
    status.add_argument("--json", action="store_true")
    run = sub.add_parser("run", help="queue a check of a branch now")
    run.add_argument("branch")
    run.add_argument("--mode", choices=["fast", "full"])
    run.add_argument("--sha")
    run.add_argument("--wait", action="store_true", help="block until the check finishes")
    run.add_argument("--wait-timeout-min", type=float, default=180)
    worker = sub.add_parser("worker", help=argparse.SUPPRESS)
    worker.add_argument("--slot", type=int, required=True)
    worker.add_argument("--branch", required=True)
    worker.add_argument("--sha", required=True)
    worker.add_argument("--mode", choices=["fast", "full"], required=True)
    worker.add_argument("--results", required=True)
    args = parser.parse_args(argv)
    if args.command == "status":
        return cmd_status(args)
    setup_logging()
    config = load_config()
    if args.command == "poll":
        poll(config)
        return 0
    if args.command == "worker":
        return Worker(args).run()
    return cmd_run(args, config)


if __name__ == "__main__":
    sys.exit(main())
