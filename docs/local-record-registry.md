# Local Operation Records

The III CLI and the configuration system keep local operation records: the
retained plan and state of each mutating `iii` command, and the configuration
reconciliation and tuning journals. They are operator-owned working state on
the machine that ran the operation. They are never committed to Git and are not
a backup.

## Location

The CLI keeps operation plans and states in the first of:

1. `$III_OPERATION_STATE_DIR`;
2. `$III_REGISTRY_ROOT/operations`;
3. `$WORKSPACE_DIR/.iii/operations` in a sourced workspace shell;
4. `$XDG_STATE_HOME/iii/operations`, or `~/.local/state/iii/operations`.

Configuration operations use `$III_OPERATIONS_ROOT`, otherwise
`$WORKSPACE_DIR/.iii/operations`, otherwise `~/.local/state/iii/operations`.
The workspace `.iii/` directory is ignored by Git.

The ground-control companion mirrors the aircraft's configuration journals into
`$WORKSPACE_DIR/.iii/operations/<session-id>` (or its `--operations-root`) and
keeps its own status and mirror cursor under `$XDG_STATE_HOME/iii/gc`, by
default `~/.local/state/iii/gc`.

The CLI also remembers the IPv4 address each `.local` aircraft name last
resolved to, so that a command can fall back to it when mDNS does not answer
(see [When `iii.local` does not resolve](ground-computer-installation.md#when-iiilocal-does-not-resolve)).
It keeps them in `host-addresses.json` (schema `iii.host-addresses/v1`) in the
first of `$III_HOST_ADDRESS_RECORD` (the file itself),
`$III_REGISTRY_ROOT/host-addresses.json`, and
`$XDG_STATE_HOME/iii/host-addresses.json` or
`~/.local/state/iii/host-addresses.json`. It does not depend on a sourced
workspace shell, so the installed `iii` and a workspace shell share it.
Deleting it only removes the fallback until the name resolves again.

## Retention

Nothing prunes operation records automatically. Delete a record directory only
when no retained operation, configuration session, or mirror still refers to
it.
