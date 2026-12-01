# Ground Control And Operator Tools

Ground control installs on a normal Linux x86_64 workstation or field laptop.
[Install it from the same checkout](ground-computer-installation.md) with the
standalone `scripts/install_gc.py` script. That install supplies the GUI,
checkout-pinned QGroundControl v5.0.8, and a native `iii` command. QGroundControl
communicates directly with PX4. Native `iii` routes runtime commands to the
matching SIM devcontainer or a selected Pi over SSH; the Pi/runtime CLI then
uses its local daemon and Runtime API.

There is no receiver gateway, signed field bundle, trusted-signer store, release
cache, or special deployment account. The normal development loop is:

```bash
python3 scripts/install_gc.py --profile deploy
source setup/setup_field.bash
iii deploy dev --host iii.local --build --restart
iii gc start   # GUI at http://127.0.0.1:5173
iii host inspect --host iii.local
iii px4 inspect --host iii.local
```

For a fresh Pi, run `iii host provision --host iii.local` after it has network
access and a normal `iii` login. Use QGroundControl directly for PX4 firmware
and calibration work. The CLI's PX4 commands inspect the Pi's link to PX4
(`iii px4 inspect`), apply a profile's parameter baseline
(`iii px4 param-baseline`), and copy flight logs (`iii px4 log`).

## PX4 flight logs

`iii px4 log` copies PX4's flight logs through the aircraft's Pi, with no USB
cable: PX4 sends them to the Pi over the Ethernet link (about 850 kB/s, a 30 MB
log in about 35 s; the telemetry radio manages a few kB/s), and the Pi passes
them on over Wi-Fi.

```bash
iii px4 log list --host iii.local
```
```bash
iii px4 log pull --host iii.local
```

- `list` shows every log on PX4 by date, with its size and the matching file
  if it is already on this computer.
- `pull` copies every log that is not here yet into `px4-logs/` in the
  workspace (untracked). `--latest`, `--id N` (repeatable) and
  `--since YYYY-MM-DD` narrow the selection, `--repull` fetches a log again and
  `--dest DIR` writes elsewhere. Each log shows its progress from PX4 to the Pi
  and from the Pi to this computer, and is verified by size and SHA-256 before
  it is kept.
- A log counts as already pulled when a `.ulg` file in `px4-logs/` has exactly
  its size and a date within a day, so logs downloaded earlier with
  QGroundControl are recognised too.
- `pull` refuses unless the aircraft is disarmed and landed. It shares the
  Runtime API's MAVSDK connection, so the runtime keeps running.

No command here arms the vehicle or controls motors. Validate the selected
simulation, OptiTrack, HIL, or field setup separately before flight.
