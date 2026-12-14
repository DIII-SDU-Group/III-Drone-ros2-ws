SCRIPT_DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" && pwd )"
WORKSPACE_DIR="$(dirname "$SCRIPT_DIR")"

# Wrapped-process (node_management_config) files are read from the installed
# iii_drone_supervision share only (docs/supervision-and-process-management.md).
export CONFIG_BASE_DIR="$WORKSPACE_DIR/.config"
export SIMULATION_CONFIG_DIR="$WORKSPACE_DIR/tools/simulation"
export III_SYSTEM_RUNTIME_DIR="$WORKSPACE_DIR/runtime"
export III_SYSTEM_DAEMON_SOCKET="$III_SYSTEM_RUNTIME_DIR/system_manager.sock"
export III_SYSTEM_DAEMON_LOG="$III_SYSTEM_RUNTIME_DIR/system_manager.log"
export III_SYSTEMD_DAEMON_SERVICE="iii-system-daemon.service"
# Flight data and the PX4 link (docs/flight-data.md). SIM defaults; the Pi's
# units read /etc/iii/runtime.env instead, and values already set win.
export III_PX4_LINK_ENDPOINT="${III_PX4_LINK_ENDPOINT:-${III_RUNTIME_API_PX4_MAVLINK_ENDPOINT:-udpin://0.0.0.0:14540}}"
export III_PX4_LINK_GRPC_PORT="${III_PX4_LINK_GRPC_PORT:-50051}"
export III_FLIGHT_DATA_MAX_BYTES="${III_FLIGHT_DATA_MAX_BYTES:-40000000000}"
export III_FLIGHT_DATA_MIN_FREE_BYTES="${III_FLIGHT_DATA_MIN_FREE_BYTES:-15000000000}"
export III_FLIGHT_DATA_HARD_FLOOR_BYTES="${III_FLIGHT_DATA_HARD_FLOOR_BYTES:-2000000000}"
export III_FLIGHT_DATA_IDLE_SPLIT_S="${III_FLIGHT_DATA_IDLE_SPLIT_S:-1800}"
