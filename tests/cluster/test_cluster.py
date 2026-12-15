"""The cluster: Redis Streams store, workers and the gateway, on fakeredis and the fake
driver (Python jobs run in a real script host process)."""

from __future__ import annotations

import asyncio
import json
import textwrap
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path
from typing import Any

import fakeredis
import httpx
import pytest
from pydantic import SecretStr

from nauto.cluster.gateway import create_app
from nauto.cluster.protocol import JobSpec, RunRequest
from nauto.cluster.settings import ClusterSettings
from nauto.cluster.store import RunStore
from nauto.cluster.worker import Worker
from nauto.core.config import RunnerConfig
from tests.support import FakeDriver

TOKEN = "a-long-random-access-token"

WORKFLOWS = json.dumps(
    {
        "workflows": [
            {
                "name": "home",
                "steps": [
                    {"action": "goto", "url": "https://shop.example/${sku}"},
                    {"action": "log", "message": "at ${sku}"},
                ],
            },
            {"name": "cart", "steps": [{"action": "goto", "url": "https://shop.example/cart"}]},
        ]
    }
)
SLOW = json.dumps({"name": "slow", "steps": [{"action": "sleep", "seconds": 30}]})
SHOP = textwrap.dedent(
    '''
    """Shop tasks."""
    import nauto

    @nauto.task
    def buy(page: nauto.Page, sku: str, qty: int = 1) -> dict:
        """Buy something."""
        page.goto("https://shop.example/" + sku)
        nauto.log(f"bought {sku}")
        return {"sku": sku, "qty": qty, "title": page.title()}
    '''
)


@pytest.fixture
def redis() -> fakeredis.FakeAsyncRedis:
    return fakeredis.FakeAsyncRedis(server=fakeredis.FakeServer())


@pytest.fixture
def library(tmp_path: Path) -> Path:
    folder = tmp_path / "scripts"
    folder.mkdir()
    (folder / "shop.json").write_text(WORKFLOWS, encoding="utf-8")
    (folder / "slow.json").write_text(SLOW, encoding="utf-8")
    (folder / "shop_py.py").write_text(SHOP, encoding="utf-8")
    return folder


def settings_for(library: Path, **overrides: Any) -> ClusterSettings:
    base = ClusterSettings(
        queue="test",
        scripts_dir=library,
        artifacts_dir=library.parent / "artifacts",
        labels=("chromium", "firefox"),
        capacity=4,
        trusted_hosts=(),
    )
    if isinstance(overrides.get("api_token"), str):
        overrides["api_token"] = SecretStr(overrides["api_token"])
    return base.model_copy(update=overrides)  # unvalidated: tests use tiny leases


def store_of(redis: fakeredis.FakeAsyncRedis) -> RunStore:
    return RunStore(redis, "test")


@pytest.fixture
async def gateway(
    redis: fakeredis.FakeAsyncRedis, library: Path
) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(settings_for(library), redis=redis, environ={})
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client


class Cluster:
    """Workers started (and drained) by a test."""

    def __init__(self, redis: fakeredis.FakeAsyncRedis, library: Path) -> None:
        self.redis = redis
        self.library = library
        self.workers: list[tuple[Worker, asyncio.Task[None]]] = []

    async def start(self, *, driver: FakeDriver | None = None, **overrides: Any) -> Worker:
        config = RunnerConfig(
            driver="fake",
            artifacts_dir=None,
            live_view_interval=None,
            network={"block_private_networks": False},
        )
        worker = Worker(
            store_of(self.redis),
            settings_for(self.library, **overrides),
            config,
            driver=driver or FakeDriver(),
            worker_id=f"w{len(self.workers)}",
        )
        task = asyncio.create_task(worker.run())
        self.workers.append((worker, task))
        await until(lambda: self._registered(worker.id))
        return worker

    async def _registered(self, worker_id: str) -> bool:
        return any(info["id"] == worker_id for info in await store_of(self.redis).workers())

    async def stop(self) -> None:
        for worker, _ in self.workers:
            await worker.stop()
        await asyncio.gather(*(task for _, task in self.workers), return_exceptions=True)


@pytest.fixture
async def cluster(redis: fakeredis.FakeAsyncRedis, library: Path) -> AsyncIterator[Cluster]:
    running = Cluster(redis, library)
    try:
        yield running
    finally:
        await asyncio.wait_for(running.stop(), 30)


async def until(check: Callable[[], Awaitable[bool]], within: float = 20) -> None:
    deadline = time.monotonic() + within
    while not await check():
        if time.monotonic() > deadline:
            raise AssertionError("timed out waiting")
        await asyncio.sleep(0.05)


async def finished(client: httpx.AsyncClient, run_id: str, within: float = 30) -> dict[str, Any]:
    record: dict[str, Any] = {}

    async def done() -> bool:
        nonlocal record
        record = (await client.get(f"/api/runs/{run_id}")).json()["data"]
        return record["status"] not in {"queued", "running"}

    await until(done, within)
    return record


def job(run_id: str = "r1", index: int = 0, browser: str = "chromium", **fields: Any) -> JobSpec:
    return JobSpec(
        run_id=run_id,
        job_id=f"j{index}",
        index=index,
        name=f"job {index}",
        browser=browser,
        kind="workflow",
        **fields,
    )


# ---------------------------------------------------------------- store
async def test_streams_deliver_each_job_once_and_track_leases(
    redis: fakeredis.FakeAsyncRedis,
) -> None:
    store = store_of(redis)
    jobs = [job(index=i) for i in range(3)] + [job(index=3, browser="firefox")]
    await store.create_run(
        "r1", kind="workflow", title="t", jobs=jobs, browsers=["chromium", "firefox"]
    )
    await store.enqueue(jobs)
    assert await store.queued() == {
        "chromium": {"waiting": 3, "running": 0},
        "firefox": {"waiting": 1, "running": 0},
    }

    first = await store.claim(["chromium"], "w1", count=2, block_ms=10)
    second = await store.claim(["chromium", "firefox"], "w2", count=5, block_ms=10)
    assert [d.job.job_id for d in first] == ["j0", "j1"]
    assert sorted(d.job.job_id for d in second) == ["j2", "j3"]
    assert await store.queued() == {
        "chromium": {"waiting": 0, "running": 3},
        "firefox": {"waiting": 0, "running": 1},
    }

    await store.ack(first[0])
    await asyncio.sleep(0.05)
    await store.renew(second, "w2")  # w2 is alive, w1 stopped renewing j1
    taken = await store.reclaim(["chromium", "firefox"], "w3", idle_ms=40, count=10)
    assert [(d.job.job_id, d.deliveries) for d in taken] == [("j1", 2)]


async def test_results_are_stored_once_and_close_the_run(redis: fakeredis.FakeAsyncRedis) -> None:
    store = store_of(redis)
    jobs = [job(index=0), job(index=1)]
    await store.create_run("r1", kind="workflow", title="t", jobs=jobs, browsers=["chromium"])
    assert await store.finish_job(
        "r1", "j0", {"job_id": "j0", "index": 0, "status": "passed", "name": "a"}, "passed"
    )
    assert not await store.finish_job("r1", "j0", {"status": "failed"}, "failed")  # redelivered
    assert (await store.run("r1") or {})["status"] == "queued"
    assert await store.finish_job(
        "r1", "j1", {"job_id": "j1", "index": 1, "status": "failed", "error": "boom"}, "failed"
    )
    record = await store.run("r1") or {}
    assert record["status"] == "failed"
    assert (record["jobs_passed"], record["jobs_failed"], record["jobs_done"]) == (1, 1, 2)
    assert [row["status"] for row in record["result"]["rows"]] == ["passed", "failed"]
    assert await redis.ttl(store.run_key("r1")) > 0


async def test_events_page_with_a_cursor_and_frames_need_a_watcher(
    redis: fakeredis.FakeAsyncRedis,
) -> None:
    store = store_of(redis)
    await store.add_events("r1", [{"kind": "log", "message": str(i)} for i in range(5)])
    page, cursor = await store.events("r1", "0", limit=3)
    rest, end = await store.events("r1", cursor)
    assert [e["message"] for e in page + rest] == ["0", "1", "2", "3", "4"]
    assert await store.events("r1", end) == ([], end)
    assert await store.watched("r1", ["j1", "j2"]) == set()
    await store.watch("r1", "j2")
    assert await store.watched("r1", ["j1", "j2"]) == {"j2"}


def test_run_requests_are_validated() -> None:
    with pytest.raises(ValueError, match="give a script or workflows"):
        RunRequest.model_validate({})
    with pytest.raises(ValueError, match="invalid input name"):
        RunRequest.model_validate({"workflows": {"id": "shop"}, "inputs": {"bad name": 1}})
    with pytest.raises(ValueError, match="library script id or its source"):
        RunRequest.model_validate({"script": {}})
    assert RunRequest.model_validate(
        {"script": {"id": "shop_py"}, "rows": [{"sku": "a"}]}
    ).rows == [{"sku": "a"}]


# ---------------------------------------------------------------- runs end to end
async def test_workflow_run_fans_out_over_rows_and_browsers(
    gateway: httpx.AsyncClient, cluster: Cluster
) -> None:
    driver = FakeDriver()
    await cluster.start(driver=driver)
    reply = await gateway.post(
        "/api/runs",
        json={
            "workflows": {"id": "shop"},
            "rows": [{"sku": "a"}, {"sku": "b"}],
            "browsers": ["chromium", "firefox"],
        },
    )
    assert reply.status_code == 202, reply.text
    data = reply.json()["data"]
    assert data["jobs"] == 8  # 2 workflows x 2 rows x 2 browsers
    assert "warning" not in data
    record = await finished(gateway, data["run_id"])
    assert record["status"] == "passed"
    assert record["jobs_passed"] == 8
    assert {job["status"] for job in record["jobs"]} == {"passed"}
    assert {job["browser"] for job in record["jobs"]} == {"chromium", "firefox"}
    assert any(job["name"] == "home[2] (firefox)" for job in record["jobs"])
    results = (await gateway.get(f"/api/runs/{data['run_id']}/results")).json()["data"]
    assert len(results) == 8
    assert all(result["worker"] == "w0" for result in results)
    events = (await gateway.get(f"/api/runs/{data['run_id']}/events")).json()["data"]
    assert any(event.get("message") == "at b" for event in events["events"])
    assert "https://shop.example/a" in [
        call.args["url"] for call in driver.calls if call.name == "goto"
    ]


async def test_python_run_uses_a_script_host(gateway: httpx.AsyncClient, cluster: Cluster) -> None:
    await cluster.start()
    reply = await gateway.post(
        "/api/runs",
        json={"script": {"id": "shop_py"}, "rows": [{"sku": "a"}, {"sku": "b", "qty": 3}]},
    )
    assert reply.status_code == 202, reply.text
    run_id = reply.json()["data"]["run_id"]
    record = await finished(gateway, run_id, within=60)
    assert record["status"] == "passed", [
        (r["status"], r["error"]) for r in record["result"]["rows"]
    ]
    assert [row["value"]["sku"] for row in record["result"]["rows"]] == ["a", "b"]
    assert record["result"]["rows"][1]["value"]["qty"] == 3
    assert record["title"] == "shop_py: buy (2 rows)"
    events = (await gateway.get(f"/api/runs/{run_id}/events")).json()["data"]["events"]
    assert any(event.get("message") == "bought b" for event in events)


async def test_python_inputs_are_checked_before_queueing(gateway: httpx.AsyncClient) -> None:
    reply = await gateway.post(
        "/api/runs", json={"script": {"id": "shop_py"}, "rows": [{"color": "red"}]}
    )
    assert reply.status_code == 400
    assert "no input named 'color'" in reply.json()["message"]
    reply = await gateway.post("/api/runs", json={"script": {"source": "import nauto\n"}})
    assert reply.status_code == 400
    assert "defines no task" in reply.json()["message"]
    reply = await gateway.post("/api/runs", json={"script": {"source": "def (:\n"}})
    assert reply.status_code == 400
    assert reply.json()["line"] == 1


async def test_cancel_stops_running_and_queued_jobs(
    gateway: httpx.AsyncClient, cluster: Cluster
) -> None:
    await cluster.start(capacity=1)
    reply = await gateway.post(
        "/api/runs", json={"workflows": {"id": "slow"}, "rows": [{}, {}, {}]}
    )
    run_id = reply.json()["data"]["run_id"]

    async def running() -> bool:
        record = (await gateway.get(f"/api/runs/{run_id}")).json()["data"]
        return any(job["status"] == "running" for job in record["jobs"])

    await until(running)
    assert (await gateway.post(f"/api/runs/{run_id}/cancel")).status_code == 202
    record = await finished(gateway, run_id)
    assert record["status"] == "cancelled"
    assert record["jobs_skipped"] == 3
    assert (await gateway.post(f"/api/runs/{run_id}/cancel")).status_code == 409


async def test_jobs_of_a_dead_worker_are_taken_over(
    redis: fakeredis.FakeAsyncRedis, gateway: httpx.AsyncClient, cluster: Cluster
) -> None:
    reply = await gateway.post(
        "/api/runs", json={"workflows": {"id": "shop"}, "inputs": {"sku": "a"}}
    )
    run_id = reply.json()["data"]["run_id"]
    store = store_of(redis)
    ghost = await store.claim(["chromium"], "ghost", count=10, block_ms=10)  # then "dies"
    assert len(ghost) == 2
    await cluster.start(lease_seconds=0.3)
    record = await finished(gateway, run_id)
    assert record["status"] == "passed", [
        (r["status"], r["error"]) for r in record["result"]["rows"]
    ]
    assert (await store.queued())["chromium"] == {"waiting": 0, "running": 0}


async def test_a_job_that_keeps_losing_its_worker_is_given_up(
    redis: fakeredis.FakeAsyncRedis, gateway: httpx.AsyncClient, cluster: Cluster
) -> None:
    reply = await gateway.post("/api/runs", json={"workflows": {"id": "shop"}})
    run_id = reply.json()["data"]["run_id"]
    store = store_of(redis)
    for name in ("ghost1", "ghost2"):
        assert await store.claim(["chromium"], name, count=10, block_ms=10) or await store.reclaim(
            ["chromium"], name, idle_ms=0, count=10
        )
        await asyncio.sleep(0.01)
    await cluster.start(lease_seconds=0.2, max_deliveries=1)
    record = await finished(gateway, run_id)
    assert record["status"] == "failed"
    assert "given up after" in record["result"]["rows"][0]["error"]
    assert await redis.xlen(store.dead_key) == 2


async def test_a_draining_worker_hands_running_jobs_back(
    redis: fakeredis.FakeAsyncRedis, gateway: httpx.AsyncClient, cluster: Cluster
) -> None:
    worker = await cluster.start(drain_seconds=0)
    reply = await gateway.post("/api/runs", json={"workflows": {"id": "slow"}})
    run_id = reply.json()["data"]["run_id"]

    async def running() -> bool:
        record = (await gateway.get(f"/api/runs/{run_id}")).json()["data"]
        return bool(record["status"] == "running")

    await until(running)
    await worker.stop()
    await asyncio.wait_for(cluster.workers[0][1], 10)
    store = store_of(redis)
    assert (await store.queued())["chromium"] == {
        "waiting": 0,
        "running": 1,
    }  # still claimed: reclaimable
    assert (await store.run(run_id) or {})["jobs_done"] == 0
    assert await store.workers() == []


async def test_a_run_can_pick_workflows(gateway: httpx.AsyncClient) -> None:
    reply = await gateway.post("/api/runs", json={"workflows": {"id": "shop", "only": ["cart"]}})
    assert reply.json()["data"]["jobs"] == 1
    reply = await gateway.post("/api/runs", json={"workflows": {"id": "shop", "only": ["nope"]}})
    assert reply.status_code == 400
    assert "no workflow named 'nope'" in reply.json()["message"]


async def test_runs_wait_for_a_worker_that_serves_their_browser(gateway: httpx.AsyncClient) -> None:
    reply = await gateway.post(
        "/api/runs", json={"workflows": {"id": "shop"}, "browsers": ["webkit"]}
    )
    assert reply.status_code == 202
    assert "no worker serves webkit" in reply.json()["data"]["warning"]
    assert (await gateway.get("/api/queues")).json()["data"] == {
        "webkit": {"waiting": 2, "running": 0}
    }
    assert (
        await gateway.post(
            "/api/runs", json={"workflows": {"id": "shop"}, "browsers": ["netscape"]}
        )
    ).status_code == 400


async def test_the_live_stream_ends_when_the_run_does(
    gateway: httpx.AsyncClient, cluster: Cluster
) -> None:
    await cluster.start()
    run_id = (await gateway.post("/api/runs", json={"workflows": {"id": "shop"}})).json()["data"][
        "run_id"
    ]
    async with gateway.stream("GET", f"/api/runs/{run_id}/stream") as stream:
        assert stream.headers["content-type"].startswith("text/event-stream")
        kinds = [line[7:] async for line in stream.aiter_lines() if line.startswith("event: ")]
    assert kinds[-1] == "end"
    assert "run" in kinds
    assert "log" in kinds


async def test_frames_are_served_only_while_watched(
    gateway: httpx.AsyncClient, redis: fakeredis.FakeAsyncRedis
) -> None:
    store = store_of(redis)
    run_id, job_id = "a" * 32, "b" * 32
    reply = await gateway.get(f"/api/runs/{run_id}/frames/{job_id}")
    assert reply.status_code == 204
    assert await store.watched(run_id, [job_id]) == {job_id}
    await store.put_frame(run_id, job_id, b"\xff\xd8jpeg")
    reply = await gateway.get(f"/api/runs/{run_id}/frames/{job_id}")
    assert (reply.status_code, reply.headers["content-type"], reply.content) == (
        200,
        "image/jpeg",
        b"\xff\xd8jpeg",
    )


# ---------------------------------------------------------------- sessions
async def test_remote_sessions_relay_tools_to_their_worker(
    gateway: httpx.AsyncClient, cluster: Cluster
) -> None:
    await cluster.start()
    opened = await gateway.post("/api/sessions", json={"browser": "chromium", "name": "agent"})
    assert opened.status_code == 201, opened.text
    session = opened.json()["data"]
    assert (session["worker"], session["browser"], session["name"]) == ("w0", "chromium", "agent")
    listed = (await gateway.get("/api/sessions")).json()["data"]
    assert [s["id"] for s in listed] == [session["id"]]

    tool = f"/api/sessions/{session['id']}/tools"
    reply = await gateway.post(f"{tool}/navigate", json={"url": "https://shop.example/"})
    assert reply.status_code == 200, reply.text
    reply = await gateway.post(f"{tool}/click", json={})
    assert reply.status_code == 400
    assert "target" in reply.json()["message"]
    assert (await gateway.post(f"{tool}/browser_open", json={})).status_code == 404

    assert (await gateway.delete(f"/api/sessions/{session['id']}")).status_code == 200
    assert (await gateway.get("/api/sessions")).json()["data"] == []
    assert (await gateway.post(f"{tool}/navigate", json={"url": "https://x.example/"})).json()[
        "code"
    ] == "SESSION_NOT_FOUND"


# ---------------------------------------------------------------- gateway
async def test_gateway_requires_the_token(redis: fakeredis.FakeAsyncRedis, library: Path) -> None:
    app = create_app(settings_for(library, api_token=TOKEN), redis=redis, environ={})
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        assert (await client.get("/api/health")).status_code == 200
        denied = await client.get("/api/runs")
        assert denied.status_code == 401
        assert denied.json()["code"] == "UNAUTHORIZED"
        assert (
            await client.get("/api/runs", headers={"Authorization": f"Bearer {TOKEN}"})
        ).status_code == 200
        assert (await client.get("/api/session")).json()["data"] == {
            "required": True,
            "authenticated": False,
        }
        assert (
            await client.post("/api/session", json={"token": "wrong-token-xxxxxxxxx"})
        ).status_code == 401
        signed = await client.post("/api/session", json={"token": TOKEN})
        assert signed.status_code == 200
        cookie = signed.headers["set-cookie"]
        assert "httponly" in cookie.lower()
        assert "samesite=strict" in cookie.lower()
        assert (await client.get("/api/runs")).status_code == 200  # the cookie
        client.cookies.set("nauto_session", "1.forged")
        assert (await client.get("/api/runs")).status_code == 401
        await client.delete("/api/session")


async def test_gateway_hardening(
    gateway: httpx.AsyncClient, redis: fakeredis.FakeAsyncRedis, library: Path
) -> None:
    reply = await gateway.get("/api/config")
    assert reply.headers["x-frame-options"] == "DENY"
    assert "frame-ancestors 'none'" in reply.headers["content-security-policy"]
    assert reply.json()["data"]["editable"] is True
    form = await gateway.post(
        "/api/runs", content=b"a=b", headers={"Content-Type": "application/x-www-form-urlencoded"}
    )
    assert form.status_code == 415
    huge = await gateway.post(
        "/api/scripts/validate",
        content=b"{" + b" " * 2_000_000 + b"}",
        headers={"Content-Type": "application/json"},
    )
    assert huge.status_code == 413
    missing = await gateway.get("/api/nothing")
    assert (missing.status_code, missing.json()["code"]) == (404, "NOT_FOUND")
    assert (await gateway.get("/api/runs/not-an-id")).status_code == 404

    app = create_app(
        settings_for(library, trusted_hosts=("nauto.example",)), redis=redis, environ={}
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://evil.example"
    ) as client:
        assert (await client.get("/api/health")).status_code == 400


async def test_script_library(gateway: httpx.AsyncClient, library: Path) -> None:
    scripts = {s["id"]: s for s in (await gateway.get("/api/scripts")).json()["data"]}
    assert scripts["shop"]["workflows"][0]["name"] == "home"
    assert scripts["shop_py"]["tasks"][0]["name"] == "buy"
    assert scripts["shop"]["editable"] is True

    bad = await gateway.post(
        "/api/scripts/validate",
        json={"source": '{"name": "x", "steps": [{"action": "fly"}]}', "format": "json"},
    )
    assert bad.status_code == 400
    assert "fly" in bad.json()["message"]
    good = await gateway.post("/api/scripts/validate", json={"source": SHOP, "format": "python"})
    assert good.json()["data"]["tasks"][0]["name"] == "buy"

    created = await gateway.put("/api/scripts/new-one", json={"source": SLOW, "format": "json"})
    assert created.status_code == 201
    assert (
        await gateway.put("/api/scripts/new-one", json={"source": SHOP, "format": "python"})
    ).status_code == 200
    assert sorted(p.name for p in library.iterdir() if p.stem == "new-one") == ["new-one.py"]
    assert (await gateway.get("/api/scripts/new-one")).json()["data"]["source"] == SHOP
    assert (
        await gateway.put("/api/scripts/Bad Name", json={"source": SLOW, "format": "json"})
    ).status_code == 400
    assert (await gateway.delete("/api/scripts/new-one")).status_code == 200
    assert (await gateway.delete("/api/scripts/new-one")).status_code == 404
    assert "python" in (await gateway.get("/api/reference")).json()["data"]


async def test_artifacts_stay_inside_their_folder(
    gateway: httpx.AsyncClient, library: Path
) -> None:
    root = library.parent / "artifacts"
    (root / "run").mkdir(parents=True)
    (root / "run" / "shot.png").write_bytes(b"png")
    (library.parent / "secret.txt").write_text("no", encoding="utf-8")
    assert (await gateway.get("/api/artifacts/run/shot.png")).content == b"png"
    assert (await gateway.get("/api/artifacts/../secret.txt")).status_code == 404
    assert (await gateway.get("/api/artifacts/run/%2e%2e/%2e%2e/secret.txt")).status_code == 404


def test_serve_refuses_to_listen_beyond_loopback_without_a_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from nauto.cluster import cli
    from nauto.core.errors import ConfigError

    monkeypatch.delenv("NAUTO_API_TOKEN", raising=False)
    with pytest.raises(ConfigError, match="without NAUTO_API_TOKEN"):
        cli.serve(host="0.0.0.0", port=5000)
