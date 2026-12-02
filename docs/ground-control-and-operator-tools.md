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
(`iii px4 param-baseline`); PX4's flight logs arrive with the flight data (`iii flight-data`).

## Flight data

Every flight's rosbag, III logs and PX4 log(s) are kept together in one
record per flight, written on the Pi as it happens and pulled to this
computer: see [Flight data](flight-data.md) for the design. A flight runs from
III boot, or the previous flight's end, until the aircraft is disarmed with no
mission running (and not perched on a cable); flights without a takeoff are
kept but marked "not flown".

```bash
iii --runtime-target opti_track --host iii.local flight-data status
```
```bash
iii --runtime-target opti_track --host iii.local flight-data list
```
```bash
iii --runtime-target opti_track --host iii.local flight-data pull --latest
```

- `status`: the open flight, recording, PX4 link, the PX4 log download (file,
  progress, time left, older logs still to back-fill), auto stop, storage.
- `list`: one line per flight: length, flown or not, airborne time, missions,
  PX4 logs (staged or still downloading), size, and whether it is here.
- `info [flight]`: the record and its timeline as segments (ground before the
  first arm, airborne stretches, mission runs, custom operations, PX4 logs);
  the newest flown flight by default.
- `pull`: copies closed flights to the same path under `flight-data/` here;
  `--latest` the newest flown flight, `--all` includes not-flown ones,
  `--since`, `--repull`, `--dest`. A flight whose PX4 log is still downloading
  is pulled and says so; pull again later to complete it.
- `clear`: deletes flights on the Pi after one confirmation that names every
  flight not complete here; never the open flight. `--not-flown` only those.

At the end of a flight, on `real` and `opti_track`, the system daemon stops
III except its keep-running nodes and downloads the flight's PX4 log into it
(about 850 kB/s over the Pi's Ethernet link to PX4). While that download runs,
`iii system boot|start|restart|shutdown`, `iii deploy dev|missions`,
`iii host provision`, `iii px4 param-baseline` and a mission start wait for
it with a message; arming cancels it. The Pi keeps whole flights within
40 GB and at least 15 GB free (`III_FLIGHT_DATA_MAX_BYTES`,
`III_FLIGHT_DATA_MIN_FREE_BYTES` in `/etc/iii/runtime.env`).

- Log dates and names are PX4's clock, in UTC (PX4 has no time zone;
  `SDLOG_UTC_OFFSET` is 0), and the CLI shows them in UTC. With a GPS fix PX4
  takes the time from GPS. Without one, PX4 restores the time saved at its last
  power-off, so its clock falls behind by every power-off; the Runtime API on
  the Pi therefore sets PX4's clock from the Pi (see below).

### PX4 clock without GPS

On the `real` and `opti_track` profiles the Runtime API keeps PX4's real-time
clock on UTC when PX4 has no GPS time. Every 30 s (5 s after connecting) it
reads PX4's clock with `date -u` in the PX4 shell, and sets it with
`date -u -s` only when all of these hold: PX4 reports no GPS fix (with a fix
GPS owns the clock), the Pi's clock is synchronized (chrony settled), the
aircraft is disarmed, and PX4 is off by at least 5 s, the threshold PX4's own
GPS driver uses. Both sources are UTC, so a GPS fix arriving at the same moment
agrees within a second and neither undoes the other. It never touches PX4's
monotonic timestamps or the uXRCE-DDS time synchronization. The state is in the
vehicle status (`command_transport.px4_clock`), and each correction is an
operator event (`px4_clock`).

No command here arms the vehicle or controls motors. Validate the selected
simulation, OptiTrack, HIL, or field setup separately before flight.
