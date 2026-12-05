from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import numpy as np
import pytest

from icon2i import HOUR, Field, Icon2iError, Run
from tests.conftest import START, ramp, write_run

INSIDE = (15.25, 37.75)
OUTSIDE = (20.0, 45.0)


def test_times_come_from_the_bands(tmp_path: Path) -> None:
    run = Run(write_run(tmp_path / "anything.tif", ramp(6)))
    assert run.start == START
    assert run.times[0] == START and run.last == START + 6 * HOUR
    assert len(run.times) == 7 and run.shape == (10, 10)
    assert "6 hours" not in repr(run) and "7 hours" in repr(run)


def test_without_tags_the_name_says_the_run_only_if_asked(tmp_path: Path) -> None:
    file = write_run(tmp_path / "TOT_PREC_2026120212.tif", ramp(3), tags=False)
    with pytest.raises(Icon2iError, match="unverified=True"):
        Run(file)
    run = Run(file, unverified=True)
    assert run.start == START and run.last == START + 3 * HOUR
    assert not run.verified and run.status == "partial"  # 3 of the 72 hours


def test_without_tags_nor_name_it_says_so(tmp_path: Path) -> None:
    with pytest.raises(Icon2iError, match="no run time"):
        Run(write_run(tmp_path / "x.tif", ramp(2), tags=False), unverified=True)


def test_a_file_that_is_not_the_precipitation(tmp_path: Path) -> None:
    file = write_run(tmp_path / "t.tif", ramp(2), kind="T_2M")
    with pytest.raises(Icon2iError, match="does not say it is TOT_PREC"):
        Run(file)
    assert not Run(file, unverified=True).verified


def test_a_verified_run(tmp_path: Path) -> None:
    run = Run(write_run(tmp_path / "r.tif", ramp(72)))
    assert run.verified and run.status == "complete" and run.missing == []
    with pytest.raises(Icon2iError, match="tolerance"):
        Run(tmp_path / "r.tif", tolerance_mm=-1)


def test_a_partial_run_does_not_invent_hours(tmp_path: Path) -> None:
    run = Run(write_run(tmp_path / "r.tif", ramp(3), leads=[0, 1, 3, 4]))
    assert run.status == "partial" and START + 2 * HOUR in run.missing
    assert run.rain(START + 2 * HOUR) is None and run.rain(START + 3 * HOUR) is None
    assert run.hours(START, START + 4 * HOUR) == [START + HOUR, START + 4 * HOUR]
    rain = run.hourly([INSIDE], START, START + 4 * HOUR)
    assert list(rain) == [START + HOUR, START + 4 * HOUR]


def test_naive_times_are_refused(tmp_path: Path) -> None:
    run = Run(write_run(tmp_path / "r.tif", ramp(2)))
    naive = START.replace(tzinfo=None)
    for call in (
        lambda: run.rain(naive + HOUR),
        lambda: run.total(naive),
        lambda: run.hourly([INSIDE], naive, naive + HOUR),
    ):
        with pytest.raises(Icon2iError, match="naive"):
            call()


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


def test_a_total_that_goes_down_by_rounding_is_no_rain(tmp_path: Path) -> None:
    totals = [np.zeros((10, 10)), np.full((10, 10), 5.0), np.full((10, 10), 4.9961)]
    run = Run(write_run(tmp_path / "r.tif", totals))
    hour = run.rain(START + 2 * HOUR)
    assert hour is not None and float(hour.data.min()) == 0.0 and hour.resets == 0


def test_a_total_that_falls_is_not_known_not_zero(tmp_path: Path) -> None:
    reset = np.full((10, 10), 5.0)
    reset[0, 0] = 1.0  # a reset, or a broken total: not rounding
    totals = [np.zeros((10, 10)), np.full((10, 10), 5.0), reset]
    run = Run(write_run(tmp_path / "r.tif", totals))
    hour = run.rain(START + 2 * HOUR)
    assert hour is not None and hour.resets == 1
    assert np.isnan(hour.data[0, 0]) and float(hour.data[5, 5]) == 0.0
    assert hour.sample([(15.05, 37.95)]) == [None]
    loose = Run(tmp_path / "r.tif", tolerance_mm=10.0).rain(START + 2 * HOUR)
    assert loose is not None and loose.resets == 0 and float(loose.data[0, 0]) == 0.0


def test_infinity_is_not_a_value(tmp_path: Path) -> None:
    totals = ramp(1)
    totals[1][0, 0] = np.inf
    run = Run(write_run(tmp_path / "r.tif", totals))
    hour = run.rain(START + HOUR)
    assert hour is not None and hour.sample([(15.05, 37.95), INSIDE]) == [None, 2.0]
    field = Field(START, START, None, np.full((2, 2), np.inf), run.transform, None)
    assert field.sample([(15.05, 37.95)]) == [None]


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
