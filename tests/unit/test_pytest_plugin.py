"""The pytest plugin, run in a nested pytest with the in-memory fake driver."""

from __future__ import annotations

import xml.etree.ElementTree as ET

import pytest

FAKE = ["--browser", "chromium@fake"]


@pytest.fixture(autouse=True)
def _quiet_ini(pytester: pytest.Pytester) -> None:
    pytester.makeini("[pytest]\nasyncio_default_fixture_loop_scope = function\n")


def test_each_test_runs_once_per_browser(pytester: pytest.Pytester) -> None:
    pytester.makepyfile(
        """
        from nauto import Page, expect

        def test_title(page: Page, browser_spec) -> None:
            page.goto("https://example.test/")
            assert page.title() == "Fake page"
            expect(page.find("h1")).to_contain_text("text")
        """
    )
    result = pytester.runpytest_inprocess(*FAKE, "--browser", "firefox@fake", "-v")
    result.assert_outcomes(passed=2)
    result.stdout.fnmatch_lines(
        ["*test_title?chromium@fake? PASSED*", "*test_title?firefox@fake? PASSED*"]
    )


def test_marks_skip_browsers(pytester: pytest.Pytester) -> None:
    pytester.makepyfile(
        """
        import pytest

        @pytest.mark.only_browsers("firefox")
        def test_only(page) -> None:
            pass

        @pytest.mark.skip_browsers("firefox")
        def test_skip(page) -> None:
            pass

        """
    )
    result = pytester.runpytest_inprocess(*FAKE, "--browser", "firefox@fake", "-rs")
    result.assert_outcomes(passed=2, skipped=2)
    result.stdout.fnmatch_lines(["*only for firefox*", "*skipped in firefox@fake*"])


def test_capability_marks_skip_before_launching(pytester: pytest.Pytester) -> None:
    pytester.makepyfile(
        """
        import pytest

        @pytest.mark.requires("pdf")
        def test_requires(page) -> None:
            raise AssertionError("never runs: Playwright's Firefox cannot print PDFs")
        """
    )
    result = pytester.runpytest_inprocess("--browser", "firefox", "-rs")
    result.assert_outcomes(skipped=1)
    result.stdout.fnmatch_lines(["*firefox lacks pdf*"])


def test_failures_keep_a_screenshot_and_name_the_browser(pytester: pytest.Pytester) -> None:
    pytester.makepyfile(
        """
        def test_broken(page) -> None:
            page.goto("https://example.test/")
            assert False, "on purpose"
        """
    )
    artifacts = pytester.path / "shots"
    result = pytester.runpytest_inprocess(
        *FAKE, "--nauto-artifacts", str(artifacts), "--junitxml", "report.xml"
    )
    result.assert_outcomes(failed=1)
    result.stdout.fnmatch_lines(["*nauto*", "browser: chromium@fake", "screenshot: *failure.png"])
    (shot,) = artifacts.rglob("*.png")
    assert shot.read_bytes().startswith(b"\x89PNG")
    case = ET.parse(pytester.path / "report.xml").getroot().find(".//testcase")  # noqa: S314 - our own report
    assert case is not None
    properties = {p.get("name"): p.get("value") for p in case.iter("property")}
    assert properties["browser"] == "chromium@fake"
    assert properties["nauto_screenshot"] == str(shot)


def test_base_url_resolves_relative_urls(pytester: pytest.Pytester) -> None:
    pytester.makepyfile(
        """
        def test_relative(page) -> None:
            page.goto("/login")
            assert page.url == "http://app.test/login"
        """
    )
    result = pytester.runpytest_inprocess(*FAKE, "--base-url", "http://app.test/")
    result.assert_outcomes(passed=1)


def test_unknown_browsers_are_a_usage_error(pytester: pytest.Pytester) -> None:
    pytester.makepyfile("def test_x(page) -> None: pass")
    result = pytester.runpytest_inprocess("--browser", "netscape")
    assert result.ret == pytest.ExitCode.USAGE_ERROR
    result.stderr.fnmatch_lines(["*unknown browser 'netscape'*"])


def test_tests_without_browser_fixtures_are_left_alone(pytester: pytest.Pytester) -> None:
    pytester.makepyfile("def test_plain() -> None: pass")
    result = pytester.runpytest_inprocess(*FAKE, "--browser", "firefox@fake")
    result.assert_outcomes(passed=1)
