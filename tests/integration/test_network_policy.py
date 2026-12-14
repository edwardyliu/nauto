"""The network policy is enforced by the browser for navigations and requests."""

from __future__ import annotations

import pytest

import nauto
from nauto import Job, NetworkPolicy, Status
from tests.integration.conftest import failures, integration_config, run_script
from tests.support import flow

pytestmark = [pytest.mark.integration, pytest.mark.asyncio(loop_scope="session")]


async def test_local_files_are_never_reachable(runner: nauto.Runner, site: str) -> None:
    result = await run_script(runner, site, 'goto("file:///etc/passwd")')
    assert result.status is Status.FAILED
    assert "scheme 'file' is not allowed" in failures(result)[0]


async def run_with_policy(site: str, policy: NetworkPolicy, source: str) -> nauto.JobResult:
    config = integration_config(network=policy, concurrency=1)
    workflow = flow(source, "policy")
    report = await nauto.Runner(config).run([Job.of(workflow, variables={"base": site})])
    return report.jobs[0]


async def test_private_networks_can_be_blocked(site: str) -> None:
    result = await run_with_policy(
        site, NetworkPolicy(block_private_networks=True), 'goto("${base}/index.html")'
    )
    assert result.status is Status.FAILED
    assert "private or local network address" in failures(result)[0]


async def test_redirects_to_disallowed_hosts_are_blocked(site: str) -> None:
    port = site.rsplit(":", 1)[1]
    policy = NetworkPolicy(allow_hosts=("127.0.0.1",))
    allowed = await run_with_policy(site, policy, 'goto("${base}/index.html")')
    assert allowed.ok, failures(allowed)
    blocked = await run_with_policy(
        site, policy, f'goto("${{base}}/redirect?to=http://localhost:{port}/index.html")'
    )
    # The redirect hop is refused by the egress proxy, so the navigation itself fails.
    assert blocked.status is Status.FAILED
    failed = blocked.workflows[0].failed_step
    assert failed is not None
    assert failed.code == "NAVIGATION_FAILED", failures(blocked)
