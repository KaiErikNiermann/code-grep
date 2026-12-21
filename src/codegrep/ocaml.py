"""Outline OCaml (`.ml`, `.mli`) with tree-sitter-ocaml.

ast-grep has no OCaml grammar, and the wheel's compiled grammar does not export
the symbol ast-grep's `customLanguages` loads, so OCaml is parsed here with
py-tree-sitter, as GDScript is. Only outlines come from this module: `cg ast`
still needs ast-grep and refuses OCaml.

Listed: `let` bindings (a function when it takes parameters or is a `fun` or
`function`, else a variable; each name of a tuple pattern; `let () =` and
`let _ =` name nothing), `val` specifications, `external`s, types with their
constructors and record fields as members, exceptions, modules and functors
with the items of their `struct` or `sig`, module types, and classes with their
methods and instance variables. `open` and `include` define nothing.
"""

from __future__ import annotations

import functools
from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path
from typing import Final, NamedTuple

import tree_sitter_ocaml
from tree_sitter import Language, Node, Parser

from codegrep.models import Outline, Symbol, SymbolKind
from codegrep.tsnode import SourceLines, outline_of, text

LANG: Final = "ocaml"
LANGUAGE_NAME: Final = "OCaml"
EXTENSIONS: Final = frozenset({".ml", ".mli"})
# ocamllex and Menhir sources embed OCaml in a grammar of their own, which this
# grammar does not parse.
GENERATOR_EXTENSIONS: Final = frozenset({".mll", ".mly"})


class _Kind(NamedTuple):
    kind: SymbolKind
    raw: str


_FUNCTION: Final = _Kind(SymbolKind.FUNCTION, "function")
_VARIABLE: Final = _Kind(SymbolKind.VARIABLE, "variable")
_TYPE: Final = _Kind(SymbolKind.TYPE, "type")
_CONSTRUCTOR: Final = _Kind(SymbolKind.FIELD, "enumMember")
_FIELD: Final = _Kind(SymbolKind.FIELD, "field")
_EXCEPTION: Final = _Kind(SymbolKind.TYPE, "exception")
_MODULE: Final = _Kind(SymbolKind.MODULE, "module")
_MODULE_TYPE: Final = _Kind(SymbolKind.TYPE, "interface")
_CLASS: Final = _Kind(SymbolKind.CLASS, "class")
_METHOD: Final = _Kind(SymbolKind.METHOD, "method")

# A `let` whose body is one of these is a function even without parameters.
_FUNCTION_BODIES: Final = frozenset({"fun_expression", "function_expression"})
# Node types that hold the items of a module or module type, wherever they sit.
_ITEM_CONTAINERS: Final = frozenset({"structure", "signature"})


@functools.cache
def _parser(interface: bool) -> Parser:
    lang = (
        tree_sitter_ocaml.language_ocaml_interface()
        if interface
        else tree_sitter_ocaml.language_ocaml()
    )
    return Parser(Language(lang))


def outline(path: str, *, members: bool = True) -> Outline:
    """Outline of one OCaml file; `members=False` for a directory's top-level view."""
    source = Path(path).read_bytes()
    tree = _parser(Path(path).suffix.lower() == ".mli").parse(source)
    file = _File(SourceLines(path, source))
    symbols = tuple(file.items(tree.root_node))
    return outline_of(path, LANGUAGE_NAME, symbols, members=members)


def all_definitions(path: str) -> tuple[Symbol, ...]:
    """Every definition in the file, local `let`s included, each without its place."""
    source = Path(path).read_bytes()
    tree = _parser(Path(path).suffix.lower() == ".mli").parse(source)
    file = _File(SourceLines(path, source))
    pending = [tree.root_node]
    found: list[Symbol] = []
    while pending:
        node = pending.pop()
        pending.extend(node.named_children)
        if (item := _ITEMS.get(node.type)) is not None:
            parts = [c for c in node.named_children if c.type in item.parts] or [node]
            for i, part in enumerate(parts):
                read = item.read(file, part, node if i == 0 else part)
                found.extend(replace(s, members=()) for s in read)
    return tuple(found)


class _File:
    def __init__(self, src: SourceLines) -> None:
        self.src = src

    def items(self, container: Node) -> Iterator[Symbol]:
        """The definitions directly inside a file, `struct ... end` or `sig ... end`."""
        for node in container.named_children:
            if (item := _ITEMS.get(node.type)) is None:
                continue
            parts = [c for c in node.named_children if c.type in item.parts] or [node]
            # The first part owns the keyword (`let rec`, `type`, `module`); an
            # `and` part starts at its own `and`.
            for i, part in enumerate(parts):
                yield from item.read(self, part, node if i == 0 else part)

    def read_let(self, binding: Node, outer: Node) -> Iterator[Symbol]:
        if (pattern := binding.child_by_field_name("pattern")) is None:
            return
        kind = _FUNCTION if _is_function(binding) else _VARIABLE
        for name in _pattern_names(pattern):
            yield self._symbol(outer, name, kind, end=binding)

    def read_value(self, node: Node, outer: Node) -> Iterator[Symbol]:
        type_node = node.child_by_field_name("type")
        is_function = type_node is not None and type_node.type == "function_type"
        name = _child(node, "value_name") or _child(node, "parenthesized_operator")
        yield from self._named_symbol(outer, name, _FUNCTION if is_function else _VARIABLE)

    def read_type(self, binding: Node, outer: Node) -> Iterator[Symbol]:
        members: list[Symbol] = []
        if (body := binding.child_by_field_name("body")) is not None:
            for decl in _descendants(body, {"constructor_declaration", "field_declaration"}):
                is_ctor = decl.type == "constructor_declaration"
                name = _child(decl, "constructor_name" if is_ctor else "field_name")
                members.extend(self._named_symbol(decl, name, _CONSTRUCTOR if is_ctor else _FIELD))
        name = binding.child_by_field_name("name")
        yield from self._named_symbol(outer, name, _TYPE, tuple(members), end=binding)

    def read_exception(self, ctor: Node, outer: Node) -> Iterator[Symbol]:
        yield from self._named_symbol(outer, _child(ctor, "constructor_name"), _EXCEPTION)

    def read_module(self, binding: Node, outer: Node) -> Iterator[Symbol]:
        name = _child(binding, "module_name")
        yield from self._named_symbol(outer, name, _MODULE, self._body_items(binding), end=binding)

    def read_module_type(self, node: Node, outer: Node) -> Iterator[Symbol]:
        name = _child(node, "module_type_name")
        yield from self._named_symbol(outer, name, _MODULE_TYPE, self._body_items(node))

    def read_class(self, binding: Node, outer: Node) -> Iterator[Symbol]:
        name = _child(binding, "class_name") or _child(binding, "class_type_name")
        members: list[Symbol] = []
        for item in _descendants(binding, _CLASS_MEMBERS):
            is_method = item.type != "instance_variable_definition"
            child = _child(item, "method_name" if is_method else "instance_variable_name")
            members.extend(self._named_symbol(item, child, _METHOD if is_method else _FIELD))
        yield from self._named_symbol(outer, name, _CLASS, tuple(members), end=binding)

    def _body_items(self, node: Node) -> tuple[Symbol, ...]:
        """The items of the first `struct`/`sig` under `node`, not those of nested modules."""
        container = next(iter(_descendants(node, _ITEM_CONTAINERS)), None)
        return tuple(self.items(container)) if container is not None else ()

    def _named_symbol(
        self,
        node: Node,
        name: Node | None,
        kind: _Kind,
        members: tuple[Symbol, ...] = (),
        *,
        end: Node | None = None,
    ) -> Iterator[Symbol]:
        if name is not None:
            yield self._symbol(node, name, kind, members, end=end)

    def _symbol(
        self,
        node: Node,
        name: Node,
        kind: _Kind,
        members: tuple[Symbol, ...] = (),
        *,
        end: Node | None = None,
    ) -> Symbol:
        return Symbol(
            name=text(name),
            kind=kind.kind,
            raw_kind=kind.raw,
            span=self.src.span(node, end),
            signature=self.src.line(node.start_point.row + 1).strip(),
            file=self.src.path,
            name_line=name.start_point.row + 1,
            name_column=self.src.column(name),
            exported=True,
            members=members,
        )


class _Item(NamedTuple):
    """How one kind of structure item is read: its `and`-joined parts, and the reader of one."""

    parts: frozenset[str]
    read: Callable[[_File, Node, Node], Iterator[Symbol]]


_CLASS_MEMBERS: Final = frozenset(
    {"method_definition", "method_specification", "instance_variable_definition"}
)
# A definition with no parts of these types is read as one part, itself.
_ITEMS: Final[dict[str, _Item]] = {
    "value_definition": _Item(frozenset({"let_binding"}), _File.read_let),
    "value_specification": _Item(frozenset(), _File.read_value),
    "external": _Item(frozenset(), _File.read_value),
    "type_definition": _Item(frozenset({"type_binding"}), _File.read_type),
    "exception_definition": _Item(frozenset({"constructor_declaration"}), _File.read_exception),
    "module_definition": _Item(frozenset({"module_binding"}), _File.read_module),
    "module_type_definition": _Item(frozenset(), _File.read_module_type),
    "class_definition": _Item(frozenset({"class_binding"}), _File.read_class),
    "class_type_definition": _Item(frozenset({"class_type_binding"}), _File.read_class),
}


def _is_function(binding: Node) -> bool:
    if any(c.type == "parameter" for c in binding.named_children):
        return True
    body = binding.child_by_field_name("body")
    return body is not None and body.type in _FUNCTION_BODIES


def _pattern_names(pattern: Node) -> Iterator[Node]:
    """The names a `let` pattern binds: `x`, `(+++)`, each name of `(a, b)` or `{ a; b }`."""
    if pattern.type in ("value_name", "parenthesized_operator"):
        yield pattern
        return
    # Constructors and type annotations hold no `value_name`, so recursing into
    # them finds nothing; the names of a tuple, record or alias pattern are found.
    for child in pattern.named_children:
        yield from _pattern_names(child)


def _child(node: Node, type_: str) -> Node | None:
    return next((c for c in node.named_children if c.type == type_), None)


def _descendants(node: Node, types: set[str] | frozenset[str]) -> Iterator[Node]:
    """Nodes of `types` under `node`, without descending into a match or a nested module."""
    for child in node.named_children:
        if child.type in types:
            yield child
        elif child.type not in _ITEM_CONTAINERS:
            yield from _descendants(child, types)
