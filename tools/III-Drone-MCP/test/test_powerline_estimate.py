from types import SimpleNamespace

from iii_drone_mcp.agent_tools import HELD_POWERLINE_ESTIMATES, powerline_estimate_label


def test_held_powerline_estimates_are_no_detection():
    # Powerline.estimate: 0 unspecified, 1 measured, 2 predicted, 3 frozen, 4 none.
    assert powerline_estimate_label(SimpleNamespace(estimate=1)) == "measured"
    assert powerline_estimate_label(SimpleNamespace(estimate=3)) == "frozen"
    assert powerline_estimate_label(SimpleNamespace(estimate=9)) == "unknown (9)"
    # Recordings and publishers without the field.
    assert powerline_estimate_label(SimpleNamespace(lines=[])) == "unspecified"
    assert {powerline_estimate_label(SimpleNamespace(estimate=v)) for v in (2, 3, 4)} == HELD_POWERLINE_ESTIMATES
    assert "measured" not in HELD_POWERLINE_ESTIMATES and "unspecified" not in HELD_POWERLINE_ESTIMATES
