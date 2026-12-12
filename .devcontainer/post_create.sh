#!/bin/bash
set -euo pipefail

# Devcontainer post-create hook.
#
# Responsibilities:
# - ensure the dev profile is sourced from ~/.bashrc
# - install PX4/Gazebo simulation prerequisites
# - run rosdep for the workspace

ensure_workspace_runtime_ownership() {
    local target_user="iii"
    local target_group="iii"

    sudo mkdir -p \
        /home/iii/ws/.config \
        /home/iii/ws/runtime \
        /home/iii/ws/flight-data \
        /home/iii/ws/build \
        /home/iii/ws/install \
        /home/iii/ws/log
    sudo chown -R "${target_user}:${target_group}" \
        /home/iii/ws/.config \
        /home/iii/ws/runtime \
        /home/iii/ws/flight-data \
        /home/iii/ws/build \
        /home/iii/ws/install \
        /home/iii/ws/log
}

ensure_source_line() {
    local line="$1"
    local file="$2"

    if ! grep -qxF "$line" "$file" 2>/dev/null; then
        echo "$line" >> "$file"
    fi
}

# Interactive non-login shells use ~/.bashrc; tmux panes launched as bash -lc
# depend on ~/.profile because ~/.bashrc returns early for non-interactive
# shells.
ensure_source_line "source /home/iii/ws/setup/setup_dev.bash" "$HOME/.bashrc"
ensure_source_line "source /home/iii/ws/setup/setup_dev.bash" "$HOME/.profile"

# Install simulation assets
if [ ! -d /home/iii/ws/PX4-Autopilot ]; then
    echo "ERROR: /home/iii/ws/PX4-Autopilot not found. Add PX4-Autopilot as a submodule before creating the devcontainer."
    exit 1
fi

# The devcontainer uses PX4 SITL/Gazebo only. Skip the NuttX ARM firmware
# toolchain; it is large and not needed for companion-computer development.
# PX4's Python requirements are unpinned: without a constraint pip resolves a
# newer pandas that pulls numpy 2 into the user site, over the distribution's
# numpy that matplotlib, OpenCV and ROS are built against (matplotlib then fails
# to import; seen 2026-12-10). Keep the distribution's numpy.
numpy_constraint="$(mktemp)"
python3 -c 'import numpy; print(f"numpy=={numpy.__version__}")' > "$numpy_constraint"
PIP_CONSTRAINT="$numpy_constraint" /bin/bash /home/iii/ws/PX4-Autopilot/Tools/setup/ubuntu.sh --no-nuttx
rm -f "${numpy_constraint:?}"

./src/III-Drone-Simulation/scripts/install_gazebo_simulation_assets.sh /home/iii/ws/PX4-Autopilot

# Rosdep install
rosdep update && rosdep install --from-paths src --ignore-src -y

# Some devcontainer lifecycle steps and VS Code helper commands may run as root.
# Normalize writable/generated paths back to the container user so runtime and
# colcon artifacts can always be updated by the remote user.
ensure_workspace_runtime_ownership
