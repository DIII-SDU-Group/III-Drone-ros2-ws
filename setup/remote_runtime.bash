#!/usr/bin/env bash
# Canonical operator-to-aircraft Runtime API binding for the development
# platform. The runtime API is intentionally unauthenticated.
# The aircraft is an explicitly selected host, else this computer's stored
# host (iii host set); there is no built-in name.
source "$(dirname "${BASH_SOURCE[0]}")/stored_host.bash"
III_RUNTIME_API_HOST="${III_HIL_PI_ENDPOINT:-${III_HIL_PI_ADDRESS:-${III_RUNTIME_API_HOST:-${III_RUNTIME_HOST:-${III_SSH_HOST:-}}}}}"
if [[ -z "${III_RUNTIME_API_HOST}" ]]; then
    III_RUNTIME_API_HOST="$(iii_stored_host || true)"
fi
if [[ -n "${III_RUNTIME_API_HOST}" ]]; then
    export III_RUNTIME_API_HOST
    export III_RUNTIME_API_URL="${III_RUNTIME_API_URL:-http://${III_RUNTIME_API_HOST}:8765}"
else
    # No aircraft: commands that need one say that no host is set.
    unset III_RUNTIME_API_HOST
fi
