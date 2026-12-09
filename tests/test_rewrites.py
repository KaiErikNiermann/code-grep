"""The C-family rewrites keep every line where it was."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from codegrep import astgrep

pytestmark = pytest.mark.usefixtures("has_ast_grep")


def _members(tmp_path: Path, name: str, text: str) -> list[tuple[int, int, str]]:
    path = tmp_path / name
    path.write_text(text)
    (o,) = astgrep.outline((str(path),))
    return [(m.name_line, m.name_column, m.name) for s in o.symbols for m in s.members]


def test_blanking_extern_c_keeps_every_line(tmp_path: Path, has_ast_grep: bool) -> None:
    if not has_ast_grep:
        pytest.skip("ast-grep not installed")
    # From codon's runtime/lib.h: the blank spanned two newlines, and every
    # member below it was reported two lines early.
    text = '#define SEQ_FUNC extern "C"\n\ntypedef int seq_int_t;\n\nstruct S {\n  int *ptr;\n};\n'
    assert _members(tmp_path, "lib.h", text) == [(6, 8, "ptr")]


def _names(path: Path) -> list[tuple[int, str, str]]:
    (o,) = astgrep.outline((str(path),))
    return [(s.name_line, s.raw_kind, s.name) for s in o.flat()]


def test_cpp_export_macro_return_type(tmp_path: Path, has_ast_grep: bool) -> None:
    if not has_ast_grep:
        pytest.skip("ast-grep not installed")
    # tree-sitter-cpp has no macro type specifier: `API(int) h(int);` was a
    # variable named `int` and `API(int)` on its own line declared nothing.
    path = tmp_path / "p.hpp"
    path.write_text("int f(void *d);\n\nAPI(int)\ng(void *b);\n\nAPI(int) h(int);\n")
    assert _names(path) == [(1, "function", "f"), (4, "function", "g"), (6, "function", "h")]


def test_header_beside_cpp_keeps_macro_typed_prototypes(tmp_path: Path, has_ast_grep: bool) -> None:
    if not has_ast_grep:
        pytest.skip("ast-grep not installed")
    # From Blender's meshoptimizer bridge: a `.h` beside a `.cpp` is read as C++,
    # and its `API(int)` prototypes all went.
    (tmp_path / "decoder.cpp").write_text("int x;\n")
    path = tmp_path / "decoder.h"
    path.write_text(
        "API(int)\ndecodeVertexBuffer(void *destination,\n  size_t n);\n\nAPI(void)\ndecodeFilterOct(void *buffer);\n"
    )
    assert _names(path) == [
        (2, "function", "decodeVertexBuffer"),
        (6, "function", "decodeFilterOct"),
    ]


def test_macro_lines_without_semicolons_are_not_return_types(
    tmp_path: Path, has_ast_grep: bool
) -> None:
    if not has_ast_grep:
        pytest.skip("ast-grep not installed")
    # Firefox's `NS_IMPL_*` / `NS_QUERYFRAME_*` lines run on without semicolons.
    path = tmp_path / "p.cpp"
    path.write_text(
        "NS_IMPL_CYCLE_COLLECTING_ADDREF(nsPaper)\nNS_IMPL_CYCLE_COLLECTING_RELEASE(nsPaper)\n\nint nsPaper::Get() { return 0; }\n"
    )
    assert [n for _, _, n in _names(path)] == ["nsPaper::Get"]


@pytest.mark.parametrize(
    "directive",
    ["#endif  ", "#else\t", "#endif /* X */  ", "#define GUARD_H  ", "#define N -99\t/* c */  "],
)
def test_directive_with_trailing_space_keeps_the_next_line(
    tmp_path: Path, directive: str, has_ast_grep: bool
) -> None:
    if not has_ast_grep:
        pytest.skip("ast-grep not installed")
    # tree-sitter-c took the line after the directive for its argument, so the
    # declaration on it was lost (CPython's pycore_warnings.h, Blender's
    # MEM_RefCounted.h, NetBSD's sh/input.c with trailing whitespace added).
    path = tmp_path / "d.h"
    path.write_text(f"{directive}\nextern int f(int *i);\nint g(void);\n")
    assert _names(path) == [(2, "function", "f"), (3, "function", "g")]


def test_backslash_then_space_stays_a_continuation(tmp_path: Path, has_ast_grep: bool) -> None:
    if not has_ast_grep:
        pytest.skip("ast-grep not installed")
    path = tmp_path / "d.h"
    path.write_text("#define M(x) \\  \n  ((x) + 1)\nint g(void);\n")
    # Function-like macros are not listed; `g` stays a function on line 3.
    assert _names(path) == [(3, "function", "g")]


def test_no_symbol_is_named_a_reserved_word(tmp_path: Path, has_ast_grep: bool) -> None:
    if not has_ast_grep:
        pytest.skip("ast-grep not installed")
    # From NetBSD's sh/parser.c: each prototype also listed a variable `union`.
    path = tmp_path / "parser.c"
    path.write_text("STATIC union node *list(int);\nSTATIC union node *andor(void);\n")
    assert _names(path) == [(1, "function", "list"), (2, "function", "andor")]


def test_cpp_reserved_words_are_c_names(tmp_path: Path, has_ast_grep: bool) -> None:
    if not has_ast_grep:
        pytest.skip("ast-grep not installed")
    # `delete` is a C++ word but a C name (a GTK test's `delete` function).
    path = tmp_path / "t.c"
    path.write_text("static void\ndelete (int i)\n{\n}\n")
    assert _names(path) == [(2, "function", "delete")]


def test_later_declarators_of_a_misparsed_field_stay(tmp_path: Path, has_ast_grep: bool) -> None:
    if not has_ast_grep:
        pytest.skip("ast-grep not installed")
    # From Blender's itasc/Scene.hpp: the macro line made `private` a field, and
    # the fields declared after the first one are still real.
    path = tmp_path / "scene.hpp"
    path.write_text(
        "class Scene {\n  EIGEN_MAKE_ALIGNED_OPERATOR_NEW\n\nprivate:\n"
        "    e_matrix m_A,m_B,m_Atemp;\n};\n"
    )
    names = [n for _, _, n in _names(path)]
    assert "private" not in names
    assert {"m_B", "m_Atemp"} <= set(names)


def test_macro_statement_without_semicolon_before_a_typedef(
    tmp_path: Path, has_ast_grep: bool
) -> None:
    if not has_ast_grep:
        pytest.skip("ast-grep not installed")
    # From CPython's _tkinter.c: the typedef after `TCL_DECLARE_MUTEX(x)` was a
    # variable, and another became a function named `TCL_DECLARE_MUTEX`.
    path = tmp_path / "tk.c"
    path.write_text(
        "TCL_DECLARE_MUTEX(call_mutex)\n\ntypedef struct E {\n    int ev;\n} E;\n\nint f(void);\n"
    )
    assert _names(path) == [
        (3, "struct", "E"),
        (4, "field", "ev"),
        (5, "type", "E"),
        (7, "function", "f"),
    ]


def test_macro_argument_is_not_a_field(tmp_path: Path, has_ast_grep: bool) -> None:
    if not has_ast_grep:
        pytest.skip("ast-grep not installed")
    # From Firefox and slangpy headers: `NS_IMETHOD_(T)` and `SGL_OBJECT(Button)`
    # inside a class were fields named `T` and `Button`.
    path = tmp_path / "r.h"
    path.write_text(
        "class R {\n"
        "  NS_IMETHOD_(MozExternalRefCountType) AddRef(void) override {\n"
        "    return 1;\n"
        "  }\n"
        "  SGL_OBJECT(Button)\n"
        "  int count;\n"
        "};\n"
    )
    assert [(line, name) for line, _, name in _names(path)] == [
        (1, "R"),
        (2, "AddRef"),
        (6, "count"),
    ]


def test_rust_impl_restriction_is_not_an_impl(tmp_path: Path, has_ast_grep: bool) -> None:
    if not has_ast_grep:
        pytest.skip("ast-grep not installed")
    # `impl(in crate)` restricts who may implement the trait (RFC 3323); it was
    # listed as an impl of the type `(in crate)`.
    path = tmp_path / "r.rs"
    path.write_text(
        "pub impl(in crate) trait A {}\nmod m {\n    pub impl(crate) trait B {}\n}\nimpl (u8) {}\n"
    )
    assert [(line, name) for line, _, name in _names(path)] == [
        (1, "A"),
        (2, "m"),
        (3, "B"),
        (5, "u8"),
    ]


def test_word_in_a_string_is_not_an_enumerator(tmp_path: Path, has_ast_grep: bool) -> None:
    if not has_ast_grep:
        pytest.skip("ast-grep not installed")
    # From curl.h: tree-sitter-c's recovery from `7.18.0` named an enumerator from
    # the string after it, and only when the line had no trailing space.
    path = tmp_path / "curl.h"
    path.write_text(
        "typedef enum {\n"
        "  CURLOPTDEPRECATED(CURLOPT_IOCTLFUNCTION, CURLOPTTYPE_FUNCTIONPOINT, 130,\n"
        '                    7.18.0, "Use CURLOPT_SEEKFUNCTION"),\n'
        "  CURLOPT_LASTENTRY\n"
        "} CURLoption;\n"
    )
    names = [name for _, _, name in _names(path)]
    assert "CURLOPT_SEEKFUNCTION" not in names
    assert names[-1] == "CURLOPT_LASTENTRY"


def test_misparse_of_a_trailing_space_does_not_outweigh_its_fix(
    tmp_path: Path, has_ast_grep: bool
) -> None:
    if not has_ast_grep:
        pytest.skip("ast-grep not installed")
    # From ksh93's builtins.c: the file as written, which loses the line after
    # `#else  `, listed more than the rewrite that fixed it and was kept over it.
    path = tmp_path / "b.c"
    path.write_text(
        'const struct t a[] =\n{\n#if X\n\t"echo",\t1,\n#else  \n\t"echo",\t2,  \n'
        '#endif\n\t"", 0\n};\nint z;\n'
    )
    assert [(line, name) for line, _, name in _names(path)] == [(1, "a"), (10, "z")]


def test_final_directive_without_a_line_end(tmp_path: Path, has_ast_grep: bool) -> None:
    if not has_ast_grep:
        pytest.skip("ast-grep not installed")
    # From sk_hdr_png.hpp, whose last line is `#pragma pop_macro(...)`: with no
    # line end after it, an `#ifdef` left open in a body lost every function.
    path = tmp_path / "p.hpp"
    path.write_text('bool\nS::f (int x)\n{\n#ifdef X\n\treturn 1;\n}\n\n#pragma pop_macro("X")')
    assert [(line, name) for line, _, name in _names(path)] == [(2, "S::f")]


def test_space_after_endif_keeps_the_declaration_span(tmp_path: Path, has_ast_grep: bool) -> None:
    if not has_ast_grep:
        pytest.skip("ast-grep not installed")
    # From SDL_joystick.c: moving `#endif  `'s spaces after the `#` made it
    # `# endif`, which tree-sitter-c recovers from differently, and the `static`
    # line left the span of the declaration after it.
    text = (
        "\n#ifndef SDL_THREAD_SAFETY_ANALYSIS\nstatic\n#endif\n"
        "SDL_Mutex *SDL_joystick_lock = NULL; // recursive\n"
        "static SDL_AtomicInt SDL_joystick_lock_pending;\nstatic int SDL_joysticks_locked;\n"
        "static bool SDL_joysticks_initialized;\nstatic bool SDL_joysticks_quitting;\n"
        "static bool SDL_joystick_being_added;\n"
        "static SDL_Joystick *SDL_joysticks SDL_GUARDED_BY(SDL_joystick_lock) = NULL;\n"
        "static int SDL_joystick_player_count SDL_GUARDED_BY(SDL_joystick_lock) = 0;\n"
    )
    plain, spaced = tmp_path / "plain.c", tmp_path / "spaced.c"
    plain.write_text(text)
    spaced.write_text(text.replace("#endif\n", "#endif  \n"))
    spans = [
        [(s.name, s.span.start, s.span.end) for s in astgrep.outline((str(p),))[0].symbols]
        for p in (plain, spaced)
    ]
    assert spans[0] == spans[1]
    assert spans[0][0] == ("SDL_joystick_lock", 3, 5)


def test_header_with_a_reference_parameter_is_cpp(tmp_path: Path, has_ast_grep: bool) -> None:
    if not has_ast_grep:
        pytest.skip("ast-grep not installed")
    # Godot's image_saver_dds.h, with no .cpp beside it: read as C, the second
    # prototype was lost.
    path = tmp_path / "image_saver_dds.h"
    path.write_text(
        '#include "core/io/image.h"\n\n'
        "Error save_dds(const String &p_path, const Ref<Image> &p_img);\n"
        "Vector<uint8_t> save_dds_buffer(const Ref<Image> &p_img);\n"
    )
    (o,) = astgrep.outline((str(path),))
    assert o.language == "Cpp"
    assert [s.name for s in o.symbols] == ["save_dds", "save_dds_buffer"]


@pytest.mark.parametrize(
    ("text", "language", "names"),
    [
        # protobuf's rust/cpp_kernel/debug.h away from its .cc: read as C, the
        # function became a variable named after its parameter.
        (
            'extern "C" {\n\n'
            "google::protobuf::rust::RustStringRawParts proto2_rust_utf8_debug_string(\n"
            "    const google::protobuf::MessageLite* msg);\n\n"
            '}  // extern "C"\n',
            "Cpp",
            ["proto2_rust_utf8_debug_string"],
        ),
        # A C23 attribute's `::` is C.
        ("[[gnu::unused]] static int f(int a);\nstruct S { int x; };\n", "C", ["f", "S"]),
    ],
)
def test_header_with_a_qualified_name_is_cpp(
    tmp_path: Path, has_ast_grep: bool, text: str, language: str, names: list[str]
) -> None:
    if not has_ast_grep:
        pytest.skip("ast-grep not installed")
    path = tmp_path / "debug.h"
    path.write_text(text)
    (o,) = astgrep.outline((str(path),))
    assert o.language == language
    assert [s.name for s in o.symbols] == names


def test_haskell_escaped_char_ends_at_its_quote(tmp_path: Path, has_ast_grep: bool) -> None:
    if not has_ast_grep:
        pytest.skip("ast-grep not installed")
    # tree-sitter-haskell's `'\\[^ ]*'` ran `'\n'` on to the `'` of `b'`: pandoc's
    # `spnl` took in the 86 lines after it.
    path = tmp_path / "M.hs"
    path.write_text("a = f '\\n'\n\nb' :: Int\nb' = 2\n\nc = '\\''\n\nd' = 3\n")
    (o,) = astgrep.outline((str(path),))
    assert [(s.name, s.span.start, s.span.end) for s in o.symbols] == [
        ("a", 1, 1),
        ("b'", 3, 4),
        ("c", 6, 6),
        ("d'", 8, 8),
    ]


_CALLING_CONVENTIONS = (
    "U_CAPI  UDataMemory* U_EXPORT2 UDataMemory_createNewInstance(UErrorCode *pErr);\n"
    "U_CAPI int32_t U_EXPORT2\nudata_getLength(const UDataMemory *pData);\n\n"
    "U_CAPI const void* U_EXPORT2\nudata_getRawMemory(const UDataMemory* pData);\n\n"
    "static HANDLE select_ws_wait(HANDLE handle);\n"
    "CURL_EXTERN CURLSH *curl_share_init(void);\n\n"
    "struct opaque;\n"
)


@pytest.mark.parametrize("name", ["udatamem.h", "udatamem.hpp"])
def test_calling_convention_and_export_macros_leave_the_function(
    tmp_path: Path, has_ast_grep: bool, name: str
) -> None:
    if not has_ast_grep:
        pytest.skip("ast-grep not installed")
    # `U_EXPORT2` before the name, and `U_CAPI` before a typedef name and `*`,
    # made the return type a variable and lost the function. An all-caps word
    # with only `static` before it is the return type and stays. In C++ `U_CAPI`
    # was kept, and the first function was lost after `U_EXPORT2` went.
    path = tmp_path / name
    path.write_text(_CALLING_CONVENTIONS)
    assert _names(path) == [
        (1, "function", "UDataMemory_createNewInstance"),
        (3, "function", "udata_getLength"),
        (6, "function", "udata_getRawMemory"),
        (8, "function", "select_ws_wait"),
        (9, "function", "curl_share_init"),
        (11, "struct", "opaque"),
    ]


def test_c_rewrites_keep_every_byte() -> None:
    # Item byte offsets are read against the file: a rewrite one byte short per
    # blanked macro dropped curl's `struct curl_pushheaders;` after five of them.
    rewrite = astgrep._c_rewrite("x.h", _CALLING_CONVENTIONS, "c", explicit_lang=False)  # pyright: ignore[reportPrivateUsage]
    assert rewrite is not None
    assert rewrite.text != _CALLING_CONVENTIONS
    assert len(rewrite.text.encode()) == len(_CALLING_CONVENTIONS.encode())


def test_calling_convention_rule_is_linear_on_pointer_runs() -> None:
    # `a * a * ...` matched both prefix alternatives of the first version of the
    # rule, which backtracked exponentially: 500 of them never finished. Now it
    # takes milliseconds; the subprocess turns a regression into a failure, not a
    # hung suite.
    code = (
        "from codegrep import astgrep\n"
        "astgrep._without_statement_macros('a * ' * 500 + 'X\\n', cpp=True)\n"
        "astgrep._without_statement_macros('a * ' * 500 + 'X\\n')\n"
    )
    subprocess.run([sys.executable, "-c", code], check=True, timeout=30)  # noqa: S603  # constant argv


def test_header_with_a_template_declaration_is_cpp(tmp_path: Path, has_ast_grep: bool) -> None:
    if not has_ast_grep:
        pytest.skip("ast-grep not installed")
    # Godot's thorvg_svg_in_ot.h, alone: read as C, `GL_State` and `FT_Byte` were
    # listed as fields in place of `glyph_map` and `document_map`.
    path = tmp_path / "svg.h"
    path.write_text(
        "struct TVG_State {\n\tMutex mutex;\n\tHashMap<uint32_t, GL_State> glyph_map;\n"
        "\tHashMap<FT_Byte *, Vector<int>> document_map;\n};\n"
    )
    (o,) = astgrep.outline((str(path),))
    assert o.language == "Cpp"
    assert [s.name for s in o.flat()] == ["TVG_State", "mutex", "glyph_map", "document_map"]


def test_attribute_macro_line_is_not_a_function(tmp_path: Path, has_ast_grep: bool) -> None:
    if not has_ast_grep:
        pytest.skip("ast-grep not installed")
    # protobuf's message_lite.h: once the export macro before `T*` is blanked in
    # C++ too, `PROTOBUF_DEPRECATE_AND_INLINE()` read as the function's declarator,
    # and was listed in place of `DynamicCastToGenerated`.
    path = tmp_path / "m.hpp"
    path.write_text(
        "template <typename T>\nPROTOBUF_DEPRECATE_AND_INLINE()\n"
        "NODISCARD T* DynamicCastToGenerated(\n    MessageLite* from) {\n  return 0;\n}\n"
    )
    assert _names(path) == [(3, "function", "DynamicCastToGenerated")]


def test_all_caps_constructor_is_not_an_attribute_macro() -> None:
    # d3dx12's all-caps classes: the default constructor's head alone on its line
    # was blanked as an attribute macro, and the constructor was lost.
    kept = "    CD3DX12_BLEND()\n        : m_Desc(0)\n    {\n    }\n"
    blanked = "ABSL_DEPRECATE_AND_INLINE()\ninline int f();\n"
    rewritten = astgrep._without_statement_macros(kept + blanked, cpp=True)  # pyright: ignore[reportPrivateUsage]
    assert rewritten == kept + " " * 27 + "\ninline int f();\n"


@pytest.mark.parametrize(
    "expansion",
    [
        "X=(${${${(@k)T}:|M}:|O})",
        "X=${(@k)T}",
        "X=${a:|M}",
        "X=${^a}",
        "X=${#${a}}",
        'X=(${(0)"$(git log -z \\\n  --abbrev=12)"})',
    ],
)
def test_zsh_expansion_keeps_the_next_function(
    tmp_path: Path, has_ast_grep: bool, expansion: str
) -> None:
    if not has_ast_grep:
        pytest.skip("ast-grep not installed")
    # ohmyzsh's tools/changelog.sh: tree-sitter-bash recovers from an expansion
    # only zsh reads by dropping the next `function f {`.
    path = tmp_path / "changelog.sh"
    path.write_text(f"{expansion}\nfunction f {{\n  echo a\n}}\ng() {{\n  echo b\n}}\n")
    lines = expansion.count("\n")
    assert [
        (s.name, s.span.start, s.span.end) for s in astgrep.outline((str(path),))[0].flat()
    ] == [
        ("f", 2 + lines, 4 + lines),
        ("g", 5 + lines, 7 + lines),
    ]


def test_zsh_length_in_a_subscript_keeps_the_functions(tmp_path: Path, has_ast_grep: bool) -> None:
    if not has_ast_grep:
        pytest.skip("ast-grep not installed")
    # zsh-autosuggestions: bash cannot read `$#BUFFER` in an arithmetic subscript,
    # and the recovery lost the function and every one after it.
    path = tmp_path / "suggest.sh"
    path.write_text(
        "f() {\n"
        "\tif (( $#POSTDISPLAY )); then\n"
        '\t\tPOSTDISPLAY="${BUFFER[$(($cursor_loc + 1)),$#BUFFER]}"\n'
        '\t\tBUFFER="${BUFFER[1,$cursor_loc]}"\n'
        "\tfi\n"
        "}\n"
        "g() {\n  echo b\n}\n"
    )
    assert [s.name for s in astgrep.outline((str(path),))[0].flat()] == ["f", "g"]


@pytest.mark.parametrize(
    "text",
    [
        "X=${a:-${b}} ${#a} ${a/b/c} '${x' \"${\"\n",
        'X=(${(0)"$(git log \\\n  -z)"}) ${(k)a}${+b}\n',
        "${" + "{" * 5000 + "\n",
    ],
)
def test_zsh_expansion_blanking_keeps_every_line_and_width(text: str) -> None:
    out = astgrep._without_zsh_expansions(text)  # pyright: ignore[reportPrivateUsage]
    assert [len(line) for line in out.split("\n")] == [len(line) for line in text.split("\n")]


def test_bash_expansions_are_left_alone() -> None:
    text = 'X=${a:-${b}} ${#a} ${a/b/c} ${a[1]} "${a[@]}"\n'
    assert astgrep._without_zsh_expansions(text) == text  # pyright: ignore[reportPrivateUsage]


def test_zsh_expansion_scan_is_linear_on_unclosed_expansions() -> None:
    # Each `${` was followed up to 4,096 characters: 40 KB of unclosed ones took
    # 3.7 s. A scan now resumes where an unclosed one gave up.
    code = (
        "from codegrep import astgrep\n"
        "astgrep._without_zsh_expansions('${' * 500_000)\n"
        'astgrep._without_zsh_expansions("${\'" * 300_000)\n'
    )
    subprocess.run([sys.executable, "-c", code], check=True, timeout=10)  # noqa: S603  # constant argv


def test_dollar_hash_in_a_long_quoted_region_is_not_blanked() -> None:
    # A `${` in a single-quoted string closes lines later; `$#a` there is no
    # reason to blank those lines.
    text = "echo '${'\nx $#a}\nf() {\n}\n"
    assert astgrep._without_zsh_expansions(text) == text  # pyright: ignore[reportPrivateUsage]


@pytest.mark.parametrize("name", ["cppspmd_math.hpp", "cppspmd_math.c"])
def test_macro_around_a_local_type_keeps_the_function(
    tmp_path: Path, has_ast_grep: bool, name: str
) -> None:
    if not has_ast_grep:
        pytest.skip("ast-grep not installed")
    # basis_universal's tan_est: tree-sitter-cpp read the macro's `const uint8_t`
    # argument as an error and lost the function.
    path = tmp_path / name
    path.write_text(
        "int a(int x)\n{\n  return x;\n}\n"
        "int b(int x)\n{\n  CPPSPMD_DECL(const uint8_t, t[4]) =\t{ 1, 2 };\n  return x;\n}\n"
        "int c(int x)\n{\n  return x;\n}\n"
    )
    assert [s.name for s in astgrep.outline((str(path),))[0].flat()] == ["a", "b", "c"]


def test_flex_array_macro_lists_its_field_once(tmp_path: Path, has_ast_grep: bool) -> None:
    if not has_ast_grep:
        pytest.skip("ast-grep not installed")
    # Linux's `DECLARE_FLEX_ARRAY(struct bpf_insn, insnsi);`: read as
    # `struct bpf_insn insnsi`, but the file's own text has a comma, which was
    # taken for a second declarator of the same name.
    assert _members(
        tmp_path, "bpf.h", "struct s {\n\tint a;\n\tDECLARE_FLEX_ARRAY(struct x, b);\n};\n"
    ) == [
        (2, 6, "a"),
        (3, 31, "b"),
    ]


def test_macro_around_a_type_in_a_macro_body_is_left_alone() -> None:
    # abseil's str_format/arg.h: in a `#define`, the call declares nothing, and
    # read as a declaration it listed `__VA_ARGS__` as a variable.
    text = "#define D(...) \\\n  X_(int, __VA_ARGS__);  \\\n  X_(char, __VA_ARGS__)\n"
    assert astgrep._without_statement_macros(text) == text  # pyright: ignore[reportPrivateUsage]


def test_macro_named_specialization_keeps_its_name(tmp_path: Path, has_ast_grep: bool) -> None:
    if not has_ast_grep:
        pytest.skip("ast-grep not installed")
    # numpy's highway_qsort_16bit.dispatch.cpp: the specialization was named
    # by its parameter list, or lost.
    path = tmp_path / "qsort.cpp"
    path.write_text(
        "template <typename T>\nvoid NPY_CPU_DISPATCH_CURFX(QSort)(T *arr, int size)\n{\n}\n\n"
        "template <>\nvoid NPY_CPU_DISPATCH_CURFX(QSort)<Half>(Half *arr, int size)\n{\n}\n"
    )
    (o,) = astgrep.outline((str(path),))
    assert [(s.name, s.span.start, s.span.end, s.name_column) for s in o.symbols] == [
        ("NPY_CPU_DISPATCH_CURFX(QSort)", 2, 4, 6),
        ("NPY_CPU_DISPATCH_CURFX(QSort)", 7, 9, 6),
    ]


@pytest.mark.parametrize("suffix", [".hpp", ".h"])
def test_export_macro_with_the_name_on_the_next_line(
    tmp_path: Path, has_ast_grep: bool, suffix: str
) -> None:
    if not has_ast_grep:
        pytest.skip("ast-grep not installed")
    # numpy's dispatching.h read as C++: the function was lost, or listed as a
    # variable named after its return type.
    path = tmp_path / f"dispatching{suffix}"
    path.write_text(
        "NPY_NO_EXPORT PyArrayMethodObject *\n"
        "promote_and_get_ufuncimpl(PyUFuncObject *ufunc,\n"
        "        PyArrayObject *const ops[],\n"
        "        npy_bool force_legacy_promotion);\n\n"
        "NPY_NO_EXPORT int\nPyUFunc_AddLoop(PyUFuncObject *ufunc, int ignore);\n"
    )
    (o,) = astgrep.outline((str(path),))
    assert [(s.name, s.span.start, s.span.end) for s in o.symbols] == [
        ("promote_and_get_ufuncimpl", 1, 4),
        ("PyUFunc_AddLoop", 6, 7),
    ]


def test_attribute_macro_line_before_an_export_macro(tmp_path: Path, has_ast_grep: bool) -> None:
    if not has_ast_grep:
        pytest.skip("ast-grep not installed")
    # harfbuzz's hb-graphite2.h and hb-directwrite.h: each deprecated function
    # was lost, or listed as `HB_EXTERN`.
    path = tmp_path / "hb-graphite2.hh"
    path.write_text(
        "HB_EXTERN gr_face *\nhb_graphite2_face_get_gr_face (hb_face_t *face);\n\n"
        "HB_DEPRECATED_FOR (hb_graphite2_face_get_gr_face)\n"
        "HB_EXTERN gr_font *\nhb_graphite2_font_get_gr_font (hb_font_t *font);\n\n"
        "HB_DEPRECATED\nHB_EXTERN IDWriteFont *\n"
        "hb_directwrite_font_get_dw_font (hb_font_t *font);\n"
    )
    (o,) = astgrep.outline((str(path),))
    assert [(s.name, s.span.start, s.span.end) for s in o.symbols] == [
        ("hb_graphite2_face_get_gr_face", 1, 2),
        ("hb_graphite2_font_get_gr_font", 5, 6),
        ("hb_directwrite_font_get_dw_font", 9, 10),
    ]


def test_file_scope_macro_call_keeps_what_follows(tmp_path: Path, has_ast_grep: bool) -> None:
    if not has_ast_grep:
        pytest.skip("ast-grep not installed")
    # abseil's usage_test.cc listed nothing: tree-sitter-cpp's recovery from these
    # flag definitions took the whole file.
    path = tmp_path / "usage_test.cc"
    path.write_text(
        "ABSL_FLAG(int64_t, usage_reporting_test_flag_04, 1000000000000004L,\n"
        '          "usage_reporting_test_flag_04 help message");\n'
        'ABSL_FLAG(std::string, usage_reporting_test_flag_07, "\\r\\n\\f\\v\\a\\b\\t ",\n'
        '          "usage_reporting_test_flag_07 help \\r\\n\\f\\v\\a\\b\\t ");\n'
        'ABSL_FLAG(UDT, usage_reporting_test_flag_05, {}, "help");\n\n'
        "struct UDT {\n  int x;\n};\n"
        "TEST_F(UsageReportingTest, TestGetFlagsHelpMessage) {\n  run();\n}\n"
    )
    (o,) = astgrep.outline((str(path),))
    assert [(s.name, s.span.start, s.span.end) for s in o.symbols] == [
        ("UDT", 7, 9),
        ("TEST_F", 10, 12),
    ]


def test_type_argument_statements_keep_the_function(tmp_path: Path, has_ast_grep: bool) -> None:
    if not has_ast_grep:
        pytest.skip("ast-grep not installed")
    # protobuf's text_format_unittest.cc: after nine of these the test ran on to
    # line 3134 and 30 tests after it were lost.
    calls = "".join(f'  EXPECT_BOOL_FIELD(bool, false, "{i}");\n' for i in range(12))
    path = tmp_path / "text_format_unittest.cc"
    path.write_text(
        "TEST_F(TextFormatParserTest, ParseFieldValueFromString) {\n"
        + calls
        + '  EXPECT_FIELD(unsigned int, 1, "1");\n}\n\n'
        "TEST_F(TextFormatParserTest, InvalidToken) {\n  run();\n}\n"
    )
    (o,) = astgrep.outline((str(path),))
    assert [(s.name, s.span.start, s.span.end) for s in o.symbols] == [
        ("TEST_F", 1, 15),
        ("TEST_F", 17, 19),
    ]


def test_instance_head_over_several_lines_is_found_at_its_class(
    tmp_path: Path, has_ast_grep: bool
) -> None:
    if not has_ast_grep:
        pytest.skip("ast-grep not installed")
    # cabal's InstallPlan.hs: the name was placed at `instance`, line 1 column 1,
    # and a search for it from there failed.
    path = tmp_path / "InstallPlan.hs"
    path.write_text(
        "module M where\n\n"
        "instance\n"
        "  (HasUnitId ipkg, HasUnitId srcpkg)\n"
        "  => HasUnitId\n"
        "      (GenericPlanPackage ipkg srcpkg)\n"
        "  where\n"
        "  installedUnitId = undefined\n"
    )
    (o,) = astgrep.outline((str(path),))
    (instance,) = o.symbols
    assert (instance.name, instance.name_line, instance.name_column) == (
        "HasUnitId (GenericPlanPackage ipkg srcpkg)",
        5,
        6,
    )


def test_bare_attribute_macro_line_before_a_method(tmp_path: Path, has_ast_grep: bool) -> None:
    if not has_ast_grep:
        pytest.skip("ast-grep not installed")
    # nlohmann's json_sax.hpp: after `JSON_HEDLEY_NEVER_INLINE` the method's body
    # was read as fields and a function named `(std::min)`.
    path = tmp_path / "json_sax.hpp"
    path.write_text(
        "class S {\n  private:\n    JSON_HEDLEY_NEVER_INLINE\n"
        "    std::size_t reserve_count_slowly(std::size_t count) noexcept\n    {\n"
        "        const std::size_t position = *input_position;\n"
        "        count = (std::min)(count, reserve_credit);\n        return count;\n    }\n"
        "    std::size_t credit = 0;\n};\n"
    )
    (o,) = astgrep.outline((str(path),))
    assert [(m.name, m.span.start) for m in o.symbols[0].members] == [
        ("reserve_count_slowly", 4),
        ("credit", 10),
    ]
