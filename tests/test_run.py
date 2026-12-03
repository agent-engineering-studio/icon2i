from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import numpy as np
import pytest

from icon2i import HOUR, Icon2iError, Run
from tests.conftest import START, ramp, write_run

INSIDE = (15.25, 37.75)
OUTSIDE = (20.0, 45.0)


def test_times_come_from_the_bands(tmp_path: Path) -> None:
    run = Run(write_run(tmp_path / "anything.tif", ramp(6)))
    assert run.start == START
    assert run.times[0] == START and run.last == START + 6 * HOUR
    assert len(run.times) == 7 and run.shape == (10, 10)
    assert "6 hours" not in repr(run) and "7 hours" in repr(run)


def test_without_tags_the_name_says_the_run(tmp_path: Path) -> None:
    run = Run(write_run(tmp_path / "TOT_PREC_2026120212.tif", ramp(3), tags=False))
    assert run.start == START and run.last == START + 3 * HOUR


def test_without_tags_nor_name_it_says_so(tmp_path: Path) -> None:
    with pytest.raises(Icon2iError, match="no run time"):
        Run(write_run(tmp_path / "x.tif", ramp(2), tags=False))


def test_not_a_grib(tmp_path: Path) -> None:
    bad = tmp_path / "TOT_PREC_2026120212.grib"
    bad.write_text("<html>maintenance</html>")
    with pytest.raises(Icon2iError, match="not a readable"):
        Run(bad)


def test_the_rain_of_an_hour_is_the_difference_of_two_totals(tmp_path: Path) -> None:
    run = Run(write_run(tmp_path / "r.tif", ramp(6, 2.0)))
    hour = run.rain(START + 3 * HOUR)
    assert hour is not None and hour.window == HOUR and hour.lead == 3 * HOUR
    assert float(hour.data.max()) == pytest.approx(2.0)
    three = run.rain(START + 6 * HOUR, 3 * HOUR)
    assert three is not None and float(three.data.min()) == pytest.approx(6.0)
    total = run.total(START + 6 * HOUR)
    assert total is not None and total.window is None and float(total.data[0, 0]) == 12.0


def test_outside_the_run_there_is_no_rain_not_zero(tmp_path: Path) -> None:
    run = Run(write_run(tmp_path / "r.tif", ramp(3)))
    assert run.rain(START) is None  # the hour before the start
    assert run.rain(START + 4 * HOUR) is None  # after the last
    assert run.rain(START + 90 * timedelta(minutes=1)) is None  # not a whole hour
    assert run.total(START + 9 * HOUR) is None
    with pytest.raises(Icon2iError, match="longer than zero"):
        run.rain(START + HOUR, timedelta(0))


def test_a_total_that_goes_down_is_no_rain(tmp_path: Path) -> None:
    totals = [np.zeros((10, 10)), np.full((10, 10), 5.0), np.full((10, 10), 4.99)]
    run = Run(write_run(tmp_path / "r.tif", totals))
    hour = run.rain(START + 2 * HOUR)
    assert hour is not None and float(hour.data.min()) == 0.0


def test_nodata_is_not_known(tmp_path: Path) -> None:
    totals = ramp(2)
    totals[2][0, 0] = -9999.0
    run = Run(write_run(tmp_path / "r.tif", totals))
    hour = run.rain(START + 2 * HOUR)
    assert hour is not None and np.isnan(hour.data[0, 0])
    assert hour.sample([(15.05, 37.95)]) == [None]


def test_hourly_at_points_has_the_signature_of_the_radar(tmp_path: Path) -> None:
    run = Run(write_run(tmp_path / "r.tif", ramp(4, 1.5)))
    rain = run.hourly([INSIDE, OUTSIDE], START + HOUR, START + 3 * HOUR)
    assert list(rain) == [START + 2 * HOUR, START + 3 * HOUR]
    assert rain[START + 2 * HOUR] == [pytest.approx(1.5), None]
    assert [f.time for f in run.fields(START, START + 2 * HOUR)] == [START + HOUR, START + 2 * HOUR]
    assert run.fields(START + 10 * HOUR, START + 12 * HOUR) == []
    assert run.hourly([], START, START + HOUR) == {START + HOUR: []}
