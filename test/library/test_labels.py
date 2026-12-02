"""The names offered for a version of an album: the configuration's, then the ones people chose to remember (one list for the terminal and the web)."""

import pytest

from bdnex.config import build_settings
from bdnex.library import Library, labels


@pytest.fixture
def env(tmp_path):
    settings = build_settings({"config_version": 2, "collection_path": str(tmp_path), "library": str(tmp_path / "l.sqlite"),
                               "duplicates": {"version_labels": ["Noir et blanc", "Dossier"]}})[0]
    return settings, Library(":memory:", root=tmp_path)


def test_the_configuration_comes_first_then_what_was_remembered_and_nothing_twice(env):
    settings, lib = env
    assert labels.version_labels(settings, lib) == ["Noir et blanc", "Dossier"]
    assert labels.remember(lib, "  Autres   couleurs ") is True  # spaces squeezed
    assert labels.remember(lib, "autres couleurs") is False and labels.remember(lib, "NOIR ET BLANC") is True
    assert labels.version_labels(settings, lib) == ["Noir et blanc", "Dossier", "Autres couleurs"]  # a name is never listed twice, whatever its case
    assert labels.remembered(lib) == ["Autres couleurs", "NOIR ET BLANC"]


def test_only_a_new_name_is_new_and_a_bad_name_is_refused(env):
    settings, lib = env
    assert labels.is_new(settings, lib, "Édition 2012") and not labels.is_new(settings, lib, "dossier") and not labels.is_new(settings, lib, "  ")
    with pytest.raises(ValueError):
        labels.remember(lib, "   ")
    with pytest.raises(ValueError):
        labels.remember(lib, "x" * (labels.MAX_LENGTH + 1))
    with pytest.raises(ValueError):
        labels.remember(lib, "bad\x00name")  # a control character cannot be part of a title
    assert labels.remember(lib, "two\nlines") and labels.remembered(lib) == ["two lines"]  # a line break is only a space


def test_a_remembered_name_can_be_forgotten_but_not_one_of_the_configuration(env):
    settings, lib = env
    labels.remember(lib, "Édition 2012")
    assert labels.forget(lib, "édition 2012") is True and labels.remembered(lib) == []
    assert labels.forget(lib, "Dossier") is False and "Dossier" in labels.version_labels(settings, lib)  # changed in the settings, not here
    lib.set_meta(labels.KEY, "{not json")
    assert labels.remembered(lib) == []  # a damaged value is no list: nothing breaks
