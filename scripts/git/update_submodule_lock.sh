#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORKSPACE_DIR="$(dirname "$(dirname "$SCRIPT_DIR")")"
LOCK_FILE="$WORKSPACE_DIR/deps/submodule-lock.txt"

usage() {
  cat <<'USAGE'
NAME
  update_submodule_lock.sh - regenerate deps/submodule-lock.txt from current submodule pointers

SYNOPSIS
  scripts/git/update_submodule_lock.sh

DESCRIPTION
  Rewrites `deps/submodule-lock.txt` from the workspace's current recursive
  submodule state. Run this only when submodule pointer changes are intentional
  and should become part of the committed workspace state.

  An initialized submodule is locked at its checked-out HEAD. One that is not
  initialized (for example in a partial worktree) is locked at the commit its
  gitlink pins in the index, and the nested lines below it are kept from the
  current lock while that pin is unchanged. If its pin moved and the lock has
  nested lines below it, those cannot be derived without a checkout: the script
  refuses and leaves the lock untouched.
USAGE
}

if [[ "${1:-}" == "-h" || "${1:-}" == "--help" ]]; then
  usage
  exit 0
fi

if ! git -C "$WORKSPACE_DIR" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
  echo "error: $WORKSPACE_DIR is not a git repository" >&2
  exit 1
fi

# shellcheck source-path=SCRIPTDIR source=submodule_lock_inventory.sh
source "$SCRIPT_DIR/submodule_lock_inventory.sh"

inventory="$(mktemp)"
trap 'rm -f "${inventory:?}"' EXIT
submodule_lock_inventory "$WORKSPACE_DIR" "$LOCK_FILE" > "$inventory"

if (( ${#LOCK_PROBLEMS[@]} )); then
  echo "error: refusing to update $LOCK_FILE (left unchanged):" >&2
  printf '  %s\n' "${LOCK_PROBLEMS[@]}" >&2
  exit 1
fi

{
  echo "# Submodule dependency lock file for III-Drone-ros2-ws."
  echo "# Format: <path> <commit-sha>"
  echo "# Managed by scripts/git/update_submodule_lock.sh"
  LC_ALL=C sort "$inventory"
} > "$LOCK_FILE"

echo "Updated $LOCK_FILE"
if (( ${#LOCK_UNINITIALIZED[@]} )); then
  echo "Not initialized here, locked at their gitlink commit: ${LOCK_UNINITIALIZED[*]}"
fi
if (( ${#LOCK_CARRIED[@]} )); then
  echo "Kept from the previous lock (nested below those, pin unchanged): ${#LOCK_CARRIED[@]} line(s)"
fi
