#!/usr/bin/env bash
set -euo pipefail

# Fast research deployment build for the Raspberry Pi. The target is built on
# the workstation in the pinned ARM64 cross-builder; only the resulting
# install tree is copied to the Pi. This remains a plain developer workflow:
# no release bundle, signing step, receiver, or Pi-side compiler is involved.

script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
workspace="$(cd -- "${script_dir}/../.." && pwd)"
image="${III_CROSS_BUILDER_IMAGE:-iii-arm64-cross-builder:p1}"
cache_root="${III_CROSS_CACHE_DIR:-${XDG_CACHE_HOME:-${TMPDIR:-/tmp}}/iii/arm64-cross}"
output_dir="${III_CROSS_OUTPUT_DIR:-${workspace}/.cache/iii/arm64-cross}"
parallel_workers="${III_CROSS_PARALLEL_WORKERS:-2}"

usage() {
  cat >&2 <<'EOF'
Usage: scripts/build/cross_compile_arm64.sh [options]

Build the Pi ARM64 runtime on the workstation and write a deployable install
tree. Options:
  --workspace PATH       workspace to build (default: repository root)
  --output-dir PATH      output containing build/, install/, and log/
  --cache-dir PATH       persistent ccache directory
  --image IMAGE          cross-builder image (default: iii-arm64-cross-builder:p1)
  --parallel-workers N   colcon worker count (default: what the memory cap allows)
EOF
  exit 64
}

while (($#)); do
  case "$1" in
    --workspace)
      (($# >= 2)) || usage
      workspace="$(cd -- "$2" && pwd)"
      shift 2
      ;;
    --output-dir)
      (($# >= 2)) || usage
      output_dir="$(mkdir -p -- "$2" && cd -- "$2" && pwd)"
      shift 2
      ;;
    --cache-dir)
      (($# >= 2)) || usage
      cache_root="$(mkdir -p -- "$2" && cd -- "$2" && pwd)"
      shift 2
      ;;
    --image)
      (($# >= 2)) || usage
      image="$2"
      shift 2
      ;;
    --parallel-workers)
      (($# >= 2)) || usage
      parallel_workers="$2"
      parallel_workers_from_option=1
      shift 2
      ;;
    -h|--help)
      usage
      ;;
    *)
      echo "unknown option: $1" >&2
      usage
      ;;
  esac
done

[[ -d "${workspace}/src" && -d "${workspace}/cc_ws" ]] || {
  echo "workspace is missing src/ or cc_ws/: ${workspace}" >&2
  exit 2
}
command -v docker >/dev/null || {
  echo "docker is required for the ARM64 cross-build" >&2
  exit 30
}
docker image inspect "${image}" >/dev/null 2>&1 || {
  echo "cross-builder image is unavailable: ${image}" >&2
  echo "build it from the workspace root first:" >&2
  echo "  docker buildx build -f Dockerfile.cc --target cross-compiler -t ${image} --load ." >&2
  exit 30
}

mkdir -p -- "${output_dir}/build" "${output_dir}/install" "${output_dir}/log" "${cache_root}/ccache"

colcon_args=(
  --log-base /out/log
  build
  --base-paths src
  --packages-skip iii_drone_simulation magnetic_charger_gripper_sim micro_ros_agent microxrcedds_agent micro_ros_msgs btcpp_ros2_samples
  --packages-skip-regex '^example_.*$'
  --build-base /out/build
  --install-base /home/iii/ws/install
  --merge-install
  --cmake-args
  -DCMAKE_TOOLCHAIN_FILE=/opt/iii/arm64-toolchain.cmake
  '-DCMAKE_PREFIX_PATH=/opt/iii/sysroot/opt/ros/jazzy;/opt/iii/sysroot/usr'
  -DBUILD_TESTING=OFF
  -DCMAKE_BUILD_TYPE=Debug
  -DBTCPP_GROOT_INTERFACE=OFF
)

# Resource caps, so a deploy cannot starve the ground computer (the field
# laptop froze twice under parallel builds on 2026-12-04). Override with
# III_CROSS_BUILD_CPUS / III_CROSS_BUILD_MEMORY.
cross_cpus="${III_CROSS_BUILD_CPUS:-$(( $(nproc) / 2 > 2 ? $(nproc) / 2 : 2 ))}"
cross_memory="${III_CROSS_BUILD_MEMORY:-7g}"

# Concurrent compilers (colcon workers x make jobs) fit the memory cap: since
# the III C++ packages build optimized (-O2, III_DRONE_OPTIMIZE_DEBUG,
# 2026-12-14) one Mission translation unit takes about 2.5 GB, and 2 workers
# x 3 jobs in 7 GB were killed out of memory; on 2026-12-16 the ARM build of
# Mission was killed at 1 x 2 too, so the budget is 3600 MB (1 x 1 at 7 GB).
# III_CROSS_COMPILE_MEMORY_MB is the budget per compiler.
compile_memory_mb="${III_CROSS_COMPILE_MEMORY_MB:-3600}"
case "${cross_memory}" in
  *[gG]) cross_memory_mb=$(( ${cross_memory%[gG]} * 1024 )) ;;
  *[mM]) cross_memory_mb=${cross_memory%[mM]} ;;
  *) cross_memory_mb=$(( cross_memory / 1048576 )) ;;
esac
max_compilers=$(( cross_memory_mb / compile_memory_mb > 1 ? cross_memory_mb / compile_memory_mb : 1 ))
make_jobs=$(( cross_cpus / 2 > 1 ? cross_cpus / 2 : 1 ))
if [[ -z "${III_CROSS_PARALLEL_WORKERS:-}" && "${parallel_workers_from_option:-0}" != 1 ]]; then
  parallel_workers=$(( max_compilers / make_jobs > 1 ? max_compilers / make_jobs : 1 ))
fi
if (( parallel_workers * make_jobs > max_compilers )); then
  make_jobs=$(( max_compilers / parallel_workers > 1 ? max_compilers / parallel_workers : 1 ))
fi

# A compile killed mid-write (a stopped or out-of-memory build) leaves an
# empty object file that make then treats as up to date, and the link fails
# with undefined references (2026-12-07). Remove them so they are rebuilt.
if [[ -d "${output_dir}/build" ]]; then
  empty_objects="$(find "${output_dir}/build" -name '*.o' -size 0 -print -delete | wc -l)"
  if (( empty_objects > 0 )); then
    echo "Removed ${empty_objects} empty object file(s) left by an interrupted build" >&2
  fi
fi

# An interface package whose set of .msg/.srv/.action files changed is
# rebuilt from scratch: an incremental build keeps the old set's generated type
# support, and the Pi's Python imports of the package fail (2026-12-10). The
# install is merged, so the package's files go by its CMake install manifest
# (docs/build-and-environments.md).
python3 "${workspace}/scripts/build/clean_stale_interfaces.py" --workspace "${workspace}" \
  --build-base "${output_dir}/build" --install-base "${output_dir}/install" --merge-install

colcon_args+=(--parallel-workers "${parallel_workers}")

echo "Cross-building ARM64 runtime with ${image} (at most ${cross_cpus} CPUs, ${cross_memory} memory; ${parallel_workers} package(s) x ${make_jobs} compile job(s))" >&2
docker run --rm --network none \
  --cpus "${cross_cpus}" --memory "${cross_memory}" --memory-swap "${cross_memory}" \
  -e MAKEFLAGS="-j${make_jobs}" -e CMAKE_BUILD_PARALLEL_LEVEL="${make_jobs}" \
  --user "$(id -u):$(id -g)" \
  -e HOME=/tmp \
  -e CCACHE_DIR=/cache/ccache \
  -e III_TARGET_INSTALL=/home/iii/ws/install \
  -e III_CROSS_PARALLEL_WORKERS="${make_jobs}" \
  --entrypoint /entrypoint.sh \
  -v "${workspace}:/home/iii/ws" \
  -v "${workspace}/cc_ws/run-target-emulated.sh:/usr/local/bin/iii-run-target-emulated:ro" \
  -v "${output_dir}/install:/home/iii/ws/install" \
  -v "${output_dir}:/out" \
  -v "${cache_root}:/cache" \
  "${image}" \
  bash -lc '
    set -e
    source /opt/iii/sysroot/opt/ros/jazzy/setup.bash
    cd /home/iii/ws
    colcon "$@"
    # Micro XRCE-DDS Agent is not a ROS package (the upstream repository has no
    # package.xml), so build it beside the colcon graph with the target ARM64
    # pinned Fast CDR/Fast DDS libraries. Logging, discovery, CAN, and P2P are
    # not needed by the Pi runtime; disabling them also avoids pulling a
    # network-fetched spdlog superbuild into an offline developer build.
    agent_build_dir=/out/build/uxrce-agent
    # Phase marker read by the live progress of `iii deploy dev --build`.
    echo "Building Micro XRCE-DDS Agent" >&2
    cmake \
      -S /home/iii/ws/src/Micro-XRCE-DDS-Agent \
      -B "$agent_build_dir" \
      -DCMAKE_TOOLCHAIN_FILE=/opt/iii/arm64-toolchain.cmake \
      -DCMAKE_PREFIX_PATH="/opt/iii/sysroot/opt/ros/jazzy;/opt/iii/sysroot/usr" \
      -DCMAKE_INSTALL_PREFIX=/home/iii/ws/install \
      -DUAGENT_SUPERBUILD=OFF \
      -DUAGENT_USE_SYSTEM_FASTCDR=ON \
      -DUAGENT_USE_SYSTEM_FASTDDS=ON \
      -DUAGENT_LOGGER_PROFILE=OFF \
      -DUAGENT_FAST_PROFILE=ON \
      -DUAGENT_CED_PROFILE=OFF \
      -DUAGENT_DISCOVERY_PROFILE=OFF \
      -DUAGENT_P2P_PROFILE=OFF \
      -DUAGENT_SOCKETCAN_PROFILE=OFF \
      -DUAGENT_BUILD_TESTS=OFF \
      -DUAGENT_BUILD_EXECUTABLE=ON \
      -DBUILD_SHARED_LIBS=ON
    cmake --build "$agent_build_dir" --parallel "${III_CROSS_PARALLEL_WORKERS:-8}"
    cmake --install "$agent_build_dir"
  ' \
  bash "${colcon_args[@]}"

# Colcon records the builder's underlay in shell and ament-index metadata.
# The target has the same ROS distro at /opt/ros/jazzy, so make the staged
# install relocatable before it is copied to the Pi. Binary objects are not
# touched; only generated text metadata is rewritten.
echo "Relocating install metadata" >&2
while IFS= read -r -d '' metadata; do
  sed -i \
    -e 's#/opt/iii/sysroot/opt/ros/jazzy#/opt/ros/jazzy#g' \
    -e 's#/out/install#/home/iii/ws/install#g' \
    "${metadata}"
done < <(
  find "${output_dir}/install" -type f \( \
    -name '*.bash' -o -name '*.sh' -o -name '*.zsh' -o -name '*.dsv' \
    -o -name '*.ps1' -o -path '*/ament_index/resource_index/parent_prefix_path/*' \
  \) -print0
)

[[ -r "${output_dir}/install/setup.bash" ]] || {
  echo "cross-build completed without install/setup.bash: ${output_dir}" >&2
  exit 31
}
[[ -x "${output_dir}/install/bin/MicroXRCEAgent" ]] || {
  echo "cross-build completed without install/bin/MicroXRCEAgent: ${output_dir}" >&2
  exit 32
}

echo "ARM64 install ready: ${output_dir}/install" >&2
