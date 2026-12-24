"""Thin, typed wrapper over the `ast-grep` binary.

Everything structural in `cg` is delegated here rather than reimplemented:
`ast-grep outline` already knows every tree-sitter grammar it ships, so file
structure, node spans and member nesting come from it verbatim. This module's
only jobs are to run the binary, convert its 0-indexed JSON into the 1-indexed
model in `models.py`, and locate the identifier column that the LSP tool needs.
"""

from __future__ import annotations

import bisect
import contextlib
import functools
import logging
import os
import re
import shutil
import subprocess
import tempfile
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, replace
from itertools import chain
from pathlib import Path
from types import MappingProxyType
from typing import Final, NamedTuple

from codegrep import (
    cdecl,
    css,
    declarators,
    gdscript,
    jsonio,
    nesting,
    ocaml,
    order,
    plugins,
    ripgrep,
    scanned_names,
    svelte,
)
from codegrep.cachefile import cache_dir, cached_text
from codegrep.jsonio import JsonObject, JsonValue
from codegrep.lines import blank, bom_columns, cached_lines, split_keeping_ends
from codegrep.models import Hit, Outline, Span, Symbol, SymbolKind
from codegrep.paths import PathNotFoundError, check_paths
from codegrep.tool_exit import check_exit

log = logging.getLogger(__name__)

TIMEOUT_S: Final = 120

# Grounded in `ast-grep outline --json` output across Python, Rust, TypeScript
# and OCaml -- not guessed. ast-grep's vocabulary is language-flavoured (`struct`
# in Rust, `interface` in TS, `object` for an `impl` block); this collapses it so
# `--kind function` means the same thing in every language.
_KIND_MAP: Final[dict[str, SymbolKind]] = {
    "function": SymbolKind.FUNCTION,
    "method": SymbolKind.METHOD,
    "class": SymbolKind.CLASS,
    "struct": SymbolKind.CLASS,
    "object": SymbolKind.CLASS,
    "interface": SymbolKind.TYPE,
    "enum": SymbolKind.TYPE,
    "type": SymbolKind.TYPE,
    "field": SymbolKind.FIELD,
    "enumMember": SymbolKind.FIELD,
    "property": SymbolKind.FIELD,
    "constant": SymbolKind.CONSTANT,
    "variable": SymbolKind.VARIABLE,
    "module": SymbolKind.MODULE,
    "namespace": SymbolKind.MODULE,
}

# ast-grep infers language from the file extension for path inputs; this table is
# only consulted for the `--lang` flag when the user searches a bare pattern.
# Language plugins (`codegrep.plugins`) add their own extensions to it.
_CORE_EXT_LANG: Final[dict[str, str]] = {
    ".py": "python",
    ".pyi": "python",
    ".rs": "rust",
    ".ts": "typescript",
    ".mts": "typescript",
    ".cts": "typescript",
    ".tsx": "tsx",
    ".js": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".jsx": "javascript",
    ".go": "go",
    ".c": "c",
    ".h": "c",
    ".cpp": "cpp",
    ".cc": "cpp",
    ".cxx": "cpp",
    ".hpp": "cpp",
    ".hh": "cpp",
    # HLSL is C-like and tree-sitter-cpp parses its functions and structs usefully.
    ".hlsl": "cpp",
    ".hlsli": "cpp",
    ".hs": "haskell",
    ".java": "java",
    ".rb": "ruby",
    # Outlined by `ocaml` with tree-sitter-ocaml; ast-grep has no OCaml grammar.
    ".ml": ocaml.LANG,
    ".mli": ocaml.LANG,
    ".lua": "lua",
    ".ex": "elixir",
    ".exs": "elixir",
    ".kt": "kotlin",
    ".scala": "scala",
    ".swift": "swift",
    ".php": "php",
    ".cs": "csharp",
    ".html": "html",
    ".css": "css",
    ".sh": "bash",
    ".bash": "bash",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".json": "json",
    # Outlined by `gdscript`, not ast-grep, so it is not in sgconfig.yml.
    ".gd": "gdscript",
    # Read by `svelte`: its `<script>` blocks are outlined as TypeScript or JavaScript.
    ".svelte": "svelte",
}


# Extensions above that ast-grep does not infer itself, passed to every call.
_AST_GREP_GLOBS: Final = (("cpp", ("*.hlsl", "*.hlsli")),)


@functools.cache
def _ext_lang() -> dict[str, str]:
    """Extension to language: the core table, then the enabled plugins'."""
    return {**_CORE_EXT_LANG, **plugins.extensions()}


# The other names ast-grep 0.51 takes for `--lang`; ripgrep and the own readers
# know only the long ones.
_LANG_ALIASES: Final = MappingProxyType(
    {
        "c++": "cpp",
        "cc": "cpp",
        "cs": "csharp",
        "cxx": "cpp",
        "ex": "elixir",
        "golang": "go",
        "hs": "haskell",
        "js": "javascript",
        "jsx": "javascript",
        "kt": "kotlin",
        "py": "python",
        "rb": "ruby",
        "rs": "rust",
        "ts": "typescript",
        "yml": "yaml",
    }
)


def canonical_language(lang: str | None) -> str | None:
    """`lang` under the name `cg` uses: ast-grep's short aliases (`py`, `rs`) spelled out.

    A name that is no alias comes back as given, for the command to accept or refuse.
    """
    return None if lang is None else _LANG_ALIASES.get(lang, lang)


@functools.cache
def extension_globs() -> dict[str, tuple[str, ...]]:
    """`*.ext` globs per language, from the one table of which extension is which language."""
    globs: dict[str, list[str]] = {}
    for ext, lang in _ext_lang().items():
        globs.setdefault(lang, []).append(f"*{ext}")
    return {lang: tuple(g) for lang, g in globs.items()}


# Languages ast-grep cannot parse at all, checked before shelling out so the
# error names the limitation instead of surfacing a raw clap parse failure.
UNSUPPORTED: Final[frozenset[str]] = frozenset({ocaml.LANG, gdscript.LANG, svelte.LANG})

# Data and markup: mapped, so `--lang` and `cg find --lang` know them, but they
# have no definitions to outline. Named here so `cg outline` and `cg show @name`
# say so instead of answering "no symbols found" as for a file with none.
NO_OUTLINE: Final[frozenset[str]] = frozenset({"html", "json", "yaml"})


def no_outline_language(path: str) -> str | None:
    """The language of `path` when it is one `cg` does not outline, else None."""
    lang = language_for(Path(path))
    return lang if lang in NO_OUTLINE else None


# Extra outline rules added on top of ast-grep's defaults; the files say what they
# fix. The last four are whole languages ast-grep has no outline rules for.
_OUTLINE_RULES: Final = tuple(
    Path(__file__).with_name(f"outline_rules{suffix}.yml")
    for suffix in ("", "_lua", "_elixir", "_scala", "_haskell")
)


class _RuleTemplate(NamedTuple):
    """Outline rules written once for grammars that share node kinds."""

    file: Path
    # `{prefix}_ID` and `{prefix}_LANGUAGE` are replaced in each copy.
    prefix: str
    languages: tuple[tuple[str, str], ...]


_RULE_TEMPLATES: Final = (
    _RuleTemplate(
        Path(__file__).with_name("outline_rules_js.yml"),
        "JS",
        (("ts", "TypeScript"), ("tsx", "Tsx"), ("js", "JavaScript")),
    ),
    _RuleTemplate(
        Path(__file__).with_name("outline_rules_ts.yml"),
        "TS",
        (("ts", "TypeScript"), ("tsx", "Tsx")),
    ),
    _RuleTemplate(
        Path(__file__).with_name("outline_rules_c.yml"), "C", (("c", "C"), ("cpp", "Cpp"))
    ),
)


@functools.cache
def _outline_args() -> tuple[str, ...]:
    rules = (*_OUTLINE_RULES, _expanded_rule_templates(), *plugins.outline_rules())
    return (
        "outline",
        "--json=compact",
        "--color",
        "never",
        *(arg for rule in rules for arg in ("--outline-rules", str(rule))),
    )


def _expanded_rule_templates() -> Path:
    """Every `_RULE_TEMPLATES` file with a copy of each rule per language, in the user cache."""
    text = "\n---\n".join(
        t.file.read_text()
        .replace(f"{t.prefix}_ID", short)
        .replace(f"{t.prefix}_LANGUAGE", language)
        for t in _RULE_TEMPLATES
        for short, language in t.languages
    )
    return cached_text("outline_rules", ".yml", text)


# Statement-like macros that C extension code writes bare, with no trailing `;`.
# tree-sitter cannot expand macros, so it misreads what follows one: a
# `Py_END_ALLOW_THREADS` line before `if (x) {...}` parses as a K&R-style function
# named `if`, and the function around both is lost. Each macro is replaced with
# the brace or `;` it expands to, padded to its own width, so every line and
# column ast-grep reports still points into the real file.
_STATEMENT_MACROS: Final[dict[str, str]] = {
    "Py_BEGIN_ALLOW_THREADS": "{",
    "Py_END_ALLOW_THREADS": "}",
    "Py_BLOCK_THREADS": ";",
    "Py_UNBLOCK_THREADS": ";",
}
_STATEMENT_MACRO_RE: Final = re.compile(r"\b(?:" + "|".join(_STATEMENT_MACROS) + r")\b")
# A macro alone on its line that opens or closes a region (`_GLIBCXX_BEGIN_NAMESPACE_VERSION`,
# `G_BEGIN_DECLS`, `__END_DECLS`) expands to a brace or to nothing, but tree-sitter
# reads it as the type of the declaration after it: libstdc++'s `_Node_handle_common`
# class became one declaration. It is replaced with `;`, an empty declaration,
# which listed more of libstdc++ than blanks did. Only names with a `BEGIN` or `END` word are
# blanked, with a word before or after it, and never one after a line ending in
# `,`, which is an enum's last enumerator written without a trailing comma.
_REGION_MACRO_LINE: Final = re.compile(
    r"^[ \t]*(?:[A-Z_][A-Z0-9_]*_(?:BEGIN|END)(?:_[A-Z0-9_]+)?|(?:BEGIN|END)_[A-Z0-9_]+)[ \t]*$",
    re.MULTILINE,
)
# A macro statement with no semicolon alone on its line at file scope, then a blank
# line: CPython's `TCL_DECLARE_MUTEX(call_mutex)`, Firefox's `NS_IMPL_ISUPPORTS(...)`.
# tree-sitter-c reads it as the start of the declaration after it, so a typedef
# after one became a variable; it is replaced by `;`, as a region macro line is.
_BARE_MACRO_STATEMENT: Final = re.compile(
    r"^[A-Z][A-Z0-9_]*\([^();{}\n]*\)[ \t]*$(?=\n[ \t]*(?:\n|\Z))", re.MULTILINE
)
# A macro call statement in a function whose first argument is a built-in type:
# protobuf's `EXPECT_BOOL_FIELD(bool, false, "0");`. A type is no expression, and
# after nine such lines tree-sitter-cpp's recovery gave up on the function and on
# the 30 tests after it. The type is replaced by one identifier of its width.
_TYPE_ARGUMENT_STATEMENT: Final = re.compile(
    r"^[ \t]++[A-Z][A-Z0-9_]*+\([ \t]*+"
    r"((?:const[ \t]++)?(?:(?:unsigned|signed)[ \t]++)?"
    r"(?:bool|int|char|short|long|float|double|void)\b(?:[ \t]++(?:long|int)\b)*+[ \t]*+[*&]*+)"
    r"(?=[ \t]*+,[^;\n]*\);[ \t]*+$)",
    re.MULTILINE,
)
# A macro call statement at file scope, from column 0 to its `);`: abseil's
# `ABSL_FLAG(std::string, name, "\\r\\n", "help");`. Its arguments are no
# expression tree-sitter-cpp can read (a type, `{}`), and in usage_test.cc its
# recovery took every declaration after it. It is replaced by `;`, the newlines
# in it kept. Arguments may hold strings, characters, and one level of `()` or
# `{}`; a `{` that would start a body is never inside, so a definition such as
# `TEST(A, B) {` never matches.
_FILE_SCOPE_MACRO_CALL: Final = re.compile(
    r"^[A-Z][A-Z0-9_]*+\("
    r"(?:[^()\"'{};]|\"(?:[^\"\\\n]|\\.)*+\"|'(?:[^'\\\n]|\\.)*+'"
    r"|\([^()\"';{}]*+\)|\{[^{}\"';]*+\})*+"
    r"\);[ \t]*+$",
    re.MULTILINE,
)
# An attribute macro called with no arguments alone on its line, before what it
# annotates: abseil's and protobuf's `ABSL_DEPRECATE_AND_INLINE()` between
# `template <typename T>` and the declaration. It read as a function declarator,
# so `PROTOBUF_DEPRECATE_AND_INLINE` was listed as a function. It is blanked to
# its width; not before what continues a function's head (`{`, a constructor's
# `:`, `const`, ...), where it is a definition: d3dx12's all-caps classes have
# `CD3DX12_BLEND_SUBOBJECT()` and `: m_Desc(...)` on the next line.
_ATTRIBUTE_MACRO_LINE: Final = re.compile(
    r"^[ \t]*+([A-Z][A-Z0-9_]*\(\))[ \t]*+$"
    r"(?!\n[ \t]*+(?:[{:=]|->|(?:const|noexcept|override|final|try|requires)\b))"
    # With arguments, or none, only before an export macro's line: harfbuzz's
    # `HB_DEPRECATED_FOR (f)` and `HB_DEPRECATED` above `HB_EXTERN gr_font *`.
    r"|^[ \t]*+([A-Z][A-Z0-9_]*[A-Z0-9](?:[ \t]*\([^()\n]*\))?)[ \t]*+$"
    r"(?=\n[ \t]*+[A-Z][A-Z0-9_]*[A-Z0-9][ \t]+[A-Za-z_])"
    # A bare one before a function's return type and name: nlohmann's
    # `JSON_HEDLEY_NEVER_INLINE` above `std::size_t reserve_count_slowly(...)`.
    r"|^[ \t]*+([A-Z][A-Z0-9_]*[A-Z0-9])[ \t]*+$"
    r"(?=\n[ \t]*+(?:[A-Za-z_][\w:]*(?:<[^<>;\n]*>)?[ \t*&]+)+~?[A-Za-z_]\w*[ \t]*\()",
    re.MULTILINE,
)
_AFTER_COMMA: Final = re.compile(r",[ \t]*(?://[^\n]*)?\n\s*\Z")
# A visibility or ABI macro between a namespace's name and its brace
# (`namespace std _GLIBCXX_VISIBILITY(default) {`, in every libstdc++ header)
# is not C++ tree-sitter can read, and left `cow_string.h` an `ERROR` from its
# first line to its last. The call is blanked to its width.
# An export macro wrapping a declaration's return type, `API(int)` or Firefox's
# `NS_IMETHODIMP_(MozExternalRefCountType)`, at the start of a line and followed by
# a declarator. tree-sitter-c reads it as a `macro_type_specifier`; tree-sitter-cpp
# has none and declares nothing (`API(int) h(int);` was a variable named `int`),
# so for C++ the macro's name and parentheses are blanked, leaving the type.
_MACRO_RETURN_TYPE: Final = re.compile(
    r"^[ \t]*([A-Z][A-Z0-9_]*\()[ \t]*[A-Za-z_][\w \t*&:]*(\))"
    # Not before another macro call: Firefox's `NS_QUERYFRAME_ENTRY(X)` lines run on
    # without semicolons, and each would read as the next one's return type.
    r"(?=[ \t]*\n?[ \t]*(?:[*&][ \t]*)*(?![A-Z][A-Z0-9_]*[ \t]*\()[A-Za-z_][\w:~]*[ \t]*\()",
    re.MULTILINE,
)
# A directive with whitespace at the end of its line: `#endif  `, `#define NAME  `,
# `#define N 1 /* c */  `. tree-sitter-c ends a directive with a newline that must
# follow its last token at once; after whitespace it skips the whitespace and the
# newline as extras and takes the next line for the directive's argument, and the
# declaration on it was lost. The whitespace is moved to the start of the line
# (`  #endif` is the same directive), keeping every width. After the `#` instead,
# `# endif` changed tree-sitter-c's recovery around SDL's `static` alone in an
# `#ifndef`: the declaration after it lost the `static` line from its span. A
# line ending in `\` and spaces is left: GCC still reads that as a continuation.
_DIRECTIVE_TRAILING_SPACE: Final = re.compile(r"^([ \t]*#)([^\n]*?[^\s\\])([ \t]+)$", re.MULTILINE)


_FINAL_DIRECTIVE: Final = re.compile(r"^[ \t]*#[^\n]*\Z", re.MULTILINE)


def _without_directive_trailing_space(text: str) -> str:
    """`text` with each directive's trailing whitespace moved before its `#`, and
    with a line end after a directive that ends the file.

    A directive ends only at a line end too: in sk_hdr_png.hpp a final
    `#pragma pop_macro(...)` with none after it lost every function. The `\n`
    goes after every offset in the file, so it moves none.
    """
    text = _DIRECTIVE_TRAILING_SPACE.sub(lambda m: m[3] + m[1] + m[2], text)
    return text + "\n" if _FINAL_DIRECTIVE.search(text) else text


# A calling-convention or export macro between a C declaration's return type and
# its function name (ICU's `U_CAPI int32_t U_EXPORT2\nudata_getLength(...)`,
# SDL's `SDLCALL`, JNI's `JNICALL`, C++'s `icu::UnicodeString & U_EXPORT2`) reads
# as the declarator in C and C++, so the return type became a variable and the
# function was lost. An all-caps word
# directly before the name, with a type before it, is blanked to its width; one
# with a `*` after it is a type (curl's `CURLSH *curl_share_init(void)`) and stays.
# An export macro that starts the line before a typedef name and `*`
# (`U_CAPI UDataMemory* f(...)`) left the typedef name a variable too; it is
# blanked the same way, as `extern` or `const` in its place parse; numpy puts
# the name on the next line (`NPY_NO_EXPORT PyObject *\nf(...)`).
_LEADING_EXPORT_MACRO: Final = re.compile(
    r"^[ \t]*([A-Z][A-Z0-9_]*[A-Z0-9])"
    r"(?=[ \t]+[A-Za-z_]\w*[ \t]*\*+[ \t]*(?:\n[ \t]*)?[A-Za-z_]\w*[ \t]*\()",
    re.MULTILINE,
)
# Each word before the macro and the separator after it can match only one way
# (possessive word, atomic separator), and there are at most 8 words: with two
# alternatives that both matched `a * `, a line of those backtracked
# exponentially.
_CALLING_CONVENTION_MACRO: Final = re.compile(
    r"^[ \t]*(?:[A-Za-z_][\w:]*+(?>[ \t]*[*&]+[ \t]*|[ \t]+)){1,8}?"
    r"([A-Z][A-Z0-9_]*[A-Z0-9])\b(?=(?:[ \t]+|[ \t]*\n[ \t]*)[A-Za-z_]\w*[ \t]*\()",
    re.MULTILINE,
)
# Words before a calling-convention macro that are no type: with only these before
# it, the all-caps word is the return type (`static HANDLE f(`, `static U32 g(`,
# Godot's `virtual AABB lightmap_get_aabb(`).
_C_SPECIFIERS: Final = frozenset(
    {"static", "extern", "inline", "__inline", "__inline__", "const", "volatile", "register"}
    | {"_Noreturn", "_Thread_local", "thread_local", "signed", "unsigned"}
    | {"virtual", "explicit", "constexpr", "consteval", "constinit", "friend", "mutable"}
)


def _without_calling_convention(m: re.Match[str]) -> str:
    """A `_CALLING_CONVENTION_MACRO` match with the macro blanked, when a type precedes it."""
    before = m[0][: m.start(1) - m.start()]
    if not {"*", "&"} & set(before) and set(before.split()) <= _C_SPECIFIERS:
        return m[0]
    return before + _blanked(m[1])


_NAMESPACE_MACRO: Final = re.compile(
    r"\bnamespace\s+[\w:]+\s+([A-Z_][A-Z0-9_]*\s*\([^()\n]*\))(?=\s*\{)"
)
# tree-sitter-c's `linkage_specification` takes a function definition, a
# declaration or a `{}` list, not a typedef, so `extern "C" typedef T (*f)(int);`
# reads `typedef` as a type name and `T(...)` as a function. The linkage is
# blanked to its width, leaving a plain typedef.
_LINKAGE_BEFORE_TYPEDEF: Final = re.compile(r'\bextern\s+"C(?:\+\+)?"\s+(?=typedef\b)')
# A macro that declares a local, written with a storage class in a function body
# (`static EIGEN_DECLARE_CONST_Packet4f(half, 0.5f);`, the kernel's
# `static DEFINE_RATELIMIT_STATE(rs, ...);`), has no type for tree-sitter to
# read, and a run of them made Eigen's `plog` swallow the next five functions.
# The name starts with an upper-case word and `_`, as macros are named, so
# `static Foo(x);` (a C++ local declared in parentheses) is left alone. Only
# an indented line is matched, so a file-scope `static DEFINE_MUTEX(m);`
# keeps its parse; the specifiers are blanked to their width, leaving a call.
# A macro that wraps a local's type and declarator, `NAME(type, declarator)` before
# `=` or `;` (basis_universal's `CPPSPMD_DECL(const uint8_t, s_table0[16]) = {...};`,
# which adds an alignment attribute). Its first argument holds a type keyword, so it
# is no expression; tree-sitter-cpp read the call as an error and lost the function
# (`tan_est`). The name, the comma and the closing parenthesis are blanked, leaving
# `const uint8_t s_table0[16] = {...};`.
# A function named by a macro call with template arguments, a specialization of
# numpy's `void NPY_CPU_DISPATCH_CURFX(QSort)<Half>(Half *arr, ...)`: tree-sitter-cpp
# reads no declarator there, so the arguments are blanked and the function keeps
# the macro call as its name, as the primary template does.
_MACRO_NAME_TEMPLATE_ARGS: Final = re.compile(
    r"\b[A-Z][A-Z0-9_]*+\([\w, ]*+\)(<[^<>();{}\n]*+>)(?=[ \t]*+\()"
)
_TYPE_DECLARATOR_MACRO: Final = re.compile(
    r"^[ \t]+([A-Z][A-Z0-9]*_[A-Z0-9_]*[ \t]*\()"
    r"(?=[^,()\n]*\b(?:const|volatile|unsigned|signed|struct|union|enum|int|char|short|long"
    r"|float|double|bool|void)\b)[^,()\n]+(,)[ \t]*[A-Za-z_]\w*(?:\[[^\]\n]*\])*[ \t]*(\))"
    # Not in a macro's body (abseil's `X_(int, __VA_ARGS__);  \`), where it declares
    # nothing.
    r"(?=[ \t]*[=;](?![^\n]*\\$))",
    re.MULTILINE,
)
_STATIC_MACRO_DECLARATION: Final = re.compile(
    r"^[ \t]+((?:(?:static|const|constexpr|thread_local)[ \t]+)+)"
    r"(?=[A-Z][A-Z0-9]*_[A-Za-z0-9_]*[ \t]*\([^;\n]*\)[ \t]*;)",
    re.MULTILINE,
)
# A preprocessor conditional is a statement or a declaration to tree-sitter-c,
# so one between the branches of an `if`/`else if` chain or inside a call's
# arguments is an `ERROR`; in gtk's `gskrenderer.c` two such groups in one
# function swallowed it and the 150 lines after it (TASK-17). In a group inside
# a function body, where the code after each of its directives is indented, the
# directives and every branch but the first are blanked, as if the first
# condition held: keeping every branch instead gave CPython's `signalmodule.c`
# two `if (...) {` lines for one body. It is one more parse `_best_parse`
# chooses from, never the only one. `#if 0` groups are left.
_CONDITIONAL_LINE: Final = re.compile(
    r"^[ \t]*#[ \t]*(?P<kw>if|ifdef|ifndef|elif|elifdef|elifndef|else|endif)\b"
)
_IF_ZERO: Final = re.compile(r"^[ \t]*#[ \t]*if[ \t]+0\b")
_DIRECTIVE: Final = re.compile(r"^[ \t]*#")

# ast-grep's outline `language` value -> its `--lang` name, for the C family.
_C_FAMILY: Final[dict[str, str]] = {"C": "c", "Cpp": "cpp"}

# A `.h` file is C to ast-grep, but in C++ headers the C grammar recovers badly:
# `enum class E : T {...}` becomes an enum named `class` with no body. A header
# is read as C++ when a source file beside it is C++, or, failing that, when its
# code (comments and string literals dropped) uses syntax C has none of, such as
# a `const T &name` reference parameter in a header-only C++ file.
_CPP_SOURCE_SUFFIXES: Final = (".cpp", ".cc", ".cxx", ".c++")
_C_NOT_CODE: Final = re.compile(
    r"/\*.*?\*/|//[^\n]*+|\"(?:[^\"\\\n]|\\.)*+\"|'(?:[^'\\\n]|\\.)*+'", re.DOTALL
)
# A C23 attribute, `[[gnu::unused]]`, whose `::` is no sign of C++.
_C_ATTRIBUTE: Final = re.compile(r"\[\[[^\[\]\n]*+\]\]")
_CPP_ONLY_SYNTAX: Final = re.compile(
    r"^[^\S\n]*+(?:namespace\b|template[^\S\n]*+<|(?:public|private|protected)[^\S\n]*+:"
    r"|using[^\S\n]++namespace\b|\#[^\S\n]*+include[^\S\n]*+<[a-z_]++>)"
    r"|\benum[^\S\n]++(?:class|struct)\b|\bclass[^\S\n]++[A-Za-z_]\w*+[^;\n()]*?[:{]"
    # a qualified name, `google::protobuf::MessageLite`: C has no `::` but in a
    # C23 attribute, `[[gnu::unused]]`, and attributes are dropped before this.
    r"|\b[A-Za-z_]\w*+::(?:[A-Za-z_~]|operator\b)"
    # a reference parameter, `const String &p_path,` (Godot's headers)
    r"|\bconst[^\S\n]++[A-Za-z_][\w:]*+(?:[^\S\n]*+<[^;{}()\n]*+>)?[^\S\n]*+&[^\S\n]*+[A-Za-z_]\w*+[^\S\n]*+[,)=]"
    # a declaration of a template type, `HashMap<uint32_t, Vector<T>> glyph_map;`
    # (one level of nesting; the classes exclude `<>`, so it cannot backtrack).
    # Not Objective-C's `id<Protocol> name`, and not a parameter (`,`), where
    # Objective-C's generics turn up.
    r"|^[^\S\n]*+(?!id<)[A-Za-z_][\w:]*+<[^;{}()\n<>]*+(?:<[^;{}()\n<>]*+>[^;{}()\n<>]*+)?>"
    r"[^\S\n*&]*+[A-Za-z_]\w*+[^\S\n]*+[;={]",
    re.MULTILINE,
)

# Languages `ast-grep outline` parses but returns no items for (0.45.3), where a
# `scan` rule on the node kind that defines a symbol recovers a flat outline.
_OUTLINE_FALLBACK_KIND: Final[dict[str, str]] = {"bash": "function_definition"}

# Interpreter (from a `#!` line, version digits dropped) -> `--lang`, for a file
# whose name gives ast-grep nothing to infer a language from, as is usual for an
# executable in `bin/`.
_SHEBANG_LANG: Final[dict[str, str]] = {
    "sh": "bash",
    "bash": "bash",
    "dash": "bash",
    "ksh": "bash",
    "zsh": "bash",
    "python": "python",
    "pypy": "python",
    "node": "javascript",
    "deno": "typescript",
    "bun": "typescript",
    "ruby": "ruby",
    "lua": "lua",
    "php": "php",
}

# ast-grep's default C/C++ rule names a function that returns a function pointer,
# `int (*get_handler(int k))(int)`, by its whole parenthesized declarator; the
# identifier inside it is the name.
_PAREN_DECLARATOR_NAME: Final = re.compile(r"^[(\s*&]+([A-Za-z_]\w*)\s*\(")
# `T (min)()`: a function's own name in parentheses, written so a function-like
# `min` macro does not expand there. Unlike `(*cb)` it is no pointer, so a function.
_PARENTHESISED_NAME: Final = re.compile(r"^\(\s*([A-Za-z_]\w*)\s*\)$")

# `name() {` and `function name {`/`function name() {` both start a definition.
_SHELL_FN_NAME: Final = re.compile(r"(?:function\s+)?([^\s(){]+)")


# clap's refusal of a `--lang` value, in ast-grep 0.51.
_UNKNOWN_LANG: Final = "for '--lang <LANG>'"


class AstGrepUnavailableError(RuntimeError):
    """Raised when the `ast-grep` binary is not on PATH."""


class UnsupportedLanguageError(RuntimeError):
    """Raised for a language ast-grep has no grammar for."""


class UnparseableFileError(UnsupportedLanguageError):
    """Raised when a file named explicitly is in no language ast-grep can infer."""


def binary() -> str:
    """Absolute path to the ast-grep binary.

    Deliberately refuses to fall back to `sg`: on Arch `/usr/bin/sg` is
    shadow-utils' setgid tool, an entirely unrelated program.
    """
    found = shutil.which("ast-grep")
    if found is None:
        raise AstGrepUnavailableError(
            "ast-grep is not on PATH. Install it (`cargo install ast-grep` or "
            "`pacman -S ast-grep`). Note: do NOT invoke it as `sg` -- that is shadow-utils."
        )
    return found


def language_for(path: Path) -> str | None:
    return _ext_lang().get(path.suffix.lower())


def _check_language(lang: str | None) -> None:
    if reason := plugins.unavailable_reason(lang):
        raise UnsupportedLanguageError(f"cannot read {lang}: {reason}")
    if lang is not None and lang in UNSUPPORTED:
        raise UnsupportedLanguageError(
            f"ast-grep has no {lang} grammar, so structural search is unavailable for it. "
            f"Use `cg find --lang {lang}` (text search) instead."
        )


def _run(args: list[str], *, stdin: str | None = None) -> str:
    return _run_proc(args, stdin=stdin).stdout


def _run_proc(args: list[str], *, stdin: str | None = None) -> subprocess.CompletedProcess[str]:
    sg = plugins.ast_grep_config(_AST_GREP_GLOBS)
    proc = subprocess.run(  # noqa: S603 -- argv list, no shell; the binary comes from shutil.which
        [binary(), args[0], "--config", str(sg.path), *sg.flags, *args[1:]],
        input=stdin,
        capture_output=True,
        text=True,
        timeout=TIMEOUT_S,
        check=False,
    )
    # A language ast-grep does not know: say what `find` says, not the command line.
    if proc.returncode and _UNKNOWN_LANG in proc.stderr:
        lang = args[args.index("--lang") + 1]
        known = ", ".join(sorted(extension_globs()))
        raise UnsupportedLanguageError(f"unknown --lang {lang!r}; known: {known}")
    # ast-grep exits 1 when a search finds nothing; that is not an error.
    check_exit(proc, f"ast-grep {' '.join(args)}", partial=bool(proc.stdout.strip()))
    # A file ast-grep could not read or parse is an `ERROR:` line on stderr while
    # the run still exits 0 (`outline` on a directory with an unreadable file, in
    # 0.51.3): the result is missing that file, so say so.
    for line in proc.stderr.splitlines():
        if line.startswith("ERROR:"):
            log.warning(
                "ast-grep skipped part of its input: %s", line.removeprefix("ERROR:").strip()
            )
    return proc


# What follows a name where it is being defined rather than used as a type, tag
# or receiver: `f(`, `T<`, `Foo {`, `Foo:`, `x =`, `S;`, or the end of the line.
_DEFINES_NAME: Final = re.compile(r"\s*(?:[(<{:=;]|$)")
# Or what comes before it: a keyword that only ever starts a definition, so that
# `class C implements I` wins over `@B(builder = C.Builder.class)` above it. Not
# `struct`, `enum` or `const`, which also come before a C type where it is used.
_DEFINED_AFTER: Final = re.compile(
    r"\b(?:class|interface|record|trait|object|module|namespace|protocol|actor"
    r"|def|fn|func|fun|function)\s+\Z"
)


def _defines(m: re.Match[str]) -> bool:
    """Whether the name `m` matched is where its line defines it."""
    return bool(
        _DEFINES_NAME.match(m.string, m.end()) or _DEFINED_AFTER.search(m.string, 0, m.start())
    )


def lsp_column(file: str, row_0: int, col_0: int) -> int:
    """ast-grep's 0-indexed column as a 1-indexed LSP one, which a BOM is not part of."""
    return col_0 + 1 - (bom_columns(file) if row_0 == 0 else 0)


def _name_position(file: str, span: Span, name: str, node_col_0: int) -> tuple[int, int]:
    """1-indexed `(line, column)` of the identifier `name` within `span`, for LSP.

    The name must match as a whole identifier outside quotes, so `b` is not found
    inside `PyObject` nor `Comp` inside a decorator's `"Comp"`, and it may sit on a
    later line than the node's start (GNU-style C puts the return type on a line
    of its own). When the name also occurs earlier as a type or tag (`struct node *`
    above `node(...)`, Go's `func (n Name) Name()`), the occurrence that looks like
    the definition wins, looked for on the first match's line and the next.
    Falls back to the node's own start when the name is not in the span.
    """
    if not name:
        return span.start, lsp_column(file, span.start - 1, node_col_0)
    matches = _identifier_matches(file, span, name)
    if (first := next(matches, None)) is None:
        # A name that is itself a string literal (`declare module "@scope/pkg"`), or
        # one joined from several lines (a Haskell instance head).
        found = _quoted_name_at(file, span, name) or _spread_name_at(file, span, name)
        return found or (span.start, lsp_column(file, span.start - 1, node_col_0))
    for line_1, m in chain([first], matches):
        if line_1 > first[0] + 1:
            break
        if _defines(m):
            return line_1, m.start() + 1
    return first[0], first[1].start() + 1


def _quoted_name_at(file: str, span: Span, name: str) -> tuple[int, int] | None:
    """1-indexed `(line, column)` of `name` written as a whole string literal in `span`."""
    pattern = re.compile(r"([\"'`])" + re.escape(name) + r"\1")
    lines = cached_lines(file)[span.start - 1 : span.end]
    return next(
        (
            (line_1, m.start() + 2)
            for line_1, text in enumerate(lines, span.start)
            if (m := pattern.search(text))
        ),
        None,
    )


def _identifier_matches(file: str, span: Span, name: str) -> Iterator[tuple[int, re.Match[str]]]:
    """`_name_matches` of `name`, or, for a qualified name or a specialisation
    rejoined from several lines, which is not in the source as written, of its
    last part without template arguments (which may hold `::` of their own)."""
    matches = _name_matches(file, span, name)
    if (first := next(matches, None)) is not None:
        return chain([first], matches)
    if "::" in name or "<" in name:
        return _name_matches(file, span, cdecl.without_template_args(name).rsplit("::", 1)[-1])
    return iter(())


def _spread_name_at(file: str, span: Span, name: str) -> tuple[int, int] | None:
    """1-indexed `(line, column)` of `name` written over several lines in `span`:
    `HasUnitId\\n      (GenericPlanPackage ipkg srcpkg)` for the name
    `HasUnitId (GenericPlanPackage ipkg srcpkg)`."""
    words = name.split()
    if len(words) < 2:
        return None
    pattern = re.compile(r"(?<![\w$])" + r"\s+".join(map(re.escape, words)) + r"(?![\w$])")
    text = "\n".join(cached_lines(file)[span.start - 1 : span.end])
    if (m := pattern.search(text)) is None:
        return None
    before = text[: m.start()]
    return span.start + before.count("\n"), m.start() - before.rfind("\n")


def _name_matches(file: str, span: Span, name: str) -> Iterator[tuple[int, re.Match[str]]]:
    """Each whole-identifier occurrence of `name` within `span`, outside quotes, and
    outside C-style comments unless every occurrence is in one.

    Blender's `struct { /* ... no merge if ... */ ... } merge[4];` put the field's
    name in the comment above its declarator.
    """
    pattern = re.compile(r"(?<![\w$\"'`])" + re.escape(name) + r"(?![\w$\"'`])")
    found = [
        (line_1, m)
        for line_1, text in enumerate(cached_lines(file)[span.start - 1 : span.end], span.start)
        for m in pattern.finditer(text)
    ]
    return iter([f for f in found if not _in_comment(f[1])] or found)


def _in_comment(m: re.Match[str]) -> bool:
    """Whether `m` looks to be in a C-style comment on its line: after `//`, inside
    an unclosed `/*`, or on a `* ...` continuation line of a block comment."""
    before = m.string[: m.start()]
    return (
        "//" in before
        or before.rfind("/*") > before.rfind("*/")
        or before.lstrip() in {"*", "**"}
        or before.lstrip().startswith("* ")
    )


def node_span(rng: JsonObject) -> Span:
    """The 1-indexed lines of ast-grep's 0-indexed `range`.

    A node that takes in its last newline (a Scala indented body, a shell function
    tree-sitter-bash runs to the end of the file) ends at column 0 of the line after
    it, which holds none of it and may be past the file's end.
    """
    start_line = jsonio.get_int(jsonio.get_obj(rng, "start"), "line") + 1
    end = jsonio.get_obj(rng, "end")
    end_line = jsonio.get_int(end, "line") + 1
    if jsonio.get_int(end, "column") == 0 and end_line > start_line:
        end_line -= 1
    return Span(start=start_line, end=max(end_line, start_line))


def _parse_symbol(raw: JsonObject, file: str) -> Symbol:
    rng = jsonio.get_obj(raw, "range")
    start = jsonio.get_obj(rng, "start")
    span = node_span(rng)
    name = jsonio.get_str(raw, "name")
    if "\n" in name:
        name = cdecl.one_line(name)
    if paren := _PAREN_DECLARATOR_NAME.match(name) or _PARENTHESISED_NAME.match(name):
        name = paren[1]
    raw_kind = jsonio.get_str(raw, "symbolType", "other")
    # ast-grep allows no `type` symbol type; the Scala and Haskell rules use this.
    raw_kind = "type" if raw_kind == "typeParameter" else raw_kind
    name_line, name_column = _name_position(file, span, name, jsonio.get_int(start, "column"))
    return Symbol(
        name=name,
        kind=_KIND_MAP.get(raw_kind, SymbolKind.OTHER),
        raw_kind=raw_kind,
        span=span,
        signature=jsonio.get_str(raw, "signature").strip(),
        file=file,
        name_line=name_line,
        name_column=name_column,
        exported=jsonio.get_bool(raw, "isExported"),
        is_import=jsonio.get_bool(raw, "isImport"),
        members=tuple(_parse_symbol(m, file) for m in _named(jsonio.get_array(raw, "members"))),
    )


def outline(paths: tuple[str, ...], *, lang: str | None = None) -> tuple[Outline, ...]:
    """File structure for each path.

    ast-grep includes nested members when given a single file and only top-level
    items when given a directory. That default is the right one for token economy
    -- a directory outline is a map, a file outline is a table of contents -- so
    it is passed through rather than overridden.
    """
    check_paths(paths)
    own = (
        *(o for reader in _own_readers() for o in _own_outlines(reader, paths, lang)),
        *_svelte_outlines(paths, lang),
    )
    rest = tuple(p for p in paths if not (Path(p).is_file() and _read_here(p, lang)))
    if rest and lang not in (*(r.lang for r in _own_readers()), svelte.LANG):
        own = (*_astgrep_outlines(rest, lang), *own)
    return order.by_argument(own, paths, lambda _: (0, 0))


def _read_here(path: str, lang: str | None) -> bool:
    """Whether a file is outlined by a module of cg's own rather than by ast-grep."""
    return any(r.is_mine(path, lang) for r in _own_readers()) or svelte.is_svelte(path, lang)


def _astgrep_outlines(paths: tuple[str, ...], lang: str | None) -> list[Outline]:
    _check_language(lang)
    args = list(_outline_args())
    if lang:
        args += ["--lang", lang]
    # `--stdin` input counts as a file, so a re-parse asks for a directory's view.
    items_mode = ["--items", "exports"] if any(Path(p).is_dir() for p in paths) else []
    outlines = [
        _outline_of_record(jsonio.obj(r), items_mode, explicit_lang=lang is not None)
        for r in _outline_records(_run([*args, "--", *paths]))
    ]
    # ast-grep silently skips a file whose name does not tell it the language, so
    # a file named explicitly but missing from the result was never parsed at all.
    parsed = {os.path.normpath(o.file) for o in outlines}
    outlines.extend(
        _outline_by_content(p, lang)
        for p in paths
        if Path(p).is_file() and os.path.normpath(p) not in parsed
    )
    return outlines


_OWN_READERS: Final = (
    plugins.OwnReader(gdscript.LANG, gdscript.EXTENSIONS, gdscript.outline),
    plugins.OwnReader(ocaml.LANG, ocaml.EXTENSIONS, ocaml.outline),
    # ast-grep parses CSS, for `cg ast`, but has no outline rules for it.
    plugins.OwnReader(css.LANG, css.EXTENSIONS, css.outline),
)


@functools.cache
def _own_readers() -> tuple[plugins.OwnReader, ...]:
    """The core's own readers, then those of plugins that outline their files themselves."""
    return (*_OWN_READERS, *plugins.own_readers())


def _own_outlines(
    reader: plugins.OwnReader, paths: tuple[str, ...], lang: str | None
) -> tuple[Outline, ...]:
    """Outlines of the files among `paths` that `reader` reads instead of ast-grep.

    A file is the reader's by its extension or by `--lang`; a directory is walked
    for those extensions the way ripgrep walks it, and outlined without members,
    as ast-grep outlines a directory.
    """
    if lang not in (None, reader.lang):
        return ()
    files = [p for p in paths if Path(p).is_file() and reader.is_mine(p, lang)]
    dirs = tuple(p for p in paths if Path(p).is_dir())
    globs = tuple(f"*{ext}" for ext in sorted(reader.extensions))
    return (
        *(reader.outline(p) for p in files),
        *(reader.outline(p, members=False) for p in _readable_files(dirs, globs)),
    )


def _svelte_outlines(paths: tuple[str, ...], lang: str | None) -> tuple[Outline, ...]:
    """Outlines of the Svelte components among `paths`, found as `_own_outlines` finds its files."""
    files = [p for p in paths if Path(p).is_file() and svelte.is_svelte(p, lang)]
    dirs = tuple(p for p in paths if Path(p).is_dir()) if lang in (None, svelte.LANG) else ()
    globs = tuple(f"*{ext}" for ext in sorted(svelte.EXTENSIONS))
    return (
        *(_svelte_outline(p) for p in files),
        *(_svelte_outline(p, members=False) for p in _readable_files(dirs, globs)),
    )


def _svelte_outline(path: str, *, members: bool = True) -> Outline:
    """A component's script definitions, outlined by ast-grep, and its snippets."""
    component = svelte.parse(path)
    items: list[JsonValue] = []
    if component.scripts and (text := _only(Path(path).read_bytes(), component.scripts)):
        items = _stdin_items(text, component.script_lang)
        items = _js_family_items(items, text.encode(), component.script_lang)
    script = tuple(_parse_symbol(jsonio.obj(i), path) for i in items)
    symbols = sorted((*script, *component.snippets), key=lambda s: (s.span.start, s.name_column))
    if not members:
        symbols = [replace(s, members=()) for s in symbols]
    return Outline(file=path, language=svelte.LANGUAGE_NAME, symbols=tuple(symbols))


def _language_items(
    path: str, language: str, items: list[JsonValue], items_mode: list[str]
) -> list[JsonValue]:
    """`items` after the fix-ups one language needs; each helper says what it fixes."""
    if language == "Rust" and not items_mode:
        return _with_module_bodies(path, items)
    if (js_lang := _JS_FAMILY.get(language)) and (source := lf_source(path)) is not None:
        return _js_family_items(items, source.encode(), js_lang)
    if language == "Haskell":
        return _merged_equations(items)
    return items


def _with_scanned_names(
    path: str,
    language: str,
    items: list[JsonValue],
    items_mode: list[str],
    rewritten: _Rewrite | None,
) -> list[JsonValue]:
    """`items` with the top-level names only a scan of the file finds (see `scanned_names`).

    Not when a plugin rewrote the file (redscript, read as Swift): its own text is
    not in the grammar's language.
    """
    if rewritten is not None and rewritten.text != rewritten.baseline:
        return items
    if not scanned_names.supported(language) or (source := lf_source(path)) is None:
        return items
    exported_only = bool(items_mode)
    return scanned_names.with_names(items, language, source, scan, exported_only=exported_only)


def _fixed_stdin_items(
    path: str, language: str, items: list[JsonValue], source: str
) -> list[JsonValue]:
    """The fix-ups that need no file, for a source ast-grep read from stdin."""
    if language == "Rust":
        return _with_module_bodies(path, items)
    if scanned_names.supported(language):
        return scanned_names.with_names(items, language, source, scan, exported_only=False)
    return items


def _outline_of_record(entry: JsonObject, items_mode: list[str], *, explicit_lang: bool) -> Outline:
    path = jsonio.get_str(entry, "path")
    language = jsonio.get_str(entry, "language")
    items = jsonio.get_array(entry, "items")
    if rewritten := _rewritten_source(path, language, explicit_lang=explicit_lang):
        language, items = _best_parse(rewritten, (language, items), items_mode)
    # After the re-parse (a CRLF file has one), whose items replace ast-grep's.
    items = _with_scanned_names(path, language, items, items_mode, rewritten)
    outline = _outline_from_items(
        path, language, _language_items(path, language, items, items_mode)
    )
    symbols = outline.symbols
    if not items_mode:
        symbols = _nested(path, language, symbols, rewritten.text if rewritten else None)
    if rewritten and rewritten.signatures_from_source:
        symbols = _with_source_signatures(symbols)
    # A directory outline lists no members, as ast-grep's own does for a path, but
    # a re-parse from stdin counts as a single file and lists them.
    if rewritten and items_mode:
        symbols = tuple(replace(s, members=()) for s in symbols)
    return replace(outline, symbols=symbols)


def _merged_equations(items: list[JsonValue]) -> list[JsonValue]:
    """One item per Haskell binding: its type signature and every equation after it.

    `greet :: String -> String` and each `greet (x:xs) = ...` clause are separate
    declarations, so the outline rules list one item per line, all named `greet`;
    `cg show F@greet` would then print only the signature.
    """
    merged: list[JsonObject] = []
    for value in items:
        item = jsonio.obj(value)
        if members := jsonio.get_array(item, "members"):
            folded: JsonValue = _merged_equations(members)
            item = {**item, "members": folded}
        if merged and _same_binding(merged[-1], item):
            merged[-1] = {**merged[-1], "range": _joined_range(merged[-1], item)}
        else:
            merged.append(item)
    return [*merged]


def _same_binding(a: JsonObject, b: JsonObject) -> bool:
    callable_kinds = ("function", "method", "variable")
    return (
        jsonio.get_str(a, "name") == jsonio.get_str(b, "name")
        and jsonio.get_str(a, "symbolType") in callable_kinds
        and jsonio.get_str(b, "symbolType") in callable_kinds
    )


def _joined_range(first: JsonObject, last: JsonObject) -> JsonObject:
    """`first`'s range extended to the end of `last`'s."""
    head, tail = jsonio.get_obj(first, "range"), jsonio.get_obj(last, "range")
    offsets = jsonio.get_obj(head, "byteOffset")
    end = jsonio.get_int(jsonio.get_obj(tail, "byteOffset"), "end")
    return {
        **head,
        "byteOffset": {**offsets, "end": end},
        "end": jsonio.get_obj(tail, "end"),
    }


_JS_FAMILY: Final[dict[str, str]] = {
    "TypeScript": "typescript",
    "Tsx": "tsx",
    "JavaScript": "javascript",
}
# Two default rules claim a whole destructuring declaration, named for its
# pattern (`{ a, b }`): `ts-top-level-const-typed`, which matches any typed
# declarator, `let` too, and `ts-export-const`. That hides the per-binding items
# of the `cg-*-destructured` rules. A re-parse of the bare pattern with `let `
# written before it, and the type and value blanked, is claimed by neither.
_BARE_LET: Final = b"let "
# A declaration's keyword is at an item's own start (`export const x`, `let x`),
# or right before a first declarator. A later declarator (`let a = 1, b`) and a
# destructured binding are looked up in the declaration ranges, scanned once.
_KEYWORD_AT_START: Final = re.compile(rb"(?:export\s+(?:declare\s+)?)?(const|let|var)\b")
_KEYWORD_BEFORE: Final = re.compile(rb"(?<![\w$])(const|let|var)\s+\Z")
_KEYWORD_LOOKBACK: Final = 32
_VARIABLE_KINDS: Final = frozenset({"constant", "variable"})
_DECLARATIONS_RULE: Final = (
    "id: declarations\nlanguage: {lang}\nrule:\n"
    "  any: [{{kind: lexical_declaration}}, {{kind: variable_declaration}}]"
)


class _Declarations:
    """`(start, end, keyword)` of every declaration in `source`, scanned on first use."""

    def __init__(self, source: bytes, js_lang: str) -> None:
        self._source, self._lang = source, js_lang
        self._spans: list[tuple[int, int, bytes]] | None = None

    def keyword_of(self, at: int) -> bytes:
        if self._spans is None:
            rule = _DECLARATIONS_RULE.format(lang=self._lang)
            self._spans = sorted(
                (lo, hi, self._source[lo:hi].split(None, 1)[0])
                for m in scan(rule, self._source.decode(errors="replace"))
                for lo, hi in [_byte_range(m)]
            )
        n = bisect.bisect_right(self._spans, at, key=lambda d: d[0])
        inner = (k for lo, hi, k in reversed(self._spans[:n]) if lo <= at < hi)
        return next(inner, b"let")


# A local export list, `export { a, b as c }`; one with `from` re-exports another file.
_EXPORT_LIST: Final = re.compile(rb"export\s+(?:type\s+)?\{([^{}]*)\}[ \t]*;?\s*")
_COMMENT: Final = re.compile(rb"//[^\n]*|/\*.*?\*/", re.DOTALL)


def _export_list_names(item: JsonObject, source: bytes) -> set[str]:
    """The local names an `export { ... }` statement exports; none for any other item."""
    if jsonio.get_str(item, "astKind") != "export_statement":
        return set()
    lo, hi = _byte_range(item)
    if (found := _EXPORT_LIST.fullmatch(source[lo:hi])) is None:
        return set()
    parts = _COMMENT.sub(b"", found[1]).decode(errors="replace").split(",")
    return {w[1] if w[0] == "type" and len(w) > 1 else w[0] for p in parts if (w := p.split())}


def _without_export_lists(items: list[JsonValue], source: bytes) -> list[JsonValue]:
    """`items` without an `export { ... }` entry (listed as a module `exports`) whose
    names are all listed themselves, those marked exported instead. One that exports
    an imported name, or that a directory's view needs, stays."""
    objs = [jsonio.obj(i) for i in items]
    listed = {jsonio.get_str(i, "name") for i in objs if jsonio.get_str(i, "name") != "exports"}
    exported: set[str] = set()
    dropped: set[int] = set()
    for n, item in enumerate(objs):
        if (names := _export_list_names(item, source)) and names <= listed:
            exported |= names
            dropped.add(n)
    return [
        {**i, "isExported": True} if jsonio.get_str(i, "name") in exported else i
        for n, i in enumerate(objs)
        if n not in dropped
    ]


def _js_family_items(items: list[JsonValue], source: bytes, js_lang: str) -> list[JsonValue]:
    """`items` with pattern-named ones split into bindings, and each kind checked.

    The default `ts-type` and `ts-export-type` rules call a type alias a `struct`,
    and `ts-top-level-const-typed` matches a typed `let` too, so a variable's kind
    is read from its own keyword rather than from the rule that matched it.
    """
    objs = [jsonio.obj(i) for i in _without_export_lists(items, source)]
    split = _split_patterns(objs, source, js_lang)
    declarations = _Declarations(source, js_lang)
    return [
        _js_kind(b, source, declarations)
        for n, item in enumerate(objs)
        for b in split.get(n, [item])
    ]


def _js_kind(item: JsonObject, source: bytes, declarations: _Declarations) -> JsonObject:
    kind = jsonio.get_str(item, "symbolType")
    if kind == "struct":
        return {**item, "symbolType": "type"}
    if kind not in _VARIABLE_KINDS:
        return item
    at = _byte_range(item)[0]
    if (own := _KEYWORD_AT_START.match(source, at)) is not None:
        keyword = own[1]
    elif (before := _KEYWORD_BEFORE.search(source, max(0, at - _KEYWORD_LOOKBACK), at)) is not None:
        keyword = before[1]
    else:
        keyword = declarations.keyword_of(at)
    return {**item, "symbolType": "constant" if keyword == b"const" else "variable"}


def _split_patterns(
    objs: list[JsonObject], source: bytes, js_lang: str
) -> dict[int, list[JsonObject]]:
    """Index in `objs` -> its bindings, for each item named for a destructuring pattern."""
    keep = {n: span for n, item in enumerate(objs) if (span := _bare_let(item, source))}
    edited = bytearray(source)
    for lo, _ in keep.values():
        edited[lo : lo + len(_BARE_LET)] = _BARE_LET
    if not keep or (text := _only(bytes(edited), keep.values())) is None:
        return {}
    found = [jsonio.obj(f) for f in _stdin_items(text, js_lang)]
    return {n: [f for f in found if lo <= _byte_range(f)[0] < hi] for n, (lo, hi) in keep.items()}


def _bare_let(item: JsonObject, source: bytes) -> tuple[int, int] | None:
    """Byte range of `let <pattern>` to re-parse, `let ` over the 4 bytes before the pattern.

    None when `item` is not named for a pattern, or when those bytes cross a line,
    which writing `let ` over would move.
    """
    name = jsonio.get_str(item, "name").encode()
    if not name.startswith((b"{", b"[")):
        return None
    at = source.find(name, *_byte_range(item))
    lo = at - len(_BARE_LET)
    if at == -1 or lo < 0 or b"\n" in source[lo:at]:
        return None
    return lo, at + len(name)


class _Rewrite(NamedTuple):
    """Source to re-parse a file from: its `--lang`, its text, and the same rewrite
    without region macros replaced and with its in-body conditionals blanked, when
    those differ. The flags are those of `plugins.SourceRewrite`."""

    lang: str
    text: str
    without_regions: str | None = None
    without_conditionals: str | None = None
    all_top_level: bool = False
    signatures_from_source: bool = False
    # The file as `_baseline_text` gives it, when that differs from the file: what
    # to compare the rewrite with in place of ast-grep's own parse of the file,
    # which read the CRLF or the directive's trailing whitespace.
    baseline: str | None = None


def _best_parse(
    rewrite: _Rewrite,
    raw: tuple[str, list[JsonValue]],
    items_mode: list[str],
) -> tuple[str, list[JsonValue]]:
    """`(language, items)` of the rewrite, or of the parse beside it that lists more.

    A rewrite that fixes one misparse can tip tree-sitter's recovery of a file
    whose `#if`/`#else` branches already fight into a worse one (an `ERROR` over
    the whole file), and error recovery loses whole subtrees, so among parses in
    the rewrite's language (the file as it was, the rewrite without its region
    macros replaced, the rewrite with its in-body conditionals blanked) the one
    that lists the most is kept, the rewrite on a tie.
    """
    # Every top-level name, when the rewritten language keeps only exports.
    mode = ["--items", "structure"] if items_mode and rewrite.all_top_level else items_mode
    parse = functools.partial(_reparse, items_mode=mode, language=raw[0])
    language, items = parse((rewrite.lang, rewrite.text))
    others = _original_parse(rewrite, raw, parse)
    others.extend(
        parse((rewrite.lang, alt))
        for alt in (rewrite.without_regions, rewrite.without_conditionals)
        if alt is not None
    )
    best = max(
        (o for o in others if o[0] == language), key=lambda o: _item_count(o[1]), default=None
    )
    if best is not None and _item_count(best[1]) > _item_count(items):
        return best
    return language, items


def _item_count(items: list[JsonValue]) -> int:
    """Items and members, variables left out: a misparse makes junk variables of
    the declarations it swallows, which would make the worse parse count as more."""
    return sum(
        (jsonio.get_str(o, "symbolType") != "variable")
        + _item_count(jsonio.get_array(o, "members"))
        for o in map(jsonio.obj, items)
    )


def _original_parse(
    rewrite: _Rewrite,
    raw: tuple[str, list[JsonValue]],
    parse: Callable[[tuple[str, str]], tuple[str, list[JsonValue]]],
) -> list[tuple[str, list[JsonValue]]]:
    """The file's own parse, to weigh a rewrite against: ast-grep's, or its parse
    from `rewrite.baseline` when it has one; none when that is the rewrite itself."""
    if (original := rewrite.baseline) is None:
        return [raw]
    return [] if original == rewrite.text else [parse((raw[0].lower(), original))]


def _reparse(
    rewritten: tuple[str, str], items_mode: list[str], language: str
) -> tuple[str, list[JsonValue]]:
    """`(language, items)` of the outline of `rewritten`'s `(--lang, source)`, read from stdin."""
    stdin_args = [*_outline_args(), *items_mode, "--stdin", "--lang", rewritten[0]]
    reparsed = _outline_records(_run(stdin_args, stdin=rewritten[1]))
    record = jsonio.obj(reparsed[0]) if reparsed else {}
    # A C++ header re-parsed from C reports the grammar that actually read it.
    return jsonio.get_str(record, "language", language), jsonio.get_array(record, "items")


def _rewritten_source(path: str, language: str, *, explicit_lang: bool) -> _Rewrite | None:
    """`(--lang, source)` to re-parse `path` from, when its own text misleads the grammar.

    A `--lang` the caller named is kept: only an inferred C is promoted to C++.
    A file with CRLF line ends is always re-parsed, from its text with LF ones.
    """
    rewrite = _rewrite_of(path, language, explicit_lang=explicit_lang)
    if (source := _source(path)) is None:
        return rewrite
    if (baseline := _baseline_text(source, language)) == source:
        return rewrite
    if rewrite is None:
        return _Rewrite(language.lower(), baseline, baseline=baseline)
    return rewrite._replace(baseline=baseline)


# An escaped Haskell char literal (`'\n'`, `'\''`, `'\x41'`). tree-sitter-haskell's
# `char` token is `'\\[^ ]*'` (grammar/literal.js, master 97288e5): it runs over
# newlines to the next `'`, so `char '\n')`, a blank line and `spnl' :: ...` were
# one literal, and pandoc's `spnl` spanned the 86 lines after it. Each one is read
# as `'x'` padded with spaces to its width.
_HASKELL_ESCAPED_CHAR: Final = re.compile(
    r"(?<![\w'])'\\(?:[abfnrtv\\\"'&]|\^[@-_]|[0-9]+|x[0-9A-Fa-f]+|o[0-7]+|[A-Z][A-Z0-9]{1,2})'"
)


# The start of a parameter expansion's body that only zsh reads: a nested `${${a}}`,
# flags `${(@k)a}`, `${^a}`, `${~a}`, `${+a}`, and the array operators `${a:|b}` and
# `${a:*b}`. Bash rejects each as a bad substitution; tree-sitter-bash (0.25.0)
# recovers from it by dropping the next `function f {` (ohmyzsh's changelog.sh lost
# 6 of its 20 functions to `${${${(@k)TYPES}:|MAIN_TYPES}:|OTHER_TYPES}`).
# How far an expansion is followed to its `}`: one that has not closed by then is
# left as it is, so an unclosed `${` costs a bounded scan, not one to the end.
_ZSH_EXPANSION_LIMIT: Final = 4096
_ZSH_ONLY_EXPANSION: Final = re.compile(r"[#=]*+(?:\$\{|\()|[\^~+]|[A-Za-z_]\w*+:[|*]")
# zsh's `$#name`, the length of `name`, inside an expansion: in an arithmetic
# subscript (`${BUFFER[2,$#BUFFER]}`) bash cannot read it, and tree-sitter-bash's
# recovery from it took zsh-autosuggestions' last 16 functions into one ERROR.
_ZSH_LENGTH: Final = re.compile(r"\$#[A-Za-z_]")


def _expansion_end(text: str, start: int) -> tuple[bool, int]:
    """`(True, the index after the "}" closing the "${" at start)`, or `(False, where
    the scan gave up)` when it does not close within `_ZSH_EXPANSION_LIMIT`
    characters. A `${` before that point is inside the unclosed one, so the caller
    goes on from there and every character is scanned once."""
    depth, i = 0, start
    stop = min(len(text), start + _ZSH_EXPANSION_LIMIT)
    while i < stop:
        match text[i]:
            case "\\":
                i += 1
            case "'" | '"' as quote:
                if (close := text.find(quote, i + 1, stop)) < 0:
                    return False, stop
                i = close
            case "{":
                depth += 1
            case "}":
                depth -= 1
                if not depth:
                    return True, i + 1
            case _:
                pass
        i += 1
    return False, stop


def _blank_expansion(expansion: str) -> str:
    """`${___}` of the width of a one-line `expansion`; for one over several lines,
    a single-quoted string of `_` that keeps its line ends, since tree-sitter-bash
    reads no line end inside `${}`, not even after a backslash."""
    if "\n" not in expansion:
        return "${" + "_" * (len(expansion) - 3) + "}"
    return "'" + re.sub(r"[^\n]", "_", expansion[1:-1]) + "'"


def _zsh_only(text: str, start: int, end: int) -> bool:
    """Whether the expansion `text[start:end]` is one only zsh reads. `$#name` counts
    only on one line: a `${` in a single-quoted string can close lines later."""
    return bool(
        _ZSH_ONLY_EXPANSION.match(text, start + 2)
        or ("\n" not in text[start:end] and _ZSH_LENGTH.search(text, start + 2, end))
    )


def _without_zsh_expansions(text: str) -> str:
    """`text` with each zsh-only `${...}` blanked to its width."""
    out: list[str] = []
    done = i = 0
    while (i := text.find("${", i)) >= 0:
        closed, end = _expansion_end(text, i)
        if closed and _zsh_only(text, i, end):
            out += (text[done:i], _blank_expansion(text[i:end]))
            done = end
        i = end
    return "".join(out) + text[done:]


def _baseline_text(source: str, language: str) -> str:
    """`source` without what only misleads the grammar and means nothing: CRLF line
    ends, in C and C++ a directive's trailing whitespace, and in Haskell an
    escaped char literal's escape.

    A parse of the file as it is lists more than the rewrite's when the grammar
    loses a line to such text, and was kept over the rewrite that fixed it
    (ksh93's `builtins.c`, an `#else ` inside an initializer).
    """
    lf = source.replace("\r\n", "\n")
    if language == "Haskell":
        return _HASKELL_ESCAPED_CHAR.sub(lambda m: "'x'".ljust(len(m[0])), lf)
    return _without_directive_trailing_space(lf) if language in _C_FAMILY else lf


def _rewrite_of(path: str, language: str, *, explicit_lang: bool) -> _Rewrite | None:
    if c_lang := _C_FAMILY.get(language):
        source = lf_source(path)
        return (
            None
            if source is None
            else _c_rewrite(path, source, c_lang, explicit_lang=explicit_lang)
        )
    if found := plugins.rewrite(path, language, lf_source):
        return _Rewrite(
            found.lang,
            found.text,
            all_top_level=found.all_top_level,
            signatures_from_source=found.signatures_from_source,
        )
    return None


def _c_rewrite(path: str, source: str, c_lang: str, *, explicit_lang: bool) -> _Rewrite | None:
    as_cpp = _read_as_cpp(path, source, c_lang, explicit_lang=explicit_lang)
    cpp = as_cpp or c_lang == "cpp"
    expanded = _without_statement_macros(source, cpp=cpp)
    unconditional = _if_changed(_without_inner_conditionals(expanded), expanded)
    if not as_cpp and expanded == source and unconditional is None:
        return None
    plain = _without_statement_macros(source, regions=False, cpp=cpp)
    # The file as ast-grep read it is the same parse, when no language changes.
    redundant = plain == expanded or (plain == source and not as_cpp)
    return _Rewrite(
        "cpp" if as_cpp else c_lang, expanded, None if redundant else plain, unconditional
    )


def _read_as_cpp(path: str, source: str, c_lang: str, *, explicit_lang: bool) -> bool:
    """Whether an inferred C header is C++, so it is re-parsed as C++."""
    return c_lang == "c" and not explicit_lang and _is_cpp_header(path, source)


def _if_changed(text: str, original: str) -> str | None:
    return None if text == original else text


def _without_inner_conditionals(source: str) -> str:
    """`source` with each conditional group inside a function body reduced to its
    first branch, the rest blanked to its width, continuation lines included."""
    lines = split_keeping_ends(source)
    dropped = {
        i
        for group in _conditional_groups(lines)
        if group.depth > 0 and all(_indented_after(lines, end) for _, end in group.directives)
        # The opening directive, then everything from the first `#elif`/`#else`
        # through `#endif`: the first branch is kept, as if its condition held.
        for start, end in (group.directives[0], (group.directives[1][0], group.directives[-1][1]))
        for i in range(start, end + 1)
    }
    if not dropped:
        return source
    return "".join(blank(line) if i in dropped else line for i, line in enumerate(lines))


@dataclass
class _Conditional:
    """One `#if`...`#endif` group: its directives' `(first, last)` line indexes (a
    directive continued with a backslash spans several), the brace depth at its
    opening, and whether the lines being read are in a branch after the first."""

    directives: list[tuple[int, int]]
    depth: int
    skipping: bool = False


def _conditional_groups(lines: list[str]) -> list[_Conditional]:
    """Every complete conditional group but `#if 0`, with its brace depth.

    Braces are counted in code only (comments, strings and directives blanked)
    and in the first branch of each group, the one the rewrite keeps, so two
    branches that each open `if (...) {` do not leave every later depth one off.
    """
    code = _C_NOT_CODE.sub(lambda m: blank(m[0]), "".join(lines))
    code_lines = split_keeping_ends(code)
    groups: list[_Conditional] = []
    stack: list[_Conditional] = []
    depth, i = 0, 0
    while i < len(lines):
        if not _DIRECTIVE.match(code_lines[i]):
            if not any(g.skipping for g in stack):
                depth += code_lines[i].count("{") - code_lines[i].count("}")
            i += 1
            continue
        end = _directive_end(lines, i)
        if (m := _CONDITIONAL_LINE.match(code_lines[i])) is not None:
            _read_directive(m["kw"], _Conditional([(i, end)], depth), stack, groups, lines)
        i = end + 1
    return groups


def _read_directive(
    kw: str,
    opened: _Conditional,
    stack: list[_Conditional],
    groups: list[_Conditional],
    lines: list[str],
) -> None:
    """Push, extend or close the group on `stack` that the directive `kw` belongs to."""
    if kw.startswith("if"):
        opened.skipping = _IF_ZERO.match(lines[opened.directives[0][0]]) is not None
        stack.append(opened)
        return
    if not stack:
        return
    group = stack[-1]
    group.directives.append(opened.directives[0])
    group.skipping = True
    if kw == "endif":
        stack.pop()
        if not _IF_ZERO.match(lines[group.directives[0][0]]):
            groups.append(group)


def _directive_end(lines: list[str], start: int) -> int:
    """The last line of the directive on line `start`, after its continuations."""
    end = start
    while lines[end].rstrip("\r\n").endswith("\\") and end + 1 < len(lines):
        end += 1
    return end


def _indented_after(lines: list[str], end: int) -> bool:
    """Whether the first code line after line `end` (blank lines and directives,
    with their continuation lines, skipped) is indented, as a body's statements are."""
    i = end + 1
    while i < len(lines):
        line = lines[i]
        if _DIRECTIVE.match(line):
            i = _directive_end(lines, i) + 1
            continue
        if line.strip():
            return line[0] in " \t"
        i += 1
    return False


def _is_cpp_header(path: str, source: str) -> bool:
    """Whether a `.h` file is C++: by the source file beside it, else by its syntax."""
    file = Path(path)
    if file.suffix.lower() != ".h":
        return False
    if file.with_suffix(".c").is_file():
        return False
    if any(file.with_suffix(s).is_file() for s in _CPP_SOURCE_SUFFIXES):
        return True
    code = _C_ATTRIBUTE.sub("", _C_NOT_CODE.sub("", source))
    return _CPP_ONLY_SYNTAX.search(code) is not None


def _with_source_signatures(symbols: tuple[Symbol, ...]) -> tuple[Symbol, ...]:
    """`symbols` with each signature read from the real file, not the re-parsed rewrite."""
    return tuple(
        replace(
            s,
            signature=(cached_lines(s.file)[s.name_line - 1 : s.name_line] or ("",))[0].strip(),
            members=_with_source_signatures(s.members),
        )
        for s in symbols
    )


# The default `c-struct`, `c-union`, `c-enum` and `cpp-struct` rules match every
# named specifier, so `struct point` used as a parameter's, a variable's or a
# typedef's type is listed as a struct of its own. Only a specifier with a body,
# or one that is all of its declaration (`struct opaque;`), defines anything.
_SPECIFIERS: Final = frozenset(
    {"struct_specifier", "union_specifier", "enum_specifier", "class_specifier"}
)
_FORWARD_DECLARATION_END: Final = re.compile(rb"\s*;")


# Items of the `cg-c-typedef` rules, which say `struct` for want of a `type`.
_TYPEDEF_KINDS: Final = frozenset({"type_definition", "type_identifier", "alias_declaration"})
# Reserved words no declaration can be named: a symbol named one is a misparse
# around a macro (`STATIC union node *list(int);` was a variable `union`). C's are
# C99's: C23 made `bool`, `true` and `typeof` words, which older code declares.
# C++ adds its own, but not the contextual `override`, `final` or `import`.
_C_RESERVED: Final = frozenset(
    [
        "auto",
        "break",
        "case",
        "char",
        "const",
        "continue",
        "default",
        "do",
        "double",
        "else",
        "enum",
        "extern",
        "float",
        "for",
        "goto",
        "if",
        "inline",
        "int",
        "long",
        "register",
        "restrict",
        "return",
        "short",
        "signed",
        "sizeof",
        "static",
        "struct",
        "switch",
        "typedef",
        "union",
        "unsigned",
        "void",
        "volatile",
        "while",
    ]
)
_CPP_RESERVED: Final = _C_RESERVED | frozenset(
    [
        "alignas",
        "alignof",
        "bool",
        "catch",
        "char8_t",
        "char16_t",
        "char32_t",
        "class",
        "concept",
        "consteval",
        "constexpr",
        "constinit",
        "const_cast",
        "co_await",
        "co_return",
        "co_yield",
        "decltype",
        "delete",
        "dynamic_cast",
        "explicit",
        "false",
        "friend",
        "mutable",
        "namespace",
        "new",
        "noexcept",
        "nullptr",
        "operator",
        "private",
        "protected",
        "public",
        "reinterpret_cast",
        "requires",
        "static_assert",
        "static_cast",
        "template",
        "this",
        "thread_local",
        "throw",
        "true",
        "try",
        "typeid",
        "typename",
        "using",
        "virtual",
        "wchar_t",
    ]
)
_RESERVED: Final = {"C": _C_RESERVED, "Cpp": _CPP_RESERVED}


def _c_family_items(path: str, language: str, items: list[JsonValue]) -> list[JsonValue]:
    """`items` without type references, with typedefs as types, and with each item
    the C defaults misread corrected: a prototype called a variable, a struct
    hidden in the variable it declares."""
    if language not in _C_FAMILY:
        return items
    try:
        source = _parsed_bytes(path)
    except OSError:
        return items
    objs = [jsonio.obj(i) for i in items]
    hidden = _specifiers_in_variables(objs, source, _C_FAMILY[language])
    out: list[JsonValue] = []

    def members(i: JsonObject) -> JsonObject:
        return _cpp_members(i, source) if language == "Cpp" else i

    for n, item in enumerate(objs):
        if (fixed := _c_item(members(item), source)) is not None:
            # A struct found inside a variable's declaration needs the same member fix-ups.
            out.extend(_clean_names(members(i)) for i in (*hidden.get(n, ()), fixed))
    return out


def _without_reserved_names(items: list[JsonValue], reserved: frozenset[str]) -> list[JsonValue]:
    """`items` and their members without those named a reserved word (see `_C_RESERVED`)."""
    return [
        {**obj, "members": _without_reserved_names(jsonio.get_array(obj, "members"), reserved)}
        for obj in map(jsonio.obj, items)
        if jsonio.get_str(obj, "name") not in reserved
    ]


# `(*cb)`, `(C::* f)`, `(NS_STDCALL C::*f)`, `(*const cb)`, `(*PROTOBUF_NONNULL cb)`:
# a parenthesised pointer declarator.
_POINTER_DECLARATOR: Final = re.compile(
    r"\([^()]*\*\s*(?:(?:const|volatile|__restrict__|__restrict|[A-Z][A-Z0-9_]*[A-Z0-9])\s+)*"
    r"([A-Za-z_]\w*)\s*\)"
)


def _cpp_members(item: JsonObject, source: bytes) -> JsonObject:
    """`item` with its members' kinds read from their declarations.

    The default `cpp-member-field` claims `void *f();` as a field, since its
    declarator is a pointer, and `cpp-member-method` claims a function-pointer
    field `int (*cb)(int);` as a method named `(*cb)`. A member whose name is
    followed by `(` in its declaration is a method; one named in parentheses is
    a field. A "constructor" not named for the class is a templated method
    declaration.
    """
    members = jsonio.get_array(item, "members")
    if not members:
        return item
    cls = cdecl.without_template_args(jsonio.get_str(item, "name")).rsplit("::", 1)[-1]
    return {**item, "members": [_cpp_member(jsonio.obj(m), source, cls) for m in members]}


def _cpp_method_by_name(member: JsonObject, cls: str) -> JsonObject | None:
    """`member` as the method its name shows it is, or None when the name does not settle it."""
    kind, name = jsonio.get_str(member, "symbolType"), jsonio.get_str(member, "name")
    if kind in ("method", "constructor") and (plain := _PARENTHESISED_NAME.match(name)):
        return {**member, "symbolType": "method", "name": plain[1]}
    # The default rules take every in-class `declaration` for a constructor, and a
    # templated member declaration (`template <class T> void f(T);`) is one.
    if kind == "constructor" and name.lstrip("~") != cls:
        return {**member, "symbolType": "method"}
    return None


def _cpp_member(member: JsonObject, source: bytes, cls: str) -> JsonObject:
    kind, name = jsonio.get_str(member, "symbolType"), jsonio.get_str(member, "name")
    # A function pointer is a field named by its declarator's identifier: `(*cb)`,
    # `(_Scanner::* _M_eat)`, and `nsresult (NS_STDCALL C::*scroll)`, which the
    # default rules take for a constructor along with its return type.
    if kind in ("method", "constructor") and (pointer := _POINTER_DECLARATOR.search(name)):
        return {**member, "symbolType": "field", "name": pointer[1]}
    if (method := _cpp_method_by_name(member, cls)) is not None:
        return method
    if jsonio.get_str(member, "astKind") in _TYPEDEF_KINDS:
        return {**member, "symbolType": "type"}
    if kind == "field":
        lo, hi = _byte_range(member)
        called = re.compile(rb"(?<![\w$])" + re.escape(name.encode()) + rb"\s*\(")
        if called.search(source, lo, hi):
            return {**member, "symbolType": "method"}
    return member


def _c_item(item: JsonObject, source: bytes) -> JsonObject | None:
    """`item` corrected, or None for a struct, union or enum that is only a type reference."""
    kind, signature = jsonio.get_str(item, "astKind"), jsonio.get_str(item, "signature")
    # The signature of a class with a long head is its first line only, so whether
    # it has a body is read from its source range.
    lo, hi = _byte_range(item)
    if kind in _SPECIFIERS and b"{" not in source[lo:hi]:
        return item if _FORWARD_DECLARATION_END.match(source, hi) else None
    if kind in _TYPEDEF_KINDS:
        return {**item, "symbolType": "type"}
    if kind == "declaration" and jsonio.get_str(item, "symbolType") == "variable":
        name = re.escape(jsonio.get_str(item, "name"))
        if re.search(rf"(?<!\w){name}\s*\(", signature):
            return {**item, "symbolType": "function"}
    return item


# A struct, union or enum defined in a top-level declaration (`struct n {...} head;`).
_DECLARED_SPECIFIERS_RULE: Final = """id: declared-specifiers
language: {lang}
rule:
  any: [{{kind: struct_specifier}}, {{kind: union_specifier}}, {{kind: enum_specifier}}{cpp}]
  has: {{field: body, any: [{{kind: field_declaration_list}}, {{kind: enumerator_list}}]}}
  inside: {{kind: declaration, inside: {{any: [{{kind: translation_unit}}, {{kind: declaration_list}}]}}}}"""


def _declared_specifiers_rule(lang: str) -> str:
    # C has no `class_specifier` kind, and a rule naming one does not load.
    cpp = ", {kind: class_specifier}" if lang == "cpp" else ""
    return _DECLARED_SPECIFIERS_RULE.format(lang=lang, cpp=cpp)


def _specifiers_in_variables(
    objs: list[JsonObject], source: bytes, lang: str
) -> dict[int, list[JsonObject]]:
    """Index in `objs` -> the struct items defined in that variable's declaration.

    The C default `c-global-variable` item, and `cg-cpp-global-variable`'s, for
    `struct node {...} head;` hides the `struct node` inside it, so each such
    specifier is outlined again on its own, with a `;` written after it and the
    rest of the file blanked.
    """
    variables = {
        n: (lo, hi)
        for n, i in enumerate(objs)
        if jsonio.get_str(i, "astKind") == "declaration"
        and b"{" in source[(lo := _byte_range(i)[0]) : (hi := _byte_range(i)[1])]
    }
    if not variables:
        return {}
    found = _outline_specifiers(source, _specifier_spans(source, variables.values(), lang), lang)
    return {n: [f for f in found if a <= _byte_range(f)[0] < b] for n, (a, b) in variables.items()}


def _specifier_spans(
    source: bytes, within: Iterable[tuple[int, int]], lang: str
) -> list[tuple[int, int]]:
    """Byte ranges of the specifiers with a body declared at the top of `source`, in `within`."""
    ranges = list(within)
    spans = (_byte_range(m) for m in scan(_declared_specifiers_rule(lang), source.decode()))
    return [(lo, hi) for lo, hi in spans if any(a <= lo < b for a, b in ranges)]


def _outline_specifiers(source: bytes, spans: list[tuple[int, int]], lang: str) -> list[JsonObject]:
    edited = bytearray(source)
    for _, hi in spans:
        if hi < len(edited) and edited[hi] != 0x0A:
            edited[hi] = ord(";")
    if not spans or (kept := _only(bytes(edited), [(lo, hi + 1) for lo, hi in spans])) is None:
        return []
    return [jsonio.obj(i) for i in _stdin_items(kept, lang)]


def _clean_names(item: JsonObject) -> JsonObject:
    """`item` and its members with each declarator name cleaned by `cdecl`."""
    name = jsonio.get_str(item, "name")
    members = jsonio.get_array(item, "members")
    if not cdecl.needs_cleaning(name) and not members:
        return item
    return {
        **item,
        "name": cdecl.declarator_name(name) if cdecl.needs_cleaning(name) else name,
        "members": [_clean_names(jsonio.obj(m)) for m in members],
    }


def _named(items: list[JsonValue]) -> Iterator[JsonObject]:
    """The items that have a name: a rule's `$NAME` can bind a node tree-sitter
    inserted as missing while recovering from a parse error, which has no text (a
    `#ifdef` inside a C++ `decltype(...)` gave a member method named "")."""
    return (i for i in map(jsonio.obj, items) if jsonio.get_str(i, "name").strip())


def _symbols_of(path: str, language: str, items: list[JsonValue]) -> tuple[Symbol, ...]:
    """The symbols of ast-grep's `items` for `path`, after the fix-ups every outline gets."""
    items = _c_family_items(path, language, items)
    if language in declarators.LANGUAGES:
        with contextlib.suppress(OSError):
            items = declarators.with_later_declarators(items, _parsed_bytes(path))
    # After the later declarators, which a misparsed first one still lists.
    if reserved := _RESERVED.get(language):
        items = _without_reserved_names(items, reserved)
    symbols = tuple(_parse_symbol(i, path) for i in _named(items))
    match language:
        case "C" | "Cpp":
            return _without_misread_names(symbols, cached_lines(path))
        case "Rust":
            return _without_impl_restrictions(symbols)
        case _:  # pyright strict wants the match exhaustive
            return symbols


# `pub impl(in crate) trait T {}` (an impl restriction, RFC 3323) parses in
# tree-sitter-rust as an impl of the type `(in crate)` before the trait.
_IMPL_RESTRICTION: Final = re.compile(r"\((?:crate|self|super|in\s+[\w:]+)\)")


def _without_impl_restrictions(symbols: tuple[Symbol, ...]) -> tuple[Symbol, ...]:
    """`symbols` and their members without an impl named by an impl restriction."""
    return tuple(
        replace(s, members=_without_impl_restrictions(s.members))
        for s in symbols
        if not _IMPL_RESTRICTION.fullmatch(s.name)
    )


# A name that is the only argument of an all-caps macro call with no `;` after it:
# `NS_IMETHOD_(T) f()` or a bare `SGL_OBJECT(Button)` line in a class, where
# tree-sitter-cpp reads `T` and `Button` as fields. `static DEFINE_MUTEX(lock);`
# does declare `lock`, and keeps it.
_IN_MACRO_CALL_BEFORE: Final = re.compile(r"\b[A-Z][A-Z0-9_]*\([ \t]*\Z")
_IN_MACRO_CALL_AFTER: Final = re.compile(r"[ \t]*\)[ \t]*(?:$|[A-Za-z_])")
_DATA_KINDS: Final = frozenset({SymbolKind.FIELD, SymbolKind.VARIABLE})


def _misread_name(s: Symbol, lines: tuple[str, ...]) -> bool:
    """Whether `s` is a C or C++ name no declaration gives: a macro's argument or
    a word in a literal or a comment."""
    text = lines[s.name_line - 1] if 0 < s.name_line <= len(lines) else ""
    at = s.name_column - 1
    if text[at : at + len(s.name)] != s.name:
        return False
    # tree-sitter's error recovery names an enumerator from a word in a string:
    # `X(A, 7.18.0, "Use B"),` listed `B`. No declaration is in a comment either.
    if any(m.start() < at < m.end() for m in _C_NOT_CODE.finditer(text)):
        return True
    return (
        s.kind in _DATA_KINDS
        and _IN_MACRO_CALL_BEFORE.search(text[:at]) is not None
        and _IN_MACRO_CALL_AFTER.match(text, at + len(s.name)) is not None
    )


def _without_misread_names(
    symbols: tuple[Symbol, ...], lines: tuple[str, ...]
) -> tuple[Symbol, ...]:
    """`symbols` and their members without the names `_misread_name` rejects."""
    return tuple(
        replace(s, members=_without_misread_names(s.members, lines))
        for s in symbols
        if not _misread_name(s, lines)
    )


def _outline_from_items(path: str, language: str, items: list[JsonValue]) -> Outline:
    symbols = _symbols_of(path, language, items)
    return Outline(
        file=path, language=language, symbols=symbols or _fallback_symbols(path, language)
    )


def _outline_by_content(path: str, lang: str | None) -> Outline:
    """Outline a file ast-grep skipped, in the language its `#!` line or its name says.

    ast-grep skips a file whose extension does not tell it the language, and also
    an empty file whose extension does; read from stdin, either is outlined.
    """
    guessed = lang or _shebang_language(path) or language_for(Path(path))
    # ast-grep also skips a file that is not UTF-8 (a Latin-1 test module); read
    # with replacement characters, as `_lines` reads it, its lines still match.
    _check_language(guessed)
    if guessed is None and Path(path).suffix.lower() in ocaml.GENERATOR_EXTENSIONS:
        raise UnparseableFileError(
            f"cannot outline {path}: ocamllex and Menhir sources mix their own grammar "
            f"with OCaml, and no grammar reads them. Use `cg find PATTERN {path}` instead."
        )
    if guessed is None or (source := _source(path) or _source_replacing(path)) is None:
        raise UnparseableFileError(
            f"cannot outline {path}: ast-grep does not recognise its language. "
            "Pass --lang to name it."
        )
    source = source.replace("\r\n", "\n")  # as `lf_source` reads it
    records = _outline_records(_run([*_outline_args(), "--stdin", "--lang", guessed], stdin=source))
    entry = jsonio.obj(records[0]) if records else {}
    language = jsonio.get_str(entry, "language", guessed)
    items = jsonio.get_array(entry, "items")
    items = _fixed_stdin_items(path, language, items, source)
    outline = _outline_from_items(path, language, items)
    return replace(outline, symbols=_nested(path, language, outline.symbols, source))


def _nested(
    path: str, language: str, symbols: tuple[Symbol, ...], text: str | None
) -> tuple[Symbol, ...]:
    """`symbols` with the members of nested types filled in (see `nesting`).

    `text` is what the symbols were read from, when that is not the file itself;
    a rewrite keeps every line and column, so the file's own lines still hold.
    """
    if not nesting.supported(language) or (source := text or lf_source(path)) is None:
        return symbols

    def outline_text(blanked: str) -> tuple[Symbol, ...]:
        items = _stdin_items(blanked, language.lower())
        if js_lang := _JS_FAMILY.get(language):
            items = _js_family_items(items, blanked.encode(), js_lang)
        return _symbols_of(path, language, items)

    return nesting.nest(symbols, source, language, outline_text)


# Every byte but a newline, as a space: blanks text while keeping the byte offsets
# and line numbers ast-grep reports.
_BLANK: Final = bytes(0x0A if b == 0x0A else 0x20 for b in range(256))


def _byte_range(item: JsonObject) -> tuple[int, int]:
    offsets = jsonio.get_obj(jsonio.get_obj(item, "range"), "byteOffset")
    return jsonio.get_int(offsets, "start"), jsonio.get_int(offsets, "end")


def _module_bodies(objs: list[JsonObject], source: bytes) -> dict[int, tuple[int, int]]:
    """Index in `objs` -> byte range inside the braces, for each `mod` with a body."""
    bodies: dict[int, tuple[int, int]] = {}
    for n, item in enumerate(objs):
        if jsonio.get_str(item, "astKind") != "mod_item":
            continue
        start, end = _byte_range(item)
        brace = source.find(b"{", start, end)
        if brace != -1 and source[end - 1 : end] == b"}":  # not `mod name;`
            bodies[n] = (brace + 1, end - 1)
    return bodies


def _with_module_bodies(path: str, items: list[JsonValue]) -> list[JsonValue]:
    """`items` with each inline Rust `mod`'s members re-outlined from its body.

    ast-grep's outline (0.45.3) is two levels deep, and its `rust-mod` member rules
    list only a module's functions, structs and enums: an `impl`, `trait` or nested
    `mod` inside one is missing, and `cg show` on a line in it falls back to the
    whole module. So every module body is outlined again as if it were a file, with
    everything outside the bodies blanked so offsets and lines still point into the
    real file; modules nested in those are expanded the same way, one run per level.
    """
    try:
        source = _parsed_bytes(path)
    except OSError:
        return items
    return _expand_modules(items, source)


def _only(source: bytes, ranges: Iterable[tuple[int, int]]) -> str | None:
    """`source` with every byte outside `ranges` blanked, or None if not UTF-8."""
    blanked = bytearray(source.translate(_BLANK))
    for lo, hi in ranges:
        blanked[lo:hi] = source[lo:hi]
    try:
        return blanked.decode()
    except UnicodeDecodeError:
        return None


def only_ranges(path: str, ranges: Iterable[tuple[int, int]]) -> str | None:
    """`path`'s text with every byte outside `ranges` blanked, or None if not UTF-8."""
    return _only(Path(path).read_bytes(), ranges)


def _expand_modules(items: list[JsonValue], source: bytes) -> list[JsonValue]:
    objs = [jsonio.obj(i) for i in items]
    bodies = _module_bodies(objs, source)
    if not bodies or (text := _only(source, bodies.values())) is None:
        return items
    inner = _expand_modules(_stdin_items(text, "rust"), source)
    starts = [_byte_range(jsonio.obj(i))[0] for i in inner]

    def inside(body: tuple[int, int]) -> list[JsonValue]:
        return [i for i, at in zip(inner, starts, strict=True) if body[0] <= at < body[1]]

    return [
        {**item, "members": inside(body)} if (body := bodies.get(n)) else item
        for n, item in enumerate(objs)
    ]


def _shebang_language(file: str) -> str | None:
    """`--lang` for the interpreter a `#!` line names, e.g. `#!/usr/bin/env -S python3 -u`."""
    try:
        with Path(file).open("rb") as fh:
            first = fh.readline(256)
    except OSError:
        return None
    if not first.startswith(b"#!"):
        return None
    words = first[2:].decode(errors="replace").split()
    if words and Path(words[0]).name == "env":
        words = [w for w in words[1:] if not w.startswith("-") and "=" not in w]
    if not words:
        return None
    return _SHEBANG_LANG.get(re.sub(r"[\d.]+$", "", Path(words[0]).name))


def _source_replacing(file: str) -> str | None:
    try:
        return Path(file).read_bytes().decode(errors="replace")
    except OSError:
        return None


def _source(file: str) -> str | None:
    try:
        return Path(file).read_text(encoding="utf-8", newline="")
    except (OSError, UnicodeDecodeError):
        return None


def lf_source(file: str) -> str | None:
    """`file`'s text with CRLF line ends as LF, the text every ast-grep outline is read from.

    Dropping a `\r` before a newline keeps every line number and column, and
    grammars misread it: tree-sitter-haskell ends a string at a CRLF string gap,
    and the C rewrites match up to a `\n`.
    """
    source = _source(file)
    return None if source is None else source.replace("\r\n", "\n")


def _parsed_bytes(file: str) -> bytes:
    """The bytes ast-grep's offsets count in: the file's, with CRLF line ends as LF."""
    return Path(file).read_bytes().replace(b"\r\n", b"\n")


def _fallback_symbols(file: str, language: str) -> tuple[Symbol, ...]:
    """Flat symbols from a node-kind rule, for languages `outline` returns nothing for."""
    lang = language.lower()
    if (kind := _OUTLINE_FALLBACK_KIND.get(lang)) is None:
        return ()
    if (source := lf_source(file)) is None:
        return ()
    if lang == "bash":
        source = _without_zsh_expansions(source)
    rule = f"id: symbols\nlanguage: {lang}\nrule:\n  kind: {kind}"
    # By content, not path: given a path, ast-grep skips a file whose extension
    # is not its language's, such as an extensionless script outlined with --lang.
    symbols: list[Symbol] = []
    for m in scan(rule, source):
        if (name := _SHELL_FN_NAME.match(jsonio.get_str(m, "text"))) is None:
            continue
        rng = jsonio.get_obj(m, "range")
        start = jsonio.get_obj(rng, "start")
        span = node_span(rng)
        start_line = span.start
        name_line, name_column = _name_position(
            file, span, name[1], jsonio.get_int(start, "column")
        )
        symbols.append(
            Symbol(
                name=name[1],
                kind=SymbolKind.FUNCTION,
                raw_kind="function",
                span=span,
                signature=(cached_lines(file)[start_line - 1 : start_line] or ("",))[0].strip(),
                file=file,
                name_line=name_line,
                name_column=name_column,
                exported=False,
                is_import=False,
                members=(),
            )
        )
    return tuple(symbols)


def scan(rule: str, stdin: str) -> list[JsonObject]:
    """The matches of an inline `ast-grep scan` rule over `stdin`."""
    out = _run(
        ["scan", "--inline-rules", rule, "--json=stream", "--color", "never", "--stdin"],
        stdin=stdin,
    )
    return [jsonio.obj(jsonio.loads(line)) for line in out.splitlines() if line.strip()]


def _stdin_items(text: str, lang: str) -> list[JsonValue]:
    """The outline items of `text` read from stdin as `lang`."""
    records = _outline_records(_run([*_outline_args(), "--stdin", "--lang", lang], stdin=text))
    return jsonio.get_array(jsonio.obj(records[0]), "items") if records else []


def _outline_records(out: str) -> list[JsonValue]:
    """The per-file records of `ast-grep outline --json=compact` output."""
    if not out.strip():
        return []
    try:
        return jsonio.array(jsonio.loads(out))
    except ValueError as exc:
        raise RuntimeError(f"could not parse ast-grep outline JSON: {exc}") from exc


def _as_semicolon(text: str, m: re.Match[str]) -> str:
    """A macro line as `;` padded to its width, unless it continues a list (`X,\n`)."""
    if _AFTER_COMMA.search(text, max(0, m.start() - 200), m.start()):
        return m[0]
    return ";".ljust(len(m[0]))


def _blanked_attribute_line(m: re.Match[str]) -> str:
    """An `_ATTRIBUTE_MACRO_LINE` match with its macro call blanked."""
    group = next(g for g in (1, 2, 3) if m[g] is not None)
    return (
        m[0][: m.start(group) - m.start()] + _blanked(m[group]) + m[0][m.end(group) - m.start() :]
    )


def _return_type_only(m: re.Match[str]) -> str:
    start = m.start()
    text = m[0]
    lo, hi = m.start(1) - start, m.end(1) - start
    close = m.start(2) - start
    return text[:lo] + _blanked(text[lo:hi]) + text[hi:close] + " "


def _type_and_declarator(m: re.Match[str]) -> str:
    """A `_TYPE_DECLARATOR_MACRO` match with its macro name, comma and closing
    parenthesis blanked."""
    text = list(m[0])
    for group in (1, 2, 3):
        text[m.start(group) - m.start() : m.end(group) - m.start()] = " " * len(m[group])
    return "".join(text)


def _blanked(text: str) -> str:
    """`text` as spaces, its newlines kept: `\\s` in a pattern can cross a line, and
    a rewrite must keep every line where it was (`extern "C"` before a blank line
    and a typedef moved the rest of a file two lines up)."""
    return blank(text)


def _without_statement_macros(source: str, *, regions: bool = True, cpp: bool = False) -> str:
    """`source` with `_STATEMENT_MACROS` expanded, a namespace's visibility macro
    and a local macro declaration's `static` blanked, a macro around a local's
    type and declarator blanked to leave both, a built-in type passed to a macro
    call statement as one identifier, region macro lines and file-scope macro
    call statements as `;`, `extern "C"` blanked before a typedef and a directive's trailing
    whitespace moved before it, each padded to its own width; for
    C++ also a return type's export macro (`_MACRO_RETURN_TYPE`) and a macro-named
    function's template arguments, and for both a
    calling-convention macro before a function's name, an export macro before a
    typedef name and `*`, and an attribute macro alone on its line."""
    expanded = _STATEMENT_MACRO_RE.sub(lambda m: _STATEMENT_MACROS[m[0]].ljust(len(m[0])), source)
    expanded = _without_directive_trailing_space(expanded)
    expanded = _CALLING_CONVENTION_MACRO.sub(_without_calling_convention, expanded)
    expanded = _ATTRIBUTE_MACRO_LINE.sub(_blanked_attribute_line, expanded)
    if cpp:
        expanded = _MACRO_RETURN_TYPE.sub(_return_type_only, expanded)
        expanded = _MACRO_NAME_TEMPLATE_ARGS.sub(
            lambda m: m[0][: m.start(1) - m.start()] + _blanked(m[1]), expanded
        )
    expanded = _LEADING_EXPORT_MACRO.sub(
        lambda m: m[0][: m.start(1) - m.start()] + _blanked(m[1]), expanded
    )
    expanded = _NAMESPACE_MACRO.sub(
        lambda m: m[0][: m.start(1) - m.start()] + _blanked(m[1]), expanded
    )
    expanded = _TYPE_DECLARATOR_MACRO.sub(_type_and_declarator, expanded)
    expanded = _TYPE_ARGUMENT_STATEMENT.sub(
        lambda m: m[0][: m.start(1) - m.start()] + "_" * len(m[1]), expanded
    )
    expanded = _STATIC_MACRO_DECLARATION.sub(
        lambda m: m[0][: m.start(1) - m.start()] + _blanked(m[1]), expanded
    )
    if not regions:
        return _LINKAGE_BEFORE_TYPEDEF.sub(lambda m: _blanked(m[0]), expanded)
    expanded = _FILE_SCOPE_MACRO_CALL.sub(lambda m: ";" + _blanked(m[0][1:]), expanded)
    for line_macro in (_REGION_MACRO_LINE, _BARE_MACRO_STATEMENT):
        expanded = line_macro.sub(functools.partial(_as_semicolon, expanded), expanded)
    return _LINKAGE_BEFORE_TYPEDEF.sub(lambda m: _blanked(m[0]), expanded)


def outline_of(file: str) -> Outline | None:
    """Outline for exactly one file, or None when it cannot be parsed."""
    try:
        got = outline((file,))
    except (PathNotFoundError, UnsupportedLanguageError):
        return None
    return got[0] if got else None


# ast-grep 0.51's warning for a pattern that does not parse in the language; it
# exits 0 with no matches, so without this the result reads as a real absence.
_PATTERN_ERROR_NODE: Final = "Pattern contains an ERROR node"


def _warn_unreadable(paths: tuple[str, ...], lang: str) -> None:
    """Warn about files of `lang` under the directories in `paths` that cannot be read.

    `ast-grep run` skips them without a word and exits as for "no match"; the
    paths named directly were already checked by `check_paths`.
    """
    dirs = tuple(p for p in paths if Path(p).is_dir())
    if dirs and (globs := extension_globs().get(lang, ())):
        _readable_files(dirs, globs)


def _readable_files(dirs: tuple[str, ...], globs: tuple[str, ...]) -> tuple[str, ...]:
    """The files under `dirs` matching `globs` that can be read; a warning names the rest."""
    files = ripgrep.files(dirs, globs)
    if skipped := [f for f in files if not os.access(f, os.R_OK)]:
        log.warning(
            "skipped %d unreadable file(s), so the result is missing them: %s",
            len(skipped),
            ", ".join(skipped[:5]) + (" ..." if len(skipped) > 5 else ""),
        )
        return tuple(f for f in files if f not in set(skipped))
    return files


class _Match(NamedTuple):
    """One ast-grep match: its file, 0-based start row and column, and its text."""

    file: str
    row: int
    column: int
    text: str


def _matches(stdout: str) -> Iterator[_Match]:
    for raw_line in stdout.splitlines():
        stripped = raw_line.strip()
        if not stripped:
            continue
        try:
            m = jsonio.obj(jsonio.loads(stripped))
        except ValueError:
            continue
        start = jsonio.get_obj(jsonio.get_obj(m, "range"), "start")
        yield _Match(
            jsonio.get_str(m, "file"),
            jsonio.get_int(start, "line"),
            jsonio.get_int(start, "column"),
            # The first line keeps a byte order mark, which `lines.split_lines` drops.
            (jsonio.get_str(m, "lines") or jsonio.get_str(m, "text")).removeprefix("\ufeff"),
        )


def _first_line(text: str) -> str:
    # A structural match can span many lines. Only its first line is shown:
    # the location plus the enclosing symbol already identify it, and
    # `cg show file:line` prints the full node when the body is wanted.
    first, _, rest = text.partition("\n")
    return _shown(first, more=bool(rest.strip()))


def _shown(first: str, *, more: bool) -> str:
    return first.rstrip() + (" ..." if more else "")


def _search_args(pattern: str, lang: str, paths: Iterable[str]) -> list[str]:
    return [
        "run", "--pattern", pattern, "--lang", lang, "--json=stream", "--color", "never",
        "--", *paths,
    ]  # fmt: skip


def search(pattern: str, paths: tuple[str, ...], *, lang: str) -> tuple[Hit, ...]:
    """Run a structural `ast-grep` pattern and return its matches."""
    check_paths(paths)
    _check_language(lang)
    if splitter := plugins.search_splitter(lang):
        stderr, hits = _search_staged(pattern, paths, lang, splitter)
    else:
        proc = _run_proc(_search_args(pattern, lang, paths))
        stderr = proc.stderr
        hits = [
            Hit(m.file, m.row + 1, lsp_column(m.file, m.row, m.column), _first_line(m.text))
            for m in _matches(proc.stdout)
        ]
    if _PATTERN_ERROR_NODE in stderr:
        log.warning(
            "the pattern does not parse as %s (ast-grep found an ERROR node in it), so it may "
            "match nothing or the wrong code: write it as a complete %s expression or statement, "
            "with $NAME for a node and $$$ for a list",
            lang,
            lang,
        )
    _warn_unreadable(paths, lang)
    return order.hits(hits, paths)


def _search_staged(
    pattern: str, paths: tuple[str, ...], lang: str, splitter: plugins.PartSplitter
) -> tuple[str, list[Hit]]:
    """Search what `splitter` stages in place of each `lang` file, with hits mapped back.

    The parts go to a temporary directory in cg's cache, one file each, and
    ast-grep searches them in one run. A hit's row is moved by its part's first
    row, its column is kept, and its text is read from the original file.
    """
    files = (
        *(p for p in paths if Path(p).is_file()),
        *_readable_files(tuple(p for p in paths if Path(p).is_dir()), extension_globs()[lang]),
    )
    cache_dir().mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=cache_dir(), prefix="ast-") as tmp:
        origin = _stage(files, Path(tmp), splitter)
        if not origin:
            return "", []
        proc = _run_proc(_search_args(pattern, lang, (tmp,)))
        return proc.stderr, [_unstaged(m, *origin[m.file]) for m in _matches(proc.stdout)]


def _stage(
    files: Iterable[str], tmp: Path, splitter: plugins.PartSplitter
) -> dict[str, tuple[str, int]]:
    """Write each file's parts into `tmp`; map each staged path to (file, first row)."""
    origin: dict[str, tuple[str, int]] = {}
    for file in files:
        source = Path(file).read_bytes()
        for part in splitter(source) or (plugins.SearchPart(source, 0),):
            staged = tmp / f"{len(origin)}{Path(file).suffix}"
            staged.write_bytes(part.text)
            origin[str(staged)] = (file, part.first_row)
    return origin


def _unstaged(m: _Match, file: str, first_row: int) -> Hit:
    line = first_row + m.row + 1
    # A staged part can differ from the file (a plugin may blank words its
    # grammar does not know), so the line is shown as the file has it.
    original = cached_lines(file)
    first = original[line - 1] if line <= len(original) else ""
    return Hit(
        file, line, m.column + 1, _shown(first, more=bool(m.text.partition("\n")[2].strip()))
    )
