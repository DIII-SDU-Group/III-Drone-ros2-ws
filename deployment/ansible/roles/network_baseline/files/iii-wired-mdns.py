#!/usr/bin/python3
"""Publish the Pi's wired mDNS name on the workstation USB Ethernet link only.

Installed by `iii host provision` (roles/network_baseline) as
/usr/local/libexec/iii/iii-wired-mdns and run by iii-wired-mdns.service.

Avahi publishes the host name (iii.local) on every interface. This adds one
more name, iii-wired.local, as an A record scoped to each interface whose name
matches the workstation link (USB Ethernet adapters, enx*), with that
interface's IPv4 addresses. A ground computer on that cable resolves it; one on
Wi-Fi does not. `avahi-publish -a` cannot do this, since it publishes on every
interface; the Avahi D-Bus API takes the interface index.

The record follows the link: it is published while the interface is up with
carrier and has an IPv4 address, updated when the address changes and
withdrawn (an mDNS goodbye) when the link goes down or the adapter is removed.
Netlink events from `ip monitor` wake the loop; it also re-checks every
RECHECK_SECONDS. A lost Avahi connection (avahi-daemon restarted) ends the
process with an error and systemd restarts it.

No reverse (PTR) record is published: Avahi already maps the address back to
iii.local, and a second PTR would collide with it.
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import os
import select
import subprocess
import sys
import time
from typing import Callable, Mapping


AVAHI_SERVICE = "org.freedesktop.Avahi"
AVAHI_SERVER_INTERFACE = "org.freedesktop.Avahi.Server"
AVAHI_ENTRY_GROUP_INTERFACE = "org.freedesktop.Avahi.EntryGroup"
# avahi-common/address.h and defs.h.
AVAHI_PROTO_UNSPEC = -1
AVAHI_PUBLISH_NO_REVERSE = 16
AVAHI_SERVER_RUNNING = 2
AVAHI_ENTRY_GROUP_COLLISION = 3
AVAHI_ENTRY_GROUP_FAILURE = 4

RECHECK_SECONDS = 30.0
# Netlink events come in bursts (link up, then addresses); publish once after.
SETTLE_SECONDS = 0.5
IP = "/usr/sbin/ip"

# {interface index: (interface name, IPv4 addresses)}
Records = Mapping[int, tuple[str, tuple[str, ...]]]


def log(message: str) -> None:
    print(message, flush=True)


def wired_records(pattern: str, ip_json: str) -> dict[int, tuple[str, tuple[str, ...]]]:
    """The addresses to publish, from `ip -j -4 address show` output.

    Only interfaces matching ``pattern`` that are up with carrier and have a
    global IPv4 address; a link that is down publishes nothing.
    """

    records: dict[int, tuple[str, tuple[str, ...]]] = {}
    for link in json.loads(ip_json or "[]"):
        name = str(link.get("ifname", ""))
        if not fnmatch.fnmatchcase(name, pattern):
            continue
        if link.get("operstate") != "UP" or "LOWER_UP" not in link.get("flags", []):
            continue
        addresses = tuple(sorted(
            str(entry["local"])
            for entry in link.get("addr_info", [])
            if entry.get("family") == "inet" and entry.get("scope") == "global" and entry.get("local")
        ))
        if addresses:
            records[int(link["ifindex"])] = (name, addresses)
    return records


def read_records(pattern: str) -> dict[int, tuple[str, tuple[str, ...]]]:
    completed = subprocess.run(
        [IP, "-j", "-4", "address", "show"], capture_output=True, text=True, check=True
    )
    return wired_records(pattern, completed.stdout)


def describe(records: Records) -> str:
    if not records:
        return "nothing (no matching link is up with an IPv4 address)"
    return ", ".join(f"{', '.join(addresses)} on {name}" for name, addresses in records.values())


class Publisher:
    """One Avahi entry group holding the name's interface-scoped A records."""

    def __init__(
        self,
        name: str,
        server,
        group_factory: Callable[[object], object],
        int32: Callable[[int], object] = int,
        uint32: Callable[[int], object] = int,
    ):
        self.name = name
        self.server = server
        self.group = group_factory(server.EntryGroupNew())
        # D-Bus argument types of AddAddress (interface and protocol are
        # int32, flags uint32).
        self.int32 = int32
        self.uint32 = uint32
        self.published: dict[int, tuple[str, tuple[str, ...]]] | None = None

    def server_running(self) -> bool:
        return int(self.server.GetState()) == AVAHI_SERVER_RUNNING

    def healthy(self) -> bool:
        return int(self.group.GetState()) not in (AVAHI_ENTRY_GROUP_COLLISION, AVAHI_ENTRY_GROUP_FAILURE)

    def publish(self, records: Records) -> bool:
        """Make the published records equal ``records``; True when they changed."""

        records = dict(records)
        if records == self.published:
            if self.healthy():
                return False
            log(f"{self.name}: name collision or Avahi failure; publishing again")
        # Reset withdraws the old records (goodbye) before the new ones.
        self.group.Reset()
        for index, (_, addresses) in sorted(records.items()):
            for address in addresses:
                self.group.AddAddress(
                    self.int32(index),
                    self.int32(AVAHI_PROTO_UNSPEC),
                    self.uint32(AVAHI_PUBLISH_NO_REVERSE),
                    self.name,
                    address,
                )
        if records:
            self.group.Commit()
        self.published = records
        log(f"{self.name}: publishing {describe(records)}")
        return True


def _avahi_publisher(name: str) -> Publisher:
    import dbus  # python3-dbus; imported here so the tests run without it

    bus = dbus.SystemBus()
    server = dbus.Interface(bus.get_object(AVAHI_SERVICE, "/"), AVAHI_SERVER_INTERFACE)

    def group(path):
        return dbus.Interface(bus.get_object(AVAHI_SERVICE, path), AVAHI_ENTRY_GROUP_INTERFACE)

    return Publisher(name, server, group, dbus.Int32, dbus.UInt32)


def _drain(fd: int) -> None:
    """Consume pending monitor output; a closed monitor is an error."""

    while select.select([fd], [], [], 0)[0]:
        if not os.read(fd, 65536):
            raise RuntimeError("ip monitor ended")


def run(name: str, pattern: str) -> int:
    monitor = subprocess.Popen(
        [IP, "-o", "monitor", "link", "address"], stdout=subprocess.PIPE, bufsize=0
    )
    fd = monitor.stdout.fileno()
    publisher = _avahi_publisher(name)
    log(f"{name}: following interfaces {pattern}")
    while True:
        # Records added while Avahi is still probing its own host name could
        # collide; wait until it runs.
        while not publisher.server_running():
            time.sleep(1.0)
        publisher.publish(read_records(pattern))
        if select.select([fd], [], [], RECHECK_SECONDS)[0]:
            time.sleep(SETTLE_SECONDS)
            _drain(fd)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--name", required=True, help="mDNS name to publish, for example iii-wired.local")
    parser.add_argument("--interfaces", required=True, help="interface name pattern, for example 'enx*'")
    args = parser.parse_args(argv)
    try:
        return run(args.name, args.interfaces)
    except Exception as exc:  # noqa: BLE001 - systemd restarts the service
        log(f"{args.name}: stopped: {type(exc).__name__}: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
