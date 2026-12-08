"""Language plugins: registry, settings, and a plugin from outside the package."""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path
from types import MappingProxyType
from typing import ClassVar

import pytest

from codegrep import astgrep, config, plugins

REDSCRIPT = Path(__file__).parent / "fixtures" / "redscript"


def _write_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, text: str) -> Path:
    file = tmp_path / "config.toml"
    file.write_text(text)
    monkeypatch.setenv(config.CONFIG_ENV, str(file))
    return file


def _names() -> set[str]:
    return {p.name for p in plugins.enabled()}


class TestSettings:
    def test_defaults_enable_every_builtin(self, reload_plugins: Callable[[], None]) -> None:
        reload_plugins()
        assert _names() == {"compix", "lean", "redscript"}

    def test_file_disables_a_plugin(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, reload_plugins: Callable[[], None]
    ) -> None:
        _write_config(tmp_path, monkeypatch, '[plugins]\ndisabled = ["redscript"]\n')
        reload_plugins()
        assert _names() == {"compix", "lean"}

    def test_environment_adds_to_the_file(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, reload_plugins: Callable[[], None]
    ) -> None:
        _write_config(tmp_path, monkeypatch, '[plugins]\ndisabled = ["redscript"]\n')
        monkeypatch.setenv(config.DISABLE_PLUGINS_ENV, " compix ,")
        reload_plugins()
        assert _names() == {"lean"}

    def test_xdg_config_home_is_the_default_location(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, reload_plugins: Callable[[], None]
    ) -> None:
        (tmp_path / "codegrep").mkdir()
        (tmp_path / "codegrep" / "config.toml").write_text('[plugins]\ndisabled = ["compix"]\n')
        monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
        reload_plugins()
        assert _names() == {"lean", "redscript"}

    @pytest.mark.parametrize(
        ("text", "message"),
        [
            ("[plugins\n", "cannot read"),
            ('plugins = "x"\n', r"\[plugins\] must be a table"),
            ('[plugins]\ndisabled = "redscript"\n', "must be a list of names"),
            ("[plugins]\ndisabled = [1]\n", "must be a list of names"),
        ],
    )
    def test_a_bad_file_fails_loudly(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        reload_plugins: Callable[[], None],
        text: str,
        message: str,
    ) -> None:
        _write_config(tmp_path, monkeypatch, text)
        reload_plugins()
        with pytest.raises(config.ConfigError, match=message):
            config.load()

    def test_a_named_file_that_is_missing_fails(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, reload_plugins: Callable[[], None]
    ) -> None:
        monkeypatch.setenv(config.CONFIG_ENV, str(tmp_path / "absent.toml"))
        reload_plugins()
        with pytest.raises(config.ConfigError, match="not a file"):
            config.load()

    def test_disabling_an_unknown_plugin_warns(
        self,
        monkeypatch: pytest.MonkeyPatch,
        reload_plugins: Callable[[], None],
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        monkeypatch.setenv(config.DISABLE_PLUGINS_ENV, "nosuch")
        reload_plugins()
        with caplog.at_level(logging.WARNING):
            assert _names() == {"compix", "lean", "redscript"}
        assert "nosuch" in caplog.text


class TestDisabledPlugin:
    def test_its_extensions_become_unknown(
        self, monkeypatch: pytest.MonkeyPatch, reload_plugins: Callable[[], None]
    ) -> None:
        monkeypatch.setenv(config.DISABLE_PLUGINS_ENV, "redscript,compix")
        reload_plugins()
        assert astgrep.language_for(Path("a.reds")) is None
        assert astgrep.language_for(Path("a.cx")) is None
        assert "compix" not in astgrep.extension_globs()
        assert astgrep.extension_globs()["swift"] == ("*.swift",)

    def test_ast_grep_is_no_longer_told_about_it(
        self, monkeypatch: pytest.MonkeyPatch, reload_plugins: Callable[[], None]
    ) -> None:
        monkeypatch.setenv(config.DISABLE_PLUGINS_ENV, "redscript,compix,lean")
        reload_plugins()
        cfg = plugins.ast_grep_config(astgrep._AST_GREP_GLOBS)  # pyright: ignore[reportPrivateUsage]
        text = cfg.path.read_text()
        assert "reds" not in text
        assert "customLanguages" not in text
        assert cfg.flags == ()
        assert plugins.outline_rules() == ()

    def test_redscript_is_then_outlined_as_plain_swift_only_with_lang(
        self,
        monkeypatch: pytest.MonkeyPatch,
        reload_plugins: Callable[[], None],
        has_ast_grep: bool,
    ) -> None:
        if not has_ast_grep:
            pytest.skip("ast-grep not installed")
        reds = REDSCRIPT / "npcState.script"
        reload_plugins()
        rewritten = astgrep.outline((str(reds),))[0]
        monkeypatch.setenv(config.DISABLE_PLUGINS_ENV, "redscript")
        reload_plugins()
        with pytest.raises(astgrep.UnsupportedLanguageError):
            astgrep.outline((str(reds),))[0]
        # tree-sitter-swift alone loses definitions the rewrite keeps.
        plain = astgrep.outline((str(reds),), lang="swift")[0]
        assert len(plain.symbols) < len(rewritten.symbols)


class _Toy(plugins.LanguagePlugin):
    """Python source under a made-up extension, as an outside package would add one."""

    name: ClassVar[str] = "toy"
    extensions: ClassVar[Mapping[str, str]] = MappingProxyType({".toy": "python"})
    language_globs: ClassVar[Mapping[str, tuple[str, ...]]] = MappingProxyType(
        {"python": ("*.toy",)}
    )


class TestExternalPlugin:
    @pytest.fixture
    def with_toy(
        self, monkeypatch: pytest.MonkeyPatch, reload_plugins: Callable[[], None]
    ) -> Iterator[None]:
        def external() -> Iterator[plugins.LanguagePlugin]:
            yield _Toy()

        monkeypatch.setattr(plugins, "_external", external)
        reload_plugins()
        yield

    @pytest.mark.usefixtures("with_toy")
    def test_its_files_are_outlined(self, tmp_path: Path, has_ast_grep: bool) -> None:
        if not has_ast_grep:
            pytest.skip("ast-grep not installed")
        f = tmp_path / "mod.toy"
        f.write_text("def hello():\n    pass\n")
        assert astgrep.language_for(f) == "python"
        assert [s.name for s in astgrep.outline((str(f),))[0].symbols] == ["hello"]

    def test_a_second_plugin_with_the_same_name_is_an_error(
        self, monkeypatch: pytest.MonkeyPatch, reload_plugins: Callable[[], None]
    ) -> None:
        class _Clash(_Toy):
            name: ClassVar[str] = "redscript"

        def external() -> Iterator[plugins.LanguagePlugin]:
            yield _Clash()

        monkeypatch.setattr(plugins, "_external", external)
        reload_plugins()
        with pytest.raises(ValueError, match="two language plugins"):
            plugins.enabled()

    def test_an_entry_point_that_is_not_a_plugin_is_an_error(
        self, monkeypatch: pytest.MonkeyPatch, reload_plugins: Callable[[], None]
    ) -> None:
        class _EntryPoint:
            name = "bad"
            value = "somewhere:THING"

            def load(self) -> object:
                return object()

        def entry_points(*, group: str) -> list[_EntryPoint]:
            assert group == plugins.ENTRY_POINT_GROUP
            return [_EntryPoint()]

        monkeypatch.setattr(plugins, "entry_points", entry_points)
        reload_plugins()
        with pytest.raises(TypeError, match="not a LanguagePlugin"):
            plugins.enabled()
