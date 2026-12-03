from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from limen_common.http import RetryPolicy

from icon2i import BASE, Icon2iError, MeteoHub
from icon2i.meteohub import file_name, parse_files, parse_runs, run_name

RUN = datetime(2026, 12, 2, 12, tzinfo=UTC)
OLDER = datetime(2026, 12, 2, 0, tzinfo=UTC)
INDEX = (
    '<a href="../">../</a><a href="2026120200/">2026120200/</a>'
    '<a href="2026120212/">2026120212/</a><a href="ICON_2I_shortname_parameter_index.txt">x</a>'
)
FILE = "ICON_2I_SURFACE_PRESSURE_LEVELS_2026120212_surface-0.grib"


def site(
    *, newest_written: bool = True, fail_first: int = 0
) -> tuple[httpx.MockTransport, list[str]]:
    asked: list[str] = []
    failures = [fail_first]

    def handle(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        asked.append(path)
        if failures[0] > 0:
            failures[0] -= 1
            return httpx.Response(503)
        if path.endswith("ICON-2I_SURFACE_PRESSURE_LEVELS/"):
            return httpx.Response(200, text=INDEX)
        if path.endswith("2026120212/TOT_PREC/"):
            return httpx.Response(200, text=f'<a href="{FILE}">x</a>' if newest_written else "")
        if path.endswith("2026120200/TOT_PREC/"):
            return httpx.Response(200, text='<a href="old.grib">x</a>')
        if path.endswith(".grib"):
            return httpx.Response(200, content=b"GRIB" + path.encode())
        return httpx.Response(404)

    return httpx.MockTransport(handle), asked


def hub(transport: httpx.MockTransport) -> MeteoHub:
    return MeteoHub(
        httpx.AsyncClient(transport=transport), policy=RetryPolicy(retries=2, backoff_s=0)
    )


def test_parsing() -> None:
    assert parse_runs(INDEX) == [RUN, OLDER]
    assert parse_files(f'<a href="{FILE}">a</a><a href="{FILE}">b</a><a href="x.txt">c</a>') == [
        FILE
    ]
    assert run_name(RUN) == "2026120212"
    assert file_name(RUN, "TOT_PREC") == "TOT_PREC_2026120212.grib"


async def test_runs_and_files() -> None:
    transport, _ = site()
    async with hub(transport) as h:
        assert await h.runs() == [RUN, OLDER]
        assert await h.files(RUN) == [FILE]
        assert await h.files(RUN, "T_2M") == []  # a 404 is no file
        assert h.url(RUN).startswith(BASE)
        with pytest.raises(Icon2iError, match="short name"):
            h.url(RUN, "../etc")


async def test_retries_a_busy_server() -> None:
    transport, asked = site(fail_first=2)
    async with hub(transport) as h:
        assert await h.runs() == [RUN, OLDER]
    assert len(asked) == 3


async def test_a_server_error_after_the_retries_is_raised() -> None:
    transport, _ = site(fail_first=9)
    async with hub(transport) as h:
        with pytest.raises(httpx.HTTPStatusError):
            await h.files(RUN)


async def test_fetch_downloads_once(tmp_path: Path) -> None:
    transport, asked = site()
    async with hub(transport) as h:
        first = await h.fetch(RUN, folder=tmp_path)
        again = await h.fetch(RUN, folder=tmp_path)
    assert first == again == tmp_path / "TOT_PREC_2026120212.grib"
    assert first.read_bytes().endswith(FILE.encode())
    assert sum(p.endswith(".grib") for p in asked) == 1


async def test_newest_skips_a_run_being_written_and_keeps_two(tmp_path: Path) -> None:
    for old in ("TOT_PREC_2026113000.grib", "TOT_PREC_2026113012.grib"):
        (tmp_path / old).write_bytes(b"old")
    transport, _ = site(newest_written=False)
    async with hub(transport) as h:
        found = await h.newest(folder=tmp_path)
    assert found == tmp_path / "TOT_PREC_2026120200.grib"
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "TOT_PREC_2026113012.grib",
        "TOT_PREC_2026120200.grib",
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
    run = Run(found)
    assert run.start == runs[0] or run.start in runs
    hour = run.rain(run.times[1])
    assert hour is not None and hour.data.shape == run.shape
