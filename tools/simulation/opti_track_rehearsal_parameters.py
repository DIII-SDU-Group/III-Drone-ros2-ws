#!/usr/bin/env python3
"""Living `opti_track` parameters and the relay calibration for an OptiTrack rehearsal.

A rehearsal qualifies the installed tracked default, not whatever values the
host's living configuration has retained. `prepare` sets the host's own
opti_track scope aside and seeds a fresh one from the installed default. The
pose relay is no managed node: its rigid-body ID and calibration file are
host settings (III_OPTI_TRACK_RIGID_BODY_ID, III_OPTI_TRACK_CALIBRATION_FILE)
that the rehearsal scripts give the system daemon and the Runtime API.
`prepare` also writes the rehearsal's own calibration of the rigid body, the
identity: the simulated lab gateway publishes the vehicle's own axes. It goes
to a file of its own, so the host's calibration file is never touched, and
its path is printed on the last line. `restore` puts the host's own scope
back and removes the rehearsal calibration.

Usage: opti_track_rehearsal_parameters.py prepare <rigid_body_id> | restore
"""

import shutil
import sys
from pathlib import Path

from iii_drone_configuration.schema_utils import (
    resolve_config_base_dir,
    resolve_iii_config_dir,
    seed_runtime_configuration,
)
from iii_drone_runtime.opti_track_calibration_file import StoredCalibration, write_calibration

PROFILE = "opti_track"
SCOPE = (f"parameter_sets/{PROFILE}", f"profiles/{PROFILE}.yaml", f"state/{PROFILE}", f"shadows/{PROFILE}")


def rehearsal_calibration_file() -> Path:
    return Path(resolve_config_base_dir()) / "opti_track" / "rehearsal" / "calibration.yaml"


def remove_scope(root: Path) -> None:
    for relative in SCOPE:
        path = root / relative
        if path.is_dir():
            shutil.rmtree(path)
        else:
            path.unlink(missing_ok=True)


def prepare(rigid_body_id: int) -> None:
    root = Path(resolve_iii_config_dir())
    backup = root.parent / f"{root.name}.before-opti-track-rehearsal"
    if backup.exists():
        # A rehearsal's leftover scope; the host's own is already set aside.
        remove_scope(root)
    else:
        backup.mkdir(parents=True)
        for relative in SCOPE:
            if (root / relative).exists():
                (backup / relative).parent.mkdir(parents=True, exist_ok=True)
                shutil.move(root / relative, backup / relative)
    seed_runtime_configuration(PROFILE)
    calibration = rehearsal_calibration_file()
    write_calibration(calibration, StoredCalibration(
        rigid_body_id=rigid_body_id, roll_deg=0.0, pitch_deg=0.0, yaw_deg=0.0, source="rehearsal",
        note="the simulated lab gateway publishes the vehicle's own axes",
    ))
    print(f"installed opti_track default; identity calibration of rigid body {rigid_body_id}:")
    print(calibration)


def restore() -> None:
    calibration = rehearsal_calibration_file()
    if calibration.parent.is_dir():
        shutil.rmtree(calibration.parent)
    root = Path(resolve_iii_config_dir())
    backup = root.parent / f"{root.name}.before-opti-track-rehearsal"
    if not backup.exists():
        return
    remove_scope(root)
    for relative in SCOPE:
        if (backup / relative).exists():
            (root / relative).parent.mkdir(parents=True, exist_ok=True)
            shutil.move(backup / relative, root / relative)
    shutil.rmtree(backup)


if __name__ == "__main__":
    if sys.argv[1:2] == ["prepare"] and len(sys.argv) == 3:
        prepare(int(sys.argv[2]))
    elif sys.argv[1:] == ["restore"]:
        restore()
    else:
        sys.exit(__doc__)
