"""Find and create metadata sources.

A source is selected by the ``source`` option of the configuration. It can be:

* a built-in name (``bedetheque``),
* the name of an installed package's entry point in the ``bdnex.sources`` group,
* the name of a file of the plugins folder (``plugins/`` beside the configuration file) that has a ``create_source``,
* a dotted path ``package.module:factory``.

The factory is called as ``factory(library, settings)`` and returns a
:class:`~bdnex.importer.source.MetadataSource`. Free-form options for a plugin go in the
``plugins:`` section of the configuration (``settings.plugins["<name>"]``).
"""

from __future__ import annotations

import importlib
import importlib.util
import logging
from importlib.metadata import entry_points
from pathlib import Path
from typing import Callable, Optional

from bdnex.config import user_config_path
from bdnex.importer.source import ADDRESS_REQUIRED, AddressSource, COVER_REQUIRED, CoverReader, MetadataSource, check_source

ENTRY_POINT_GROUP = "bdnex.sources"
BUILTIN = {"bedetheque": "bdnex.importer.bedetheque:create_source"}
ADDRESS_ENTRY_POINT_GROUP = "bdnex.address_sources"
COVER_BUILTIN = {name: f"bdnex.importer.cover_readers:create_{name}" for name in ("ocr", "openai", "claude")} | {"openai_find": "bdnex.importer.cover_finder:create_openai_find"}
COVER_ENTRY_POINT_GROUP = "bdnex.cover_readers"
ADDRESS_BUILTIN = {"comicvine": "bdnex.importer.comicvine:create_addresses", "bnf": "bdnex.importer.bnf:create_addresses",
                   "gcd": "bdnex.importer.gcd:create_addresses",
                   "bdtheque": "bdnex.importer.bdtheque:create_addresses"}

RESERVED = {*BUILTIN, "manual"}  # names albums are stored under already: an address source can not take them

logger = logging.getLogger(__name__)
_modules: dict[tuple[str, int], object] = {}  # (file, when it was written) -> its module: run once, and again when the file is changed


class UnknownSource(Exception):
    """The configured source can not be found."""


def plugins_folder() -> Path:
    """Where your own plugins are: beside the configuration file (``/config/plugins`` in Docker). Not an option: a plugin is a program, and nothing the web page
    can change may say where one is read from."""
    return user_config_path().parent / "plugins"


def _plugin_files() -> dict[str, Path]:
    """name -> file, for every ``NAME.py`` of the folder (one that starts with ``_`` or ``.`` is not a plugin)."""
    try:
        return {path.stem: path for path in sorted(plugins_folder().glob("*.py")) if not path.name.startswith(("_", "."))}
    except OSError:
        return {}


def _factory_in(path: Path, attr: str) -> Optional[Callable]:
    """The factory called ``attr`` in a file of the plugins folder, ``None`` when it has none. Raises whatever running the file raises."""
    key = (str(path), path.stat().st_mtime_ns)
    if key not in _modules:
        spec = importlib.util.spec_from_file_location(f"bdnex_plugin_{path.stem}", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _modules[key] = module
    return getattr(_modules[key], attr, None)


def available_sources() -> dict[str, str]:
    """name -> ``module:factory`` for built-in and installed sources (built-ins win a name clash)."""
    installed = {ep.name: ep.value for ep in entry_points(group=ENTRY_POINT_GROUP)}
    return {**installed, **BUILTIN}


def _load(spec: str):
    module_name, _, attr = spec.partition(":")
    if not module_name or not attr:
        raise UnknownSource(f"{spec!r} is not a 'package.module:factory' path")
    try:
        factory = getattr(importlib.import_module(module_name), attr)
    except (ImportError, AttributeError) as err:
        raise UnknownSource(f"can not load source {spec!r}: {err}") from err
    if not callable(factory):
        raise UnknownSource(f"{spec!r} is not callable")
    return factory


def create_source(name: str, library, settings) -> MetadataSource:
    """Instantiate the source called ``name`` (or located by a dotted path)."""
    spec = name if ":" in name else available_sources().get(name)
    if spec is None and name in _plugin_files():
        path = _plugin_files()[name]
        try:
            factory = _factory_in(path, "create_source")
        except Exception as err:  # (a plugin's own error, whatever it is)
            raise UnknownSource(f"can not load source {name!r} ({path}): {err}") from err
        if factory is None:
            raise UnknownSource(f"{path} has no `create_source(library, settings)`")
        source = factory(library, settings)
        check_source(source, name)
        return source
    if spec is None:
        known = ", ".join(sorted(available_sources())) or "none"
        raise UnknownSource(f"unknown source {name!r} (available: {known}; or use 'package.module:factory')")
    source = _load(spec)(library, settings)
    check_source(source, spec)
    return source


def _load_all(settings, kind: str, builtin: dict[str, str], attr: str, group: str, required: tuple, taken: set) -> tuple[dict, list[str]]:
    """``(name -> plugin, problems)``: the built-in ones, then those of the plugins folder (``attr`` of each file), then the installed ones (the first of a name
    wins). One that does not load is left out and said in ``problems``: it must not take the others with it."""
    factories = [(name, lambda spec=spec: _load(spec)) for name, spec in builtin.items()]
    factories += [(path.name, lambda path=path: _factory_in(path, attr)) for path in _plugin_files().values()]
    factories += [(ep.name, lambda spec=ep.value: _load(spec)) for ep in entry_points(group=group) if ep.name not in builtin]
    found: dict = {}
    problems: list[str] = []
    for label, load in factories:
        try:
            factory = load()
            if factory is None:  # (a file of the folder that is another kind of plugin only)
                continue
            plugin = factory(settings)
            missing = [member for member in required if not hasattr(plugin, member)]
            if missing:
                raise TypeError(f"missing: {', '.join(missing)}")
            if plugin.name in taken or plugin.name in found:
                raise ValueError(f"the name {plugin.name!r} is taken by another source")
        except Exception as err:  # (a plugin's own error, whatever it is)
            logger.warning("%s %s can not be used: %s", kind, label, err)
            problems.append(f"{label} can not be used: {err}")
            continue
        found[plugin.name] = plugin  # (its own name: what its albums are stored under, and what a plan gives back)
    return found, problems


def load_address_sources(settings) -> tuple[dict[str, AddressSource], list[str]]:
    """``(name -> source, problems)``, for every source you give an address to."""
    return _load_all(settings, "address source", ADDRESS_BUILTIN, "create_addresses", ADDRESS_ENTRY_POINT_GROUP, ADDRESS_REQUIRED, RESERVED)


def load_cover_readers(settings) -> tuple[dict[str, CoverReader], list[str]]:
    """``(name -> reader, problems)``, for all that can look at a cover."""
    return _load_all(settings, "cover reader", COVER_BUILTIN, "create_cover_reader", COVER_ENTRY_POINT_GROUP, COVER_REQUIRED, set())


def address_sources(settings) -> dict[str, AddressSource]:
    """name -> source (see :func:`load_address_sources`)."""
    return load_address_sources(settings)[0]


def title_of(source: AddressSource | CoverReader) -> str:
    return getattr(source, "title", None) or source.name


def address_source_for(settings, text: str) -> AddressSource | None:
    """The source ``text`` is an address of, else ``None`` (then it is the matching source's business)."""
    return next((source for source in address_sources(settings).values() if source.claims(text)), None)


class OfflineError(FileNotFoundError):
    """A page was needed that is not in the library's cache, while working offline."""


def offline_settings(settings):
    """``settings`` with a page fetcher that can not reach the network and no politeness delays (nothing is requested, so there
    is nothing to be polite about): the source built from it works only from what is stored."""
    return settings.model_copy(update={
        "fetch": settings.fetch.model_copy(update={"fetcher": "bdnex.importer.registry:offline_fetch", "delay": (0, 0)}),
        "bedetheque": settings.bedetheque.model_copy(update={"sitemap_delay": (0, 0)})})


def offline_fetch(url: str) -> bytes:
    """A fetcher that never touches the network: use it to work only from the stored pages."""
    raise OfflineError(f"{url} is not stored in the library and the network is not used")
