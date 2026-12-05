# Report: multivariable surface fields

Issue [#1](https://github.com/agent-engineering-studio/icon2i/issues/1),
coordinated with [limen#850](https://github.com/agent-engineering-studio/limen/issues/850)
and the FWI consumers ([fwi-chain](https://github.com/agent-engineering-studio/fwi-chain)).
Audit of 2026-12-05 on the run **2026-12-05 12 UTC** of MeteoHub.

## The variables published, and what icon2i reads

The run folder lists 57 variables (`ICON_2I_shortname_parameter_index.txt`).
The matrix below is what was audited; the rest download with
`MeteoHub.fetch` but `Surface` refuses them as *unavailable*
(`icon2i variables` prints it).

| Variable | Published | Files | GRIB2 (d, c, n) | Template | Unit (ecCodes → icon2i) | Steps | icon2i |
|---|---|---|---|---|---|---|---|
| `T_2M` | yes | 1 (`heightAboveGround-2`) | 0, 0, 0 | 4.0 instant | K → °C | 0…72 h, 1 h | **validated** |
| `TD_2M` | yes | 1 (`heightAboveGround-2`) | 0, 0, 6 | 4.0 instant | K → °C | 0…72 h, 1 h | **validated** |
| `U_10M` | yes | 1 (`heightAboveGround-10`) | 0, 2, 2 | 4.0 instant | m/s | 0…72 h, 1 h | **validated** |
| `V_10M` | yes | 1 (`heightAboveGround-10`) | 0, 2, 3 | 4.0 instant | m/s | 0…72 h, 1 h | **validated** |
| `W_SO` | yes | 4 (`depthBelowLandLayer-0, -1, -2, -7`) | 2, 3, 20 | 4.0 instant | kg/m² | 0…72 h, 1 h | **validated**, 8 layers |
| RH at 2 m | **no** (`RELHUM` only on pressure levels) | — | — | — | — | — | derived from `T_2M`, `TD_2M` |
| wind speed / direction | no | — | — | — | — | — | derived from `U_10M`, `V_10M` |
| `QV_2M`, `T_SO`, `VMAX_10M`, `PS`, `PMSL`, … | yes | | | | | | unavailable (not audited) |

`W_SO` layers (m below ground): file `-0` holds five, interleaved by time
(0–0.01, 0.01–0.03, 0.03–0.09, 0.09–0.27, 0.27–0.81; 365 bands, 423 MB); files
`-1`, `-2`, `-7` one each (0.81–2.43, 2.43–7.29, 7.29–21.87; 85 MB). It is
**0 over the sea** (46 % of the grid): an exact 0 is read as "no soil", `None`.

All files: 761 × 761, the grid of `TOT_PREC`, one reference time, no bitmap
(no missing values), 16-bit simple packing.

## Checked against an independent decoder

ecCodes 2.x (`pip install eccodes`, outside the library) decoded the same
files; icon2i (rasterio/GDAL) sampled the same pixels at four places —
Siracusa (15.29, 37.08), Milano (9.19, 45.46), Roma (12.50, 41.90), the
Tyrrhenian Sea (15.0, 40.0) — at leads +1, +24 and +72 h.

| Variable | Largest difference | `None` where ecCodes has no soil |
|---|---|---|
| `T_2M` (°C vs K − 273.15) | 3.8 × 10⁻⁷ °C | — |
| `TD_2M` | 1.5 × 10⁻⁵ °C | — |
| `U_10M`, `V_10M` | 0 | — |
| `W_SO` (0.81–2.43 m) | 0 | yes, at sea |

Derived at +24 h (run 2026-12-05 12 UTC), as an example:
RH 61.4 / 64.9 / 56.3 / 51.8 %, wind 4.07 / 0.83 / 1.87 / 6.35 m/s from
68° / 83° / 19° / 32°.

## Formulas and conventions

- **Relative humidity**: Magnus over water, `100·exp(a·Td/(b+Td) − a·T/(b+T))`,
  a = 17.625, b = 243.04 °C (Alduchov and Eskridge 1996). Not clipped at 100.
- **Wind**: speed `hypot(u, v)`; direction the wind blows **from**, degrees
  clockwise from north, `atan2(−u, −v)`; NaN when calm. The grid is regular
  lat/lon, so `u` is eastward and `v` northward.
- **Temperatures**: GDAL converts K to °C by default (`GRIB_NORMALIZE_UNITS`);
  a band in K is converted. icon2i always gives °C.
- **Instantaneous** fields are never differenced; `TOT_PREC` (an
  accumulation) is refused by `Surface` and read with `Run`.

## Reproduce

```bash
uv run icon2i variables
uv run icon2i sample T_2M 12.50 41.90 --hours 24          # downloads T_2M (~85 MB)
uv run icon2i sample W_SO 12.50 41.90 --file-level depthBelowLandLayer-1
uv run pytest -m live tests/test_surface.py
```

The live test, run on 2026-12-05: **passed** (newest `T_2M` complete, 761 ×
761, °C; the four `W_SO` files listed).

## GO / NO-GO

GO for `T_2M`, `TD_2M`, `U_10M`, `V_10M`, `W_SO` and the derived RH and wind.
NO-GO (explicitly unavailable) for every other variable until audited.
