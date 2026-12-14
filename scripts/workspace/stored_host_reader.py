"""This computer's stored runtime host for the workspace scripts.

The scripts take the Pi's host from an explicit selection (``--host``,
``III_HIL_PI_ENDPOINT``), else from the host stored with ``iii host set``
(``~/.config/iii/host.json``), read here with the reader the CLI and the GUI
use (``iii_drone_contracts/stored_host.py``, standard library only). There is
no built-in name: without a host, :func:`stored_host` returns None and the
caller says that no host is set.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
import sys
from typing import Any

WORKSPACE = Path(__file__).resolve().parents[2]
READER = WORKSPACE / "src/III-Drone-Contracts/iii_drone_contracts/stored_host.py"
NO_HOST = "no Pi host is set: store it with 'iii host set <pi>' or pass --host <pi>"


def _reader() -> Any:
    name = "iii_drone_contracts.stored_host"
    module = sys.modules.get(name)
    if module is None:
        spec = importlib.util.spec_from_file_location(name, READER)
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return module


def resolve() -> dict[str, Any]:
    """``{host, source, file, error}`` (``iii_drone_contracts.stored_host.resolve``)."""
    return _reader().resolve()


def stored_host() -> str | None:
    """The stored host, or None when none is stored or the file cannot be used."""
    return resolve()["host"]
