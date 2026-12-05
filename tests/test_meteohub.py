from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from limen_common.http import RetryPolicy

from icon2i import BASE, Expected, Icon2iError, Manifest, MeteoHub, PartialRunError, inspect
from icon2i.manifest import sidecar
from icon2i.meteohub import (
    Listed,
    choose,
    file_name,
    level_of,
    parse_files,
    parse_listing,
    parse_runs,
    quarantine,
    run_name,
)
from tests.conftest import ramp, write_run

RUN = datetime(2026, 12, 2, 12, tzinfo=UTC)
OLDER = datetime(2026, 12, 2, 0, tzinfo=UTC)
INDEX = (
    '<a href="../">../</a><a href="2026120200/">2026120200/</a>'
    '<a href="2026120212/">2026120212/</a><a href="ICON_2I_shortname_parameter_index.txt">x</a>'
)
FILE = "ICON_2I_SURFACE_PRESSURE_LEVELS_2026120212_surface-0.grib"
OLD_FILE = "ICON_2I_SURFACE_PRESSURE_LEVELS_2026120200_surface-0.grib"
#: The fixtures hold 3 hours on a 10 x 10 grid.
SMALL = Expected(leads=3, shape=None, transform=None)
NOW = datetime(2026, 12, 2, 14, 30, tzinfo=UTC)


def grib(tmp_path: Path, run: datetime, hours: int = 3, leads: list[int] | None = None) -> bytes:
    name = tmp_path / f"src_{run_name(run)}_{hours}_{len(leads or [])}.tif"
    totals = ramp(hours) if leads is None else ramp(len(leads) - 1)
    return write_run(name, totals, ref=run, leads=leads).read_bytes()


def entry(name: str, size: int | str) -> str:
    return f'<a href="{name}">{name[:20]}..&gt;</a> 02-Dec-2026 13:53   {size}\n'


def site(
    tmp_path: Path,
    *,
    newest_written: bool = True,
    fail_first: int = 0,
    bodies: list[bytes] | None = None,
    listed_size: int | None = None,
    newest_partial: bool = False,
) -> tuple[httpx.MockTransport, list[str]]:
    asked: list[str] = []
    failures = [fail_first]
    good = grib(tmp_path, RUN)
    newest = grib(tmp_path, RUN, leads=[0, 1, 2]) if newest_partial else good
    old = grib(tmp_path, OLDER)
    queue = list(bodies or [])

    def handle(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        asked.append(path)
        if failures[0] > 0:
            failures[0] -= 1
            return httpx.Response(503)
        if path.endswith("ICON-2I_SURFACE_PRESSURE_LEVELS/"):
            return httpx.Response(200, text=INDEX)
        if path.endswith("2026120212/TOT_PREC/"):
            size = listed_size if listed_size is not None else len(newest)
            return httpx.Response(200, text=entry(FILE, size) if newest_written else "")
        if path.endswith("2026120200/TOT_PREC/"):
            return httpx.Response(200, text=entry(OLD_FILE, len(old)))
        if path.endswith(FILE):
            return httpx.Response(200, content=queue.pop(0) if queue else newest)
        if path.endswith(OLD_FILE):
            return httpx.Response(200, content=old)
        return httpx.Response(404)

    return httpx.MockTransport(handle), asked


def hub(transport: httpx.MockTransport, **kwargs: object) -> MeteoHub:
    return MeteoHub(
        httpx.AsyncClient(transport=transport),
        policy=RetryPolicy(retries=2, backoff_s=0),
        expected=SMALL,
        clock=lambda: NOW,
        **kwargs,  # type: ignore[arg-type]
    )


def test_parsing() -> None:
    assert parse_runs(INDEX) == [RUN, OLDER]
    assert parse_files(f'<a href="{FILE}">a</a><a href="{FILE}">b</a><a href="x.txt">c</a>') == [
        FILE
    ]
    assert run_name(RUN) == "2026120212"
    assert file_name(RUN, "TOT_PREC") == "TOT_PREC_2026120212.grib"
    assert file_name(RUN, "W_SO", "depthBelowLandLayer-1") == (
        "W_SO-depthBelowLandLayer-1_2026120212.grib"
    )
    assert level_of(FILE) == "surface-0" and level_of("x.grib") is None


def test_the_listing_of_nginx() -> None:
    html = (
        "<pre>"
        + entry(FILE, 83408754)
        + entry("a_2026120212_b-1.grib", "-")
        + '<a href="c.grib">c</a> 02-Xyz-2026 13:53 12\n'
    )
    assert parse_listing(html) == [
        Listed(FILE, "surface-0", datetime(2026, 12, 2, 13, 53, tzinfo=UTC), 83408754),
        Listed("a_2026120212_b-1.grib", "b-1", datetime(2026, 12, 2, 13, 53, tzinfo=UTC), None),
        Listed("c.grib", None, None, 12),
    ]
    assert parse_listing('<a href="d.grib">d</a>') == [Listed("d.grib", None)]


def test_choose_a_level() -> None:
    soil = [Listed("x_2026120212_layer-0.grib", "layer-0"), Listed("y", "layer-1")]
    with pytest.raises(Icon2iError, match="one a level"):
        choose(soil, "W_SO", None)
    assert choose(soil, "W_SO", "layer-1").name == "y"
    with pytest.raises(Icon2iError, match="no file of the level"):
        choose(soil, "W_SO", "layer-9")


async def test_runs_and_files(tmp_path: Path) -> None:
    transport, _ = site(tmp_path)
    async with hub(transport) as h:
        assert await h.runs() == [RUN, OLDER]
        assert await h.files(RUN) == [FILE]
        assert await h.files(RUN, "T_2M") == []  # a 404 is no file
        assert h.url(RUN).startswith(BASE)
        with pytest.raises(Icon2iError, match="short name"):
            h.url(RUN, "../etc")


async def test_retries_a_busy_server(tmp_path: Path) -> None:
    transport, asked = site(tmp_path, fail_first=2)
    async with hub(transport) as h:
        assert await h.runs() == [RUN, OLDER]
    assert len(asked) == 3


async def test_a_server_error_after_the_retries_is_raised(tmp_path: Path) -> None:
    transport, _ = site(tmp_path, fail_first=9)
    async with hub(transport) as h:
        with pytest.raises(httpx.HTTPStatusError):
            await h.files(RUN)


async def test_fetch_downloads_once_checks_and_writes_the_manifest(tmp_path: Path) -> None:
    transport, asked = site(tmp_path)
    folder = tmp_path / "data"
    async with hub(transport) as h:
        first = await h.fetch(RUN, folder=folder)
        again = await h.fetch(RUN, folder=folder)
    assert first == again == folder / "TOT_PREC_2026120212.grib"
    assert sum(p.endswith(".grib") for p in asked) == 1
    assert not (folder / "TOT_PREC_2026120212.grib.part").exists()
    manifest = Manifest.read(first)
    assert manifest is not None and manifest.matches(first)
    assert manifest.origin == "downloaded" and manifest.status == "complete"
    assert manifest.upstream == FILE and manifest.source and manifest.source.endswith(FILE)
    assert manifest.retrieved_at == NOW and manifest.first_seen == NOW
    assert manifest.server_modified == datetime(2026, 12, 2, 13, 53, tzinfo=UTC)
    assert manifest.leads == [0, 1, 2, 3] and manifest.parameter == [0, 1, 52]
    assert manifest.license == "CC-BY-4.0"
    raw = json.loads(sidecar(first).read_text())
    assert raw["schema"] == "icon2i-manifest/1" and raw["run"] == "2026-12-02T12:00:00Z"


async def test_a_truncated_download_is_retried_then_refused(tmp_path: Path) -> None:
    good = grib(tmp_path, RUN)
    transport, asked = site(tmp_path, bodies=[good[:1000], good])
    folder = tmp_path / "data"
    async with hub(transport) as h:
        found = await h.fetch(RUN, folder=folder)
    assert Manifest.read(found) is not None
    assert sum(p.endswith(".grib") for p in asked) == 2
    transport, _ = site(tmp_path, bodies=[good[:1000], good[:1000]])
    async with hub(transport) as h:
        with pytest.raises(Icon2iError, match="truncated"):
            await h.fetch(RUN, folder=tmp_path / "other")
    assert not (tmp_path / "other" / "TOT_PREC_2026120212.grib").exists()


async def test_an_invalid_download_goes_to_quarantine(tmp_path: Path) -> None:
    html = b"<html>maintenance</html>"
    transport, _ = site(tmp_path, bodies=[html, html], listed_size=len(html))
    folder = tmp_path / "data"
    async with hub(transport) as h:
        with pytest.raises(Icon2iError, match="not a readable"):
            await h.fetch(RUN, folder=folder)
    assert len(list((folder / "quarantine").iterdir())) == 2
    assert not (folder / "TOT_PREC_2026120212.grib").exists()


async def test_the_wrong_run_or_variable_is_refused(tmp_path: Path) -> None:
    older = grib(tmp_path, OLDER)
    transport, _ = site(tmp_path, bodies=[older], listed_size=len(older))
    async with hub(transport, attempts=1) as h:
        with pytest.raises(Icon2iError, match="is the run 2026120200"):
            await h.fetch(RUN, folder=tmp_path / "a")
    temperature = write_run(tmp_path / "t.tif", ramp(3), ref=RUN, kind="T_2M").read_bytes()
    transport, _ = site(tmp_path, bodies=[temperature], listed_size=len(temperature))
    async with hub(transport, attempts=1) as h:
        with pytest.raises(Icon2iError, match="not TOT_PREC"):
            await h.fetch(RUN, folder=tmp_path / "b")


async def test_a_bad_accumulation_is_refused(tmp_path: Path) -> None:
    file = write_run(tmp_path / "x.tif", ramp(3), ref=RUN)
    import rasterio

    from tests.conftest import grib_tags

    with rasterio.open(file, "r+") as dst:
        dst.update_tags(3, **grib_tags(RUN + timedelta(hours=2), ref=RUN, since=timedelta(hours=1)))
    data = file.read_bytes()
    transport, _ = site(tmp_path, bodies=[data], listed_size=len(data))
    async with hub(transport, attempts=1) as h:
        with pytest.raises(Icon2iError, match="accumulation since the start"):
            await h.fetch(RUN, folder=tmp_path / "a")


async def test_a_partial_file_is_not_kept_unless_asked(tmp_path: Path) -> None:
    transport, asked = site(tmp_path, newest_partial=True)
    folder = tmp_path / "data"
    async with hub(transport) as h:
        with pytest.raises(PartialRunError, match="partial"):
            await h.fetch(RUN, folder=folder)
        assert sum(p.endswith(FILE) for p in asked) == 1  # not downloaded again
        kept = await h.fetch(RUN, folder=folder, allow_partial=True)
        manifest = Manifest.read(kept)
        assert manifest is not None and manifest.status == "partial" and manifest.missing == [3]
        assert await h.fetch(RUN, folder=folder, allow_partial=True) == kept


async def test_newest_skips_a_partial_run(tmp_path: Path) -> None:
    transport, _ = site(tmp_path, newest_partial=True)
    async with hub(transport) as h:
        found = await h.newest(folder=tmp_path / "data")
    assert found == tmp_path / "data" / "TOT_PREC_2026120200.grib"


async def test_a_cached_file_that_changed_is_downloaded_again(tmp_path: Path) -> None:
    transport, asked = site(tmp_path)
    folder = tmp_path / "data"
    async with hub(transport) as h:
        found = await h.fetch(RUN, folder=folder)
        found.write_bytes(found.read_bytes()[:500])  # a disk that lost a part
        again = await h.fetch(RUN, folder=folder)
    assert again == found and Manifest.read(found) is not None
    assert Manifest.read(found).matches(found)  # type: ignore[union-attr]
    assert sum(p.endswith(FILE) for p in asked) == 2
    assert len(list((folder / "quarantine").iterdir())) == 1


async def test_a_legacy_file_is_adopted_with_no_invented_times(tmp_path: Path) -> None:
    folder = tmp_path / "data"
    folder.mkdir()
    (folder / "TOT_PREC_2026120212.grib").write_bytes(grib(tmp_path, RUN))
    transport, asked = site(tmp_path)
    async with hub(transport) as h:
        found = await h.fetch(RUN, folder=folder)
    manifest = Manifest.read(found)
    assert manifest is not None and manifest.origin == "adopted"
    assert manifest.retrieved_at is None and manifest.first_seen is None
    assert manifest.server_modified is None
    assert not any(p.endswith(".grib") for p in asked)


async def test_a_legacy_file_that_fails_is_replaced(tmp_path: Path) -> None:
    folder = tmp_path / "data"
    folder.mkdir()
    (folder / "TOT_PREC_2026120212.grib").write_bytes(b"<html>")
    transport, _ = site(tmp_path)
    async with hub(transport) as h:
        found = await h.fetch(RUN, folder=folder)
        assert inspect(found).start == RUN
        legacy = folder / "TOT_PREC_2026120200.grib"
        legacy.write_bytes(b"old")
        assert await h.fetch(OLDER, folder=folder, verify=False) == legacy  # trusted as it is
        assert legacy.read_bytes() == b"old"


async def test_concurrent_fetches_download_once(tmp_path: Path) -> None:
    transport, asked = site(tmp_path)
    folder = tmp_path / "data"
    async with hub(transport) as h:
        found = await asyncio.gather(*(h.fetch(RUN, folder=folder) for _ in range(4)))
    assert len(set(found)) == 1
    assert sum(p.endswith(FILE) for p in asked) == 1
    assert not list(folder.glob("*.lock"))


async def test_newest_skips_a_run_being_written_and_keeps_two(tmp_path: Path) -> None:
    for old in ("TOT_PREC_2026113000.grib", "TOT_PREC_2026113012.grib"):
        (tmp_path / old).write_bytes(b"old")
        (tmp_path / (old + ".json")).write_text("{}")
    transport, _ = site(tmp_path, newest_written=False)
    folder = tmp_path
    async with hub(transport) as h:
        found = await h.newest(folder=folder)
    assert found == tmp_path / "TOT_PREC_2026120200.grib"
    assert sorted(p.name for p in tmp_path.glob("TOT_PREC_*")) == [
        "TOT_PREC_2026113012.grib",
        "TOT_PREC_2026113012.grib.json",
        "TOT_PREC_2026120200.grib",
        "TOT_PREC_2026120200.grib.json",
    ]


async def test_no_file_anywhere(tmp_path: Path) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("LEVELS/"):
            return httpx.Response(200, text=INDEX)
        return httpx.Response(200, text="")

    async with hub(httpx.MockTransport(handle)) as h:
        assert await h.newest(folder=tmp_path) is None
        with pytest.raises(Icon2iError, match="no TOT_PREC"):
            await h.download(RUN)
        with pytest.raises(Icon2iError, match="no TOT_PREC"):
            await h.fetch(RUN, folder=tmp_path)


async def test_download_names_the_level(tmp_path: Path) -> None:
    listing = entry("x_2026120212_layer-0.grib", 3) + entry("x_2026120212_layer-1.grib", 3)

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("W_SO/"):
            return httpx.Response(200, text=listing)
        return httpx.Response(200, content=request.url.path[-12:].encode())

    async with hub(httpx.MockTransport(handle)) as h:
        with pytest.raises(Icon2iError, match="name one"):
            await h.download(RUN, "W_SO")
        assert await h.download(RUN, "W_SO", level="layer-1") == b"layer-1.grib"


def test_quarantine_keeps_the_newest(tmp_path: Path) -> None:
    for k in range(6):
        bad = tmp_path / f"bad{k}.grib"
        bad.write_bytes(b"x")
        quarantine(bad, keep=3)
    assert len(list((tmp_path / "quarantine").iterdir())) == 3


async def test_own_client_is_closed() -> None:
    h = MeteoHub()
    await h.aclose()
    assert h._client.is_closed


@pytest.mark.live
async def test_live_newest(tmp_path: Path) -> None:  # pragma: no cover - the network
    from icon2i import Run

    async with MeteoHub() as h:
        runs = await h.runs()
        assert runs and runs[0].hour in (0, 12)
        found = await h.newest(folder=tmp_path)
    assert found is not None
    manifest = Manifest.read(found)
    assert manifest is not None and manifest.status == "complete" and manifest.matches(found)
    assert manifest.leads == list(range(73)) and manifest.parameter == [0, 1, 52]
    run = Run(found)
    assert run.verified and run.status == "complete" and run.start in runs
    hour = run.rain(run.times[1])
    assert hour is not None and hour.data.shape == run.shape == (761, 761)
    assert hour.resets == 0
