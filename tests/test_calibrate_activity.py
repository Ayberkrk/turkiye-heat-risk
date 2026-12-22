import importlib.util
from pathlib import Path

import numpy as np
import pytest

SPEC = importlib.util.spec_from_file_location(
    "calibrate_activity", Path(__file__).resolve().parent.parent / "tools" / "calibrate_activity.py")
calibrate = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(calibrate)


@pytest.mark.parametrize("share", [0.2, 0.75])
def test_known_share_and_elasticity_are_recovered(share):
    rng = np.random.default_rng(1)
    people, activity = rng.lognormal(9, 1, (2, 300))
    modes = np.eye(2)[rng.integers(0, 2, 300)]
    rides = modes @ [2.0, 3.0] + 0.6 * np.log((1 - share) * people + share * activity + 1) + rng.normal(0, 0.05, 300)
    found, coefficient = calibrate.fit_share(rides, people, activity, modes)
    assert found == pytest.approx(share, abs=0.04)
    assert coefficient == pytest.approx([2.0, 3.0, 0.6], abs=0.15)
    towns = rng.integers(0, 10, 300)
    assert calibrate.held_out_r2(rides, people, activity, modes, towns) > 0.9


def test_unrelated_ridership_has_no_predictive_power():
    rng = np.random.default_rng(2)
    people, activity = rng.lognormal(9, 1, (2, 200))
    r2 = calibrate.held_out_r2(rng.normal(8, 1, 200), people, activity, np.ones((200, 1)), rng.integers(0, 10, 200))
    assert r2 < 0.05


def test_entrances_share_a_station_name():
    assert len({calibrate._base_name(n) for n in ("Yenikapı", "Yenikapı-2", "Yenikapı Kuzey")}) == 1
