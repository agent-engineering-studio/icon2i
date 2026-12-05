# Report: run archive and batch sampling

Issue [#3](https://github.com/agent-engineering-studio/icon2i/issues/3),
coordinated with the storage contract of
[limen#850](https://github.com/agent-engineering-studio/limen/issues/850).
Measured on 2026-12-05, macOS (Apple silicon), Python 3.13, rasterio/GDAL
from the wheels, on the real `TOT_PREC` of the run **2026-12-05 12 UTC**
(83.4 MB, 73 bands, 761 × 761).

## Two places, two policies

| | Hot cache | Archive |
|---|---|---|
| Where | `$DATA_ROOT/icon2i/` (or `$ICON2I_DATA_DIR`) | `$DATA_ROOT/icon2i/archive/<YYYYMMDDHH>/` |
| Filled by | `MeteoHub.newest` / `fetch` | `Archive.acquire`, `icon2i fetch --archive` |
| Eviction | `newest(keep=2)`: as in 0.1, the older files of the variable go | none unless asked: `Archive.retain(keep, apply=True)`; pinned runs never |
| Manifest | yes (`<file>.json`) | yes, with `first_seen` from `Archive.observe` |
| Network to read | no | no (`Archive.run`, `Archive.surface`) |

The hot cache keeps its 0.1 behaviour on purpose: Limen and the dpc-radar demo
rely on it. `newest` never looks into `archive/` (its glob is not recursive);
a test checks it.

Every write goes through limen-common's `atomic_write` (or a staged `.part`
renamed after the check); each file, `pins.json` and `observations.json` has a
lock (`<name>.lock`, exclusive create, stale after 30 min). No database.

## Times in the manifest: never retrospective

| Field | Meaning | Source |
|---|---|---|
| `server_modified` | the modification time the MeteoHub listing gives the file | the server; the nearest public proxy of availability, not a guarantee |
| `first_seen` | when this library first saw the file listed | `Archive.observe` (run `icon2i archive inventory` on a schedule); else the time of the acquisition |
| `retrieved_at` | when this library downloaded it | the clock at the download |

A file adopted from an older cache has all three `null`. The download time is
never written as the time of availability.

## Batch sampling: measured

`benchmarks/hourly.py` (reproducible, seeded nodes over Italy): the rain of the
72 hours at N nodes, with the batch reader of `Run.hourly` and with the reader
of 0.1 (`Run.fields` then `Field.sample` every hour). Results equal at every
count.

| nodes | reader | wall s | CPU s | peak Python MiB | bands read | equal |
|---:|---|---:|---:|---:|---:|---|
| 1 | batch | 0.79 | 0.77 | 0.0 | 73 | yes |
| 1 | 0.1 | 14.84 | 13.76 | 165.7 | 144 | yes |
| 100 | batch | 2.09 | 1.54 | 3.5 | 73 | yes |
| 100 | 0.1 | 20.51 | 17.95 | 165.7 | 144 | yes |
| **1 446** (FWI nodes, #142) | batch | 2.01 | 1.69 | 4.3 | 73 | yes |
| 1 446 | 0.1 | 14.80 | 12.94 | 165.7 | 144 | yes |
| **8 538** (flood grid, #142) | batch | 2.35 | 2.08 | 21.8 | 73 | yes |
| 8 538 | 0.1 | 19.25 | 17.05 | 178.6 | 144 | yes |

Peak Python memory is tracemalloc's (numpy included, GDAL's own C memory not).
The whole process, 8 538 nodes, `/usr/bin/time -l`:

| reader | GDAL block cache | wall s | max RSS MiB |
|---|---|---:|---:|
| 0.1 | default | 15.8 | 213 |
| batch | default (5 % of RAM) | 2.7 | 282 |
| batch | `GDAL_CACHEMAX=64 MB` | 1.4 | 252 |
| batch | `GDAL_CACHEMAX=16 MB` | 1.3 | 206 |
| batch | `GDAL_CACHEMAX=0` | 2.0 | 195 |
| (import and open only) | | | 88 |

Why it is faster: 0.1 opened the file for every band it read (two a hour,
144), and GDAL's GRIB driver indexes the 73 messages at every open. The batch
reader opens once, reads each band once (73), keeps only the values at the
nodes (points × hours floats) and never a grid-wide difference.

The cost: with the dataset open, GDAL's block cache keeps decoded bands, up to
`GDAL_CACHEMAX` (5 % of RAM by default). The library does not change that
process-wide setting; a service that samples many runs can bound it with
`GDAL_CACHEMAX=16MB` (or `rasterio.Env(GDAL_CACHEMAX=...)` before the first
read), which measured both faster and lighter than 0.1.

`Surface.sample` uses the same reader.

## Bytes per run (MeteoHub, run 2026-12-05 12 UTC)

| Files | Bytes |
|---|---:|
| `TOT_PREC` | 83 408 754 |
| `T_2M`, `TD_2M`, `U_10M`, `V_10M` | 84 565 244 each |
| `W_SO` (4 files, 8 layers) | 676 521 952 |
| a run with all the validated variables | ≈ 1.10 GB |
| a manifest | ≈ 1 KB |

Fourteen days of `TOT_PREC` alone (28 runs): ≈ 2.3 GB.

## Checked

- Unit tests (`tests/test_archive.py`, `tests/test_batch.py`): inventory then
  acquisition keeps the first sighting; idempotent acquisition; five
  concurrent acquisitions download once; a run not written; pins; retention
  dry run, apply, idempotence, pinned runs kept; verify (hash, missing
  manifest); offline replay; restore into the hot cache trusted by its
  manifest; the hot cache does not touch the archive; parity of the batch
  readers with the readers of 0.1 (nodata, ∞, rounding, reset, outside, K,
  soil without soil).
- Live (`pytest -m live`, 2026-12-05): inventory, acquisition, idempotence,
  `first_seen ≤ retrieved_at`, verify, offline replay, batch = 0.1 at three
  places, retention dry run: **passed**.

## Reproduce

```bash
uv run icon2i fetch --folder /tmp/icon2i                 # a TOT_PREC
uv run python benchmarks/hourly.py /tmp/icon2i/TOT_PREC_*.grib
uv run icon2i archive inventory                          # on a schedule: first sightings
uv run icon2i fetch --archive                            # the newest complete run, archived
uv run icon2i archive pin 2026120512
uv run icon2i archive retain --keep 14                   # dry run; --apply to remove
uv run icon2i archive verify
uv run icon2i archive restore 2026120512                 # back into the hot cache
uv run pytest -m live
```
