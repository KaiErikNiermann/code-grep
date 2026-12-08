# Plugins

A language plugin teaches `cg` a language that ast-grep does not ship with. The built-in plugins are `compix`, `lean` and `redscript`; other packages can add their own.

## Turning a plugin off

Settings are read from `$CODEGREP_CONFIG` when it is set, otherwise from `codegrep/config.toml` under `$XDG_CONFIG_HOME` (default `~/.config`). A missing file means the defaults: every plugin on.

```toml
[plugins]
disabled = ["redscript"]
```

`CODEGREP_DISABLE_PLUGINS` takes a comma-separated list of names and adds to the file's list:

```bash
CODEGREP_DISABLE_PLUGINS=compix,lean,redscript cg outline src/
```

A disabled plugin's extensions are unknown to `cg`, as any other unknown extension is: `cg outline` on such a file says the language is unsupported, and `--lang` can still name an ast-grep language to read it as. A settings file that does not parse, or a value of the wrong type, is an error rather than being ignored. Naming a plugin that does not exist logs a warning.

## Writing a plugin

A plugin is an instance of `codegrep.plugins.LanguagePlugin` that overrides what applies to its language:

| Member | What it gives `cg` |
| --- | --- |
| `name` | The name it is turned off by. |
| `extensions` | File extension (lower case, with the dot) to the language `cg` reports. |
| `language_globs` | Extra globs ast-grep should read as one of its own languages. |
| `unavailable_reason()` | Why the plugin cannot read its files on this machine, or `None`. |
| `custom_language()` | A `CustomLanguage`: a compiled tree-sitter grammar for ast-grep to load. |
| `outline_rules()` | Extra ast-grep `--outline-rules` files. |
| `rewrite(path, ast_grep_language, source)` | A `SourceRewrite` to outline the file from, when the grammar misreads the original. It must keep every line where it was. |
| `outliner()` | A function that outlines the plugin's files itself, for `cg outline`, `show` and `find`, in place of ast-grep's outline. |
| `search_parts(source)` | The `SearchPart`s `cg ast` searches in place of a file, each with the row it starts at, when ast-grep cannot match well across the whole file. Columns must stay where they were. |

`custom_language()`, `outline_rules()`, `outliner()` and `search_parts()` are only used when `unavailable_reason()` returns `None`.

Register it in your package's `pyproject.toml` under the `codegrep.plugins` entry-point group:

```toml
[project.entry-points."codegrep.plugins"]
toy = "toy_lang:PLUGIN"
```

```python
from collections.abc import Mapping
from types import MappingProxyType
from typing import ClassVar

from codegrep.plugins import LanguagePlugin


class Toy(LanguagePlugin):
    """Python source under a `.toy` extension."""

    name: ClassVar[str] = "toy"
    extensions: ClassVar[Mapping[str, str]] = MappingProxyType({".toy": "python"})
    language_globs: ClassVar[Mapping[str, tuple[str, ...]]] = MappingProxyType(
        {"python": ("*.toy",)}
    )


PLUGIN = Toy()
```

Two plugins with the same name, or an entry point that does not name a `LanguagePlugin`, stop `cg` with an error. The built-in plugins in `src/codegrep/plugins/` are full examples: `compix` loads a grammar, `lean` outlines and stages its own files, `redscript` rewrites its source.
