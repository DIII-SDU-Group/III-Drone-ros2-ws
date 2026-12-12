# Developer Field Host Provisioning

The Raspberry Pi is provisioned as a normal editable development host.

1. Flash the prepared Ubuntu Raspberry Pi image once with
   `iii host image write --image <ubuntu-raspi-image> --device <sd-card>`.
   Its default first-boot seed creates the normal `iii` account, installs this
   computer's SSH key, grants passwordless sudo, and gives the Pi's USB
   Ethernet adapter its one address, `10.42.0.15/24`, for the direct
   workstation link (see [Workstation link and `iii-wired.local`](#workstation-link-and-iii-wiredlocal)).
2. Connect with `iii@iii.local` when name resolution is available. The `iii`
   commands remember the address `iii.local` last resolved to and use it, with
   a note, when mDNS does not answer (see
   [When `iii.local` does not resolve](ground-computer-installation.md#when-iiilocal-does-not-resolve)).
   On the workstation cable the Pi is also `iii-wired.local`, and
   `iii@10.42.0.15` always works there. The ground computer's end of the cable
   is `10.42.0.1/24`: NetworkManager's "Shared to other computers", or that
   address set by hand.
3. From this workspace, run:

   ```bash
   python3 scripts/install_gc.py --profile dev
   iii host provision --host <pi-host-or-ip> --profile hil
   ```

   Install the native host CLI, GUI, and pinned QGroundControl once per
   checkout as described in the [ground-computer install guide](ground-computer-installation.md).
   Use `--profile deploy` for a field ground computer. The installer does not
   deploy to or start the Pi.

4. Deploy the workspace directly:

   ```bash
   iii deploy dev --host <pi-host-or-ip> --build --restart
   ```

   The build runs on the workstation in the pinned ARM64 cross-builder. It
   also builds the Pi's Micro XRCE-DDS agent against the pinned ARM64
   Fast-DDS sysroot. It synchronizes the resulting install tree to the Pi;
   no compiler or colcon build is run on the Pi.

5. For the HIL profile, inspect the dedicated Pi--PX4 link before starting a
   test:

   ```bash
   iii px4 inspect --host <pi-host-or-ip>
   ```

   A ready HIL host reports the Pi address `10.41.10.1/24`, a route to the PX4
   peer at `10.41.10.2` through `eth0`, and UDP listeners for DDS `8889` and
   MAVLink `14542`. The command is read-only; it never arms the vehicle or
   changes PX4.

The provisioner creates `/home/iii/ws`, grants `iii` passwordless sudo, enables
normal interactive SSH capabilities, configures the Pi--PX4 Ethernet link, and
installs unsandboxed systemd units that run the workspace after it has been
built.  It does not need a receiver bundle, signing key, trust store,
enrollment file, runtime token, immutable release, or finalization pass.

For every profile it also writes the stack's ROS 2 domain (`--ros-domain-id`,
default 42) and Fast DDS settings into `/etc/iii/runtime.env`; the flight
controller's `UXRCE_DDS_DOM_ID` must equal that domain.

## No automatic package updates

Provisioning turns off automatic package updates on the aircraft host
(`roles/update_policy`, tag `updates`). On 2026-11-26 Ubuntu's
unattended-upgrades installed library updates during a HIL mission and
needrestart then restarted `iii-system-daemon.service`, which stopped and
restarted the whole III runtime mid-flight. The role:

- sets APT's periodic refresh and unattended upgrades to off in
  `/etc/apt/apt.conf.d/99-iii-no-automatic-updates`;
- stops, disables and masks `apt-daily.timer`, `apt-daily-upgrade.timer`,
  their services and `unattended-upgrades.service`;
- sets needrestart to list only (`/etc/needrestart/conf.d/90-iii-list-only.conf`),
  so no package operation restarts a service by itself.

Packages change only when an operator runs `apt` or `iii host provision`
deliberately, with the aircraft on the ground; restart the runtime afterwards
with `iii deploy dev --restart` or a reboot. The host health check fails while
any of those units is not masked.

To apply only this policy to a host whose runtime must keep running (it does
not restart the daemon or the Runtime API):

```bash
ANSIBLE_CONFIG=deployment/ansible/ansible.cfg ansible-playbook -i <pi-host-or-ip>, -u iii --become \
  deployment/ansible/playbooks/aircraft-converge.yml -e iii_profile=<profile> --tags updates
```

## Switching profiles

`iii host provision --host <pi> --profile hil|opti_track|real` is how the Pi
changes profile, and the only place a profile is chosen: every other command
reads the profile provisioned on the Pi. A successful run also stores `<pi>`
as this computer's host (`iii host show`), so later commands need no `--host`
([the runtime host and its profile](ground-computer-installation.md#the-runtime-host-and-its-profile)).
Before Ansible runs it resets the mission selection stored on the Pi to the
profile default ([mission selection](mission-and-behavior-layer.md#mission-selection));
when the reset fails, provisioning stops before it changes anything else.
It ends by restarting the system daemon and the Runtime API,
so the new profile is live when it returns; no deployment is needed unless the
code changed. The restarted daemon boots III in the new profile by itself
(never the stack; [auto-boot](supervision-and-process-management.md#8-auto-boot))
and provisioning waits for that boot and reports it (a boot that fails ends the
run with a warning and the reason; a deferred Wi-Fi switch skips the wait). Afterwards bring the flight controller to the same profile with
`iii px4 param-baseline --profile <profile>`
(see [PX4 parameter baselines](px4-parameter-baselines.md)).

## Fast re-provisioning and `--full`

A run on a provisioned Pi, such as a profile switch, does only what changes.
`roles/apt_baseline` first reads, without changing anything, the installed
packages (`dpkg-query`) and the configured package sources (`apt-get
indextargets` and `/etc/apt/sources.list.d/ros2.sources`). It then:

- skips all package work when every package is installed and both the Ubuntu
  universe component (in every Ubuntu suite) and the official ROS source are
  configured: no `apt update`, no GitHub lookup of the ROS source release, no
  install step. The run prints which case applies;
- otherwise does only the missing part: adds universe or the ROS source when
  absent, refreshes the indexes once (always after a source change, else when
  older than an hour) and installs the missing packages.

Installed packages are never upgraded, with or without `--full`. Retired files
and units are removed, and the automatic update units read, in one SSH round
trip each, and facts are gathered once with only the subsets the roles read.

Everything that depends on the profile still converges on every run: the
Wi-Fi slot and the deferred Wi-Fi switch, the PX4 link endpoint in
`/etc/iii/runtime.env` (the PX4 link restarts only when that file or its unit
changed), the ROS domain overrides, the daemon and Runtime API restart, host
health, and this computer's GUI pin.

```bash
iii host provision --host <pi> --profile opti_track --full
```

`--full` runs every package step regardless: it enables universe again,
reinstalls the newest official ROS source package (for example after a ROS
signing-key rotation), refreshes the indexes and checks every package. Use it
when `apt` on the Pi reports a stale or broken source; a first provision of a
freshly flashed Pi does all of this without the option. The run summary names
the slowest tasks.

## Workstation link and `iii-wired.local`

The ground computer reaches the Pi by Ethernet through a USB Ethernet adapter
on the Pi (an ASIX AX88179, `enx806d97376322`). The ground computer shares its
connection on that cable (NetworkManager "Shared to other computers",
`10.42.0.1/24`).

**One address.** Provisioning gives the adapter exactly one IPv4 address,
static `10.42.0.15/24`, and no DHCP client, in its own root-only netplan file
`/etc/netplan/70-iii-workstation.yaml` (variables `iii_workstation_*` in
`deployment/ansible/vars/raspberry-pi-5-noble-arm64.yml`):

- It matches any USB Ethernet adapter by name (`enx*`: Ubuntu names every USB
  Ethernet adapter `enx<MAC>`), not one MAC address or driver, so a
  replacement adapter works unchanged. Do not plug in two at once.
- The ground computer's shared connection stays the Pi's default route
  (metric 100, behind Wi-Fi's 50) and DNS server, so the Pi keeps reaching the
  internet through the ground computer without a DHCP lease.
- The address is static because the documentation, recovery commands and HIL
  configuration use `10.42.0.15`. It also works when the ground computer sets
  `10.42.0.1/24` by hand and serves no DHCP, and switching to it keeps the
  address a session to `10.42.0.15` already uses. The Pi no longer takes a DHCP
  address on that adapter, so on a router's LAN use Wi-Fi.

Images seeded before 2026-12-09 configured this link in cloud-init's
`/etc/netplan/50-cloud-init.yaml` as static `10.42.0.15` **and** DHCP. The
shared connection then leased the Pi a second address (`10.42.0.51`), and
`iii.local` could resolve to either one. Provisioning takes the link over from
cloud-init: it installs `70-iii-workstation.yaml` under the same netplan ID
(`workstation-usb-ethernet`), turns cloud-init's network configuration off
(`/etc/cloud/cloud.cfg.d/99-iii-disable-network-config.cfg`), and moves
`50-cloud-init.yaml` to `/etc/iii/netplan-retired/` (root-only). Newly written
images (`iii host image write`) seed the same single address.

**Applied after the session.** Provisioning runs over Ethernet (see the
[vehicle gate](#vehicle-gate)), which is this link, and the session may use
the DHCP address the change removes. A change to this link is therefore always
deferred, like a Wi-Fi switch over Wi-Fi: every task runs first (the PX4
link, the daemon and Runtime API restarts, host health), then a transient
systemd timer (`iii-network-switch-<epoch>`) runs `netplan apply` about 15 s
after the run. The summary says so (`III_DEVELOPER_HOST_NETWORK_SWITCH_DEFERRED`).
`10.42.0.15` stays on the adapter throughout. The DHCP address and its route
are dropped. A run that leaves nothing to change applies nothing.

**`iii-wired.local`.** On that cable the Pi also answers to `iii-wired.local`
with the link's address. `iii.local` stays Avahi's host name on every
interface (Ethernet and Wi-Fi). `iii-wired-mdns.service` publishes the name
through Avahi's D-Bus API (`/usr/local/libexec/iii/iii-wired-mdns`):

- one A record, scoped to the adapter's interface, so a computer on Wi-Fi
  never resolves it to an address it cannot reach. There is no reverse record,
  since `10.42.0.15` maps back to `iii.local`. `avahi-publish -a` cannot scope
  a record to an interface, so it is not used.
- It follows the link through netlink events: the record is published while
  the adapter is up with carrier and has an address, updated when the address
  changes, and withdrawn (an mDNS goodbye) when the cable is pulled or the
  adapter is removed.
- It runs after `avahi-daemon.service` and is stopped and restarted with it.
  It restarts on failure (`Restart=always`), runs as a dynamic unprivileged
  user, and is enabled at boot.

Use it to make a command take the cable while the Pi is also on Wi-Fi, for
example `iii host inspect --host iii-wired.local`. The `iii` commands resolve
and remember it like `iii.local`. SSH keeps host keys per name, so the first
SSH to `iii-wired.local` asks to confirm the Pi's key (the same key as
`iii.local`).

**Ground computer.** Resolving `.local` names needs Avahi and nss-mdns
(`avahi-daemon` and `libnss-mdns`, Ubuntu's default). `/etc/nsswitch.conf`
must list `mdns4_minimal [NOTFOUND=return]` before `dns` on its `hosts:` line.
mDNS (UDP 5353) must be allowed on the shared interface. Avahi queries every
interface, including the shared cable, so nothing is configured per interface.
Check from the ground computer:

```bash
getent ahostsv4 iii-wired.local    # 10.42.0.15
ping -c 3 iii-wired.local
```

**Check after provisioning.** About 15 s after the run:

```bash
iii host inspect --host iii-wired.local   # the enx* line lists only 10.42.0.15/24
ssh iii@10.42.0.15 'ip -4 addr show; systemctl is-active iii-wired-mdns.service'
```

## OptiTrack rigid-body ID

`opti_track` also needs the aircraft's Motive rigid-body ID for the pose
relay. It is a host setting, not a managed parameter: give it once,

```bash
iii host provision --host <pi> --profile opti_track --opti-track-rigid-body-id 10
```

and provisioning stores it as `III_OPTI_TRACK_RIGID_BODY_ID` in
`/etc/iii/opti_track.env`, which the system daemon (and so the relay, a
boot-level entity) and the Runtime API read. Later runs keep it; the option
replaces it. An `opti_track` run is refused, before anything changes, while
the Pi has none stored and the option is not given. Other relay settings
(`III_OPTI_TRACK_*`, see
[OptiTrack lab readiness](opti-track-lab-readiness.md#how-the-aircraft-uses-motion-capture))
may be added to that file by hand; provisioning keeps them.

## Wi-Fi client per profile

`real` and `opti_track` require a Wi-Fi client, and each keeps its own on the
Pi. Give the network once:

```bash
iii host provision --host <pi> --profile opti_track \
  --wifi-ssid OptiTrack_5G --wifi-psk-file ~/.config/iii/optitrack-wifi.psk --wifi-country DK \
  --wifi-hidden
```

`--wifi-hidden` is for a network that does not broadcast its SSID, such as the
OptiTrack lab's: the Pi then probes for it by name. Without it the Pi never
finds a hidden network. A client stored without the flag has to be given again
with it.

Later runs of `iii host provision --profile opti_track` need no Wi-Fi options:
they activate that profile's stored client again. `--wifi-ssid` replaces the
stored client of the profile being provisioned. Provisioning one of these
profiles without a stored client and without `--wifi-ssid` is refused. For
`hil` the Wi-Fi client is optional: `--wifi-ssid` sets it, `--remove-wifi`
removes it, and without either the active client stays as it is. See
[Pi, PX4, and HIL links](deployment-hardware-roles.md).

When the run changes the active Wi-Fi client while this computer reaches the Pi
over that Wi-Fi (for example `--profile real` from the OptiTrack lab network),
the Pi does not switch mid-run, which would cut the provisioning session. It
finishes every task (the PX4 link, the daemon and Runtime API restarts, host
health) and then switches about 15 s after the run. `iii host provision` says so
in its summary and a note: connect this computer to the new network and find the
Pi at `iii.local` or in that network's client list; the remembered fallback
address belongs to the old network. On a Pi already on `real` or
`opti_track` such a run over Wi-Fi needs `--force` (see the
[vehicle gate](#vehicle-gate)). Over the workstation USB Ethernet link a
Wi-Fi switch happens during the run, as before. A change to the workstation
link itself is always deferred (see
[Workstation link and `iii-wired.local`](#workstation-link-and-iii-wiredlocal)).
If a run fails after it deferred a switch, the next run defers it again. Each run uses its own SSH
connection sockets, so a connection left from an earlier or interrupted run to
the old network is never reused.

## Vehicle gate

`iii host provision`, `iii deploy dev` (every run, including a `--path`-only
sync) and `iii deploy missions` restart the system daemon and the Runtime API,
which stops a running aircraft system. They are therefore allowed only while
the aircraft is provably disarmed and landed and while the SSH session to the
Pi runs over Ethernet:

- A Pi without a provisioned profile, and a Pi on `hil` (which flies the
  simulated PX4 without a propulsion battery), pass both rules: there is no
  aircraft whose runtime a restart could take away in flight.
- A Pi on `real` or `opti_track` (or an unknown profile) must report a fresh
  disarmed and landed vehicle state through its Runtime API, and the session
  must reach it over Ethernet.
- The Pi decides the link itself, in the SSH round trip that reads its
  profile: it takes the session's client address from `SSH_CONNECTION` and
  runs `ip -o route get <client>` to find the interface it answers on.
  Ethernet is a physical, non-wireless interface: the onboard port, the USB
  Ethernet adapter, or a USB-gadget link. Loopback (the CLI on the Pi itself)
  passes. Wi-Fi (`/sys/class/net/<dev>/wireless`, or a `wl*` name), cellular,
  a tunnel, a bridge, and a route the Pi cannot read do not. A refusal names
  the interface and its type, for example
  `the session to the Pi runs over wlan0 (Wi-Fi), not Ethernet`.
- `--force` proceeds when the session is not Ethernet, when the vehicle state
  cannot be read (for example with the flight controller unpowered on the
  bench), or when a PX4 log download would be cut. It never overrides an
  aircraft reported armed or in flight. A forced run ends with outcome
  `warning` (exit code 10) and a `III_VEHICLE_GATE_FORCED` warning naming what
  was overridden.

Every result reports the session link: a `III_VEHICLE_GATE_LINK` note
(`session to the Pi: enx806d97376322 (USB Ethernet adapter, driver
ax88179_178a)`) and, in the JSON payload, `vehicle_gate.link` with `kind`
(`ethernet`, `usb-gadget`, `loopback`, `wireless`, `virtual` or `unknown`),
`interface`, `detail`, `ethernet`, `client` and `route`, next to
`ethernet_required`, `forced` and `problems`. The `iii deploy dev` receipt
keeps the same `vehicle_gate` object.

The cross-deployed Pi runtime intentionally skips the desktop-only
`iii_drone_simulation` package and build-only sample packages. HIL sensor and
transform peers are workstation-owned, so installing Gazebo on the aircraft
would add a large, unused dependency without improving HIL coverage.

`iii deploy dev --dry-run` shows the exact SSH and rsync commands.  Use
`--mirror` only when deliberately removing remote files absent locally. Every
deployment ends by restarting the system daemon and the Runtime API (`--restart`
is accepted and no longer needed). The daemon then boots III by itself and the
deployment waits for that and reports it; the stack stays stopped until `iii
system start` (see [build and environments](build-and-environments.md)).

The deployment path never arms the vehicle or writes PX4 firmware or parameters.
It never powers off the Pi. Rebooting is allowed when required; normal edits,
builds, and runtime restarts happen online.

Before the first physical-PX4 HIL validation, apply the explicit
[PX4 HIL Ethernet Baseline](px4-hil-ethernet-baseline.md) with
`iii px4 param-baseline --profile hil`. This is a separate PX4 operation and
is not performed by provisioning or developer deployment.
