"""The nauto pytest plugin: browser tests that run in every browser you ask for.

It is installed with nauto and loads by itself. Ask for the ``page`` (or ``browser``)
fixture and write the test with the ordinary synchronous API::

    from nauto import Page, expect

    def test_sign_up(page: Page) -> None:
        page.goto("/form.html")                 # relative to --base-url
        page.fill("#name", "Ada")
        page.click("#submit")
        expect(page.find("#result")).to_contain_text("Welcome, Ada")

Run it in several browsers at once::

    pytest --browser chromium --browser firefox --browser webkit --base-url http://localhost:8000

* Each test runs once per ``--browser`` (test ids end in ``[chrome]``, ``[firefox]`` ...),
  in a fresh isolated session (cookies, storage) of a browser shared by the whole run.
* Marks: ``@pytest.mark.browsers("chrome", "firefox@webdriver")`` (these browsers,
  whatever ``--browser`` says), ``@pytest.mark.only_browsers("chromium", "msedge")``,
  ``@pytest.mark.skip_browsers("webkit")`` and ``@pytest.mark.requires("pdf")`` (a
  :class:`~nauto.Capability` the browser's driver must have).
* When a test fails, a screenshot of every open page is saved under
  ``--nauto-artifacts`` (``nauto-artifacts`` by default), named in the failure report and
  recorded as JUnit properties, with the browser. ``--nauto-trace retain-on-failure`` also
  keeps a Playwright trace.
* Options: ``--browser`` (repeatable; default ``NAUTO_BROWSER``/``NAUTO_CHANNEL`` or
  chromium), ``--headed``, ``--slow-mo MS``, ``--base-url URL``, ``--nauto-trace``,
  ``--nauto-artifacts DIR``. Override the ``nauto_config`` fixture for anything else
  (``RunnerConfig`` settings: viewport, locale, timeouts, network policy ...).
* Fixtures: ``page``, ``browser`` (the session: tabs, cookies), ``browser_spec`` (the
  :class:`~nauto.BrowserSpec` of this test), ``nauto_config``, ``base_url``.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

import pytest

from nauto.api.aio import AsyncBrowser
from nauto.api.bridge import Bridge, LoopThread
from nauto.api.context import RunContext
from nauto.api.sync import Browser, Page
from nauto.core.artifacts import ArtifactStore
from nauto.core.capabilities import Capability
from nauto.core.config import RunnerConfig, TraceMode, local_config
from nauto.core.errors import ConfigError, NautoError, describe_error
from nauto.core.results import Artifact
from nauto.core.specs import BrowserSpec
from nauto.drivers import get_driver
from nauto.drivers.base import BrowserHandle, Driver
from nauto.engine.sessions import Browsers, Session
from nauto.scripting.secrets import registered

__all__ = ["BrowserTest", "NautoRuntime"]

_MARKS: Final = {
    "browsers": "browsers(*names): run these tests in these browsers, whatever --browser says",
    "only_browsers": "only_browsers(*names): run this test only in these browsers",
    "skip_browsers": "skip_browsers(*names): skip this test in these browsers",
    "requires": "requires(*capabilities): skip unless the browser driver has them (e.g. 'pdf')",
}
_TEST_KEY: Final = pytest.StashKey["BrowserTest"]()
_FAILED_KEY: Final = pytest.StashKey[bool]()
_CLOSE_TIMEOUT: Final = 10.0


# ---------------------------------------------------------------- options
def pytest_addoption(parser: pytest.Parser) -> None:
    group = parser.getgroup("nauto", "nauto browser tests")
    group.addoption(
        "--browser",
        action="append",
        default=[],
        dest="nauto_browsers",
        metavar="NAME",
        help="run browser tests in this browser (chromium, chrome, msedge, firefox, webkit "
        "...); repeat it for several",
    )
    group.addoption(
        "--headed", action="store_true", dest="nauto_headed", help="show the browser windows"
    )
    group.addoption(
        "--slow-mo",
        type=float,
        default=0,
        dest="nauto_slow_mo",
        metavar="MS",
        help="pause before each browser operation",
    )
    group.addoption(
        "--base-url",
        dest="nauto_base_url",
        metavar="URL",
        help="resolve relative URLs (page.goto('/login')) against this",
    )
    group.addoption(
        "--nauto-trace",
        choices=("off", "on", "retain-on-failure"),
        default="off",
        dest="nauto_trace",
        help="record a Playwright trace per test (kept as an artifact)",
    )
    group.addoption(
        "--nauto-artifacts",
        type=Path,
        default=Path("nauto-artifacts"),
        dest="nauto_artifacts",
        metavar="DIR",
        help="where failure screenshots and traces are written",
    )


def pytest_configure(config: pytest.Config) -> None:
    for name, description in _MARKS.items():
        config.addinivalue_line("markers", f"{name}: {description}")
    _specs(config)  # a misspelt --browser is a usage error, before collection


def _specs(config: pytest.Config) -> list[BrowserSpec]:
    names: list[str] = config.getoption("nauto_browsers") or []
    if not names:
        return [local_config().spec]
    try:
        specs = [BrowserSpec.parse(name) for name in names]
    except ConfigError as exc:
        raise pytest.UsageError(f"--browser: {exc}") from None
    return list(dict.fromkeys(specs))  # each browser once, in order


def pytest_generate_tests(metafunc: pytest.Metafunc) -> None:
    if "browser_spec" in metafunc.fixturenames:
        mark = metafunc.definition.get_closest_marker("browsers")
        if mark is not None:
            try:
                specs = list(dict.fromkeys(BrowserSpec.parse(str(name)) for name in mark.args))
            except ConfigError as exc:
                raise pytest.UsageError(f"@pytest.mark.browsers: {exc}") from None
        else:
            specs = _specs(metafunc.config)
        metafunc.parametrize(
            "browser_spec", specs, ids=[spec.name for spec in specs], scope="session"
        )


# ---------------------------------------------------------------- the runtime
@dataclass
class _Launched:
    browsers: Browsers
    handle: BrowserHandle


class NautoRuntime:
    """One event loop (in a background thread) and one browser per spec, for a run."""

    def __init__(self) -> None:
        self.loop = LoopThread("nauto-pytest")
        self._drivers: dict[str, Driver] = {}
        self._launched: dict[tuple[BrowserSpec, RunnerConfig], _Launched] = {}

    def run(self, coro: Any) -> Any:
        return asyncio.run_coroutine_threadsafe(coro, self.loop.loop).result()

    def capabilities(self, spec: BrowserSpec) -> frozenset[Capability]:
        return self._driver(spec).capabilities(spec).supported

    def _driver(self, spec: BrowserSpec) -> Driver:
        driver = self._drivers.get(spec.driver)
        if driver is None:
            driver = self._drivers[spec.driver] = get_driver(spec.driver)
        return driver

    async def _browser(self, spec: BrowserSpec, config: RunnerConfig) -> _Launched:
        key = (spec, config)
        launched = self._launched.get(key)
        if launched is None or not launched.handle.is_connected():
            browsers = Browsers(config, self._driver(spec), spec=spec, owns_driver=False)
            await browsers.start()
            launched = _Launched(browsers, await browsers.launch())
            self._launched[key] = launched
        return launched

    async def open(
        self, spec: BrowserSpec, config: RunnerConfig, ctx: RunContext
    ) -> tuple[Session, AsyncBrowser]:
        # One browser per spec and launch settings, whatever the test's base URL.
        launched = await self._browser(spec, config.model_copy(update={"base_url": None}))
        session = await launched.browsers.open_session(launched.handle, downloads=True)
        ctx.bind(asyncio.get_running_loop())
        return session, session.automation(ctx)

    async def _close(self) -> None:
        for launched in self._launched.values():
            with contextlib.suppress(Exception):
                await asyncio.wait_for(launched.handle.close(), _CLOSE_TIMEOUT)
            with contextlib.suppress(Exception):
                await launched.browsers.stop()
        for driver in self._drivers.values():
            with contextlib.suppress(Exception):
                await driver.stop()

    def close(self) -> None:
        try:
            self.run(self._close())
        finally:
            self.loop.stop()


@dataclass
class BrowserTest:
    """The browser session of one test, and what it saved."""

    spec: BrowserSpec
    config: RunnerConfig
    runtime: NautoRuntime
    session: Session
    context: RunContext
    browser: Browser
    artifacts: list[Artifact] = field(default_factory=list)

    def capture(self, name: str) -> list[Artifact]:
        """A screenshot of every open page (best effort)."""

        async def shoot() -> list[Artifact]:
            shots: list[Artifact] = []
            async_browser = self.browser._impl
            for number, page in enumerate(async_browser.pages, start=1):
                with RunContext.unrecorded(), contextlib.suppress(Exception):
                    label = name if number == 1 else f"{name}-page{number}"
                    shots.append(await asyncio.wait_for(page.screenshot(label), 10))
            return shots

        shots: list[Artifact] = self.runtime.run(shoot())
        self.artifacts.extend(shots)
        return shots

    def close(self, *, failed: bool) -> None:
        async def finish() -> None:
            trace = self.config.trace
            if trace != "off":
                try:
                    data = await self.session.stop_trace(keep=failed or trace == "on")
                    if data:
                        self.artifacts.append(
                            await self.context.save(
                                name="trace",
                                kind="trace",
                                data=data,
                                media_type="application/zip",
                                extension="zip",
                            )
                        )
                except Exception as exc:  # noqa: BLE001 - a debugging aid, never fatal
                    self.context.note("warning", f"could not save the trace: {describe_error(exc)}")
            with contextlib.suppress(Exception):
                await asyncio.wait_for(self.session.close(), _CLOSE_TIMEOUT)

        self.runtime.run(finish())


# ---------------------------------------------------------------- fixtures
@pytest.fixture(scope="session")
def _nauto_runtime() -> Iterator[NautoRuntime]:
    runtime = NautoRuntime()
    try:
        yield runtime
    finally:
        runtime.close()


@pytest.fixture(scope="session")
def base_url(pytestconfig: pytest.Config) -> str | None:
    """The URL relative ``goto`` URLs resolve against: ``--base-url`` or
    ``NAUTO_BASE_URL``. Override this fixture to serve the site under test yourself."""
    option: str | None = pytestconfig.getoption("nauto_base_url")
    return option or os.environ.get("NAUTO_BASE_URL") or None


@pytest.fixture(scope="session")
def nauto_config(pytestconfig: pytest.Config) -> RunnerConfig:
    """The settings browser tests run with (``NAUTO_*`` variables, then the command
    line). Override this fixture to change any :class:`~nauto.RunnerConfig` setting."""
    trace: TraceMode = pytestconfig.getoption("nauto_trace")
    return local_config(
        headless=not pytestconfig.getoption("nauto_headed"),
        slow_mo=pytestconfig.getoption("nauto_slow_mo") or None,
        trace=trace,
        artifacts_dir=pytestconfig.getoption("nauto_artifacts"),
        screenshot_on_failure=False,  # the plugin captures failures itself
    )


def _names(spec: BrowserSpec) -> set[str]:
    return {name for name in (spec.name, spec.browser, spec.channel) if name}


def _skip_if_excluded(
    request: pytest.FixtureRequest, spec: BrowserSpec, runtime: NautoRuntime
) -> None:
    names = _names(spec)
    for mark in request.node.iter_markers("only_browsers"):
        if not names & set(mark.args):
            pytest.skip(f"only for {', '.join(mark.args)}")
    for mark in request.node.iter_markers("skip_browsers"):
        if names & set(mark.args):
            pytest.skip(f"skipped in {spec.name}")
    supported = runtime.capabilities(spec)
    for mark in request.node.iter_markers("requires"):
        missing = [str(c) for c in mark.args if Capability(str(c)) not in supported]
        if missing:
            pytest.skip(f"{spec.name} lacks {', '.join(missing)}")


def _test_id(nodeid: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "-", nodeid.split("::", 1)[-1])[-120:]


@pytest.fixture
def browser(
    request: pytest.FixtureRequest,
    browser_spec: BrowserSpec,
    nauto_config: RunnerConfig,
    base_url: str | None,
    _nauto_runtime: NautoRuntime,
) -> Iterator[Browser]:
    """A fresh, isolated browser session (cookies, storage, tabs) for this test."""
    runtime = _nauto_runtime
    _skip_if_excluded(request, browser_spec, runtime)
    config = nauto_config.model_copy(update={"base_url": base_url}) if base_url else nauto_config
    test_id = _test_id(request.node.nodeid)
    ctx = RunContext(
        config=config,
        name=test_id,
        artifacts=ArtifactStore(config.artifacts_dir, test_id),
    )
    for value in registered():
        ctx.add_secret(value)
    problem: str | None = None
    try:
        session, async_browser = runtime.run(runtime.open(browser_spec, config, ctx))
    except NautoError as exc:  # not installed, cannot launch, unsupported settings
        problem = f"{browser_spec.name}: {exc}" + (f" (hint: {exc.hint})" if exc.hint else "")
    if problem is not None:
        pytest.fail(problem, pytrace=False)
    sync = Browser(async_browser, Bridge(runtime.loop.loop, ctx.cancelled))
    test = BrowserTest(browser_spec, config, runtime, session, ctx, sync)
    request.node.stash[_TEST_KEY] = test
    request.node.user_properties.append(("browser", browser_spec.name))
    token = ctx.activate()
    try:
        yield sync
    finally:
        RunContext.deactivate(token)
        failed = request.node.stash.get(_FAILED_KEY, False)
        test.close(failed=failed)
        for artifact in test.artifacts:
            if artifact.path is not None:
                request.node.user_properties.append((f"nauto_{artifact.kind}", str(artifact.path)))


@pytest.fixture
def page(browser: Browser) -> Page:
    """The test's page (a tab in its fresh browser session)."""
    return browser.page


# ---------------------------------------------------------------- failures
@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(item: pytest.Item, call: pytest.CallInfo[None]) -> Any:
    report: pytest.TestReport = yield
    if report.failed and report.when in ("setup", "call"):
        item.stash[_FAILED_KEY] = True
        test = item.stash.get(_TEST_KEY, None)
        if test is not None and report.when == "call":
            shots = test.capture("failure")
            lines = [f"browser: {test.spec.name}"]
            lines += [f"screenshot: {shot.path}" for shot in shots if shot.path is not None]
            report.sections.append(("nauto", "\n".join(lines)))
    return report
