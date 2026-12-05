"""The batch readers give what the readers of 0.1 gave, point by point."""

from __future__ import annotations

import random
from pathlib import Path

import numpy as np
import pytest
from affine import Affine

from icon2i import HOUR, Run, Surface
from icon2i.run import pixels
from tests.conftest import START, write_run


def points(count: int, seed: int = 7) -> list[tuple[float, float]]:
    rng = random.Random(seed)
    # The grid covers 15-16°E, 37-38°N: some points fall outside.
    return [(rng.uniform(14.8, 16.2), rng.uniform(36.8, 38.2)) for _ in range(count)]


def messy_totals(hours: int, seed: int = 3) -> list[np.ndarray]:
    rng = np.random.default_rng(seed)
    total = np.zeros((10, 10), dtype="float32")
    out = [total.copy()]
    for _ in range(hours):
        total = total + rng.gamma(0.5, 2.0, (10, 10)).astype("float32")
        out.append(total.copy())
    out[2][1, 1] = -9999.0  # nodata
    out[3][2, 2] = np.inf  # not finite
    out[4][3, 3] = out[3][3, 3] - 0.004  # rounding: no rain
    out[5][4, 4] = 0.0  # a reset: not known
    return out


def legacy(run: Run, pts: list[tuple[float, float]]) -> dict[object, list[float | None]]:
    return {f.time: f.sample(pts) for f in run.fields(run.start, run.last)}


def test_hourly_equals_the_fields_sampled(tmp_path: Path) -> None:
    run = Run(write_run(tmp_path / "r.tif", messy_totals(8)))
    pts = points(300)
    assert run.hourly(pts, run.start, run.last) == legacy(run, pts)
    window = run.hourly(pts, START + 2 * HOUR, START + 5 * HOUR)
    assert list(window) == [START + 3 * HOUR, START + 4 * HOUR, START + 5 * HOUR]
    assert run.hourly(pts, START + 20 * HOUR, START + 30 * HOUR) == {}


def test_hourly_with_every_point_outside(tmp_path: Path) -> None:
    run = Run(write_run(tmp_path / "r.tif", messy_totals(6)))
    assert run.hourly([(40.0, 10.0)], START, START + 2 * HOUR) == {
        START + HOUR: [None],
        START + 2 * HOUR: [None],
    }


def test_totals_at_points(tmp_path: Path) -> None:
    run = Run(write_run(tmp_path / "r.tif", messy_totals(6)))
    found = run.totals_at([(15.05, 37.95), (40.0, 10.0)], [START + 3 * HOUR])
    assert np.isfinite(found[START + 3 * HOUR][0]) and np.isnan(found[START + 3 * HOUR][1])


@pytest.mark.parametrize("unit", ["[C]", "[K]"])
def test_surface_sample_equals_the_fields_sampled(tmp_path: Path, unit: str) -> None:
    rng = np.random.default_rng(1)
    values = [(rng.normal(280, 5, (10, 10))).astype("float32") for _ in range(5)]
    values[1][0, 0] = np.nan
    file = write_run(tmp_path / "t.tif", values, kind="T_2M", unit=unit)
    t = Surface(file, "T_2M")
    pts = points(200)
    old = {f.time: f.sample(pts) for f in t.fields(t.start, t.times[-1])}
    assert t.sample(pts, t.start, t.times[-1]) == old


def test_soil_sample_equals_the_fields_sampled(tmp_path: Path) -> None:
    top, deep = "0-0.01-DBLL", "0.01-0.03-DBLL"
    values = [np.full((10, 10), v, dtype="float32") for v in (1.0, 2.0, 3.0, 4.0)]
    values[2][:, :5] = 0.0  # no soil there
    file = write_run(
        tmp_path / "w.tif", values, kind="W_SO", leads=[0, 0, 1, 1], levels=[top, deep] * 2
    )
    soil = Surface(file, "W_SO")
    pts = points(100)
    for level in (top, deep):
        old = {f.time: f.sample(pts) for f in soil.fields(START, START + HOUR, level)}
        assert soil.sample(pts, START, START + HOUR, level) == old


def test_pixels_in_a_projected_grid() -> None:
    from rasterio.crs import CRS

    # UTM 33N around Siracusa: the points are projected before they are placed.
    transform = Affine(1000, 0, 500000, 0, -1000, 4110000)
    rows, cols, inside = pixels((20, 20), transform, CRS.from_epsg(32633), [(15.0, 37.1)])
    assert inside.tolist() == [True] and 0 <= rows[0] < 20 and 0 <= cols[0] < 20
