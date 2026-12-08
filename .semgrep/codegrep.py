# Planted cases for .semgrep/codegrep.yml; `semgrep --test .semgrep` checks them.
import re
from pathlib import Path
from typing import Final

from codegrep import jsonio

path = Path("x")
node = object()
paths = ("a",)
dirs = ("b",)
flags = ("-q",)
item = jsonio.get_obj({}, "x")

# ruleid: cg-source-lines-use-lines-module
a = path.read_text(errors="replace").splitlines()
# ruleid: cg-source-lines-use-lines-module
b = path.read_bytes().decode().splitlines()
# ok: cg-source-lines-use-lines-module
c = "tool output\nlines".splitlines()

# ruleid: cg-tree-sitter-column-use-tsnode
col = node.start_point.column
# ruleid: cg-tree-sitter-column-use-tsnode
row, col = node.start_point
# ok: cg-tree-sitter-column-use-tsnode
line = node.start_point.row + 1
# ruleid: cg-tree-sitter-column-use-tsnode
last = node.end_point[0] + 1

rng = jsonio.get_obj(item, "range")
# ruleid: cg-range-end-line-use-span
end_line = jsonio.get_int(jsonio.get_obj(rng, "end"), "line") + 1
# ok: cg-range-end-line-use-span
start_line = jsonio.get_int(jsonio.get_obj(rng, "start"), "line") + 1

# ruleid: cg-c-literal-regex-use-c-not-code
_C_LITERAL = re.compile(r"\"(?:\\.|[^\"\\\n])*\"|'(?:\\.|[^'\\\n])*'")
# ok: cg-c-literal-regex-use-c-not-code
_C_NOT_CODE: Final = re.compile(r"/\*.*?\*/|\"(?:[^\"\\\n]|\\.)*+\"", re.DOTALL)
# ok: cg-c-literal-regex-use-c-not-code
_WORD = re.compile(r"\w+")

raw = b"x"
# ruleid: cg-byte-column-use-lines-characters
col = len(raw[:3].decode("utf-8", errors="replace")) + 1
# ruleid: cg-byte-column-use-lines-characters
col = len(raw.decode())
# ok: cg-byte-column-use-lines-characters
size = len(raw)

# ruleid: cg-subprocess-paths-after-double-dash
argv = ["rg", "--json", "pat", *paths]
# ruleid: cg-subprocess-paths-after-double-dash
argv = ["rg", "--regexp", "pat", *(paths or (".",))]
# ok: cg-subprocess-paths-after-double-dash
argv = ["rg", "--files", "--", *dirs]
# ok: cg-subprocess-paths-after-double-dash
argv = ["rg", "--regexp", "pat", "--", *(paths or (".",))]
# ok: cg-subprocess-paths-after-double-dash
argv = ["sg", "outline", *flags]

# ruleid: cg-diagnostic-path-use-file-fragment
RUFF = r"^(?P<file>[^\s:]+):(?P<line>\d+):(?P<col>\d+):\s+(?P<msg>.*)$"
# ruleid: cg-diagnostic-path-use-file-fragment
RUSTC = r"^\s*--> (?P<file>[^:]+):(?P<line>\d+)"
# ruleid: cg-diagnostic-path-use-file-fragment
TSC = r"^(?P<file>[^\s(]+?)\((?P<l1>\d+),(?P<c1>\d+)\)"
# ok: cg-diagnostic-path-use-file-fragment
TSC_NOW = r"^(?P<file>[^\s(][^(]*?)\((?P<l1>\d+),(?P<c1>\d+)\)"
# ok: cg-diagnostic-path-use-file-fragment
OCAML = r'^File "(?P<file>[^"]+)", line (?P<line>\d+)'

# ruleid: cg-language-table-use-ext-lang
LANG_GLOBS = {"python": ("*.py", "*.pyi"), "rust": ("*.rs",)}
# ruleid: cg-language-table-use-ext-lang
EXT_LANG = {".py": "python", ".rs": "rust"}
# ok: cg-language-table-use-ext-lang
EXTS = frozenset({".py", ".rs"})
# ok: cg-language-table-use-ext-lang
ABBREV = {"function": "fn", "exception": "exn"}

# ruleid: cg-core-imports-no-plugin
from codegrep.plugins import compix  # noqa: F401 -- planted rule-test import
# ruleid: cg-core-imports-no-plugin
from codegrep.plugins.redscript import as_swift  # noqa: F401 -- planted rule-test import
# ruleid: cg-core-imports-no-plugin
import codegrep.plugins.compix  # noqa: F401 -- planted rule-test import
# ok: cg-core-imports-no-plugin
from codegrep import plugins  # noqa: F401 -- planted rule-test import

text = "x"
# ruleid: cg-blank-text-use-lines-blank
blanked = re.sub(r"[^\n]", " ", text)
# ruleid: cg-blank-text-use-lines-blank
blanked = [c if c == "\n" else " " for c in text]
# ok: cg-blank-text-use-lines-blank
squeezed = re.sub(r"\s+", " ", text)
