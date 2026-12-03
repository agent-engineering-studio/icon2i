from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import rasterio
from affine import Affine

START = datetime(2026, 12, 2, 12, tzinfo=UTC)
#: A small grid in degrees: 10 x 10 pixels of 0.1° from 15°E, 38°N down.
TRANSFORM = Affine(0.1, 0, 15.0, 0, -0.1, 38.0)


def write_run(path: Path, totals: list[np.ndarray], *, tags: bool = True) -> Path:
    """A TOT_PREC file as the GDAL GRIB driver reads one: one band an hour, the time in its tags."""
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        width=totals[0].shape[1],
        height=totals[0].shape[0],
        count=len(totals),
        dtype="float32",
        crs="EPSG:4326",
        transform=TRANSFORM,
        nodata=-9999.0,
    ) as dst:
        for k, total in enumerate(totals, start=1):
            dst.write(total.astype("float32"), k)
            if tags:
                ref = int(START.timestamp())
                dst.update_tags(
                    k, GRIB_REF_TIME=f"{ref} sec UTC", GRIB_VALID_TIME=str(ref + 3600 * (k - 1))
                )
    return path


def ramp(hours: int, mm_per_hour: float = 2.0) -> list[np.ndarray]:
    """Totals that grow by ``mm_per_hour`` every hour, everywhere."""
    return [np.full((10, 10), mm_per_hour * k, dtype="float32") for k in range(hours + 1)]
