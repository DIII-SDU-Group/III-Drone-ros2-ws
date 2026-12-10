# shellcheck shell=bash
# Sourced by update_submodule_lock.sh and verify_submodule_lock.sh: the
# recursive submodule inventory that deps/submodule-lock.txt records.
#
# submodule_lock_inventory WORKSPACE_DIR LOCK_FILE
#   Prints "<path> <sha>" for every gitlink, recursively, unsorted:
#   - an initialized submodule: its checked-out HEAD (a locally advanced but
#     unstaged gitlink must not make a stale lock look valid), and its own
#     gitlinks below it;
#   - an uninitialized one: the commit its gitlink pins in the parent's index,
#     and the lines below it carried over from LOCK_FILE, which is valid only
#     while that pin equals the locked one (the nested submodules belong to
#     that commit and cannot be read without a checkout).
#   Run it with stdout redirected to a file, not in a command substitution:
#   it sets these arrays for the caller:
#     LOCK_UNINITIALIZED  paths recorded from their gitlink
#     LOCK_CARRIED        nested paths carried over from LOCK_FILE
#     LOCK_PROBLEMS       uninitialized submodules whose pin moved while the
#                         lock has nested lines below them (not derivable)

submodule_lock_inventory() {
  local workspace="$1" lock_file="$2" path sha
  LOCK_UNINITIALIZED=()
  LOCK_CARRIED=()
  LOCK_PROBLEMS=()
  declare -gA _SUBMODULE_LOCK_OLD=()
  if [[ -f "$lock_file" ]]; then
    while read -r path sha _; do
      [[ -z "$path" || "$path" == \#* ]] && continue
      _SUBMODULE_LOCK_OLD["$path"]="$sha"
    done < "$lock_file"
  fi
  _submodule_lock_walk "$workspace" ""
}

# True when DIR is the top of its own checkout (an initialized submodule), not
# an empty directory inside the parent's work tree.
_submodule_lock_initialized() {
  local dir="$1" top
  [[ -d "$dir" && -e "$dir/.git" ]] || return 1
  top="$(git -C "$dir" rev-parse --show-toplevel 2>/dev/null)" || return 1
  [[ "$(realpath "$top")" == "$(realpath "$dir")" ]]
}

_submodule_lock_walk() {
  local repo="$1" prefix="$2" entry meta path mode sha full nested key
  while IFS= read -r -d '' entry; do
    meta="${entry%%$'\t'*}"
    path="${entry#*$'\t'}"
    read -r mode sha _ <<< "$meta"
    [[ "$mode" == 160000 ]] || continue
    full="$prefix$path"
    if _submodule_lock_initialized "$repo/$path"; then
      printf '%s %s\n' "$full" "$(git -C "$repo/$path" rev-parse HEAD)"
      _submodule_lock_walk "$repo/$path" "$full/"
      continue
    fi
    printf '%s %s\n' "$full" "$sha"
    LOCK_UNINITIALIZED+=("$full")
    nested=()
    for key in "${!_SUBMODULE_LOCK_OLD[@]}"; do
      [[ "$key" == "$full/"* ]] && nested+=("$key")
    done
    (( ${#nested[@]} )) || continue
    if [[ "${_SUBMODULE_LOCK_OLD[$full]:-}" == "$sha" ]]; then
      for key in "${nested[@]}"; do
        printf '%s %s\n' "$key" "${_SUBMODULE_LOCK_OLD[$key]}"
        LOCK_CARRIED+=("$key")
      done
    else
      LOCK_PROBLEMS+=("$full is not initialized and its gitlink pins $sha (lock: ${_SUBMODULE_LOCK_OLD[$full]:-none}), so the ${#nested[@]} nested submodule line(s) below it cannot be derived; initialize it first: git submodule update --init --recursive -- $full")
    fi
  done < <(git -C "$repo" ls-files -s -z)
}
