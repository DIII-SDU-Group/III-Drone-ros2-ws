# Dependency Notes

The workspace retains `deps/submodule-lock.txt` as a useful reproducibility
reference.  It is not a deployment authorization gate: an attending developer
may deploy the editable workspace, including local changes, directly to the Pi.

Use ordinary Git review and tests when sharing changes.  Field deployment does
not require protected branches, release tags, signatures, or qualification
evidence.

## The lock file

`scripts/git/update_submodule_lock.sh` records every submodule recursively:
an initialized one at its checked-out commit, one that is not initialized (for
example in a worktree that initialized only some submodules) at the commit its
gitlink pins. The lines nested below an uninitialized submodule are kept from
the current lock while its pin is unchanged; if the pin moved, the script
refuses until that submodule is initialized. `verify_submodule_lock.sh` checks
the same way and names the nested lines it could not verify; `--fresh`
initializes everything in a temporary worktree.

## Submodule branches

A pinned submodule commit must stay reachable after temporary branches are
deleted. The pull-request check
`scripts/ci/verify_iii_submodule_branch_policy_ci.sh` enforces this for each
changed pin:

- **III repositories** (`src/III-*`, `tools/III-*`): the pinned commit must be
  on a branch in the workspace branch stack between the pull request's base
  and feature branches. Use the same branch name as the workspace branch.
- **Governed forks** (`PX4-Autopilot`, `src/px4-ros2-interface-lib`,
  `src/BehaviorTree.CPP`, `src/BehaviorTree.ROS2`,
  `src/iwr6843aop-ROS2-pkg`): the same rule applies. A fork may also pin an
  unmodified upstream commit that is on the fork's default branch.
- **Nested forks** such as `src/III-Drone-Simulation/Gazebo-simulation-assets`
  follow the same naming, although the check covers only top-level pins.
- **The public charger/gripper repository** (`src/magnetic-charger-gripper-ros2`,
  `git@github.com:DIII-SDU-Group/magnetic-charger-gripper-ros2.git`, MIT): the
  driver, its interfaces and the simulated board, maintained by III but public
  and free of III-specific code (`docs/charger-gripper-safety.md` section 8).
  It is editable III code. Its pin must be on its `main` (the check treats it
  like a governed fork) or on a same-named workspace branch. Nothing private
  goes into it: no hostnames, addresses, keys, credentials, site data or
  firmware internals; III's integration (the bench interlocks, the parameter
  set, the udev name) stays in the III repositories. The board's firmware is a
  separate private repository and is not a submodule.

When a fork carries III changes, push them to a fork branch named after the
workspace branch, for example `deployment-infrastructure-redesign`. Editing
fork content still requires explicit approval, as `CLAUDE.md` and `AGENTS.md`
describe.
