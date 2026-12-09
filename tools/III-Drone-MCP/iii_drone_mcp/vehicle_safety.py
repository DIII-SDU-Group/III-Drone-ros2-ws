"""Agent-side refusals that keep a perched aircraft on its cable.

The magnetic charger gripper holds a perched aircraft on a power line while it
hangs disarmed. Two rules protect it: the gripper is never opened unless the
aircraft flies with upward thrust (enforced by the charger/gripper node), and
the aircraft is never disarmed with the gripper open, neither in the air nor
on the cable.

The MCP reaches PX4 directly (``/fmu/in/vehicle_command``, MAVSDK) and the
mission executor, bypassing III's own gates, so it refuses here:

- a forced disarm (``mission.executor_action`` ``force_disarm``, ``px4
  disarm_direct`` ``force``) unless the runtime is provably a simulated one
  (``sim`` or ``hil``): PX4 then skips its landed check, which is what keeps a
  flying aircraft armed;
- any direct PX4 disarm (``px4 disarm``, ``px4 disarm_direct``) outside
  ``sim``/``hil`` while Core's combined drone awareness reports the aircraft
  on the cable without a latched gripper, or cannot be read;
- a forced arm (``px4 arm_direct`` ``force``) and any PX4 parameter write
  (``px4 set_param``) unless the runtime is provably a simulated one: on a
  real aircraft PX4 parameters change only through ``iii px4 param-baseline``;
- a configuration write (``configuration set``, ``configuration load``)
  unless the runtime is provably a simulated one: the MCP calls the
  configuration server's services directly, past the Runtime API's
  permission gate (boot-only values disarmed and landed only, live values in
  PX4 Hold or on the ground) that the GUI and ``iii`` go through; the server
  itself holds arming around every write, whoever calls it;
- a ROS service call into the charger/gripper node's namespace through the
  generic service tools (its OPEN and bench-open services have their own
  tools and gates; the bench override is CLI-only, interactive).

The runtime profile comes from the Runtime API's public ``/identity``
(``III_RUNTIME_API_URL``, else ``127.0.0.1:8765``), cross-checked with
``III_SYSTEM_PROFILE``. The MCP's devcontainer sources the dev environment
even when its ROS graph reaches a real aircraft, so the environment alone never
proves a simulation; an unreadable identity counts as a real aircraft.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import os
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


SIMULATED_PROFILES = frozenset({"sim", "hil"})
GRIPPER_SERVICE_NAMESPACE = "/payload/charger_gripper/"

# CombinedDroneAwareness.drone_location
DRONE_LOCATION_UNKNOWN = 0
DRONE_LOCATION_ON_GROUND = 1
DRONE_LOCATION_IN_FLIGHT = 2
DRONE_LOCATION_ON_CABLE = 3
_LOCATION_NAMES = {
    DRONE_LOCATION_UNKNOWN: "unknown",
    DRONE_LOCATION_ON_GROUND: "on the ground",
    DRONE_LOCATION_IN_FLIGHT: "in flight",
    DRONE_LOCATION_ON_CABLE: "on the cable",
}


def normalize_profile(value: Any) -> str | None:
    text = str(value or "").strip().lower()
    if not text:
        return None
    return {"simulation": "sim", "optitrack": "opti_track"}.get(text, text)


def runtime_api_url() -> str:
    url = os.environ.get("III_RUNTIME_API_URL")
    if url:
        return url.rstrip("/")
    return f"http://127.0.0.1:{os.environ.get('III_RUNTIME_API_PORT', '8765')}"


@dataclass(frozen=True)
class ProfileEvidence:
    """What says which runtime (and so which aircraft) the MCP acts on."""

    api_url: str
    api_profile: str | None
    api_error: str | None
    env_profile: str | None

    @property
    def simulated(self) -> bool:
        """Provably SIM or HIL: the Runtime API says so and nothing disagrees."""
        return self.api_profile in SIMULATED_PROFILES and (
            self.env_profile is None or self.env_profile in SIMULATED_PROFILES
        )

    @property
    def profile(self) -> str | None:
        return self.api_profile

    def describe(self) -> str:
        if self.api_profile is None:
            where = f"the Runtime API's identity at {self.api_url} could not be read"
            where += f" ({self.api_error})" if self.api_error else ""
            return where + ", so the aircraft may be real"
        text = f"the Runtime API at {self.api_url} reports profile {self.api_profile}"
        if self.env_profile is not None and self.env_profile != self.api_profile:
            text += f" and III_SYSTEM_PROFILE is {self.env_profile}"
        return text

    def as_dict(self) -> dict[str, Any]:
        return {
            "runtime_api_url": self.api_url,
            "runtime_api_profile": self.api_profile,
            "runtime_api_error": self.api_error,
            "environment_profile": self.env_profile,
            "simulated": self.simulated,
        }


def read_profile_evidence(
    *,
    url: str | None = None,
    timeout_sec: float = 2.0,
    environment: dict[str, str] | None = None,
    fetch: Callable[[str, float], dict[str, Any]] | None = None,
) -> ProfileEvidence:
    env = os.environ if environment is None else environment
    base = (url or runtime_api_url()).rstrip("/")
    api_profile: str | None = None
    api_error: str | None = None
    try:
        identity = (fetch or _fetch_json)(f"{base}/identity", timeout_sec)
        api_profile = normalize_profile(identity.get("profile") if isinstance(identity, dict) else None)
        if api_profile is None:
            api_error = "the identity names no profile"
    except Exception as exc:  # noqa: BLE001 - any failure means unknown
        api_error = str(exc) or type(exc).__name__
    return ProfileEvidence(
        api_url=base,
        api_profile=api_profile,
        api_error=api_error,
        env_profile=normalize_profile(env.get("III_SYSTEM_PROFILE")),
    )


def _fetch_json(url: str, timeout_sec: float) -> dict[str, Any]:
    request = Request(url, headers={"Accept": "application/json"})
    try:
        with urlopen(request, timeout=timeout_sec) as response:
            body = response.read().decode("utf-8")
    except HTTPError as exc:
        raise RuntimeError(f"HTTP {exc.code}") from exc
    except (URLError, OSError) as exc:
        raise RuntimeError(str(getattr(exc, "reason", exc))) from exc
    value = json.loads(body) if body else {}
    if not isinstance(value, dict):
        raise RuntimeError("the identity is not a JSON object")
    return value


def forced_disarm_refusal(evidence: ProfileEvidence, action: str) -> str | None:
    """Why ``action`` (a forced disarm) is refused, or None in SIM/HIL."""
    if evidence.simulated:
        return None
    return (
        f"{action} refused: a forced disarm skips PX4's landed check and drops a flying "
        "or perched aircraft; the MCP sends it only to a simulated runtime (sim, hil), and "
        f"{evidence.describe()}"
    )


def simulated_only_refusal(evidence: ProfileEvidence, action: str, why: str) -> str | None:
    """Why ``action`` is refused outside a provably simulated runtime, or None."""
    if evidence.simulated:
        return None
    return (
        f"{action} refused: {why}; the MCP sends it only to a simulated runtime (sim, hil), and "
        f"{evidence.describe()}"
    )


FORCED_ARM_WHY = (
    "a forced arm skips PX4's preflight checks and III's arming gate (a perched aircraft, the "
    "Custom Operation left selected, the PX4 log download)"
)
CONFIGURATION_WRITE_WHY = (
    "on an aircraft, III parameters change through the GUI or `iii` (the Runtime API's permission "
    "gate: boot-only values only disarmed and landed, live values in PX4 Hold or on the ground), "
    "which the MCP's direct configuration-server calls would bypass"
)
SET_PARAM_WHY = (
    "on a real aircraft PX4 parameters change only through `iii px4 param-baseline --profile "
    "<profile>` (CLAUDE.md 7.2)"
)


def direct_disarm_refusal(evidence: ProfileEvidence, awareness: Any | None, action: str) -> str | None:
    """Why a direct (non-forced) PX4 disarm is refused, or None.

    Outside SIM/HIL, Core's combined drone awareness must say the aircraft is
    not on the cable, or on it with the gripper latched (a perched aircraft
    may disarm; one whose gripper is open would fall).
    """
    if evidence.simulated:
        return None
    if awareness is None:
        return (
            f"{action} refused: Core's combined drone awareness "
            "(/control/maneuver_controller/combined_drone_awareness) was not received, so the MCP "
            f"cannot tell whether the aircraft hangs on a cable with the gripper open; {evidence.describe()}"
        )
    try:
        location = int(getattr(awareness, "drone_location", DRONE_LOCATION_UNKNOWN))
    except (TypeError, ValueError):
        location = DRONE_LOCATION_UNKNOWN
    latched = getattr(awareness, "gripper_latched", None)
    if location == DRONE_LOCATION_ON_CABLE and latched is not True:
        return (
            f"{action} refused: Core reports the aircraft on the cable and the gripper not latched; "
            "disarming would drop it"
        )
    if location not in _LOCATION_NAMES or location == DRONE_LOCATION_UNKNOWN:
        return f"{action} refused: Core reports the aircraft's location unknown; {evidence.describe()}"
    return None


def awareness_summary(awareness: Any | None) -> dict[str, Any] | None:
    if awareness is None:
        return None
    try:
        location = int(getattr(awareness, "drone_location", DRONE_LOCATION_UNKNOWN))
    except (TypeError, ValueError):
        location = DRONE_LOCATION_UNKNOWN
    return {
        "drone_location": _LOCATION_NAMES.get(location, f"code {location}"),
        "armed": getattr(awareness, "armed", None),
        "gripper_latched": getattr(awareness, "gripper_latched", None),
        "on_cable_id": getattr(awareness, "on_cable_id", None),
    }


def service_call_refusal(service_name: str) -> str | None:
    """The generic service tools never reach the charger/gripper node."""
    name = "/" + str(service_name or "").strip().lstrip("/")
    if name.startswith(GRIPPER_SERVICE_NAMESPACE) or name.rstrip("/") == GRIPPER_SERVICE_NAMESPACE.rstrip("/"):
        return (
            f"{service_name} is the charger/gripper node's: the MCP opens or closes the gripper "
            "only with payload.gripper (through the node's OPEN gate), and the bench override "
            "is `iii payload gripper open --bench` at a terminal"
        )
    return None
