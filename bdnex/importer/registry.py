"""Find and create metadata sources.

A source is selected by the ``source`` option of the configuration. It can be:

* a built-in name (``bedetheque``),
* the name of an installed package's entry point in the ``bdnex.sources`` group,
* a dotted path ``package.module:factory``.

The factory is called as ``factory(library, settings)`` and returns a
:class:`~bdnex.importer.source.MetadataSource`. Free-form options for a plugin go in the
``plugins:`` section of the configuration (``settings.plugins["<name>"]``).
"""

from __future__ import annotations

import importlib
import logging
from importlib.metadata import entry_points

from bdnex.importer.source import ADDRESS_REQUIRED, AddressSource, MetadataSource, check_source

ENTRY_POINT_GROUP = "bdnex.sources"
BUILTIN = {"bedetheque": "bdnex.importer.bedetheque:create_source"}
ADDRESS_ENTRY_POINT_GROUP = "bdnex.address_sources"
ADDRESS_BUILTIN = {"comicvine": "bdnex.importer.comicvine:create_addresses", "bdtheque": "bdnex.importer.bdtheque:create_addresses"}

logger = logging.getLogger(__name__)


class UnknownSource(Exception):
    """The configured source can not be found."""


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
    if spec is None:
        known = ", ".join(sorted(available_sources())) or "none"
        raise UnknownSource(f"unknown source {name!r} (available: {known}; or use 'package.module:factory')")
    source = _load(spec)(library, settings)
    check_source(source, spec)
    return source


def address_sources(settings) -> dict[str, AddressSource]:
    """name -> source, for every source you give an address to: the built-in ones, then the installed ones. A plugin that does
    not load is left out with a warning: it must not take the others with it."""
    installed = {ep.name: ep.value for ep in entry_points(group=ADDRESS_ENTRY_POINT_GROUP)}
    found: dict[str, AddressSource] = {}
    for name, spec in {**ADDRESS_BUILTIN, **{n: v for n, v in installed.items() if n not in ADDRESS_BUILTIN}}.items():
        try:
            source = _load(spec)(settings)
            missing = [member for member in ADDRESS_REQUIRED if not hasattr(source, member)]
            if missing:
                raise TypeError(f"missing: {', '.join(missing)}")
        except Exception as err:  # (a plugin's own error, whatever it is)
            logger.warning("address source %s can not be used: %s", name, err)
            continue
        found[name] = source
    return found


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
