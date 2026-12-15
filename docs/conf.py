"""Sphinx configuration for the nauto documentation site.

Build it with ``uv run --group docs sphinx-build -W docs docs/_build/html``. The API
pages (``docs/api``) are rendered from the docstrings; the pages in ``docs/reference``
are filled in at build time by :mod:`nauto.docgen`, the same generator that writes the
skills' references, so they cannot drift from the code.
"""

from __future__ import annotations

import re
from importlib.metadata import version as _version
from pathlib import Path
from typing import Any

from sphinx.application import Sphinx

# Import the MCP SDK before Sphinx's extensions load: its pydantic models fail to build
# once autodoc has patched typing, and the MCP tools page needs them.
import mcp  # noqa: F401  # isort: skip

ROOT = Path(__file__).resolve().parent.parent
REPOSITORY = "https://github.com/edwardyliu/nauto"

project = "nauto"
author = "Edward Y. Liu"
copyright = "Edward Y. Liu"
release = _version("nauto")
version = ".".join(release.split(".")[:2])

extensions = [
    "sphinx.ext.autodoc",
    "sphinx.ext.intersphinx",
    "sphinx.ext.viewcode",
    "myst_parser",
    "sphinx_copybutton",
    "sphinxcontrib.mermaid",
]

source_suffix = {".rst": "restructuredtext", ".md": "markdown"}
root_doc = "index"
exclude_patterns = ["_build", "Thumbs.db", ".DS_Store"]
myst_enable_extensions = ["attrs_inline", "colon_fence", "deflist"]
myst_fence_as_directive = ["mermaid"]
myst_heading_anchors = 3
# The guides are also read on GitHub, where a heading's anchor is its slug; keep those.
suppress_warnings = ["myst.header"]

# ---------------------------------------------------------------- autodoc
autodoc_member_order = "bysource"
autodoc_typehints = "signature"
autodoc_typehints_format = "short"
autodoc_class_signature = "separated"
autodoc_preserve_defaults = True
autodoc_inherit_docstrings = True
autodoc_default_options = {"members": True, "exclude-members": "model_config"}
python_use_unqualified_type_names = True
add_module_names = False
toc_object_entries_show_parents = "hide"

intersphinx_mapping = {"python": ("https://docs.python.org/3", None)}

# ---------------------------------------------------------------- HTML
html_theme = "furo"
html_title = f"nauto {release}"
html_static_path = ["_static"]
html_css_files = ["nauto.css"]
html_logo = "../assets/brand/nauto-mark.svg"
html_favicon = "../client/public/favicon.svg"
html_show_sourcelink = False
html_theme_options: dict[str, Any] = {
    "source_repository": f"{REPOSITORY}/",
    "source_branch": "main",
    "source_directory": "docs/",
    "light_css_variables": {
        "color-brand-primary": "#5B3FD6",
        "color-brand-content": "#5B3FD6",
    },
    "dark_css_variables": {
        "color-brand-primary": "#A996FF",
        "color-brand-content": "#A996FF",
    },
    "footer_icons": [
        {
            "name": "GitHub",
            "url": REPOSITORY,
            "html": "GitHub",
            "class": "",
        }
    ],
}

# ---------------------------------------------------------------- generated pages
# docs/reference/<page>.md -> nauto.docgen.render(<page>)
GENERATED = {
    "reference/actions": "actions",
    "reference/errors": "errors",
    "reference/settings": "settings",
    "reference/cli": "cli",
    "reference/browsers": "browsers",
    "reference/tools": "tools",
}

# Links the guides make to files outside docs/ (they are written for GitHub).
_OUTSIDE = re.compile(r"\]\(\.\./([^)#]+)(#[^)]*)?\)")
# HTML anchors the guides use for GitHub (<a id="x"></a>), as MyST targets.
_ANCHOR = re.compile(r'<a id="([\w-]+)"></a>')


def _outside(match: re.Match[str]) -> str:
    path, anchor = match.group(1), match.group(2) or ""
    kind = "tree" if (ROOT / path).is_dir() else "blob"
    return f"]({REPOSITORY}/{kind}/main/{path}{anchor})"


def _source_read(app: Sphinx, docname: str, source: list[str]) -> None:
    if docname in GENERATED:
        from nauto import docgen

        source[0] = docgen.render(GENERATED[docname])
    else:
        text = _OUTSIDE.sub(_outside, source[0])
        source[0] = _ANCHOR.sub(r"[]{#\1}", text)


def setup(app: Sphinx) -> None:
    app.connect("source-read", _source_read)
