from __future__ import annotations

import os
import json
from pathlib import Path
import subprocess
import time

import pytest


ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts/workspace/iii_ground_control.sh"


def _live_ground_runs() -> list[Path]:
    return sorted((ROOT / "flight-data").glob("*/logs/ground/*/*"))


@pytest.fixture(autouse=True)
def _private_ground_logs(tmp_path, monkeypatch):
    """Every launcher run logs under the test's own folder: a real start or
    stop without III_GC_LOG_DIR made a run folder in the checkout's
    flight-data and moved its `latest`. The tests of the default path drop the
    variable and use --dry-run, which creates nothing."""
    monkeypatch.setenv("III_GC_LOG_DIR", str(tmp_path / "logs"))
    live = _live_ground_runs()
    yield
    assert _live_ground_runs() == live, "a test wrote into the checkout's ground-control logs"


def _run(
    tmp_path: Path,
    *,
    curl_body: str,
    compose_ids: str = "gc-1\n",
    configured_services: str = "proxy\nfrontend\n",
    running_services: str = "proxy\nfrontend\n",
    compose_config_rc: int = 0,
    compose_up_rc: int = 0,
    foreign_project: bool = False,
    script_path: Path = SCRIPT,
    sleep_body: str = "#!/bin/bash\nexit 0\n",
) -> subprocess.CompletedProcess[str]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    docker_log = tmp_path / "docker.jsonl"
    (bin_dir / "docker").write_text(
        "#!/bin/bash\n"
        'printf \'%s\\n\' "$*" >> "$FAKE_DOCKER_LOG"\n'
        # The environment Compose interpolates the files with.
        'printf \'%s\\n\' "${III_GC_ENV_FILE:-}" >> "$FAKE_DOCKER_LOG.env"\n'
        'printf \'%s\\n\' "${III_GC_IMAGE_TAG:-}" >> "$FAKE_DOCKER_LOG.tag"\n'
        'case "$*" in\n'
        "  *'ps -a --filter label=com.docker.compose.project='* ) printf '%s' \"$FAKE_COMPOSE_IDS\" ;;\n"
        '  *\'inspect --format \'* ) [[ "${FAKE_FOREIGN_PROJECT:-0}" == 1 ]] && echo /another/checkout/docker-compose.prod.yml || echo "$FAKE_COMPOSE_FILE" ;;\n'
        "  *' config --services'*) printf '%s' \"$FAKE_CONFIGURED_SERVICES\" ;;\n"
        "  *' config --quiet'*) exit \"$FAKE_COMPOSE_CONFIG_RC\" ;;\n"
        "  *' ps --services --status running'*) printf '%s' \"$FAKE_RUNNING_SERVICES\" ;;\n"
        "  *' ps --all --quiet'*) printf '%s' \"$FAKE_COMPOSE_IDS\" ;;\n"
        "  *' ps --quiet'*) printf '%s' \"$FAKE_COMPOSE_IDS\" ;;\n"
        "  *' up '* ) exit \"$FAKE_COMPOSE_UP_RC\" ;;\n"
        "esac\n"
        "exit 0\n",
        encoding="utf-8",
    )
    (bin_dir / "curl").write_text(curl_body, encoding="utf-8")
    (bin_dir / "sleep").write_text(sleep_body, encoding="utf-8")
    for executable in ("docker", "curl", "sleep"):
        (bin_dir / executable).chmod(0o755)
    env = {
        **os.environ,
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "HOME": str(tmp_path),
        "FAKE_DOCKER_LOG": str(docker_log),
        "FAKE_COMPOSE_IDS": compose_ids,
        "FAKE_CONFIGURED_SERVICES": configured_services,
        "FAKE_RUNNING_SERVICES": running_services,
        "FAKE_COMPOSE_CONFIG_RC": str(compose_config_rc),
        "FAKE_COMPOSE_UP_RC": str(compose_up_rc),
        "FAKE_FOREIGN_PROJECT": "1" if foreign_project else "0",
        "FAKE_COMPOSE_FILE": str(ROOT / "src/III-Drone-GC/docker-compose.prod.yml"),
        "III_GC_LOG_DIR": str(tmp_path / "logs"),
    }
    result = subprocess.run(
        [str(script_path), "start"],
        cwd=ROOT,
        env=env,
        text=True,
        capture_output=True,
        check=False,
        timeout=10,
    )
    result.docker_commands = (
        docker_log.read_text(encoding="utf-8").splitlines()
        if docker_log.exists()
        else []
    )
    return result


def test_start_returns_without_compose_up_when_both_endpoints_are_healthy(tmp_path):
    result = _run(tmp_path, curl_body="#!/bin/bash\nexit 0\n")
    assert result.returncode == 0, result.stderr
    assert any("config --quiet" in command for command in result.docker_commands)
    assert not any(" up " in f" {command} " for command in result.docker_commands)
    assert "already ready" in result.stdout


def test_compose_gets_the_pin_file_path_for_the_proxys_mismatch_message(tmp_path):
    result = _run(tmp_path, compose_ids="", running_services="", curl_body="#!/bin/bash\nexit 0\n")
    seen = (tmp_path / "docker.jsonl.env").read_text(encoding="utf-8").splitlines()
    assert any(" up -d --build" in f" {command} " for command in result.docker_commands)
    assert seen and set(seen) == {str(tmp_path / ".config/iii-ground-control.env")}


def test_an_installed_launcher_starts_compose_with_the_installs_image_tag(tmp_path):
    install_root = tmp_path / "install"
    script_path = install_root / "workspace/scripts/workspace/iii_ground_control.sh"
    script_path.parent.mkdir(parents=True)
    script_path.write_bytes(SCRIPT.read_bytes())
    script_path.chmod(0o755)
    (install_root / "install.json").write_text(
        json.dumps({"checkout": {"checkout": str(ROOT)}, "profile": "deploy", "gui_image_tag": "deploy"}),
        encoding="utf-8",
    )
    result = _run(tmp_path, compose_ids="", running_services="", curl_body="#!/bin/bash\nexit 0\n",
                  script_path=script_path)
    tags = (tmp_path / "docker.jsonl.tag").read_text(encoding="utf-8").splitlines()
    assert any(" up -d --build" in f" {command} " for command in result.docker_commands)
    assert tags and set(tags) == {"deploy"}


def test_a_source_checkout_launcher_keeps_the_compose_default_tag(tmp_path):
    result = _run(tmp_path, compose_ids="", running_services="", curl_body="#!/bin/bash\nexit 0\n")
    tags = (tmp_path / "docker.jsonl.tag").read_text(encoding="utf-8").splitlines()
    assert any(" up -d --build" in f" {command} " for command in result.docker_commands)
    assert tags and set(tags) == {os.environ.get("III_GC_IMAGE_TAG", "")}


def test_start_does_not_accept_healthy_foreign_ports_without_owned_containers(tmp_path):
    result = _run(
        tmp_path,
        compose_ids="",
        running_services="",
        curl_body="#!/bin/bash\nexit 0\n",
    )
    assert result.returncode == 3
    assert any(" up -d --build" in f" {command} " for command in result.docker_commands)
    assert "already ready" not in result.stdout


def test_start_preserves_foreign_same_named_compose_project(tmp_path):
    result = _run(
        tmp_path,
        curl_body="#!/bin/bash\nexit 0\n",
        foreign_project=True,
    )
    assert result.returncode == 3
    assert "belongs to another Compose checkout" in result.stderr
    assert not any(" up " in f" {command} " for command in result.docker_commands)
    assert not any(" down " in f" {command} " for command in result.docker_commands)


def test_installed_launcher_recognizes_legacy_project_from_its_source_checkout(
    tmp_path,
):
    install_root = tmp_path / "install"
    script_path = install_root / "workspace/scripts/workspace/iii_ground_control.sh"
    script_path.parent.mkdir(parents=True)
    script_path.write_bytes(SCRIPT.read_bytes())
    script_path.chmod(0o755)
    (install_root / "install.json").write_text(
        json.dumps({"checkout": {"checkout": str(ROOT)}}), encoding="utf-8"
    )
    result = _run(tmp_path, curl_body="#!/bin/bash\nexit 0\n", script_path=script_path)
    assert result.returncode == 0, result.stderr
    assert "already ready" in result.stdout


def _dry_run_logs(tmp_path, script_path=SCRIPT, **variables):
    environment = dict(os.environ)
    environment["HOME"] = str(tmp_path)
    for name in (
        "III_GC_LOG_DIR",
        "III_GC_LOG_RUN_DIR",
        "III_GC_ENV_FILE",
        "III_GC_WORKSPACE_ROOT",
        "III_SYSTEM_PROFILE",
        "III_GC_EXPECTED_PROFILE",
        "III_GC_INSTALL_PROFILE",
    ):
        environment.pop(name, None)
    environment.update(variables)
    result = subprocess.run(
        [str(script_path), "start", "--dry-run"],
        cwd=ROOT,
        env=environment,
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    return next(line for line in result.stdout.splitlines() if line.startswith("Logs: "))


def test_ground_logs_go_to_the_checkouts_flight_data_by_runtime_profile(tmp_path):
    # From the source checkout, a dev workstation serving SIM.
    assert _dry_run_logs(tmp_path) == f"Logs: {ROOT}/flight-data/sim/logs/ground"
    assert _dry_run_logs(tmp_path, III_SYSTEM_PROFILE="hil") == f"Logs: {ROOT}/flight-data/hil/logs/ground"
    assert (
        _dry_run_logs(tmp_path, III_GC_INSTALL_PROFILE="opti_track")
        == f"Logs: {ROOT}/flight-data/opti_track/logs/ground"
    )
    assert _dry_run_logs(tmp_path, III_GC_INSTALL_PROFILE="unknown") == f"Logs: {ROOT}/flight-data/sim/logs/ground"
    # The ground-control env file's expected profile names the target too.
    env_file = tmp_path / "gc.env"
    env_file.write_text("III_GC_EXPECTED_PROFILE=real\nIII_GC_EXPECTED_RUNTIME_ID=r\nIII_GC_EXPECTED_SYSTEM_ID=s\n")
    assert _dry_run_logs(tmp_path, III_GC_ENV_FILE=str(env_file)) == f"Logs: {ROOT}/flight-data/real/logs/ground"


def test_an_installed_launcher_logs_into_its_source_checkout_not_the_install_snapshot(tmp_path):
    install_root = tmp_path / "install"
    script_path = install_root / "workspace/scripts/workspace/iii_ground_control.sh"
    script_path.parent.mkdir(parents=True)
    script_path.write_bytes(SCRIPT.read_bytes())
    script_path.chmod(0o755)
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    (install_root / "install.json").write_text(
        json.dumps({"checkout": {"checkout": str(checkout)}}), encoding="utf-8"
    )
    assert (
        _dry_run_logs(tmp_path, script_path, III_SYSTEM_PROFILE="real")
        == f"Logs: {checkout}/flight-data/real/logs/ground"
    )


def test_each_start_gets_its_own_log_folder_and_stop_captures_into_it(tmp_path):
    import re

    result = _run(
        tmp_path,
        compose_ids="",
        running_services="",
        curl_body="#!/bin/bash\nexit 0\n",
    )
    assert result.returncode == 3  # the faked project never runs
    logs = tmp_path / "logs"
    latest = logs / "latest"
    assert latest.is_symlink()
    target = os.readlink(latest)
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}/\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}Z", target), target
    assert target.split("/")[1].startswith(target.split("/")[0])
    run = logs / target
    assert f"Ground-control logs: {run}" in result.stdout
    # The failed start's capture is in its run folder.
    captures = sorted(path.name for path in run.glob("ground-control-*.log"))
    assert len(captures) == 1 and re.fullmatch(
        r"ground-control-\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}Z\.log", captures[0]
    )

    env = {
        **os.environ,
        "PATH": f"{tmp_path / 'bin'}:{os.environ['PATH']}",
        "HOME": str(tmp_path),
        "FAKE_DOCKER_LOG": str(tmp_path / "stop.jsonl"),
        "FAKE_COMPOSE_IDS": "gc-1\n",
        "FAKE_COMPOSE_FILE": str(ROOT / "src/III-Drone-GC/docker-compose.prod.yml"),
        "III_GC_LOG_DIR": str(logs),
    }
    env.pop("III_GC_LOG_RUN_DIR", None)
    stopped = subprocess.run(
        [str(SCRIPT), "stop"], cwd=ROOT, env=env, capture_output=True, text=True, check=False
    )
    assert stopped.returncode == 0, stopped.stderr
    # Stopping writes into the running start's folder, not a new one.
    assert [path for path in logs.iterdir() if path.name != "latest"] == [run.parent]
    assert f"Ground-control logs: {run}/ground-control-" in stopped.stdout


def test_a_given_run_folder_is_used_and_made_latest(tmp_path, monkeypatch):
    # `iii-dev hil` shares its command log's run folder with ground control.
    run = tmp_path / "logs" / "2026-12-01" / "2026-12-01_14-15-02Z"
    monkeypatch.setenv("III_GC_LOG_RUN_DIR", str(run))
    result = _run(tmp_path, compose_ids="", running_services="", curl_body="#!/bin/bash\nexit 0\n")
    assert result.returncode == 3
    assert os.readlink(tmp_path / "logs" / "latest") == "2026-12-01/2026-12-01_14-15-02Z"
    assert len(list(run.glob("ground-control-*.log"))) == 1


def test_start_propagates_compose_config_failure_without_starting_or_waiting(tmp_path):
    result = _run(
        tmp_path,
        curl_body="#!/bin/bash\necho curl-called >&2\nexit 0\n",
        compose_config_rc=17,
    )
    assert result.returncode == 17
    assert "Compose configuration validation failed" in result.stderr
    assert not any(" up -d" in f" {command} " for command in result.docker_commands)


def test_start_propagates_compose_up_failure_without_endpoint_waits(tmp_path):
    result = _run(
        tmp_path,
        compose_ids="",
        running_services="",
        curl_body="#!/bin/bash\necho curl-called >&2\nexit 0\n",
        compose_up_rc=19,
    )
    assert result.returncode == 19
    assert "Compose project startup failed" in result.stderr
    assert "curl-called" not in result.stderr


def test_owned_query_is_exact_project_container_presence(tmp_path):
    result = _run(tmp_path, curl_body="#!/bin/bash\nexit 0\n")
    env = {
        **os.environ,
        "PATH": f"{tmp_path / 'bin'}:{os.environ['PATH']}",
        "HOME": str(tmp_path),
        "FAKE_DOCKER_LOG": str(tmp_path / "owned.jsonl"),
        "FAKE_COMPOSE_IDS": "gc-1\n",
        "FAKE_COMPOSE_FILE": str(ROOT / "src/III-Drone-GC/docker-compose.prod.yml"),
    }
    owned = subprocess.run(
        [str(SCRIPT), "owned"], cwd=ROOT, env=env, capture_output=True, text=True
    )
    assert result.returncode == 0
    assert owned.returncode == 0
    empty_env = {**env, "FAKE_COMPOSE_IDS": ""}
    empty = subprocess.run(
        [str(SCRIPT), "owned"], cwd=ROOT, env=empty_env, capture_output=True, text=True
    )
    assert empty.returncode == 1


def test_start_reaps_parallel_probes_and_captures_logs_once_on_combined_failure(
    tmp_path,
):
    result = _run(
        tmp_path,
        curl_body=(
            "#!/bin/bash\n"
            'case "$*" in\n'
            "  *8780*) exit 1 ;;\n"
            "  *5173*) exit 0 ;;\n"
            "  *) exit 1 ;;\n"
            "esac\n"
        ),
    )
    assert result.returncode == 3
    assert "GC proxy" in result.stderr
    assert "operator interface" not in result.stderr
    log_commands = [
        command for command in result.docker_commands if " logs " in f" {command} "
    ]
    assert len(log_commands) == 1


def test_start_reports_both_endpoint_failures_in_stable_order(tmp_path):
    result = _run(
        tmp_path,
        compose_ids="",
        curl_body="#!/bin/bash\nexit 1\n",
    )
    assert result.returncode == 3
    assert (
        "Ground-control startup failed: GC proxy operator interface did not become reachable."
        in result.stderr
    )
    log_commands = [
        command for command in result.docker_commands if " logs " in f" {command} "
    ]
    assert len(log_commands) == 1


@pytest.mark.timing
def test_start_waits_for_both_endpoint_probes_concurrently(tmp_path):
    # The first health check fails, so start leaves the already-running fast
    # path (whose two checks are sequential by design), brings the project up
    # and then waits for the proxy and the operator interface at the same
    # time. Each of those probes records when it starts and ends; concurrent
    # probes overlap. (The old version timed the fast path against a 0.7 s
    # bound that two 0.25 s probes met either way, so it never saw whether the
    # waits were concurrent; the bound also failed on a loaded host.)
    probes = tmp_path / "probes.log"
    first = tmp_path / "first-probe-done"
    result = _run(
        tmp_path,
        compose_ids="gc-1\n",
        running_services="proxy\nfrontend\n",
        curl_body=(
            "#!/bin/bash\n"
            f"if [[ ! -e {first} ]]; then touch {first}; exit 7; fi\n"
            f"echo \"start $(date +%s.%N)\" >> {probes}\n"
            "/usr/bin/sleep 0.5\n"
            f"echo \"end $(date +%s.%N)\" >> {probes}\n"
            "exit 0\n"
        ),
        sleep_body='#!/bin/bash\n/usr/bin/sleep "$@"\n',
    )
    assert result.returncode == 0, result.stderr
    assert any(" up -d --build" in f" {command} " for command in result.docker_commands)
    events = [line.split() for line in probes.read_text(encoding="utf-8").splitlines()]
    starts = sorted(float(t) for kind, t in events if kind == "start")
    ends = [float(t) for kind, t in events if kind == "end"]
    assert len(starts) == 2 and len(ends) == 2, events
    assert starts[1] < min(ends), "the endpoint waits ran one after the other"


def test_start_requires_every_configured_service_before_fast_path(tmp_path):
    result = _run(
        tmp_path,
        configured_services="proxy\nfrontend\nworker\n",
        running_services="proxy\nfrontend\n",
        curl_body="#!/bin/bash\nexit 0\n",
    )
    assert result.returncode == 3
    assert any(" up -d --build" in f" {command} " for command in result.docker_commands)
    assert "already ready" not in result.stdout


def test_exact_project_mutations_are_serialized_by_the_gc_lock(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "docker.log"
    started = tmp_path / "started"
    release = tmp_path / "release"
    stopped = tmp_path / "stopped"
    (bin_dir / "docker").write_text(
        "#!/bin/bash\n"
        'echo "$*" >> "$FAKE_DOCKER_LOG"\n'
        'case "$*" in\n'
        "  *' config --services'*) printf 'proxy\\nfrontend\\n' ;;\n"
        "  *' ps --services --status running'*) [[ -e \"$FAKE_STARTED\" ]] && printf 'proxy\\nfrontend\\n' ;;\n"
        "  *' ps --all --quiet'*) ;;\n"
        '  *\' up \'* ) touch "$FAKE_STARTED"; while [[ ! -e "$FAKE_RELEASE" ]]; do /bin/sleep 0.02; done ;;\n'
        "  *' down '*) touch \"$FAKE_STOPPED\" ;;\n"
        "esac\n"
        "exit 0\n",
        encoding="utf-8",
    )
    (bin_dir / "curl").write_text("#!/bin/bash\nexit 0\n", encoding="utf-8")
    for executable in ("docker", "curl"):
        (bin_dir / executable).chmod(0o755)
    env = {
        **os.environ,
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "HOME": str(tmp_path),
        "FAKE_DOCKER_LOG": str(log),
        "FAKE_STARTED": str(started),
        "FAKE_RELEASE": str(release),
        "FAKE_STOPPED": str(stopped),
        "III_GC_LOCK_DIR": str(tmp_path / "locks"),
    }
    starter = subprocess.Popen(
        [str(SCRIPT), "start"],
        cwd=ROOT,
        env=env,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline and not started.exists():
        time.sleep(0.02)
    assert started.exists()
    stopper = subprocess.Popen(
        [str(SCRIPT), "stop"],
        cwd=ROOT,
        env=env,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    time.sleep(0.2)
    assert stopper.poll() is None
    assert not stopped.exists()
    release.touch()
    start_result = starter.communicate(timeout=5)
    stop_result = stopper.communicate(timeout=5)
    assert starter.returncode == 0, start_result
    assert stopper.returncode == 0, stop_result
    assert stopped.exists()


def _dry_run_with_environment(tmp_path: Path, content: str) -> subprocess.CompletedProcess[str]:
    env_file = tmp_path / "ground-control.env"
    env_file.write_text(content, encoding="utf-8")
    return subprocess.run(
        [str(SCRIPT), "start", "--dry-run"],
        cwd=ROOT,
        env={**os.environ, "HOME": str(tmp_path), "III_GC_ENV_FILE": str(env_file)},
        text=True,
        capture_output=True,
        check=False,
        timeout=10,
    )


def test_aircraft_profiles_require_a_pinned_identity(tmp_path):
    for profile in ("real", "opti_track"):
        directory = tmp_path / profile
        directory.mkdir()
        unpinned = _dry_run_with_environment(directory, f"III_GC_EXPECTED_PROFILE={profile}\n")
        assert unpinned.returncode == 2, unpinned.stdout
        assert (
            f"{profile} profile requires III_GC_EXPECTED_RUNTIME_ID and III_GC_EXPECTED_SYSTEM_ID"
            in unpinned.stderr
        )
        pinned = _dry_run_with_environment(
            directory,
            "III_GC_EXPECTED_RUNTIME_ID=iii-runtime\n"
            "III_GC_EXPECTED_SYSTEM_ID=iii-drone\n"
            f"III_GC_EXPECTED_PROFILE={profile}\n",
        )
        assert pinned.returncode == 0, pinned.stderr
        assert "Would start production ground control" in pinned.stdout


def test_virtual_profiles_need_no_pinned_identity(tmp_path):
    for profile in ("hil", "sim"):
        directory = tmp_path / profile
        directory.mkdir()
        result = _dry_run_with_environment(directory, f"III_GC_EXPECTED_PROFILE={profile}\n")
        assert result.returncode == 0, result.stderr


def test_the_launcher_passes_the_stored_host_to_the_gui_and_says_when_none_is_set(tmp_path):
    environment = dict(os.environ)
    environment["HOME"] = str(tmp_path)
    host_file = tmp_path / "host.json"
    environment["III_STORED_HOST_FILE"] = str(host_file)
    for name in ("III_GC_ENV_FILE", "III_GC_LOG_DIR", "III_GC_LOG_RUN_DIR"):
        environment.pop(name, None)

    def runtime_host_line():
        result = subprocess.run(
            [str(SCRIPT), "start", "--dry-run"], cwd=ROOT, env=environment,
            text=True, capture_output=True, check=False,
        )
        assert result.returncode == 0, result.stderr
        return next(line for line in result.stdout.splitlines() if line.startswith("Runtime host: "))

    assert runtime_host_line() == (
        f"Runtime host: no host is set (nothing stored in {host_file}; 'iii host set <host>' stores one)"
    )
    host_file.write_text('{"schema": "iii.stored-host/v1", "host": "10.42.0.15"}')
    assert runtime_host_line() == f"Runtime host: 10.42.0.15 (stored host, {host_file})"
    host_file.write_text("not json")
    assert runtime_host_line().startswith("Runtime host: no usable host: the stored host file")
