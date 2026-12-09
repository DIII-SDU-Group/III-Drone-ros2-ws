"""Reading a flight record's rosbag(s) (needs a sourced ROS 2 workspace).

A flight is ``<flight>/rosbag``, ``rosbag_2``, ... (a recorder restart adds a
folder). Messages come back with their bag receive time in ns.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
from typing import Iterable, Iterator

import yaml


def bag_folders(flight: Path) -> list[Path]:
    def order(path: Path) -> int:
        match = re.fullmatch(r"rosbag(?:_(\d+))?", path.name)
        return int(match.group(1) or 1) if match else 0
    return sorted((p for p in Path(flight).iterdir() if p.is_dir() and re.fullmatch(r"rosbag(_\d+)?", p.name)),
                  key=order)


def topics(flight: Path) -> dict[str, tuple[str, int]]:
    """{topic: (type, message count)} over every bag folder (metadata.yaml)."""
    found: dict[str, tuple[str, int]] = {}
    for folder in bag_folders(flight):
        meta = folder / "metadata.yaml"
        if not meta.is_file():
            continue
        info = yaml.safe_load(meta.read_text())["rosbag2_bagfile_information"]
        for entry in info.get("topics_with_message_count", []):
            name = entry["topic_metadata"]["name"]
            kind = entry["topic_metadata"]["type"]
            count = int(entry.get("message_count", 0)) + found.get(name, ("", 0))[1]
            found[name] = (kind, count)
    return found


@dataclass
class Message:
    topic: str
    recv_ns: int
    msg: object


def read(flight: Path, wanted: Iterable[str]) -> Iterator[Message]:
    """Messages of the wanted topics, folder by folder, in bag order."""
    import rosbag2_py
    from rclpy.serialization import deserialize_message
    from rosidl_runtime_py.utilities import get_message

    wanted = list(wanted)
    for folder in bag_folders(flight):
        storage = "mcap" if any(folder.glob("*.mcap")) else "sqlite3"
        reader = rosbag2_py.SequentialReader()
        reader.open(rosbag2_py.StorageOptions(uri=str(folder), storage_id=storage),
                    rosbag2_py.ConverterOptions("", ""))
        types = {t.name: t.type for t in reader.get_all_topics_and_types()}
        present = [t for t in wanted if t in types]
        if not present:
            continue
        reader.set_filter(rosbag2_py.StorageFilter(topics=present))
        classes = {t: get_message(types[t]) for t in present}
        while reader.has_next():
            topic, data, recv_ns = reader.read_next()
            yield Message(topic, int(recv_ns), deserialize_message(data, classes[topic]))
