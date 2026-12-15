# nauto

Browser automation and cross-browser testing in plain Python, from a library to a
distributed cluster, with an MCP server for AI agents.

```python
import nauto


@nauto.task
def headline(page: nauto.Page, url: str = "https://example.com") -> str:
    page.goto(url)
    return page.text("h1")


if __name__ == "__main__":
    nauto.main()
```

These pages document nauto 3:

- **[Python API](api/index.rst)**: every public name of `import nauto`, from its
  docstrings: the browser classes, the runner, results, workflows and errors.
- **[Reference](reference/index.md)**: workflow actions, settings, error codes, the
  command line, browsers and capabilities, and the MCP tools, generated from the code.
- **Guides**: how to write scripts and tests, use the cluster and its HTTP API, and
  connect AI agents.

Install it with `pip install "nauto @ git+https://github.com/edwardyliu/nauto"`; the
[README](https://github.com/edwardyliu/nauto#readme) has the overview.

```{toctree}
:caption: Guides
:maxdepth: 1
:hidden:

SCRIPTING
TESTING
BROWSERS
MCP
CLUSTER
MIGRATING
```

```{toctree}
:caption: Python API
:maxdepth: 2
:hidden:

api/index
api/functions
api/page
api/expect
api/async
api/running
api/results
api/workflows
api/errors
```

```{toctree}
:caption: Reference
:maxdepth: 1
:hidden:

reference/index
reference/actions
reference/settings
reference/errors
reference/cli
reference/browsers
reference/tools
```

```{toctree}
:caption: Design
:maxdepth: 1
:hidden:

DESIGN
V3-ARCHITECTURE
```
