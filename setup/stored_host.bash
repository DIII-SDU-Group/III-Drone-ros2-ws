#!/usr/bin/env bash
# This computer's stored runtime host (iii host set, ~/.config/iii/host.json),
# read with the reader the CLI and the GUI use
# (src/III-Drone-Contracts/iii_drone_contracts/stored_host.py). Shell profiles
# take the Pi's host from here, never from a built-in name.
#
# iii_stored_host prints the stored host, or nothing when none is stored; when
# the file exists but cannot be used it says why on stderr and returns 2.

_iii_stored_host_reader="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/src/III-Drone-Contracts/iii_drone_contracts/stored_host.py"

iii_stored_host() {
  [[ -r "${_iii_stored_host_reader}" ]] || return 0
  python3 "${_iii_stored_host_reader}"
}
