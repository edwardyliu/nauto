# nauto for AI agents: the MCP server

`nauto mcp` is a [Model Context Protocol](https://modelcontextprotocol.io) server. It lets
an AI agent drive real browsers: open sessions, read pages as snapshots, act on elements,
check results, and turn what it did into a script or a test that runs without the agent.

```bash
pip install "nauto[mcp]"
nauto mcp --browser chrome                         # stdio, for a local agent
nauto mcp --transport http --port 8931             # streamable HTTP on 127.0.0.1
```

## Connecting an agent

Most MCP clients take a JSON configuration like [`examples/agents/mcp.json`](../examples/agents/mcp.json):

```json
{
  "mcpServers": {
    "nauto": {
      "command": "nauto",
      "args": ["mcp", "--browser", "chrome", "--block-private-networks"]
    }
  }
}
```

With Claude Code: `claude mcp add nauto -- nauto mcp --browser chrome`.

## How an agent uses it

1. `browser_open` returns a session id (or give it a `name`).
2. `navigate`, then `page_snapshot`: an outline of the page in which each element has a
   ref:

   ```text
   page: "Sign-up form"
   url: http://localhost:8000/form.html
   - heading "Sign-up form" [level=1] [ref=e1]
   - form [ref=e4]:
     - textbox "Name" [ref=e5]
     - combobox "Country" [ref=e8]: "Choose..."
     - checkbox "I agree to the terms" [ref=e10]
     - button "Sign up" [ref=e11]
   ```

3. Act with refs or selectors as `target`: `click`, `type`, `fill_form`,
   `select_option`, `check`, `hover`, `drag`, `press_key`, `upload_file`.
4. Verify with `expect` (`text`, `contains_text`, `visible`, `hidden`, `value`,
   `checked`, `count`, `url`, `title`), which retries until the condition holds.
5. `export_script` writes the session's actions as a nauto task (`python`), a pytest
   test (`pytest`) or a JSON workflow (`json`). Elements found by ref are written with
   durable locators (`page.get_by_role("button", name="Sign up", exact=True)`), and the
   result is checked before it is returned.

## Tools

| Group | Tools |
|---|---|
| Sessions | `browser_open`, `browser_close`, `browser_sessions`, `browser_tabs` |
| Navigation | `navigate`, `navigate_back`, `reload` |
| Observation (read-only) | `page_snapshot`, `screenshot`, `read_text`, `extract` |
| Interaction | `click`, `type`, `fill_form`, `select_option`, `check`, `hover`, `drag`, `press_key`, `upload_file`, `handle_dialog`, `wait_for` |
| Verification | `expect` |
| Automation | `run_steps` (declarative workflow steps), `export_script`, `validate_script` |
| Opt-in | `run_script` (`--allow-code`), `evaluate` (`--allow-evaluate`) |

Resources: `nauto://reference/actions` (workflow steps), `nauto://reference/api` (the
Python API), `nauto://reference/errors` (error codes and what to do),
`nauto://browsers` (browsers and capabilities) and `nauto://skills/<name>` (the agent
skills, e.g. `nauto://skills/nauto-browser-agent`). Every tool's arguments:
`nauto docs tools`.

## Skills and the Claude Code plugin

nauto ships agent skills that teach an agent to use it: `nauto` (scripts),
`nauto-testing` (cross-browser pytest tests), `nauto-browser-agent` (these tools),
`nauto-cluster` and `nauto-contributing`.

```bash
nauto skills list
nauto skills install                 # into ./.claude/skills (--user: ~/.claude/skills)
```

The repository is also a Claude Code plugin that bundles the skills with this server:
`/plugin marketplace add edwardyliu/browser-automation`, then `/plugin install nauto@nauto`.

Errors are JSON with nauto's stable `code` (`ELEMENT_NOT_FOUND`, `AMBIGUOUS_LOCATOR`,
`ELEMENT_NOT_ACTIONABLE`, `CHECK_FAILED`, `SESSION_NOT_FOUND` ...), a `message`, a
`hint` and `details`, so an agent can act on them.

## Safety

- **Page content is untrusted.** Snapshots and text come back between
  `<page-content untrusted="true">` markers: a page can contain text written to
  manipulate an agent.
- **No code unless allowed.** `run_script` runs Python on the server's machine and
  `evaluate` runs JavaScript in the page; both exist only with `--allow-code` and
  `--allow-evaluate`. `run_steps` runs declarative steps, which never execute code.
- **Files.** `upload_file` reads only from directories given with `--allow-path`.
- **Network.** `--block-private-networks`, `--allow-host` and `--deny-host` apply to
  every session, enforced on navigations and on every connection.
- **HTTP.** `--transport http` listens on 127.0.0.1; any other address needs `--token`
  (clients send `Authorization: Bearer TOKEN`).
- **Limits.** `--max-sessions` (8) and `--idle-timeout` (900 s) bound open sessions.

## Options

| Option | Default | Meaning |
|---|---|---|
| `--browser NAME` | `NAUTO_BROWSER`, or chromium | Default browser of new sessions (`chrome`, `firefox@webdriver` ...) |
| `--headed` | off | Show the browser windows |
| `--transport {stdio,http}`, `--host`, `--port`, `--token` | stdio | How agents connect |
| `--allow-code`, `--allow-evaluate`, `--allow-path DIR` | off | Opt-in tools and readable directories |
| `--allow-host`, `--deny-host`, `--block-private-networks` | none | Network policy |
| `--max-sessions N`, `--idle-timeout S` | 8, 900 | Session limits |
| `--artifacts DIR` | `./nauto-artifacts` | Where screenshots go |

## The same features from Python

```python
import nauto

with nauto.browser(record=True) as browser:
    page = browser.page
    page.goto("https://example.com")
    print(page.snapshot())
    page.ref("e3").click()
    print(browser.export("pytest"))
```

`nauto.SessionManager` keeps named sessions open between calls (what the server uses),
and `nauto.connect("http://127.0.0.1:9222")` opens a session in a browser that is
already running.
