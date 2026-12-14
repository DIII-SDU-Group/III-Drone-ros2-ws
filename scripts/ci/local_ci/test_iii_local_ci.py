"""Offline tests of the local CI's branch detection, queueing and retention."""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import time
from pathlib import Path

import pytest

MODULE_PATH = Path(__file__).resolve().parent / "iii_local_ci.py"


@pytest.fixture()
def ci(tmp_path, monkeypatch):
    monkeypatch.setenv("III_LOCAL_CI_HOME", str(tmp_path / "ci"))
    spec = importlib.util.spec_from_file_location("iii_local_ci_under_test", MODULE_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def config(ci, **overrides):
    data = json.loads(json.dumps(ci.DEFAULTS))
    data.update(overrides)
    return data


def test_branch_selection_and_mode(ci):
    cfg = config(ci)
    assert ci.wanted("ws-foo", cfg) and ci.wanted("feature/x", cfg)
    assert not ci.wanted("main", cfg) and not ci.wanted("dependabot/npm/x", cfg)
    # N50's accept merge queue pushes <branch>-q after its own full acceptance.
    assert not ci.wanted("int-fix5a-q", cfg)
    assert ci.mode_for("deployment-infrastructure-redesign", cfg) == "full"
    assert ci.mode_for("int-fix4", cfg) == "full"
    assert ci.mode_for("ws-foo", cfg) == "fast"
    assert ci.mode_for("test-speed", cfg) == "fast"
    narrow = config(ci, include=["int-*", "ws-*"])
    assert ci.wanted("int-1", narrow) and not ci.wanted("feature/x", narrow)


def test_first_poll_seeds_without_running(ci):
    state = ci.empty_state()
    t = time.time()
    events = ci.detect(state, {"int-a": ("a" * 40, t), "ws-b": ("b" * 40, t)}, config(ci))
    assert events == [] and state["queue"] == {} and state["seeded"]
    ci.detect(state, {"int-a": ("c" * 40, t), "ws-b": ("b" * 40, t)}, config(ci))
    assert state["queue"]["int-a"]["sha"] == "c" * 40
    assert state["queue"]["int-a"]["mode"] == "full"
    assert "ws-b" not in state["queue"]


def test_newer_head_supersedes_queued_and_deleted_branch_drops(ci):
    state = ci.empty_state()
    state["seeded"] = True
    t = time.time()
    ci.detect(state, {"ws-x": ("1" * 40, t)}, config(ci))
    events = ci.detect(state, {"ws-x": ("2" * 40, t)}, config(ci))
    assert state["queue"]["ws-x"]["sha"] == "2" * 40
    assert any("superseded" in e for e in events)
    events = ci.detect(state, {}, config(ci))
    assert "ws-x" not in state["queue"] and any("deleted" in e for e in events)


def test_old_commits_and_excluded_branches_are_not_run(ci):
    state = ci.empty_state()
    state["seeded"] = True
    old = time.time() - 40 * 86400
    events = ci.detect(state, {"ws-old": ("1" * 40, old), "main": ("2" * 40, time.time())}, config(ci))
    assert state["queue"] == {}
    assert any("older than" in e for e in events)


def test_one_run_per_branch_and_full_first(ci):
    state = ci.empty_state()
    cfg = config(ci, slots=2)
    ci.enqueue(state, "ws-a", "a" * 40, "fast", "push")
    time.sleep(0.01)
    ci.enqueue(state, "int-b", "b" * 40, "full", "push")
    assert ci.next_run(state)[0] == "int-b"
    state["running"]["int-b"] = {"slot": 1, "sha": "b" * 40, "mode": "full"}
    del state["queue"]["int-b"]
    ci.enqueue(state, "int-b", "c" * 40, "full", "push")
    # int-b is running, so its newer head waits; ws-a goes next.
    assert ci.next_run(state)[0] == "ws-a"
    assert ci.free_slot(state, cfg) == 2
    state["running"]["ws-a"] = {"slot": 2, "sha": "a" * 40, "mode": "fast"}
    assert ci.free_slot(state, cfg) is None
    # The running head is not queued again by a re-detection.
    assert ci.enqueue(state, "ws-a", "a" * 40, "fast", "push") == "already running"


def test_prune_results_keeps_newest_per_branch_and_total_cap(ci):
    cfg = config(ci)
    cfg["retention"] = {"runs_per_branch": 2, "max_age_days": 30, "max_total_mb": 1}
    for index in range(4):
        run = ci.RESULTS / "ws-a" / f"{index:040d}"
        run.mkdir(parents=True)
        (run / "RESULT").write_text("PASS\n")
        os.utime(run, (time.time() - 100 + index, time.time() - 100 + index))
    big = ci.RESULTS / "ws-b" / ("f" * 40)
    big.mkdir(parents=True)
    (big / "log").write_bytes(b"x" * 2_000_000)
    os.utime(big, (time.time() - 1000, time.time() - 1000))
    ci.prune_results(cfg)
    kept = sorted(p.name for p in (ci.RESULTS / "ws-a").iterdir())
    assert kept == [f"{2:040d}", f"{3:040d}"]
    assert not (ci.RESULTS / "ws-b").exists()


def test_remove_tree_refuses_paths_outside_root(ci, tmp_path):
    outside = tmp_path / "keep"
    outside.mkdir()
    ci.remove_tree(outside, ci.RESULTS)
    assert outside.exists()


def test_branch_dir_is_reversible(ci):
    import urllib.parse

    assert ci.branch_dir("feature/a b") == "feature%2Fa%20b"
    assert urllib.parse.unquote(ci.branch_dir("feature/a b")) == "feature/a b"


def test_sim_capacity_reads_sim_slot_status(ci, tmp_path):
    tool = tmp_path / "sim-slot"
    tool.write_text("#!/bin/sh\nprintf 'slot 1: held by x\\nslot 2: held by y\\nslot 3: free\\nqueue: 0 waiting\\n'\n")
    tool.chmod(0o755)
    assert ci.sim_at_capacity(config(ci, sim_slot=str(tool))) is False
    tool.write_text("#!/bin/sh\nprintf 'slot 1: held\\nslot 2: held\\nslot 3: held\\n'\n")
    assert ci.sim_at_capacity(config(ci, sim_slot=str(tool))) is True
    assert ci.sim_at_capacity(config(ci, sim_slot=str(tmp_path / "absent"))) is False


def _git(*args, cwd):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True,
                   env=dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t",
                            GIT_COMMITTER_EMAIL="t@t"))


def test_fetch_heads_mirrors_origin_branches(ci, tmp_path):
    origin = tmp_path / "origin"
    origin.mkdir()
    _git("init", "-q", "-b", "main", cwd=origin)
    _git("commit", "-q", "--allow-empty", "-m", "a", cwd=origin)
    _git("branch", "ws-one", cwd=origin)
    heads = ci.fetch_heads(config(ci, remote_url=str(origin)))
    assert set(heads) == {"main", "ws-one"}
    _git("branch", "-D", "ws-one", cwd=origin)
    _git("branch", "int-two", cwd=origin)
    heads = ci.fetch_heads(config(ci, remote_url=str(origin)))
    assert set(heads) == {"main", "int-two"}


@pytest.fixture()
def fake_systemd(tmp_path, monkeypatch):
    """systemd-run, systemctl and docker fakes: record calls; units are active
    while their name is listed in active.txt."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    calls = tmp_path / "calls.log"
    active = tmp_path / "active.txt"
    active.write_text("")
    (bin_dir / "systemd-run").write_text(
        "#!/bin/sh\n"
        f"echo \"systemd-run $*\" >> {calls}\n"
        "for a in \"$@\"; do case \"$a\" in --unit=*) echo \"${a#--unit=}\" >> " + str(active) + ";; esac; done\n")
    (bin_dir / "systemctl").write_text(
        "#!/bin/sh\n"
        f"echo \"systemctl $*\" >> {calls}\n"
        "for a in \"$@\"; do u=\"$a\"; done\n"
        f"grep -qx \"${{u%.service}}\" {active}\n")
    (bin_dir / "docker").write_text(f"#!/bin/sh\necho \"docker $*\" >> {calls}\n")
    for tool in bin_dir.iterdir():
        tool.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ['PATH']}")
    return calls, active


def test_poll_starts_queued_checks_as_unique_units_and_reaps_dead_ones(ci, fake_systemd, tmp_path):
    calls, active = fake_systemd
    cfg = config(ci, sim_slot=str(tmp_path / "no-sim-slot"))
    with ci.state_lock() as state:
        state["seeded"] = True
        ci.enqueue(state, "int-a", "a" * 40, "full", "push")
        ci.enqueue(state, "ws-b", "b" * 40, "fast", "push")
        ci.enqueue(state, "ws-c", "c" * 40, "fast", "push")
    ci.poll(cfg, fetch=False)
    state = ci.load_state()
    assert set(state["running"]) == {"int-a", "ws-b"}  # two slots, FULL first
    assert set(state["queue"]) == {"ws-c"}
    units = [r["unit"] for r in state["running"].values()]
    assert len(set(units)) == 2 and all(u.startswith("iii-local-ci-slot") for u in units)
    assert "worker --slot" in calls.read_text()
    status = (ci.CI_HOME / "status.txt").read_text()
    assert "RUNNING int-a" in status and "QUEUED ws-c" in status

    # ws-b's unit ends without a report (a crash): the next poll fails it and
    # starts ws-c on the freed slot.
    active.write_text(state["running"]["int-a"]["unit"] + "\n")
    with ci.state_lock() as locked:
        locked["running"]["ws-b"]["started_at"] -= 60
    ci.poll(cfg, fetch=False)
    state = ci.load_state()
    assert state["last"]["ws-b"]["result"] == "FAIL"
    assert state["last"]["ws-b"]["failed"] == ["worker ended without a report"]
    assert set(state["running"]) == {"int-a", "ws-c"}
    latest = ci.RESULTS / "ws-b" / "LATEST"
    assert latest.read_text().startswith("ws-b bbbbbbbbb FAST FAIL")


def test_run_queues_a_pinned_commit_and_starts_it(ci, fake_systemd, tmp_path, capsys, monkeypatch):
    (ci.CI_HOME).mkdir(parents=True, exist_ok=True)
    (ci.CI_HOME / "config.json").write_text(json.dumps({"sim_slot": str(tmp_path / "none")}))
    assert ci.main(["run", "ws-a", "--mode", "fast", "--sha", "d" * 40]) == 0
    state = ci.load_state()
    assert state["running"]["ws-a"]["sha"] == "d" * 40
    assert state["running"]["ws-a"]["mode"] == "fast"
    assert "requested fast check of ws-a" in capsys.readouterr().out


def test_unknown_branch_is_not_queued(ci, fake_systemd, tmp_path):
    cfg = config(ci, sim_slot=str(tmp_path / "none"))
    ci.poll(cfg, fetch=False, requests=[{"branch": "nope", "sha": None, "mode": None}])
    assert ci.load_state()["queue"] == {} and ci.load_state()["running"] == {}


def test_checkout_commands_that_reach_remotes_are_retried(ci, tmp_path):
    counter = tmp_path / "count"
    flaky = tmp_path / "flaky.sh"
    flaky.write_text(f'#!/bin/sh\nn=$(cat {counter} 2>/dev/null || echo 0); echo $((n + 1)) > {counter}\n[ "$n" -ge 2 ]\n')
    flaky.chmod(0o755)
    worker = ci.Worker.__new__(ci.Worker)
    worker.checkout = tmp_path
    with open(tmp_path / "log", "w") as handle:
        assert worker.sh_retry(handle, [str(flaky)], network=True, backoff_s=0) == 0
    assert counter.read_text().strip() == "3"  # failed twice (a network hiccup), then succeeded
    counter.unlink()
    with open(tmp_path / "log", "w") as handle:
        assert worker.sh_retry(handle, [str(flaky)], network=False, backoff_s=0) != 0
    assert counter.read_text().strip() == "1"  # a local command is not retried
