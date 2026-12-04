"""User settings for cg, from a TOML file and the environment.

The file is `$CODEGREP_CONFIG` when set, else `codegrep/config.toml` under
`$XDG_CONFIG_HOME` (default `~/.config`). A missing file means the defaults.

```toml
[plugins]
disabled = ["redscript"]   # language plugins to turn off, by name
```

`CODEGREP_DISABLE_PLUGINS` (comma-separated names) adds to `plugins.disabled`.
A malformed file or a value of the wrong type fails loudly: a setting that is
silently ignored looks the same as one that took effect.
"""

from __future__ import annotations

import functools
import os
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Final, TypeIs, cast

CONFIG_ENV: Final = "CODEGREP_CONFIG"
DISABLE_PLUGINS_ENV: Final = "CODEGREP_DISABLE_PLUGINS"


class ConfigError(ValueError):
    """The settings file cannot be read or holds a value of the wrong type."""


@dataclass(frozen=True, slots=True)
class Settings:
    disabled_plugins: frozenset[str] = frozenset()


def path() -> Path:
    """Where the settings file is read from, whether or not it exists."""
    if explicit := os.environ.get(CONFIG_ENV):
        return Path(explicit)
    base = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(base) / "codegrep" / "config.toml"


@functools.cache
def load() -> Settings:
    """The settings, read once per process."""
    file = path()
    try:
        document = tomllib.loads(file.read_text()) if file.is_file() else {}
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ConfigError(f"cannot read {file}: {exc}") from exc
    if os.environ.get(CONFIG_ENV) and not file.is_file():
        raise ConfigError(f"{CONFIG_ENV} names {file}, which is not a file")
    disabled = _names(document.get("plugins", {}), "disabled", file)
    from_env = os.environ.get(DISABLE_PLUGINS_ENV, "")
    return Settings(disabled | {n.strip() for n in from_env.split(",") if n.strip()})


def _names(table: object, key: str, file: Path) -> frozenset[str]:
    if not _is_table(table):
        raise ConfigError(f"{file}: [plugins] must be a table")
    value = table.get(key, [])
    if not _is_names(value):
        raise ConfigError(f"{file}: plugins.{key} must be a list of names")
    return frozenset(value)


def _is_table(value: object) -> TypeIs[dict[str, object]]:
    # tomllib gives str keys for every table.
    return isinstance(value, dict)


def _is_names(value: object) -> TypeIs[list[str]]:
    return isinstance(value, list) and all(isinstance(v, str) for v in cast("list[object]", value))
