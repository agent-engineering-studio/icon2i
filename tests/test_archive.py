from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from limen_common.http import RetryPolicy

from icon2i import Archive, Icon2iError, Manifest, MeteoHub
from icon2i.archive import OBSERVATIONS, PINS
from icon2i.manifest import sidecar
from tests.conftest import write_run
from tests.test_meteohub import FILE, OLDER, RUN, SMALL, grib, site

T0 = datetime(2026, 12, 2, 13, 55, tzinfo=UTC)


class Clock:
    def __init__(self, now: datetime) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


def hub(transport: httpx.MockTransport, clock: Clock) -> MeteoHub:
    return MeteoHub(
        httpx.AsyncClient(transport=transport),
        policy=RetryPolicy(retries=1, backoff_s=0),
        expected=SMALL,
        clock=clock,
    )


def downloads(asked: list[str]) -> int:
    return sum(p.endswith(".grib") for p in asked)


async def test_inventory_then_acquire_keeps_the_first_sighting(tmp_path: Path) -> None:
    transport, asked = site(tmp_path)
    clock = Clock(T0)
    archive = Archive(tmp_path / "archive")
    async with hub(transport, clock) as h:
        found = await archive.inventory(h)
        assert [one.name for one in found[RUN]["TOT_PREC"]] == [FILE]
        assert downloads(asked) == 0  # nothing downloaded
        clock.now = T0 + timedelta(hours=3)
        await archive.inventory(h)  # a second sighting does not move the first
        assert archive.first_seen(RUN, "TOT_PREC", FILE) == T0
        clock.now = T0 + timedelta(hours=5)
        path = await archive.acquire(h, RUN)
        again = await archive.acquire(h, RUN)
    assert (
        path
        == again
        == archive.path(RUN)
        == tmp_path / "archive/2026120212/TOT_PREC_2026120212.grib"
    )
    assert downloads(asked) == 1  # idempotent
    manifest = Manifest.read(path)
    assert manifest is not None
    assert manifest.first_seen == T0 and manifest.retrieved_at == T0 + timedelta(hours=5)
    assert manifest.server_modified == datetime(2026, 12, 2, 13, 53, tzinfo=UTC)
    assert archive.first_seen(RUN, "T_2M", "x") is None


async def test_acquire_without_inventory_sees_it_now(tmp_path: Path) -> None:
    transport, _ = site(tmp_path)
    archive = Archive(tmp_path / "archive")
    async with hub(transport, Clock(T0)) as h:
        path = await archive.acquire(h, OLDER)
    manifest = Manifest.read(path)
    assert manifest is not None and manifest.first_seen == manifest.retrieved_at == T0


async def test_acquire_a_run_not_written(tmp_path: Path) -> None:
    transport, _ = site(tmp_path, newest_written=False)
    async with hub(transport, Clock(T0)) as h:
        with pytest.raises(Icon2iError, match=r"\(yet\)"):
            await Archive(tmp_path / "a").acquire(h, RUN)


async def test_concurrent_acquisitions_download_once(tmp_path: Path) -> None:
    transport, asked = site(tmp_path)
    archive = Archive(tmp_path / "archive")
    async with hub(transport, Clock(T0)) as h:
        paths = await asyncio.gather(*(archive.acquire(h, RUN) for _ in range(5)))
    assert len(set(paths)) == 1 and downloads(asked) == 1
    assert not list(archive.root.rglob("*.lock"))


async def filled(tmp_path: Path) -> Archive:
    transport, _ = site(tmp_path)
    archive = Archive(tmp_path / "archive")
    async with hub(transport, Clock(T0)) as h:
        await archive.acquire(h, RUN)
        await archive.acquire(h, OLDER)
    older = datetime(2026, 12, 1, 12, tzinfo=UTC)
    data = archive.path(older)
    data.parent.mkdir(parents=True)
    data.write_bytes(grib(tmp_path, older))
    Manifest.read(archive.path(OLDER)).__class__
    from icon2i.grib import inspect
    from icon2i.meteohub import _manifest

    _manifest(data, inspect(data), "TOT_PREC", None, origin="downloaded").write(data)
    return archive


async def test_pins_and_retention(tmp_path: Path) -> None:
    archive = await filled(tmp_path)
    oldest = datetime(2026, 12, 1, 12, tzinfo=UTC)
    assert archive.runs() == [RUN, OLDER, oldest]
    archive.pin(oldest)
    archive.pin(oldest)
    assert archive.pinned() == [oldest]
    dry = archive.retain(1)
    assert not dry.applied and dry.keep == [RUN, oldest] and dry.pinned == [oldest]
    assert {p.parent.name for p in dry.remove} == {"2026120200"} and dry.bytes > 0
    assert archive.runs() == [RUN, OLDER, oldest]  # a dry run removes nothing
    done = archive.retain(1, apply=True)
    assert done.applied and archive.runs() == [RUN, oldest]
    assert archive.retain(1, apply=True).remove == []  # idempotent
    archive.unpin(oldest)
    assert archive.pinned() == []
    archive.retain(1, apply=True)
    assert archive.runs() == [RUN]
    with pytest.raises(Icon2iError, match="zero or more"):
        archive.retain(-1)


async def test_entries_sizes_and_verify(tmp_path: Path) -> None:
    archive = await filled(tmp_path)
    assert [e.run for e in archive.entries()] == archive.runs()
    sizes = archive.size()
    assert all(v > 0 for v in sizes.values())
    assert all(c.ok for c in archive.verify())
    archive.path(RUN).write_bytes(b"changed")
    sidecar(archive.path(OLDER)).unlink()
    verdict = {c.path.parent.name: c for c in archive.verify()}
    assert not verdict["2026120212"].ok and "SHA-256" in verdict["2026120212"].reason
    assert verdict["2026120200"].reason == "no manifest"


async def test_replay_offline_and_restore(tmp_path: Path) -> None:
    archive = await filled(tmp_path)
    # No hub here: the archive alone.
    run = archive.run(RUN)
    assert run.verified and run.start == RUN and run.last == RUN + timedelta(hours=3)
    hot = tmp_path / "hot"
    restored = archive.restore(RUN, to=hot)
    assert restored == hot / "TOT_PREC_2026120212.grib" and Manifest.read(restored) is not None
    transport, asked = site(tmp_path)
    async with hub(transport, Clock(T0)) as h:
        assert await h.fetch(RUN, folder=hot) == restored
    assert downloads(asked) == 0  # the restored file is trusted by its manifest
    with pytest.raises(Icon2iError, match="no T_2M"):
        archive.surface(RUN, "T_2M")
    archive.path(RUN).write_bytes(b"x")
    with pytest.raises(Icon2iError, match="no longer matches"):
        archive.run(RUN)


async def test_surface_from_the_archive(tmp_path: Path) -> None:
    import numpy as np

    body = write_run(
        tmp_path / "t.tif",
        [np.full((10, 10), 1.0, dtype="float32") for _ in range(4)],
        kind="T_2M",
        ref=RUN,
    ).read_bytes()
    listing = f'<a href="a_2026120212_heightAboveGround-2.grib">a</a> 02-Dec-2026 13:53 {len(body)}'

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("T_2M/"):
            return httpx.Response(200, text=listing)
        return httpx.Response(200, content=body)

    archive = Archive(tmp_path / "archive")
    async with hub(httpx.MockTransport(handle), Clock(T0)) as h:
        await archive.acquire(h, RUN, "T_2M")
    assert archive.surface(RUN, "T_2M").unit == "°C"


async def test_the_hot_cache_does_not_touch_the_archive(tmp_path: Path) -> None:
    transport, _ = site(tmp_path)
    data = tmp_path / "data"
    archive = Archive(data / "archive")
    async with hub(transport, Clock(T0)) as h:
        await archive.acquire(h, OLDER)
        for old in ("TOT_PREC_2026113000.grib", "TOT_PREC_2026113012.grib"):
            (data / old).write_bytes(b"old")
        await h.newest(folder=data, keep=1)
    assert archive.path(OLDER).exists()
    assert sorted(p.name for p in data.glob("TOT_PREC_*.grib")) == ["TOT_PREC_2026120212.grib"]


def test_an_empty_archive(tmp_path: Path) -> None:
    archive = Archive(tmp_path / "nothing")
    assert archive.entries() == [] and archive.runs() == [] and archive.verify() == []
    assert archive.pinned() == [] and "nothing" in repr(archive)
    assert Archive().root.name == "archive"


def test_broken_files_of_the_archive(tmp_path: Path) -> None:
    archive = Archive(tmp_path)
    (tmp_path / PINS).write_text("{nope")
    with pytest.raises(Icon2iError, match="not JSON"):
        archive.pinned()
    (tmp_path / PINS).write_text('["2026-12"]')
    with pytest.raises(Icon2iError, match="YYYYMMDDHH"):
        archive.pinned()
    (tmp_path / OBSERVATIONS).write_text("{}")
    assert archive.first_seen(RUN, "TOT_PREC", FILE) is None


@pytest.mark.live
async def test_live_archive(tmp_path: Path) -> None:  # pragma: no cover - the network
    archive = Archive(tmp_path / "archive")
    async with MeteoHub() as h:
        seen = await archive.inventory(h)
        newest = next(run for run, v in seen.items() if v["TOT_PREC"])
        path = await archive.acquire(h, newest)
        assert await archive.acquire(h, newest) == path  # idempotent
    manifest = Manifest.read(path)
    assert manifest is not None and manifest.status == "complete"
    assert manifest.first_seen is not None and manifest.retrieved_at is not None
    assert manifest.first_seen <= manifest.retrieved_at
    assert all(c.ok for c in archive.verify())
    run = archive.run(newest)  # offline
    places = [(15.29, 37.08), (9.19, 45.46), (12.50, 41.90)]
    batch = run.hourly(places, run.start, run.last)
    assert batch == {f.time: f.sample(places) for f in run.fields(run.start, run.last)}
    assert archive.retain(0).remove and archive.runs() == [newest]  # a dry run
