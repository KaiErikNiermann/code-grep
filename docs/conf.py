"""Sphinx configuration for the code-grep documentation."""

import sys
import tomllib
from pathlib import Path

# Local extensions (docs/_ext): the command palette index generator lives here.
sys.path.insert(0, str(Path(__file__).parent / "_ext"))

# The version comes from pyproject.toml so the docs never carry a second copy.
_pyproject = Path(__file__).resolve().parent.parent / "pyproject.toml"
release = tomllib.loads(_pyproject.read_text(encoding="utf-8"))["project"]["version"]

project = "code-grep"
copyright = "2026, KaiErikNiermann"  # noqa: A001 -- Sphinx reads this module-level name
author = "KaiErikNiermann"

extensions = [
    "myst_parser",
    "sphinx_copybutton",
    "sphinx_design",
    "command_palette",
]

myst_enable_extensions = [
    "colon_fence",
    "deflist",
    "fieldlist",
    "tasklist",
]
# Generate anchors for h1-h3 so in-page `](#section)` links resolve.
myst_heading_anchors = 3

templates_path = ["_templates"]
exclude_patterns = ["_build", "Thumbs.db", ".DS_Store", ".venv", "README.md"]

html_theme = "furo"
html_theme_options = {
    "navigation_with_keys": True,
}

html_static_path = ["_static"]
html_css_files = ["custom.css"]

# The palette is an ES module: it imports the vendored ninja-keys bundle and
# reads the action index that the command_palette extension writes.
html_js_files = [
    ("command-palette.js", {"type": "module"}),
    ("sidebar-shadow.js", {"defer": "defer"}),
]

html_sidebars = {
    "**": [
        "sidebar/brand.html",
        "sidebar/search.html",
        "sidebar/scroll-start.html",
        "sidebar/navigation.html",
        "sidebar/ethical-ads.html",
        "sidebar/scroll-end.html",
        "sidebar/variant-selector.html",
    ],
}

repo_url = "https://github.com/KaiErikNiermann/code-grep"

# Context for templates and for the command palette's project links.
html_context = {
    "repo_url": repo_url,
}

source_suffix = {
    ".rst": "restructuredtext",
    ".md": "markdown",
}
