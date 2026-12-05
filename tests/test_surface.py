from __future__ import annotations

import math
from datetime import timedelta
from pathlib import Path

import numpy as np
import pytest

from icon2i import (
    SURFACE,
    UNAVAILABLE,
    Icon2iError,
    Surface,
    SurfaceField,
    relative_humidity,
    wind,
)
from icon2i.surface import KELVIN, depth_m, humidity, speed_direction, variable
from tests.conftest import START, TRANSFORM, write_run

HOUR = timedelta(hours=1)
INSIDE = (15.25, 37.75)
OUTSIDE = (30.0, 50.0)


def grids(*values: float) -> list[np.ndarray]:
    return [np.full((10, 10), v, dtype="float32") for v in values]


def test_the_matrix_of_variables() -> None:
    assert set(SURFACE) == {"T_2M", "TD_2M", "U_10M", "V_10M", "W_SO"}
    assert "RH_2M" in UNAVAILABLE and "TOT_PREC" in UNAVAILABLE
    assert variable("T_2M").unit == "°C"
    with pytest.raises(Icon2iError, match="relative_humidity"):
        variable("RH_2M")
    with pytest.raises(Icon2iError, match="not a surface variable"):
        Surface(Path("x"), "FOO")


def test_temperature_in_celsius_as_gdal_gives_it(tmp_path: Path) -> None:
    t = Surface(write_run(tmp_path / "t.tif", grids(2.5, 3.0, 4.0), kind="T_2M"), "T_2M")
    assert t.unit == "°C" and t.levels == ["2-HTGL"] and t.start == START
    assert t.status == "partial" and len(t.missing) == 70 and "3 hours" in repr(t)
    field = t.field(START + HOUR)
    assert field is not None and field.lead == HOUR and field.variable == "T_2M"
    assert field.sample([INSIDE, OUTSIDE]) == [3.0, None]
    assert t.field(START + 9 * HOUR) is None


def test_temperature_in_kelvin_is_converted(tmp_path: Path) -> None:
    file = write_run(tmp_path / "t.tif", grids(276.0287, 263.94), kind="T_2M", unit="[K]")
    t = Surface(file, "T_2M")
    first = t.field(START)
    assert first is not None and first.unit == "°C"
    assert first.sample([INSIDE])[0] == pytest.approx(276.0287 - KELVIN, abs=1e-4)


def test_instants_are_not_differenced(tmp_path: Path) -> None:
    u = Surface(write_run(tmp_path / "u.tif", grids(1.0, 5.0, 2.0), kind="U_10M"), "U_10M")
    rows = u.sample([INSIDE], START, START + 2 * HOUR)
    assert rows == {START: [1.0], START + HOUR: [5.0], START + 2 * HOUR: [2.0]}
    assert list(u.sample([INSIDE], START + HOUR, START + HOUR)) == [START + HOUR]


def test_the_wrong_file_is_refused(tmp_path: Path) -> None:
    td = write_run(tmp_path / "td.tif", grids(1.0, 2.0), kind="TD_2M")
    with pytest.raises(Icon2iError, match="not T_2M"):
        Surface(td, "T_2M")
    rain = write_run(tmp_path / "r.tif", grids(0.0, 1.0))
    with pytest.raises(Icon2iError, match="an accumulation: read it with"):
        Surface(rain, "TOT_PREC")
    bad_unit = write_run(tmp_path / "w.tif", grids(1.0), kind="U_10M", unit="[km/h]")
    with pytest.raises(Icon2iError, match="unit"):
        Surface(bad_unit, "U_10M")


def test_an_accumulation_is_not_an_instant(tmp_path: Path) -> None:
    file = write_run(tmp_path / "x.tif", grids(1.0, 2.0), kind="T_2M")
    import rasterio

    with rasterio.open(file, "r+") as dst:
        for k in (1, 2):
            dst.update_tags(k, GRIB_PDS_PDTN="8")
    with pytest.raises(Icon2iError, match="instantaneous"):
        Surface(file, "T_2M")


def test_a_mixed_run_is_refused(tmp_path: Path) -> None:
    file = write_run(
        tmp_path / "t.tif", grids(1.0, 2.0), kind="T_2M", refs=[START, START + 12 * HOUR]
    )
    with pytest.raises(Icon2iError, match="mixes runs"):
        Surface(file, "T_2M")


def test_soil_layers_and_no_soil(tmp_path: Path) -> None:
    top, deep = "0-0.01-DBLL", "0.01-0.03-DBLL"
    totals = grids(10.0, 20.0, 11.0, 21.0)
    totals[0][0, 0] = 0.0  # the sea: no soil
    file = write_run(
        tmp_path / "w.tif",
        totals,
        kind="W_SO",
        leads=[0, 0, 1, 1],
        levels=[top, deep, top, deep],
    )
    soil = Surface(file, "W_SO")
    assert soil.levels == [top, deep] and soil.times == [START, START + HOUR]
    with pytest.raises(Icon2iError, match="name one"):
        soil.field(START)
    with pytest.raises(Icon2iError, match="no level"):
        soil.field(START, "9-10-DBLL")
    first = soil.field(START, top)
    assert first is not None and first.sample([(15.05, 37.95), INSIDE]) == [None, 10.0]
    assert soil.sample([INSIDE], START, START + HOUR, deep) == {
        START: [20.0],
        START + HOUR: [21.0],
    }
    assert depth_m("0.81-2.43-DBLL") == (0.81, 2.43)
    assert depth_m("2-HTGL") is None and depth_m("a-b-DBLL") is None


def test_not_finite_and_nodata_are_none(tmp_path: Path) -> None:
    values = grids(1.0)
    values[0][0, 0] = np.inf
    values[0][0, 1] = -9999.0
    t = Surface(write_run(tmp_path / "t.tif", values, kind="T_2M"), "T_2M")
    field = t.field(START)
    assert field is not None
    assert field.sample([(15.05, 37.95), (15.15, 37.95), INSIDE]) == [None, None, 1.0]


def test_naive_times_are_refused(tmp_path: Path) -> None:
    t = Surface(write_run(tmp_path / "t.tif", grids(1.0), kind="T_2M"), "T_2M")
    with pytest.raises(Icon2iError, match="naive"):
        t.field(START.replace(tzinfo=None))


def field(name: str, value: float, *, start=START, time=START) -> SurfaceField:  # type: ignore[no-untyped-def]
    unit = "°C" if name.startswith("T") else "m/s"
    data = np.full((10, 10), value, dtype="float32")
    return SurfaceField(name, unit, "x", start, time, data, TRANSFORM, None)


def test_relative_humidity() -> None:
    assert float(humidity(np.array(20.0), np.array(20.0))) == pytest.approx(100.0)
    # T 2.8787 °C, Td -9.2101 °C: the pixel checked against ecCodes on the live run.
    # By hand: e_s(T) = 6.1094·exp(17.625·2.8787/245.9187) = 7.509 hPa,
    # e(Td) = 6.1094·exp(17.625·-9.2101/233.8299) = 3.052 hPa: 40.64 %.
    rh = relative_humidity(field("T_2M", 2.8787), field("TD_2M", -9.2101))
    assert rh.variable == "RH_2M" and rh.unit == "%"
    assert rh.sample([INSIDE])[0] == pytest.approx(40.64, abs=0.01)
    with pytest.raises(Icon2iError, match="needed"):
        relative_humidity(field("TD_2M", 1), field("T_2M", 2))
    with pytest.raises(Icon2iError, match="two runs"):
        relative_humidity(field("T_2M", 1), field("TD_2M", 0, start=START - 12 * HOUR))
    with pytest.raises(Icon2iError, match="two times"):
        relative_humidity(field("T_2M", 1), field("TD_2M", 0, time=START + HOUR))
    other = SurfaceField(
        "TD_2M", "°C", "x", START, START, np.zeros((5, 5), "float32"), TRANSFORM, None
    )
    with pytest.raises(Icon2iError, match="two grids"):
        relative_humidity(field("T_2M", 1), other)


@pytest.mark.parametrize(
    ("u", "v", "speed", "direction"),
    [
        (0.0, -5.0, 5.0, 0.0),  # blowing south: from the north
        (-5.0, 0.0, 5.0, 90.0),  # blowing west: from the east
        (0.0, 5.0, 5.0, 180.0),
        (5.0, 0.0, 5.0, 270.0),
        (3.0, 4.0, 5.0, 216.87),
    ],
)
def test_wind_convention(u: float, v: float, speed: float, direction: float) -> None:
    s, d = speed_direction(np.array(u), np.array(v))
    assert float(s) == pytest.approx(speed) and float(d) == pytest.approx(direction, abs=0.01)


def test_wind_fields_and_calm() -> None:
    speed, direction = wind(field("U_10M", 0.0), field("V_10M", 0.0))
    assert speed.sample([INSIDE]) == [0.0] and direction.sample([INSIDE]) == [None]
    assert speed.unit == "m/s" and direction.unit == "°"
    with pytest.raises(Icon2iError, match="needed"):
        wind(field("V_10M", 0.0), field("U_10M", 0.0))


def test_a_value_above_100_is_not_clipped() -> None:
    assert float(humidity(np.array(10.0), np.array(10.01))) > 100.0
    assert not math.isnan(float(humidity(np.array(-30.0), np.array(-35.0))))


@pytest.mark.live
async def test_live_surface(tmp_path: Path) -> None:  # pragma: no cover - the network
    from icon2i import MeteoHub

    async with MeteoHub() as hub:
        runs = await hub.runs()
        soil = await hub.listing(runs[-1], "W_SO")
        assert {one.level for one in soil} >= set(SURFACE["W_SO"].files)
        found = await hub.newest("T_2M", folder=tmp_path)
    assert found is not None
    t = Surface(found, "T_2M")
    assert t.status == "complete" and t.unit == "°C" and t.shape == (761, 761)
    roma = t.field(t.start + 24 * HOUR)
    assert roma is not None
    (value,) = roma.sample([(12.50, 41.90)])
    assert value is not None and -30.0 < value < 45.0
