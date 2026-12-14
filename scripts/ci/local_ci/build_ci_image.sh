#!/usr/bin/env bash
# Build (or reuse) the III-Drone CI image for a checkout and print its ref.
#
#   build_ci_image.sh <checkout> [<repository>]       (default iii-local-ci-image)
#
# Stage 1 is the devcontainer image from <checkout>/Dockerfile.dev, tagged
# <repository>-base:<hash of its inputs>. Stage 2 adds the post-create
# dependencies (Dockerfile.ci next to this script), tagged
# <repository>:<hash of stage 1 and its own inputs>. Both are content-addressed,
# so an unchanged checkout reuses the images without a docker build, and a
# branch that changes Dockerfile.dev, requirements.txt, PX4's setup script or a
# package.xml gets its own image. Build output goes to stderr.
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ws="$(cd "${1:?usage: build_ci_image.sh <checkout> [<repository>]}" && pwd)"
repo="${2:-iii-local-ci-image}"
uid="$(id -u)"
gid="$(id -g)"

hash_files() { # <dir> <paths...>: content hash of files (recursing into dirs)
  local dir="$1"; shift
  (cd "$dir" && find "$@" -type f -print0 2>/dev/null | LC_ALL=C sort -z | xargs -0 sha256sum) | sha256sum | cut -c1-16
}

base_hash="$( { hash_files "$ws" Dockerfile.dev requirements.txt entrypoint_dev.sh .bashrc tools/terminator; echo "$uid:$gid"; } | sha256sum | cut -c1-16)"
base="${repo}-base:${base_hash}"
if ! docker image inspect "$base" >/dev/null 2>&1; then
  docker build -f "$ws/Dockerfile.dev" --build-arg ROS_DISTRO=jazzy --build-arg USERNAME=iii \
    --build-arg "USER_UID=${uid}" --build-arg "USER_GID=${gid}" -t "$base" "$ws" >&2
fi

ctx="$(mktemp -d "${TMPDIR:-/tmp}/iii-ci-image.XXXXXX")"
trap 'rm -rf "${ctx:?}"' EXIT
mkdir -p "$ctx/px4-setup" "$ctx/rosdep-src"
cp "$ws/PX4-Autopilot/Tools/setup/ubuntu.sh" "$ws/PX4-Autopilot/Tools/setup/requirements.txt" "$ctx/px4-setup/"
(cd "$ws" && find src -name package.xml -not -path '*/node_modules/*' -print0 \
  | xargs -0 -I{} cp --parents {} "$ctx/rosdep-src/")
cp "$here/Dockerfile.ci" "$ctx/Dockerfile"
image_hash="$( { echo "$base"; hash_files "$ctx" .; } | sha256sum | cut -c1-16)"
image="${repo}:${image_hash}"
if ! docker image inspect "$image" >/dev/null 2>&1; then
  docker build --build-arg "BASE=${base}" -t "$image" "$ctx" >&2
fi
echo "$image"
