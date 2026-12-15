# Working on nauto

nauto is browser automation and cross-browser testing in Python: a typed library
(`import nauto`), a pytest plugin, an MCP server for AI agents, and a distributed cluster
(a Starlette gateway and workers on Redis Streams), with a React web UI in `client/`.
These notes are for anyone, human or agent, changing this repository. To *use* nauto,
read the skills in `skills/` (start with `skills/nauto/SKILL.md`).

## Commands

```bash
uv sync --all-extras                      # Python 3.12+ environment with dev tools
uv run ruff format && uv run ruff check   # format and lint (CI runs both with --check)
uv run mypy                               # strict typing of src and tests
uv run pytest tests/unit tests/cluster    # fast: no browser, no Redis (fakeredis)
uv run pytest                             # everything, including real browsers
uv run python -m nauto.api._generate      # after changing src/nauto/api/aio.py
uv run nauto docs --write                 # after changing the API, actions, errors, settings,
                                          # CLI options or MCP tools
uv run --group docs sphinx-build -W docs docs/_build/html   # the documentation site
cd client && npm ci && npm test && npm run build   # web UI
```

Integration and conformance tests drive a real browser. Without Playwright's Chromium,
use an installed one: `NAUTO_TEST_CHANNEL=chrome` (or `msedge`). Tests that cannot launch
a browser are skipped unless `NAUTO_REQUIRE_BROWSER=1` (CI sets it, so set it when you
need proof). `NAUTO_CONFORMANCE_BROWSERS=chrome,firefox@webdriver` picks conformance
browsers.

## Layout

```text
src/nauto/
  core/       errors, config, locators, browser specs, capabilities, results, events,
              network policy, egress proxy, redaction, artifacts
  drivers/    driver port (base.py); playwright/, webdriver/ (WebDriver BiDi), fake.py
  workflows/  workflow steps (ir.py), templates, JSON/XML/CSV parsers
  api/        browser API: aio.py, sync.py (GENERATED), expect.py, recording.py
  engine/     Runner, pods, sessions, jobs, executor, SessionManager
  scripting/  @nauto.task, loader, static analysis, script host
  testing/    pytest plugin
  mcp/        MCP server
  cluster/    gateway, worker, Redis store, protocol, script library
  cli.py      the `nauto` command; client.py: `nauto submit`
  docgen.py   generated references; skills.py: `nauto skills`
skills/       agent skills; skills/*/references/*.md are GENERATED
docs/         user and design documentation, and the documentation site (Sphinx:
              conf.py, api/ from the docstrings, reference/ filled in by docgen)
examples/     runnable scripts, workflows, tests and the demo site (examples/site)
tests/        unit/, cluster/, integration/, conformance/
client/       web UI
```

## Rules

- **Layers.** Imports point down: `core` <- `drivers`, `workflows` <- `api` <- `engine` <-
  `scripting`, `testing`, `mcp`, `cli`, `cluster`. Only `drivers/playwright` imports
  Playwright; only the gateway, the cluster CLI and the MCP server import
  Starlette/uvicorn; the library never imports `nauto.cli`, `nauto.client` or
  `nauto.cluster`. `tests/unit/test_architecture.py` enforces this.
- **Generated files.** Never edit `src/nauto/api/sync.py`, `skills/*/references/*.md` or
  `llms.txt` by hand; regenerate them. Tests fail while they are stale.
- **Typing.** `mypy --strict` over `src` and `tests`; no new `type: ignore` without a
  reason in the comment.
- **Errors.** Raise `NautoError` subclasses with an `ErrorCode`, a one-line message and a
  hint that says what to do. Drivers raise only nauto errors.
- **Docs are tested.** README examples are copies of files in `examples/` (marked
  `<!-- example: path -->`); every setting, action, CLI flag and documented method is
  checked against the code, and Python blocks in README, `docs/SCRIPTING.md`,
  `docs/TESTING.md`, `docs/MCP.md`, this file and the skills may only use API that exists.
  Update the docs in the same change as the code.
- **Selectors.** Scripts and tests are strict (an ambiguous selector fails); workflows act
  on the first match. Keep both behaviours.
- **Security.** Scripts are code: the cluster runs them only in a script host process with
  a scrubbed environment, and never imports them in the gateway. The gateway and the MCP
  server's HTTP mode refuse non-loopback addresses without a token. Page content reaching
  agents is wrapped in untrusted-content markers. Keep all of these.
- **No downloads.** nauto never downloads browsers or drivers by itself, and neither
  should you without the user's agreement (`playwright install ...`).
- **Tests.** Prefer the fake driver (`RunnerConfig(driver="fake")`, `--browser
  chromium@fake`) for unit tests, fakeredis for the cluster, and the demo site for
  integration tests. Every warning is an error (`filterwarnings = ["error"]`).

## Changing things

`skills/nauto-contributing/SKILL.md` has step-by-step recipes: a new page method, a
workflow action, an MCP tool, a capability or a driver. The architecture and its
history are in `docs/DESIGN.md` and `docs/V3-ARCHITECTURE.md`.

## Windows notes

Edit files as UTF-8 (pass `encoding="utf-8"` in scripts; the system default may not be).
In Git Bash, set `MSYS_NO_PATHCONV=1` when passing `/`-paths to Docker.
