from __future__ import annotations

import pytest

from nauto.core.config import NetworkPolicy, RunnerConfig
from nauto.core.errors import ConfigError, ParseError
from nauto.workflows.parsers import Limits, parse_rows


def test_from_env_and_overrides() -> None:
    environ = {
        "NAUTO_CONCURRENCY": "9",
        "NAUTO_CONTEXTS_PER_POD": "4",
        "NAUTO_VIEWPORT": "1024x768",
        "NAUTO_HEADLESS": "false",
        "NAUTO_JOB_TIMEOUT": "none",
        "NAUTO_BLOCK_RESOURCES": "image, font",
        "NAUTO_NETWORK__ALLOW_HOSTS": "Example.com,*.example.org",
        "NAUTO_NETWORK__BLOCK_PRIVATE_NETWORKS": "1",
        "NAUTO_UNKNOWN_SETTING": "ignored",
        "OTHER": "ignored",
    }
    config = RunnerConfig.from_env(environ, step_timeout=3)
    assert config.concurrency == 9
    assert config.pod_count == 3
    assert config.viewport == (1024, 768)
    assert config.headless is False
    assert config.job_timeout is None
    assert config.block_resources == frozenset({"image", "font"})
    assert config.network.allow_hosts == ("example.com", "*.example.org")
    assert config.network.block_private_networks is True
    assert config.step_timeout == 3


@pytest.mark.parametrize(
    "environ",
    [
        {"NAUTO_CONCURRENCY": "0"},
        {"NAUTO_BROWSER": "netscape"},
        {"NAUTO_VIEWPORT": "wide"},
        {"NAUTO_BROWSER": "firefox", "NAUTO_CHANNEL": "chrome"},
        {"NAUTO_NETWORK__ALLOWED_SCHEMES": "file"},
    ],
)
def test_invalid_config(environ: dict[str, str]) -> None:
    with pytest.raises(ConfigError):
        RunnerConfig.from_env(environ)


def test_secure_defaults() -> None:
    config = RunnerConfig()
    assert config.chromium_sandbox is True
    assert config.scrub_browser_env is True
    assert config.ignore_https_errors is False
    assert NetworkPolicy().allowed_schemes == frozenset({"http", "https"})
    assert not NetworkPolicy().filters_requests


def test_csv_and_json_rows() -> None:
    assert parse_rows("user,pw\nann,1\n\nbob,2\n", kind="csv") == [
        {"user": "ann", "pw": "1"},
        {"user": "bob", "pw": "2"},
    ]
    assert parse_rows("user\tpw\nann\t1\n", kind="tsv") == [{"user": "ann", "pw": "1"}]
    assert parse_rows('[{"user": "ann", "n": 1, "ok": true}]', kind="json") == [
        {"user": "ann", "n": "1", "ok": "true"}
    ]


@pytest.mark.parametrize(
    ("text", "kind", "message"),
    [
        ("bad name\nx\n", "csv", "not a valid variable name"),
        ("a,a\n1,2\n", "csv", "duplicate column"),
        ("a\n1,2\n", "csv", "more cells"),
        ('{"a": 1}', "json", "list of objects"),
        ('[{"a": {"b": 1}}]', "json", "must be a string"),
        ("[1]", "json", "must be an object"),
        ("a\n1\n", "yaml", "unsupported data format"),
    ],
)
def test_row_errors(text: str, kind: str, message: str) -> None:
    with pytest.raises(ParseError, match=message):
        parse_rows(text, kind=kind)


def test_row_limit() -> None:
    with pytest.raises(ParseError, match="more than 2 rows"):
        parse_rows("a\n1\n2\n3\n", kind="csv", limits=Limits(max_rows=2))
