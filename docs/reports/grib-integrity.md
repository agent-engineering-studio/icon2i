# Report: GRIB completeness and accumulation semantics

Issue [#2](https://github.com/agent-engineering-studio/icon2i/issues/2),
coordinated with [limen#850](https://github.com/agent-engineering-studio/limen/issues/850).
Audit of 2026-12-05 on the run **2026-12-05 12 UTC** of MeteoHub.

## What the provider publishes (audited, not assumed)

| Check | Found |
|---|---|
| Runs listed | 7 (`2026120212` … `2026120512`), 00 and 12 UTC |
| `TOT_PREC/` | one file, `…_2026120512_surface-0.grib`, 83 408 754 bytes |
| Bands | 73, leads 0 … 72 h, step 3600 s, one reference time |
| Grid (GDAL) | 761 × 761, origin 2.9875°E 48.91°N, **0.025° lon × 0.02° lat** |
| Grid (ecCodes) | first point 33.7°N 3.0°E, `jScansPositively=1`, `iDirectionIncrement 0.025`, `jDirectionIncrement 0.02` |
| Template | 4.8 (statistic over an interval), process 1 (accumulation), interval from the start of the run to the band's time |
| GDAL's name | `TPRATE`, `kg/(m^2*s)`: wrong; ecCodes says `tp`, `kg m**-2`, `stepType=accum`, `stepRange 0-1, 0-24 …` |
| Packing | `grid_simple`, 16 bits, binary scale −12 … −7: a step of at most 2⁻⁷ = 0.0078 mm |
| Bitmap | none: no missing values in the file |
| Falls of the total | 226 259 of 41 696 712 hour-pixel pairs went down, the largest by **0.0039 mm** (half a step of the packing) |
| Other variables | `W_SO/` holds **four** files, by depth: the first had been chosen blindly before (`names[0]`) |

The values rasterio reads equal ecCodes' (an independent decoder) at the
checked pixels and bands, once GDAL's conversion of K to °C is accounted for.

## What changed

| Before (0.1.1) | Now |
|---|---|
| `download` took `names[0]` | one file, or the one of `level=`; several and none named is an error |
| `fetch` trusted `path.exists()` | the file must match its manifest (size, SHA-256); a file without one is checked and *adopted*; a file that fails goes to `quarantine/` and is downloaded again |
| a download was written as received | staged as `.part`, size checked against the listing, inventory checked (run, parameter, accumulation since the start, grid, 73 leads), hashed, given its manifest, then renamed; at most `attempts` downloads |
| `newest` checked that the listing was not empty | it also skips a run whose file is partial; old files go only after the new one is in place |
| a band without times: hours guessed from the name | refused; `Run(path, unverified=True)` to read it so, and `run.verified` is `False` |
| `_band` silently kept the last of two bands at one time | a time twice, two runs, two parameters, bands out of order: refused |
| `np.clip(after - before, 0)` | a fall up to `TOLERANCE_MM` (0.01 mm, above the packing step) is 0; a larger one is NaN and counted in `Field.resets` |
| `_sample` filtered NaN only | NaN and ±∞ are `None` |
| naive datetimes compared silently false | refused with `Icon2iError` |

## Reproduce

```bash
make check                       # the gate CI runs: ruff, mypy --strict, pytest with coverage
uv run pytest -m live            # downloads the newest TOT_PREC (~80 MB) and checks it
uv run icon2i fetch --folder /tmp/icon2i
uv run icon2i inspect /tmp/icon2i/TOT_PREC_*.grib   # the inventory and the manifest, as JSON
```

The live test, run on 2026-12-05 against MeteoHub: **passed** (run 2026-12-05
12 UTC, 73 leads, `verified`, `complete`, manifest hash matching, 0 resets over
the 72 hours). The audit of the other variables (`T_2M`, `W_SO`) was run with
`icon2i.inspect(path, Expected())` on files downloaded by hand from the same
run: both `complete`, parameters `(0, 0, 0)` and `(2, 3, 20)`.

## Compatibility

- `Run(path)` refuses a file that does not say its times or that it is
  `TOT_PREC`: pass `unverified=True` for a legacy fixture.
- `Run.rain` may now hold NaN where the total fell by more than rounding:
  before, it was 0.
- `MeteoHub.download(run, "W_SO")` (or any variable with one file a level)
  needs `level=`.
- The files of 0.1.x in the data folder are kept: they are checked and adopted
  on the next `fetch`, never re-dated.
