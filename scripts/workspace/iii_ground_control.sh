#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORKSPACE_DIR="${III_GC_WORKSPACE_ROOT:-$(cd "$SCRIPT_DIR/../.." && pwd)}"
COMPOSE_FILE="$WORKSPACE_DIR/src/III-Drone-GC/docker-compose.prod.yml"
ENV_FILE="${III_GC_ENV_FILE:-$HOME/.config/iii-ground-control.env}"
if [[ -f "$ENV_FILE" ]]; then
  set -a
  # shellcheck source=/dev/null
  source "$ENV_FILE"
  set +a
fi
# The GUI image tag: an installed launcher runs the images its install built
# (install.json "gui_image_tag", written by scripts/install_gc.py with the
# launcher itself), whatever the environment says; a launcher in a source
# checkout keeps the Compose default ("workspace").
installed_image_tag() {
  local install_json="$WORKSPACE_DIR/../install.json"
  [[ -f "$install_json" ]] || return 0
  python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("gui_image_tag") or "")' "$install_json" 2>/dev/null || true
}
INSTALLED_IMAGE_TAG="$(installed_image_tag)"
if [[ -n "$INSTALLED_IMAGE_TAG" ]]; then
  export III_GC_IMAGE_TAG="$INSTALLED_IMAGE_TAG"
fi
# Compose passes the pin file's path to the GC proxy, which names it in
# identity-mismatch messages.
export III_GC_ENV_FILE="$ENV_FILE"
# The aircraft the GUI acts on is this computer's stored host (iii host set),
# read with the reader the CLI uses (iii_drone_contracts/stored_host.py, which
# needs only the standard library). Without one the GUI offers the local
# runtime and says that no host is set; it never falls back to a built-in name.
# `iii host set|clear|provision` restart a running GUI so that it rereads it.
STORED_HOST_READER="$WORKSPACE_DIR/src/III-Drone-Contracts/iii_drone_contracts/stored_host.py"
resolve_stored_host() {
  local assignments
  if [[ ! -r "$STORED_HOST_READER" ]]; then
    # The GUI still starts and says why it has no host.
    export III_GC_RUNTIME_HOST="" III_GC_RUNTIME_HOST_SOURCE="invalid" III_GC_RUNTIME_HOST_FILE=""
    export III_GC_RUNTIME_HOST_ERROR="the stored host reader $STORED_HOST_READER is missing; reinstall the ground computer (scripts/install_gc.py)"
    export III_GC_RUNTIME_HOST_DESCRIPTION="no usable host: $III_GC_RUNTIME_HOST_ERROR"
    return 0
  fi
  if ! assignments="$(python3 - "$STORED_HOST_READER" <<'PY'
import importlib.util, shlex, sys
spec = importlib.util.spec_from_file_location("stored_host", sys.argv[1])
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
resolution = module.resolve()
for name, value in (
    ("III_GC_RUNTIME_HOST", resolution["host"] or ""),
    ("III_GC_RUNTIME_HOST_SOURCE", resolution["source"]),
    ("III_GC_RUNTIME_HOST_FILE", resolution["file"]),
    ("III_GC_RUNTIME_HOST_ERROR", resolution["error"] or ""),
    ("III_GC_RUNTIME_HOST_DESCRIPTION", module.describe(resolution)),
):
    print(f"export {name}={shlex.quote(value)}")
PY
)"; then
    echo "Ground-control startup failed: the stored host could not be read with $STORED_HOST_READER." >&2
    exit 2
  fi
  eval "$assignments"
}
resolve_stored_host
PROJECT_NAME="${III_GC_COMPOSE_PROJECT:-iii-ground-control}"

# The checkout this launcher belongs to: the GC install's source checkout
# (install.json beside the install's workspace snapshot), else this workspace.
checkout_root() {
  local install_json="$WORKSPACE_DIR/../install.json" checkout=""
  if [[ -f "$install_json" ]]; then
    checkout="$(python3 -c 'import json,sys; data=json.load(open(sys.argv[1])); print(data.get("checkout",{}).get("checkout",""))' "$install_json" 2>/dev/null)" || checkout=""
  fi
  if [[ -n "$checkout" && -d "$checkout" ]]; then
    printf '%s\n' "$checkout"
  else
    printf '%s\n' "$WORKSPACE_DIR"
  fi
}

# The runtime profile this ground control serves: its aircraft pin (which
# iii host provision moves to the provisioned profile), else a sourced shell
# profile's; 'sim' on a dev workstation.
ground_profile() {
  local profile="${III_GC_EXPECTED_PROFILE:-${III_SYSTEM_PROFILE:-}}"
  if [[ -z "$profile" && "${III_GC_INSTALL_PROFILE:-unknown}" != "unknown" ]]; then
    profile="$III_GC_INSTALL_PROFILE"
  fi
  case "${profile:-sim}" in
    sim|hil|real|opti_track) printf '%s\n' "${profile:-sim}" ;;
    *) printf 'unknown\n' ;;
  esac
}

# The ground computer's own logs, one folder per ground-control start:
# <checkout>/flight-data/<profile>/logs/ground/<UTC date>/<UTC start>Z/, with
# a `latest` pointer to the current one.
LOG_DIR="${III_GC_LOG_DIR:-$(checkout_root)/flight-data/$(ground_profile)/logs/ground}"
COMMAND="${1:-help}"
DRY_RUN=0
GC_LOCK_DIR="${III_GC_LOCK_DIR:-${XDG_RUNTIME_DIR:-/tmp}/iii-ground-control}"
GC_LOCK_PATH="${III_GC_LOCK_PATH:-${GC_LOCK_DIR}/${PROJECT_NAME//[^A-Za-z0-9_.-]/_}.lock}"
GC_LOCK_ACQUIRED=0

if [[ "${2:-}" == "--dry-run" || "${1:-}" == "--dry-run" ]]; then
  DRY_RUN=1
  [[ "$COMMAND" == "--dry-run" ]] && COMMAND="start"
fi

compose() {
  local args=(-p "$PROJECT_NAME" -f "$COMPOSE_FILE")
  [[ -f "$ENV_FILE" ]] && args+=(--env-file "$ENV_FILE")
  docker compose "${args[@]}" "$@"
}

require_tools() {
  command -v docker >/dev/null || { echo "Ground-control startup failed: Docker is not installed." >&2; exit 2; }
  docker compose version >/dev/null 2>&1 || { echo "Ground-control startup failed: Docker Compose is unavailable." >&2; exit 2; }
  command -v curl >/dev/null || { echo "Ground-control startup failed: curl is not installed." >&2; exit 2; }
}

validate_field_identity() {
  # Aircraft profiles (real, opti_track) pin the provisioned runtime and
  # system identity, as the GC proxy does.
  case "${III_GC_EXPECTED_PROFILE:-}" in
    real|opti_track) ;;
    *) return 0 ;;
  esac
  if [[ -z "${III_GC_EXPECTED_RUNTIME_ID:-}" || -z "${III_GC_EXPECTED_SYSTEM_ID:-}" ]]; then
    echo "Ground-control startup failed: ${III_GC_EXPECTED_PROFILE} profile requires III_GC_EXPECTED_RUNTIME_ID and III_GC_EXPECTED_SYSTEM_ID." >&2
    exit 2
  fi
}

# A new run folder for this start (or the one III_GC_LOG_RUN_DIR names, as
# `iii-dev hil` passes), made the `latest` one; prints its path.
new_log_run() {
  local now run
  if [[ -n "${III_GC_LOG_RUN_DIR:-}" ]]; then
    run="$III_GC_LOG_RUN_DIR"
  else
    now="$(date -u +%Y-%m-%d_%H-%M-%S)"
    run="$LOG_DIR/${now%%_*}/${now}Z"
  fi
  mkdir -p "$run" "$LOG_DIR"
  if [[ "$run" == "$LOG_DIR/"* ]]; then
    ln -sfn "${run#"$LOG_DIR"/}" "$LOG_DIR/latest"
  else
    ln -sfn "$run" "$LOG_DIR/latest"
  fi
  printf '%s\n' "$run"
}

# The current run folder: the latest start's, else a new one.
current_log_run() {
  if [[ -n "${III_GC_LOG_RUN_DIR:-}" ]]; then
    mkdir -p "$III_GC_LOG_RUN_DIR"
    printf '%s\n' "$III_GC_LOG_RUN_DIR"
  elif [[ -d "$LOG_DIR/latest" ]]; then
    (cd -P "$LOG_DIR/latest" && pwd)
  else
    new_log_run
  fi
}

capture_logs() {
  local run stamp output
  run="$(current_log_run)"
  stamp="$(date -u +%Y-%m-%d_%H-%M-%SZ)"
  output="$run/ground-control-$stamp.log"
  compose logs --no-color >"$output" 2>&1 || true
  echo "Ground-control logs: $output"
}

wait_for_url() {
  shift
  local url="$1"
  for _attempt in $(seq 1 30); do
    curl --fail --silent --show-error --max-time 2 "$url" >/dev/null 2>&1 && return 0
    sleep 1
  done
  return 1
}

endpoint_healthy() {
  local url="$1"
  curl --fail --silent --show-error --max-time 2 "$url" >/dev/null 2>&1
}

project_has_containers() {
  [[ -n "$(compose ps --all --quiet)" ]]
}

assert_project_ownership() {
  local ids id config_file checkout_file
  if ! ids="$(docker ps -a --filter "label=com.docker.compose.project=${PROJECT_NAME}" --format '{{.ID}}')"; then
    echo "Ground-control startup failed: could not inspect Compose project ownership." >&2
    return 2
  fi
  for id in $ids; do
    if ! config_file="$(docker inspect --format '{{ index .Config.Labels "com.docker.compose.project.config_files" }}' "$id")"; then
      echo "Ground-control startup failed: could not inspect container $id." >&2
      return 2
    fi
    if [[ "$config_file" != "$COMPOSE_FILE" ]]; then
      checkout_file=""
      if [[ -f "$WORKSPACE_DIR/../install.json" ]]; then
        checkout_file="$(python3 -c 'import json,sys; from pathlib import Path; data=json.load(open(sys.argv[1])); checkout=data.get("checkout",{}).get("checkout",""); print(str(Path(checkout)/"src/III-Drone-GC/docker-compose.prod.yml") if checkout else "")' "$WORKSPACE_DIR/../install.json")" || return 2
      fi
      if [[ "$config_file" != "$checkout_file" ]]; then
        echo "Ground-control project $PROJECT_NAME belongs to another Compose checkout ($config_file); refusing to manage it." >&2
        return 3
      fi
    fi
  done
}

project_has_all_running_services() {
  local configured_services running_services
  configured_services="$(compose config --services)" || return 1
  running_services="$(compose ps --services --status running)" || return 1
  [[ -n "${configured_services}" && -n "${running_services}" ]] || return 1
  diff -u \
    <(printf '%s\n' "${configured_services}" | sort -u) \
    <(printf '%s\n' "${running_services}" | sort -u) \
    >/dev/null
}

acquire_mutation_lock() {
  [[ "${III_GC_LOCK_HELD:-0}" == "1" ]] && return 0
  command -v flock >/dev/null || { echo "Ground-control startup failed: flock is not installed." >&2; return 2; }
  mkdir -p "$(dirname "$GC_LOCK_PATH")"
  exec 8>"$GC_LOCK_PATH"
  flock -x 8
  GC_LOCK_ACQUIRED=1
}

release_mutation_lock() {
  if ((GC_LOCK_ACQUIRED)); then
    flock -u 8 2>/dev/null || true
    exec 8>&-
    GC_LOCK_ACQUIRED=0
  fi
}

start_unlocked() {
  validate_field_identity
  if [[ "$DRY_RUN" == "1" ]]; then
    echo "Would start production ground control with project $PROJECT_NAME"
    echo "Compose file: $COMPOSE_FILE"
    echo "Environment file: $ENV_FILE"
    echo "Runtime host: $III_GC_RUNTIME_HOST_DESCRIPTION"
    echo "Image tag: ${III_GC_IMAGE_TAG:-workspace}"
    echo "Logs: $LOG_DIR"
    return
  fi
  local compose_result
  if require_tools; then
    :
  else
    compose_result=$?
    return "${compose_result}"
  fi
  assert_project_ownership || return $?
  if compose config --quiet; then
    :
  else
    compose_result=$?
    echo "Ground-control startup failed: Compose configuration validation failed." >&2
    return "${compose_result}"
  fi
  local proxy_port frontend_port proxy_url frontend_url
  proxy_port="${III_GC_PROXY_PORT:-8780}"
  frontend_port="${III_GC_FRONTEND_PORT:-5173}"
  proxy_url="http://127.0.0.1:$proxy_port/health"
  frontend_url="http://127.0.0.1:$frontend_port/"
  if project_has_all_running_services && endpoint_healthy "$proxy_url" && endpoint_healthy "$frontend_url"; then
    echo "Ground control already ready: http://127.0.0.1:$frontend_port"
    return 0
  fi
  local log_run
  log_run="$(new_log_run)"
  echo "Ground-control logs: $log_run"
  echo "Runtime host: $III_GC_RUNTIME_HOST_DESCRIPTION"
  if compose up -d --build --remove-orphans; then
    :
  else
    compose_result=$?
    echo "Ground-control startup failed: Compose project startup failed." >&2
    capture_logs >&2
    return "${compose_result}"
  fi
  if project_has_all_running_services; then
    :
  else
    echo "Ground-control startup failed: the exact Compose project did not reach the configured running-service set." >&2
    capture_logs >&2
    return 3
  fi
  local proxy_pid frontend_pid proxy_rc frontend_rc
  wait_for_url "GC proxy" "$proxy_url" & proxy_pid=$!
  wait_for_url "operator interface" "$frontend_url" & frontend_pid=$!
  set +e
  wait "$proxy_pid"
  proxy_rc=$?
  wait "$frontend_pid"
  frontend_rc=$?
  set -e
  if ((proxy_rc != 0 || frontend_rc != 0)); then
    local -a failed=()
    ((proxy_rc == 0)) || failed+=("GC proxy")
    ((frontend_rc == 0)) || failed+=("operator interface")
    echo "Ground-control startup failed: ${failed[*]} did not become reachable." >&2
    capture_logs >&2
    return 3
  fi
  echo "Ground control ready: http://127.0.0.1:$frontend_port"
  echo "Select and positively confirm the expected aircraft before connecting."
}

start() {
  acquire_mutation_lock || return
  local result=0
  set +e
  start_unlocked
  result=$?
  set -e
  release_mutation_lock
  return "$result"
}

stop_unlocked() {
  require_tools
  assert_project_ownership || return $?
  capture_logs
  compose down --remove-orphans
}

stop() {
  acquire_mutation_lock || return
  local result=0
  set +e
  stop_unlocked
  result=$?
  set -e
  release_mutation_lock
  return "$result"
}

restart() {
  acquire_mutation_lock || return
  local result=0
  set +e
  require_tools || result=$?
  if ((result == 0)); then assert_project_ownership || result=$?; fi
  if ((result == 0)); then capture_logs || result=$?; fi
  if ((result == 0)); then compose down --remove-orphans || result=$?; fi
  if ((result == 0)); then start_unlocked || result=$?; fi
  set -e
  release_mutation_lock
  return "$result"
}

case "$COMMAND" in
  start)
    start
    ;;
  stop)
    stop
    ;;
  restart|recover)
    restart
    ;;
  status)
    require_tools
    assert_project_ownership
    compose ps
    echo "Runtime host: $III_GC_RUNTIME_HOST_DESCRIPTION"
    ;;
  owned)
    require_tools
    assert_project_ownership
    project_has_containers
    ;;
  logs)
    require_tools
    assert_project_ownership
    compose logs --no-color "${@:2}"
    ;;
  help|-h|--help)
    echo "Usage: $(basename "$0") {start|stop|restart|recover|status|logs} [--dry-run]"
    echo "Configuration: III_GC_ENV_FILE (default $ENV_FILE)"
    ;;
  *)
    echo "Unknown command: $COMMAND" >&2
    exit 2
    ;;
esac
