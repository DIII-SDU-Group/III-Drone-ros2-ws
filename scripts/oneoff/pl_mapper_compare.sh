#!/usr/bin/env bash
# ONE-OFF (not maintained, not part of the CLI): the PL mapper's duplicate-line
# fix (Core d11c718, per-scan clustering) side by side with the mapper output
# recorded in the field, in RViz. Original (recorded) = red, new = green.
#
#   scripts/oneoff/pl_mapper_compare.sh                       # 2026-12-08 14:36 P2 flight, 470 s to the end
#   scripts/oneoff/pl_mapper_compare.sh --no-rviz --measure   # headless: prints each side's duplicate share
#   scripts/oneoff/pl_mapper_compare.sh --cluster 0           # the old behaviour (both radii 0)
#   scripts/oneoff/pl_mapper_compare.sh --params radii.yaml   # other values
#   scripts/oneoff/pl_mapper_compare.sh --stop
#
# Runs everything in the devcontainer in ROS domain 46 (localhost only): the
# bag's recorded /tf_static, the configuration server with the `real` set plus
# overrides (private CONFIG_BASE_DIR), pl_mapper from the workspace install
# (SIMULATION=false, sim time), the overlay (pl_mapper_compare.py), the bag's
# mapper inputs and its ORIGINAL mapper outputs under /original/..., and RViz
# (pl_mapper_compare.rviz). Running it again restarts it. --help for options.
set -euo pipefail

usage() {
  cat <<'EOF'
Usage: scripts/oneoff/pl_mapper_compare.sh [options]

  --bag <flight>      flight id, flight folder or bag folder
                      (default 2026-12-08_14-36-17Z, the P2 approach flight)
  --start <s>         start, seconds into the bag (default 470)
  --end <s>           end, seconds into the bag (default: the bag's end)
  --rate <r>          playback rate (default 1; the mapper's 25 ms prediction
                      timer runs on wall time, so only 1 is faithful)
  --loop              replay the window in a loop
  --params <yaml>     parameter overrides for the replayed mapper: a
                      `/**: ros__parameters:` file or a flat name: value map
  --cluster <m>       /perception/pl_mapper/point_cluster_radius; 0 is the
                      old behaviour: both radii 0 unless --exclusion is given
  --exclusion <m>     /perception/pl_mapper/new_line_exclusion_radius
  --no-rviz           do not open RViz
  --measure           record both estimates and print the duplicate share
                      (two visible lines < 1 m apart) of each at the end
  --detach            start and return; stop later with --stop
  --stop              stop a running replay and exit
  --domain <id>       ROS domain (default $III_PL_REPLAY_DOMAIN_ID or 46)
  --install <dir>     colcon install in the container (default /home/iii/ws/install)
  -h, --help          this help

Running it again stops the previous replay first. Ctrl-C stops everything.
EOF
}

RUN_DIR=/tmp/iii-pl-mapper-replay          # inside the container
CONTAINER_WS=/home/iii/ws
MARKER=III_PL_MAPPER_REPLAY=1

# ===================================================================== inner
# Runs inside the container, as the leader of its own session: every process
# below is in its process group, and the stop kills that group.
inner() {
  local bag="$1" start="$2" end="$3" rate="$4" loop="$5" overrides="$6" rviz="$7" measure="$8"
  local install="$9" rviz_config="${10}" tool="${11}"
  local log_dir="$RUN_DIR/logs"
  mkdir -p "$log_dir"
  echo "$$" >"$RUN_DIR/pgid"

  set +u
  source /opt/ros/jazzy/setup.bash
  source "$install/setup.bash"
  set -u
  export ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST ROS_STATIC_PEERS="" RMW_IMPLEMENTATION=rmw_fastrtps_cpp
  export SIMULATION=false III_SYSTEM_PROFILE=real III_ENVIRONMENT_PROFILE=real
  export CONFIG_BASE_DIR="$RUN_DIR/config" III_OPERATIONS_ROOT="$RUN_DIR/operations"
  export III_TUNING_STATE_ROOT="$RUN_DIR/tuning"
  unset III_CONFIGURATION_MANAGED_PARAMETER_NODES

  local pids=()
  # Background jobs of a non-interactive shell ignore SIGINT: stop with SIGTERM.
  stop_all() {
    trap - INT TERM EXIT
    kill -TERM "${pids[@]}" 2>/dev/null || true
    sleep 2
    kill -KILL -- "-$$" 2>/dev/null || true
  }
  trap 'echo "Stopping."; stop_all; exit 130' INT TERM

  # --- the parameter set: real tracked default + this run's overrides
  python3 - "$overrides" <<'PY'
import json, sys
from pathlib import Path
import yaml
from iii_drone_configuration.schema_utils import (
    resolve_iii_config_dir, seed_runtime_configuration)
seed_runtime_configuration("real")
root = resolve_iii_config_dir()
sets = root / "parameter_sets" / "real"
tracked = yaml.safe_load((sets / "tracked" / "default.yaml").read_text())
values = tracked["/**"]["ros__parameters"]
overrides = json.loads(sys.argv[1])
for name, value in overrides.items():
    if name not in values:
        sys.exit(f"unknown parameter {name} (not in the real tracked default)")
    if isinstance(values[name], float) and isinstance(value, int):
        value = float(value)
    values[name] = value
(sets / "replay").mkdir(exist_ok=True)
(sets / "replay" / "compare.yaml").write_text(yaml.safe_dump(tracked, sort_keys=False))
(root / "profiles" / "real.yaml").write_text("version: 1\nactive_parameter_set: replay/compare.yaml\n")
seed_runtime_configuration("real")
for name in sorted(n for n in values if n.startswith("/perception/pl_mapper/") or n in overrides):
    print(f"  {name}: {values[name]}" + ("   (override)" if name in overrides else ""))
PY
  local param_set="$RUN_DIR/config/iii_drone/parameter_sets/real/replay/compare.yaml"

  # --- the bag's recorded static transforms (radar mount)
  python3 "$tool" static-tf "$bag" >"$log_dir/static_tf.log" 2>&1 &
  pids+=($!)
  for _ in $(seq 50); do grep -q "recorded /tf_static" "$log_dir/static_tf.log" && break; sleep 0.2; done
  sed 's/^/  /' "$log_dir/static_tf.log"

  # --- configuration server (real), serving only the mapper
  ros2 run iii_drone_configuration configuration_server_node.py --ros-args \
    -r __ns:=/configuration/configuration_server -r __node:=configuration_server \
    -p "managed_parameter_nodes:=['/perception/pl_mapper/pl_mapper']" \
    >"$log_dir/configuration_server.log" 2>&1 &
  pids+=($!)
  # Always on since Configuration d2f0800; a lifecycle node before.
  python3 "$tool" lifecycle /configuration/configuration_server/configuration_server configure activate --optional --timeout 10

  # --- the mapper under test: the set's values from the start, then served
  PL_MAPPER_LOG_LEVEL=INFO ros2 run iii_drone_core pl_mapper --ros-args \
    -r __ns:=/perception/pl_mapper -r __node:=pl_mapper \
    --params-file "$param_set" -p use_sim_time:=true \
    >"$log_dir/pl_mapper.log" 2>&1 &
  pids+=($!)
  python3 "$tool" lifecycle /perception/pl_mapper/pl_mapper configure activate

  python3 "$tool" overlay >"$log_dir/overlay.log" 2>&1 &
  local overlay_pid=$!
  pids+=($overlay_pid)

  local measure_bag="$RUN_DIR/measure" recorder_pid=""
  if [[ "$measure" == 1 ]]; then
    rm -rf "$measure_bag"
    ros2 bag record --use-sim-time -s mcap -o "$measure_bag" \
      --topics /perception/pl_mapper/powerline /original/perception/pl_mapper/powerline \
      >"$log_dir/record.log" 2>&1 &
    recorder_pid=$!
    pids+=($recorder_pid)
  fi

  local rviz_pid=""
  if [[ "$rviz" == 1 ]]; then
    rviz2 -d "$rviz_config" --ros-args -p use_sim_time:=true >"$log_dir/rviz.log" 2>&1 &
    rviz_pid=$!
    pids+=($rviz_pid)
  fi

  local play=(ros2 bag play "$bag" --clock 100 --disable-keyboard-controls --delay 2
    --rate "$rate" --start-offset "$start"
    --topics /sensor/mmwave/points /tf /tf_static /perception/pl_dir_computer/powerline_direction_quat
             /perception/pl_mapper/points_est /perception/pl_mapper/powerline
             /perception/pl_mapper/transformed_points /perception/pl_mapper/projected_points
    --remap /perception/pl_mapper/points_est:=/original/perception/pl_mapper/points_est
            /perception/pl_mapper/powerline:=/original/perception/pl_mapper/powerline
            /perception/pl_mapper/transformed_points:=/original/perception/pl_mapper/transformed_points
            /perception/pl_mapper/projected_points:=/original/perception/pl_mapper/projected_points)
  [[ -n "$end" ]] && play+=(--playback-duration "$(python3 -c "print(max(0.1, $end - $start))")")
  [[ "$loop" == 1 ]] && play+=(--loop)
  echo "Playing: ${play[*]}"
  "${play[@]}" >"$log_dir/play.log" 2>&1 &
  local play_pid=$!
  pids+=($play_pid)
  wait "$play_pid" || true
  echo "Playback finished."

  if [[ -n "$recorder_pid" ]]; then
    kill -TERM "$recorder_pid" 2>/dev/null || true
    wait "$recorder_pid" 2>/dev/null || true
    # The sim clock stops with the player while the mapper keeps publishing
    # (wall-time timer): the window ends 0.5 s before the last played second.
    local window
    window="$(python3 - "$tool" "$bag" "$start" "$end" <<'PY'
import sys
from pathlib import Path
tool, bag, start, end = sys.argv[1:]
sys.path.insert(0, str(Path(tool).parent))
import yaml
import pl_mapper_compare as p
info = yaml.safe_load((Path(bag) / "metadata.yaml").read_text())["rosbag2_bagfile_information"]
duration = info["duration"]["nanoseconds"] * 1e-9
stop = min(float(end), duration) if end else duration
print(p._bag_start_s(bag), float(start) + 5.0, stop - 0.5)
PY
)"
    read -r origin warm stop <<<"$window"
    echo "Two visible lines closer than 1 m, from ${warm} s (5 s after the replay starts) to ${stop} s into the bag:"
    for topic in /original/perception/pl_mapper/powerline /perception/pl_mapper/powerline; do
      python3 "$tool" analyze "$measure_bag" --topic "$topic" --origin "$origin" --start "$warm" --end "$stop" \
        | sed 's/^/  /'
    done
  fi

  if [[ -n "$rviz_pid" ]] && kill -0 "$rviz_pid" 2>/dev/null; then
    echo "RViz stays open on the last state; close it (or Ctrl-C / --stop) to stop everything."
    wait "$rviz_pid" || true
  fi
  stop_all
}

if [[ "${1:-}" == "--inner" ]]; then
  shift
  inner "$@"
  exit 0
fi

# ===================================================================== host
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CHECKOUT="$(cd "$SCRIPT_DIR/../.." && pwd)"
# The devcontainer mounts the main checkout; a worktree lies inside it.
MAIN="$(cd "$CHECKOUT" && cd "$(dirname "$(git rev-parse --path-format=absolute --git-common-dir)")" && pwd)"

bag_arg=2026-12-08_14-36-17Z start=470 end="" rate=1 loop=0 params="" cluster="" exclusion=""
rviz=1 measure=0 detach=0 stop_only=0 domain="${III_PL_REPLAY_DOMAIN_ID:-46}" install="$CONTAINER_WS/install"
while [[ $# -gt 0 ]]; do
  case "$1" in
    --bag) bag_arg="$2"; shift 2 ;;
    --start) start="$2"; shift 2 ;;
    --end) end="$2"; shift 2 ;;
    --rate) rate="$2"; shift 2 ;;
    --loop) loop=1; shift ;;
    --params) params="$2"; shift 2 ;;
    --cluster) cluster="$2"; shift 2 ;;
    --exclusion) exclusion="$2"; shift 2 ;;
    --no-rviz) rviz=0; shift ;;
    --measure) measure=1; shift ;;
    --detach) detach=1; shift ;;
    --stop) stop_only=1; shift ;;
    --domain) domain="$2"; shift 2 ;;
    --install) install="$2"; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "unknown option: $1" >&2; usage >&2; exit 2 ;;
  esac
done

to_container() {  # host path inside the main checkout -> container path
  local path; path="$(realpath "$1")"
  [[ "$path" == "$MAIN" || "$path" == "$MAIN"/* ]] || { echo "$1 is outside $MAIN" >&2; exit 2; }
  echo "$CONTAINER_WS${path#"$MAIN"}"
}

mapfile -t containers < <(docker ps --filter "label=devcontainer.local_folder=$MAIN" --format '{{.ID}}')
if [[ ${#containers[@]} -ne 1 ]]; then
  echo "expected one running devcontainer for $MAIN, found ${#containers[@]} (./iii-dev container up)" >&2
  exit 1
fi
CONTAINER="${containers[0]}"

stop_previous() {
  # The previous run's process group, then anything still carrying the marker.
  docker exec --user iii "$CONTAINER" bash -c '
    run='"$RUN_DIR"'; marker='"$MARKER"'
    if [[ -r $run/pgid ]]; then
      pg=$(cat $run/pgid)
      if kill -0 -- -$pg 2>/dev/null; then
        kill -INT -- -$pg 2>/dev/null
        for _ in $(seq 30); do kill -0 -- -$pg 2>/dev/null || break; sleep 0.2; done
        kill -KILL -- -$pg 2>/dev/null
        echo "Stopped the previous replay."
      fi
      rm -f $run/pgid
    fi
    for p in /proc/[0-9]*; do
      [[ ${p#/proc/} == $$ ]] && continue
      tr "\0" "\n" 2>/dev/null <$p/environ | grep -qx "$marker" && kill -KILL ${p#/proc/} 2>/dev/null
    done
    true'
}

stop_previous
if [[ "$stop_only" == 1 ]]; then
  exit 0
fi

# --- the bag
resolve_bag() {
  local arg="$1" dir=""
  if [[ -d "$arg" ]]; then dir="$(realpath "$arg")"
  else
    mapfile -t found < <(find "$MAIN/flight-data" -mindepth 3 -maxdepth 3 -type d -name "$arg" 2>/dev/null)
    [[ ${#found[@]} -eq 1 ]] || { echo "flight $arg: found ${#found[@]} matches under $MAIN/flight-data" >&2; exit 2; }
    dir="${found[0]}"
  fi
  if [[ -f "$dir/metadata.yaml" ]]; then echo "$dir"
  elif [[ -f "$dir/rosbag/metadata.yaml" ]]; then echo "$dir/rosbag"
  else echo "$dir holds no bag (metadata.yaml)" >&2; exit 2
  fi
}
bag_host="$(resolve_bag "$bag_arg")"
bag="$(to_container "$bag_host")"

# --- overrides as JSON (names as in the parameter set)
overrides="$(python3 - "$params" "$cluster" "$exclusion" <<'PY'
import json, sys
import yaml
path, cluster, exclusion = sys.argv[1:]
values = {"/perception/begin_running": True}
if path:
    data = yaml.safe_load(open(path)) or {}
    if "/**" in data:
        data = data["/**"]["ros__parameters"]
    values.update(data)
if cluster != "":
    values["/perception/pl_mapper/point_cluster_radius"] = float(cluster)
    if float(cluster) == 0.0 and exclusion == "":
        values["/perception/pl_mapper/new_line_exclusion_radius"] = 0.0
if exclusion != "":
    values["/perception/pl_mapper/new_line_exclusion_radius"] = float(exclusion)
print(json.dumps(values))
PY
)"

tool="$(to_container "$SCRIPT_DIR/pl_mapper_compare.py")"
self="$(to_container "$SCRIPT_DIR/pl_mapper_compare.sh")"
rviz_config="$(to_container "$SCRIPT_DIR/pl_mapper_compare.rviz")"

env_args=(-e "$MARKER" -e "ROS_DOMAIN_ID=$domain")
if [[ "$rviz" == 1 ]]; then
  [[ -n "${DISPLAY:-}" ]] || { echo "DISPLAY is not set: run from the desktop session or pass --no-rviz" >&2; exit 2; }
  env_args+=(-e "DISPLAY=$DISPLAY" -e QT_X11_NO_MITSHM=1)
  if [[ -n "${XAUTHORITY:-}" && -r "$XAUTHORITY" ]]; then
    # Same as iii viz: the session's current X cookie through the checkout mount.
    mkdir -p "$MAIN/.cache/iii/viz"
    install -m 600 "$XAUTHORITY" "$MAIN/.cache/iii/viz/Xauthority"
    env_args+=(-e "XAUTHORITY=$CONTAINER_WS/.cache/iii/viz/Xauthority")
  fi
fi

echo "PL mapper replay comparison"
echo "  bag:     $bag_host"
echo "  window:  ${start} s to ${end:-the end}, rate ${rate}$([[ $loop == 1 ]] && echo ', loop')"
echo "  domain:  $domain (localhost only), container ${CONTAINER:0:12}, install $install"
echo "  RViz:    $([[ $rviz == 1 ]] && echo "$rviz_config" || echo off)"
echo "  stop:    Ctrl-C, or $CHECKOUT/scripts/oneoff/pl_mapper_compare.sh --stop"
echo "  logs:    $RUN_DIR/logs/ in the container"
echo "Parameters of the replayed mapper (real tracked default + overrides):"

docker exec --user iii "$CONTAINER" bash -c "rm -rf $RUN_DIR && mkdir -p $RUN_DIR"
docker exec -d --user iii --workdir "$CONTAINER_WS" "${env_args[@]}" "$CONTAINER" \
  setsid bash -c "exec nice -n 10 bash $(printf '%q' "$self") --inner $(printf '%q ' \
    "$bag" "$start" "$end" "$rate" "$loop" "$overrides" "$rviz" "$measure" "$install" "$rviz_config" "$tool") \
    >$RUN_DIR/replay.log 2>&1"

if [[ "$detach" == 1 ]]; then
  sleep 3
  docker exec --user iii "$CONTAINER" cat "$RUN_DIR/replay.log" 2>/dev/null || true
  echo "Started in the background. Stop: $CHECKOUT/scripts/oneoff/pl_mapper_compare.sh --stop"
  exit 0
fi

trap 'echo; stop_previous; exit 130' INT TERM
# Follow the replay's output until its process group is gone.
docker exec --user iii "$CONTAINER" bash -c '
  run='"$RUN_DIR"'
  for _ in $(seq 50); do [[ -r $run/pgid ]] && break; sleep 0.1; done
  pg=$(cat $run/pgid 2>/dev/null) || { cat $run/replay.log; exit 1; }
  tail -n +1 -F --pid=$pg $run/replay.log 2>/dev/null' &
follower=$!
wait "$follower" || true
