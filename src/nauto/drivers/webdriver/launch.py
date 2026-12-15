"""Starting browsers for the WebDriver driver.

* **Firefox** speaks WebDriver BiDi itself: nauto starts the installed Firefox with a
  fresh profile and ``--remote-debugging-port=0`` and connects to the address it prints.
  No geckodriver is needed.
* **Chrome, Edge and Safari** are started by their WebDriver servers (``chromedriver``,
  ``msedgedriver``, ``safaridriver``), found on ``PATH``; nauto asks for a session with
  ``webSocketUrl: true`` and connects to the BiDi address it returns. nauto never
  downloads drivers.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import re
import shutil
import socket
import sys
import tempfile
import urllib.request
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final
from urllib.parse import urlsplit

from nauto.core.errors import BrowserLaunchError, ConfigError, ErrorCode
from nauto.core.options import LaunchOptions, ProxySettings
from nauto.core.specs import BrowserSpec

__all__ = ["Launched", "find_firefox", "launch"]

_LISTENING: Final = re.compile(rb"WebDriver BiDi listening on (ws://\S+)")
_STARTUP_TIMEOUT: Final = 30.0
_DRIVERS: Final = {
    "chrome": "chromedriver",
    "chromium": "chromedriver",
    "msedge": "msedgedriver",
    "safari": "safaridriver",
}
_FIREFOX_PREFS: Final = {
    "browser.shell.checkDefaultBrowser": False,
    "browser.startup.homepage_override.mstone": "ignore",
    "browser.aboutwelcome.enabled": False,
    "datareporting.policy.dataSubmissionEnabled": False,
    "toolkit.telemetry.reportingpolicy.firstRun": False,
    "app.update.disabledForTesting": True,
    "browser.tabs.warnOnClose": False,
    "dom.disable_open_during_load": False,
}


@dataclass
class Launched:
    """A started browser: where to connect, and how to stop it."""

    url: str
    process: asyncio.subprocess.Process | None
    """``None`` for a browser nauto attached to (it is never stopped)."""
    profile: Path | None = None
    server: str | None = None
    """The WebDriver server's URL and session (driver-started browsers)."""
    session_id: str | None = None
    _drain: asyncio.Task[None] | None = field(default=None, repr=False)

    async def stop(self) -> None:
        if self.server and self.session_id:
            with contextlib.suppress(Exception):
                await asyncio.to_thread(_http, "DELETE", f"{self.server}/session/{self.session_id}")
        if self.process is not None and self.process.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                self.process.terminate()
            try:
                await asyncio.wait_for(self.process.wait(), 10)
            except TimeoutError:
                with contextlib.suppress(ProcessLookupError):
                    self.process.kill()
                await self.process.wait()
        if self._drain is not None:
            self._drain.cancel()
        if self.profile is not None:
            await asyncio.to_thread(shutil.rmtree, self.profile, True)


async def launch(spec: BrowserSpec, options: LaunchOptions) -> Launched:
    """Start the browser for ``spec``; :class:`BrowserLaunchError` when that fails."""
    if spec.browser == "firefox":
        return await _firefox(spec, options)
    if spec.browser == "webkit":
        raise ConfigError(
            "the webdriver driver drives Safari, not WebKit builds",
            hint="use 'safari' (macOS), or 'webkit' with the playwright driver",
        )
    return await _with_driver(spec, options)


# ---------------------------------------------------------------- Firefox
def find_firefox() -> Path | None:
    """The installed Firefox, if there is one."""
    try:
        return _firefox_executable(BrowserSpec(browser="firefox", driver="webdriver"))
    except BrowserLaunchError:
        return None


def _firefox_executable(spec: BrowserSpec) -> Path:
    if spec.executable is not None:
        return spec.executable
    candidates: list[Path] = []
    if sys.platform == "win32":
        for root in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
            base = os.environ.get(root)
            if base:
                candidates.append(Path(base) / "Mozilla Firefox" / "firefox.exe")
    elif sys.platform == "darwin":
        candidates.append(Path("/Applications/Firefox.app/Contents/MacOS/firefox"))
    found = shutil.which("firefox")
    if found:
        candidates.append(Path(found))
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise BrowserLaunchError(
        "could not launch firefox@webdriver: Firefox is not installed",
        code=ErrorCode.BROWSER_NOT_INSTALLED,
        hint="install Firefox, or name its executable: 'firefox:/path/to/firefox@webdriver'",
        details={"browser": spec.name},
    )


def _proxy_prefs(proxy: ProxySettings) -> dict[str, Any]:
    if proxy.username:
        raise ConfigError("the webdriver driver does not support proxies with credentials")
    parts = urlsplit(proxy.server)
    host, port = parts.hostname or "", parts.port or (1080 if parts.scheme == "socks5" else 8080)
    prefs: dict[str, Any] = {
        "network.proxy.type": 1,
        "network.proxy.no_proxies_on": proxy.bypass or "",
    }
    if parts.scheme == "socks5":
        prefs |= {
            "network.proxy.socks": host,
            "network.proxy.socks_port": port,
            "network.proxy.socks_version": 5,
        }
    else:
        prefs |= {
            "network.proxy.http": host,
            "network.proxy.http_port": port,
            "network.proxy.ssl": host,
            "network.proxy.ssl_port": port,
            "network.proxy.share_proxy_settings": True,
        }
    if proxy.enforce:
        prefs |= {
            "network.proxy.allow_hijacking_localhost": True,
            "network.proxy.no_proxies_on": "",
            "media.peerconnection.ice.proxy_only": True,
            "network.http.http3.enable": False,
        }
    return prefs


def _write_prefs(profile: Path, prefs: Mapping[str, Any]) -> None:
    lines = [
        f"user_pref({json.dumps(name)}, {json.dumps(value)});" for name, value in prefs.items()
    ]
    (profile / "user.js").write_text("\n".join(lines) + "\n", encoding="utf-8")


async def _firefox(spec: BrowserSpec, options: LaunchOptions) -> Launched:
    executable = _firefox_executable(spec)
    profile = Path(tempfile.mkdtemp(prefix="nauto-firefox-"))
    prefs = dict(_FIREFOX_PREFS)
    if options.proxy is not None:
        prefs |= _proxy_prefs(options.proxy)
    await asyncio.to_thread(_write_prefs, profile, prefs)
    args = ["--remote-debugging-port=0", "--no-remote", "--profile", str(profile), *options.args]
    if options.headless:
        args.append("--headless")
    env = dict(options.env) if options.env is not None else None
    try:
        process = await asyncio.create_subprocess_exec(
            str(executable),
            *args,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
            env=env,
        )
    except OSError as exc:
        shutil.rmtree(profile, ignore_errors=True)
        raise BrowserLaunchError(f"could not launch {spec.name}: {exc}") from None
    if process.stderr is None:  # pragma: no cover - stderr=PIPE above
        raise BrowserLaunchError(f"could not launch {spec.name}: no stderr")
    tail: list[str] = []
    try:
        url = await asyncio.wait_for(_listening(process.stderr, tail), _STARTUP_TIMEOUT)
    except (TimeoutError, EOFError):
        if process.returncode is None:
            process.kill()
        await process.wait()
        shutil.rmtree(profile, ignore_errors=True)
        reason = " | ".join(tail[-3:]) or "no BiDi address within 30s"
        raise BrowserLaunchError(f"could not launch {spec.name}: {reason}") from None
    drain = asyncio.get_running_loop().create_task(_drain(process.stderr))
    return Launched(url=url + "/session", process=process, profile=profile, _drain=drain)


async def _listening(stream: asyncio.StreamReader, tail: list[str]) -> str:
    while True:
        line = await stream.readline()
        if not line:
            raise EOFError
        tail.append(line.decode(errors="replace").strip())
        match = _LISTENING.search(line)
        if match:
            return match[1].decode()


async def _drain(stream: asyncio.StreamReader) -> None:
    with contextlib.suppress(Exception):
        while await stream.read(65536):
            pass


# ---------------------------------------------------------------- WebDriver servers
def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def _http(method: str, url: str, body: Mapping[str, Any] | None = None, timeout: float = 60) -> Any:
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(  # noqa: S310 - a local WebDriver server we started
        url, data=data, method=method, headers={"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
        return json.loads(response.read() or b"null")


def _capabilities(spec: BrowserSpec, options: LaunchOptions) -> dict[str, Any]:
    name = spec.channel or spec.browser
    always: dict[str, Any] = {"webSocketUrl": True, "unhandledPromptBehavior": "ignore"}
    if spec.browser == "safari":
        always["browserName"] = "safari"
        return always
    arguments = [*options.args]
    if options.headless:
        arguments.append("--headless=new")
    if not options.sandbox:
        arguments.append("--no-sandbox")
    if options.proxy is not None:
        if options.proxy.username:
            raise ConfigError("the webdriver driver does not support proxies with credentials")
        arguments.append(f"--proxy-server={options.proxy.server}")
        if options.proxy.enforce:
            arguments += [
                "--proxy-bypass-list=<-loopback>",
                "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
                "--disable-quic",
            ]
    browser_options: dict[str, Any] = {"args": arguments}
    if spec.executable is not None:
        browser_options["binary"] = str(spec.executable)
    if name.startswith("msedge"):
        always["browserName"] = "MicrosoftEdge"
        always["ms:edgeOptions"] = browser_options
    else:
        always["browserName"] = "chrome"
        always["goog:chromeOptions"] = browser_options
    return always


async def _with_driver(spec: BrowserSpec, options: LaunchOptions) -> Launched:
    key = "msedge" if (spec.channel or "").startswith("msedge") else spec.channel or spec.browser
    binary_name = _DRIVERS.get(key) or _DRIVERS.get(spec.browser)
    binary = shutil.which(binary_name) if binary_name else None
    if binary is None:
        raise BrowserLaunchError(
            f"could not launch {spec.name}: {binary_name or 'a WebDriver server'} is not on PATH",
            code=ErrorCode.BROWSER_NOT_INSTALLED,
            hint=f"install {binary_name} matching the browser's version and put it on PATH"
            + (
                " (safaridriver ships with macOS: run `safaridriver --enable` once)"
                if spec.browser == "safari"
                else ""
            ),
            details={"browser": spec.name},
        )
    port = _free_port()
    flag = ["-p", str(port)] if spec.browser == "safari" else [f"--port={port}"]
    process = await asyncio.create_subprocess_exec(
        binary,
        *flag,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
        env=dict(options.env) if options.env is not None else None,
    )
    server = f"http://127.0.0.1:{port}"
    launched = Launched(url="", process=process, server=server)
    try:
        for _ in range(100):
            with contextlib.suppress(OSError):
                status = await asyncio.to_thread(_http, "GET", f"{server}/status", None, 2)
                if status and status.get("value", {}).get("ready", True):
                    break
            await asyncio.sleep(0.1)
        payload = {"capabilities": {"alwaysMatch": _capabilities(spec, options)}}
        reply = await asyncio.to_thread(_http, "POST", f"{server}/session", payload)
        value = reply.get("value", {})
        launched.session_id = value.get("sessionId")
        url = value.get("capabilities", {}).get("webSocketUrl")
        if not isinstance(url, str):
            raise BrowserLaunchError(
                f"could not launch {spec.name}: the driver offers no WebDriver BiDi connection",
                hint="update the browser and its driver; BiDi needs recent versions",
            )
        launched.url = url
        return launched
    except BrowserLaunchError:
        await launched.stop()
        raise
    except Exception as exc:  # noqa: BLE001 - any failure here is a failed launch
        await launched.stop()
        raise BrowserLaunchError(f"could not launch {spec.name}: {exc}") from None
