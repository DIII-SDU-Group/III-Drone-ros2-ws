# Pi, PX4, and HIL Links

The Pi uses its dedicated PX4 Ethernet connection at `10.41.10.1/24`; the PX4
endpoint is normally `10.41.10.2`.  The workstation--Pi link is separate and is
used for the HIL simulator and normal developer SSH.

These address assignments preserve a clear test topology. They do not impose
an access policy or firewall restriction. `iii px4 inspect --host <pi>`
confirms the Pi-side address and route plus the DDS and MAVLink listeners of
the profile provisioned on the Pi: UDP `8889`/`14542` for HIL and
`8888`/`14540` for real and OptiTrack. This inspection is read-only.

The Pi's USB Ethernet adapter has exactly one address, static
`10.42.0.15/24`, for the direct workstation link, and no DHCP client. The
workstation's end is `10.42.0.1/24` (NetworkManager "Shared to other
computers", or set by hand), which is also the Pi's default route behind
Wi-Fi and its DNS server. On that cable the Pi publishes the mDNS name
`iii-wired.local`; `iii.local` answers on every interface. See
[Workstation link and `iii-wired.local`](host-provisioning.md#workstation-link-and-iii-wiredlocal).

The PX4's Ethernet transport belongs to the profile's PX4 parameter baseline;
apply it with `iii px4 param-baseline --profile <profile>`
([PX4 parameter baselines](px4-parameter-baselines.md)) before expecting any
DDS or MAVLink packet from the PX4. On `real` and `opti_track` the Pi checks
the baseline before every system boot and start.

## Stack ROS domain

Provisioning writes one ROS 2 domain for the aircraft stack into
`/etc/iii/runtime.env` for every aircraft profile (`iii_ros_domain_id`, default
42, `iii host provision --ros-domain-id N`), together with Fast DDS over UDPv4.
The flight controller's `UXRCE_DDS_DOM_ID` must equal it; otherwise the agent
creates PX4's topics in a domain the stack does not see.

## Wi-Fi client

`iii host provision` manages one Wi-Fi client on `wlan0` in its own root-only
netplan file (`/etc/netplan/85-iii-wifi.yaml`). It does not change the PX4
Ethernet link or the workstation USB-Ethernet link. While associated, the
Wi-Fi owns the default route (route metric 50 against 100 for wired DHCP); out
of range it never delays boot. The passphrase comes from an owner-only file
outside the checkout or a prompt and is stored only on the Pi.

`real` and `opti_track` require a Wi-Fi client and each keep their own in a
root-only slot (`/etc/iii/wifi/<profile>.yaml`): the OptiTrack lab network for
`opti_track`, the ground station's network for `real`. Provisioning a profile
activates its slot, so switching profiles switches networks; `--wifi-ssid`
replaces the slot of the profile being provisioned. For `hil` the client is
optional (`--wifi-ssid` sets it, `--remove-wifi` removes it). Add
`--wifi-hidden` for a network that does not broadcast its SSID.

A changed Wi-Fi client normally takes effect during provisioning (`netplan
apply`). When the provisioning SSH session arrived on `wlan0`, or its interface
cannot be determined, the switch is deferred instead: the play finishes, then a
transient systemd timer (`iii-network-switch-<epoch>`) runs `netplan apply` about
15 s later, so the switch outlives the session. `netplan apply` applies every
file at once, so a PX4 Ethernet change in the same run waits with it. A marker
(`/run/iii-netplan-pending`) makes the next run defer again a switch that a
failed run deferred but never scheduled. A change to the workstation USB
Ethernet link is always deferred the same way.

## OptiTrack lab data flow

```text
Motive PC 192.168.10.3 --NatNet unicast--> lab gateway 192.168.10.1
                                            ROS domain 0: /body_splitter/body_<id>/pose
                                                  |
                                     Wi-Fi OptiTrack_5G (192.168.10.0/24)
                                                  |
drone Pi wlan0 --> opti_track_pose_relay --> /fmu/in/vehicle_visual_odometry (stack domain)
                                                  |
               micro_ros_agent UDP 8888 <-- eth0 10.41.10.1 <--> 10.41.10.2 PX4
ground computer (OptiTrack_5G) --SSH, Runtime API--> drone Pi
QGroundControl --telemetry radio--> PX4
```

The lab gateway owns the lab network (DHCP, NAT, internet). Only the relay's
motion-capture subscription joins the lab ROS domain; the stack and PX4 stay in
the provisioned stack domain. See [OptiTrack lab readiness](opti-track-lab-readiness.md)
for the lab facts, commissioning, and acceptance.
