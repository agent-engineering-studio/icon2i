from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import numpy as np
import pytest

from icon2i import Expected, Icon2iError, inspect
from icon2i.grib import ANY, GRID_TRANSFORM, HOUR, band_from_tags, is_accumulation
from tests.conftest import START, TRANSFORM, grib_tags, ramp, write_run


def test_the_inventory_of_a_run(tmp_path: Path) -> None:
    inv = inspect(write_run(tmp_path / "r.tif", ramp(3)))
    assert inv.start == START and inv.leads == [0, 1, 2, 3]
    assert inv.parameter == (0, 1, 52) and inv.levels == ("0-SFC",)
    assert inv.status == "complete" and inv.missing == ()
    assert is_accumulation(inv)
    assert inv.band(START + HOUR) == 2 and inv.band(START + 9 * HOUR) is None
    summary = inv.to_dict()
    assert summary["run"] == "2026-12-02T12:00:00Z" and summary["status"] == "complete"
    assert summary["unit"] == "kg/(m^2*s)"


def test_missing_leads_make_a_partial_run(tmp_path: Path) -> None:
    file = write_run(tmp_path / "r.tif", ramp(3), leads=[0, 1, 3, 4])
    inv = inspect(file, Expected(leads=4, shape=None, transform=None))
    assert inv.status == "partial" and inv.missing == (2 * HOUR,)
    truncated = inspect(file, Expected(leads=6, shape=None, transform=None))
    assert [int(m / HOUR) for m in truncated.missing] == [2, 5, 6]


def test_a_mixed_run_is_refused(tmp_path: Path) -> None:
    refs = [START, START, START + 12 * HOUR]
    with pytest.raises(Icon2iError, match="mixes runs"):
        inspect(write_run(tmp_path / "r.tif", ramp(2), refs=refs))


def test_a_time_twice_is_refused(tmp_path: Path) -> None:
    with pytest.raises(Icon2iError, match="twice"):
        inspect(write_run(tmp_path / "r.tif", ramp(2), leads=[0, 1, 1]))


def test_bands_out_of_order_are_refused(tmp_path: Path) -> None:
    with pytest.raises(Icon2iError, match="order"):
        inspect(write_run(tmp_path / "r.tif", ramp(2), leads=[0, 2, 1]))


def test_mixed_parameters_are_refused(tmp_path: Path) -> None:
    file = write_run(tmp_path / "r.tif", ramp(1))
    import rasterio

    with rasterio.open(file, "r+") as dst:
        dst.update_tags(2, **grib_tags(START + HOUR, kind="T_2M"))
    with pytest.raises(Icon2iError, match="mixes parameters"):
        inspect(file)


def test_a_band_without_times(tmp_path: Path) -> None:
    with pytest.raises(Icon2iError, match="without its reference"):
        inspect(write_run(tmp_path / "r.tif", ramp(1), tags=False))


def test_the_grid_of_icon2i_is_checked(tmp_path: Path) -> None:
    file = write_run(tmp_path / "r.tif", ramp(1))
    with pytest.raises(Icon2iError, match="a grid of"):
        inspect(file, Expected(leads=None))
    with pytest.raises(Icon2iError, match="not the grid"):
        inspect(file, Expected(leads=None, shape=(10, 10)))
    assert inspect(file, Expected(leads=None, shape=(10, 10), transform=TRANSFORM)).shape == (
        10,
        10,
    )
    assert GRID_TRANSFORM.e == pytest.approx(-0.02)  # 0.02° of latitude, not 0.025


def test_an_accumulation_not_since_the_start(tmp_path: Path) -> None:
    file = write_run(tmp_path / "r.tif", ramp(1))
    import rasterio

    with rasterio.open(file, "r+") as dst:
        dst.update_tags(2, **grib_tags(START + HOUR, since=HOUR))
    assert not is_accumulation(inspect(file))


def test_a_level_missing_at_one_time(tmp_path: Path) -> None:
    levels = ["a-DBLL", "b-DBLL", "a-DBLL"]
    with pytest.raises(Icon2iError, match="every level"):
        inspect(write_run(tmp_path / "r.tif", ramp(2), leads=[0, 0, 1], kind="W_SO", levels=levels))


def test_tags_that_do_not_parse() -> None:
    assert band_from_tags(1, {"GRIB_REF_TIME": "x", "GRIB_VALID_TIME": "1"}) is None
    one = band_from_tags(
        1,
        {
            "GRIB_REF_TIME": "0",
            "GRIB_VALID_TIME": "3600",
            "GRIB_PDS_TEMPLATE_ASSEMBLED_VALUES": "a b",
        },
    )
    assert one is not None and one.parameter is None and one.lead == timedelta(hours=1)


def test_not_a_raster(tmp_path: Path) -> None:
    bad = tmp_path / "x.grib"
    bad.write_bytes(b"GRIB-ish")
    with pytest.raises(Icon2iError, match="not a readable"):
        inspect(bad, ANY)


def test_values_are_not_read(tmp_path: Path) -> None:
    # The inventory reads tags only: a band full of NaN is still a band.
    totals = [np.full((10, 10), np.nan, dtype="float32") for _ in range(2)]
    assert inspect(write_run(tmp_path / "r.tif", totals)).leads == [0, 1]
