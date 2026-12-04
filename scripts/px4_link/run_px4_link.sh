#!/bin/bash
# Run the PX4 link: mavsdk_server on the profile's MAVLink endpoint, serving
# gRPC to the system daemon and the Runtime API (docs/flight-data.md).
#
# Started by iii-px4-link.service (deployment/systemd on the Pi, tools/systemd
# in the devcontainer). Environment:
#   III_PX4_LINK_ENDPOINT      MAVLink endpoint (udpin://0.0.0.0:<port>);
#                              falls back to III_RUNTIME_API_PX4_MAVLINK_ENDPOINT,
#                              then udpin://0.0.0.0:14540
#   III_PX4_LINK_GRPC_PORT     gRPC port (default 50051)
#   III_MAVSDK_SYSTEM_ID       MAVLink system id of mavsdk_server itself (default 255)
#   III_MAVSDK_COMPONENT_ID    MAVLink component id of mavsdk_server (default 190)
#   III_PX4_LINK_PYTHON        Python whose mavsdk package ships the binary
#                              (default: /home/iii/ws/.venv/bin/python, else python3)
#   III_PX4_LINK_SERVER        mavsdk_server binary (overrides the lookup)
#
# mavsdk_server has no option to bind gRPC to one address: it listens on all
# interfaces, and only once it has discovered PX4.
#
# --print-command prints the command instead of running it.
set -euo pipefail

PRINT_ONLY=false
if [[ "${1:-}" == "--print-command" ]]; then
    PRINT_ONLY=true
fi

endpoint="${III_PX4_LINK_ENDPOINT:-${III_RUNTIME_API_PX4_MAVLINK_ENDPOINT:-udpin://0.0.0.0:14540}}"
grpc_port="${III_PX4_LINK_GRPC_PORT:-50051}"
system_id="${III_MAVSDK_SYSTEM_ID:-255}"
component_id="${III_MAVSDK_COMPONENT_ID:-190}"

find_python() {
    local candidate
    for candidate in "${III_PX4_LINK_PYTHON:-}" /home/iii/ws/.venv/bin/python python3; do
        [[ -n "$candidate" ]] || continue
        if command -v "$candidate" >/dev/null 2>&1; then
            echo "$candidate"
            return 0
        fi
    done
    return 1
}

server="${III_PX4_LINK_SERVER:-}"
if [[ -z "$server" ]]; then
    python="$(find_python)" || {
        echo "iii-px4-link: no Python found to locate mavsdk_server" >&2
        exit 1
    }
    # find_spec locates the package without importing it (no deprecation noise).
    package_dir="$("$python" -c '
import importlib.util, os, sys
for name in ("mavsdk_grpc", "mavsdk"):
    spec = importlib.util.find_spec(name)
    if spec is not None and spec.origin:
        print(os.path.dirname(spec.origin))
        sys.exit(0)
sys.exit(1)
')" || {
        echo "iii-px4-link: the mavsdk Python package is not installed for $python" >&2
        exit 1
    }
    server="$package_dir/bin/mavsdk_server"
fi

if [[ ! -x "$server" ]]; then
    echo "iii-px4-link: mavsdk_server not found or not executable: $server" >&2
    exit 1
fi

command=("$server" -p "$grpc_port" --sysid "$system_id" --compid "$component_id" "$endpoint")
if [[ "$PRINT_ONLY" == true ]]; then
    printf '%q ' "${command[@]}"
    echo
    exit 0
fi
echo "iii-px4-link: ${command[*]}"
exec "${command[@]}"
