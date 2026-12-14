#!/usr/bin/env bash
# Install or update the workstation's local CI from this checkout
# (docs/local-ci.md).
#
#   scripts/ci/local_ci/install.sh [CI_HOME]     (default /home/ffn/iii-infra/ci)
#
# Copies the tool and the CI image builder to CI_HOME/bin, writes
# CI_HOME/config.json if it is absent, and writes the user units
# iii-local-ci.service and iii-local-ci.timer. It starts nothing: enable the
# timer afterwards with
#   systemctl --user daemon-reload
#   systemctl --user enable --now iii-local-ci.timer
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ci_home="${1:-/home/ffn/iii-infra/ci}"
unit_dir="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
mkdir -p "${ci_home:?}/bin" "${ci_home:?}/results" "${ci_home:?}/state" "${ci_home:?}/log" "$unit_dir" "$HOME/.local/bin"
install -m 0755 "$here/iii_local_ci.py" "${ci_home:?}/bin/iii-local-ci"
install -m 0755 "$here/build_ci_image.sh" "${ci_home:?}/bin/build_ci_image.sh"
install -m 0644 "$here/Dockerfile.ci" "${ci_home:?}/bin/Dockerfile.ci"
if [[ ! -f "${ci_home:?}/config.json" ]]; then
  install -m 0644 "$here/config.example.json" "${ci_home:?}/config.json"
fi
for unit in iii-local-ci.service iii-local-ci.timer; do
  sed "s#@CI_HOME@#${ci_home}#g" "$here/$unit" > "$unit_dir/$unit"
done
ln -sfn "${ci_home:?}/bin/iii-local-ci" "$HOME/.local/bin/iii-local-ci"
echo "installed iii-local-ci into ${ci_home} and ${unit_dir}/iii-local-ci.{service,timer}"
