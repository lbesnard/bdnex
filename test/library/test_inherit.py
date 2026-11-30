"""A new album of a series takes the collection you set by hand on the others, only when they agree, and only if you say yes."""

import json

import pytest

from bdnex.library import AlbumInfo, Library, SeriesInfo, browse, inherit


@pytest.fixture
def lib():
    with Library(":memory:") as library:
        yield library


def add(lib, n, series="Nains", sid="s1", **kw):
    info = SeriesInfo("b", sid, series) if series else None
    album = lib.add_album(AlbumInfo("b", str(n), f"Titre {n}", series=info, volume=n if info else None, **kw))
    return album


def site(lib, album_id, collection):
    lib.conn.execute("UPDATE albums SET extra = ? WHERE id = ?", (json.dumps({"edition_fields": {"Collection": collection}}), album_id))
    lib.conn.commit()


def test_a_new_volume_gets_what_the_others_have(lib):
    one, two = add(lib, 1), add(lib, 2)
    lib.edit_album(one, {"collection": "Mondes d'Aldébaran"})
    new = add(lib, 3)
    proposals, conflicts = inherit.find(lib)
    assert conflicts == []
    assert [(p.series, p.field, p.value, sorted(p.album_ids)) for p in proposals] == [("Nains", "collection", "Mondes d'Aldébaran", sorted([two, new]))]
    inherit.apply(lib, proposals[0])
    assert lib.get_album(new)["collection"] == "Mondes d'Aldébaran"
    assert inherit.find(lib) == ([], [])  # nothing left to ask


def test_several_values_are_a_conflict_and_nothing_is_proposed(lib):
    one, two, new = add(lib, 1), add(lib, 2), add(lib, 3)
    lib.edit_album(one, {"collection": "A"})
    lib.edit_album(two, {"collection": "B"})
    proposals, conflicts = inherit.find(lib)
    assert proposals == []
    assert [(c.series, c.field, c.values, c.album_ids) for c in conflicts] == [("Nains", "collection", {"A": 1, "B": 1}, [new])]


def test_no_hand_set_value_means_nothing_to_inherit(lib):
    add(lib, 1), add(lib, 2)
    assert inherit.find(lib) == ([], [])


def test_an_album_the_site_already_agrees_on_is_left_alone(lib):
    one, two = add(lib, 1), add(lib, 2)
    lib.edit_album(one, {"collection": "A"})
    site(lib, two, "A")
    assert inherit.find(lib) == ([], [])


def test_saying_no_is_remembered_for_that_field_only(lib):
    one, two = add(lib, 1), add(lib, 2)
    lib.edit_album(one, {"collection": "A", "cycle": "2"})
    proposals, _ = inherit.find(lib)
    for p in proposals:
        if p.field == "collection":
            inherit.decline(lib, p)
    left, _ = inherit.find(lib)
    assert [p.field for p in left] == ["cycle"]
    assert lib.attrs_of("album", two)[inherit.DECLINED] == "collection"


def test_only_the_albums_of_a_run_are_looked_at(lib):
    one, two = add(lib, 1), add(lib, 2)
    lib.edit_album(one, {"collection": "A"})
    other = add(lib, 11, series="Autre", sid="s2")
    proposals, _ = inherit.find(lib, [other])
    assert proposals == []
    proposals, _ = inherit.find(lib, [two])
    assert [p.album_ids for p in proposals] == [[two]]


def test_one_shots_have_no_series_to_inherit_from(lib):
    add(lib, 1, series=None)
    assert inherit.find(lib) == ([], [])


def test_the_review_filters_list_the_same_albums(lib, make_cbz):
    one, two, new = add(lib, 1), add(lib, 2), add(lib, 3)
    lib.edit_album(one, {"collection": "A"})
    for album in (one, two, new):
        lib.add_file(make_cbz(f"{album}.cbz"), album_id=album)
    found = dict(browse.facets(lib)["Other"])
    assert found["to inherit"] == 2 and found["values differ"] == 0
    lib.edit_album(two, {"collection": "B"})
    found = dict(browse.facets(lib)["Other"])
    assert found["to inherit"] == 0 and found["values differ"] == 3


# ---------------------------------------------------------------- the command and the import


class Answers:
    def __init__(self, *answers):
        self.answers, self.asked = list(answers), []

    def confirm(self, message, default=False):
        self.asked.append(message)
        return self.answers.pop(0)


def test_offer_asks_once_per_series_and_a_no_is_remembered(lib):
    import io

    from bdnex.ui import inheriting

    one, two, new = add(lib, 1), add(lib, 2), add(lib, 3)
    lib.edit_album(one, {"collection": "A"})
    out = io.StringIO()
    asked = Answers(False)
    assert inheriting.offer(lib, [two, new], asked, out, False) == 0
    assert len(asked.asked) == 1 and "Nains" in asked.asked[0] and "\"A\"" in asked.asked[0]
    assert lib.get_album(new)["collection"] is None
    again = Answers()
    inheriting.offer(lib, [two, new], again, out, False)
    assert again.asked == []  # said no: not asked again
    yes = Answers(True)
    four = add(lib, 4)
    assert inheriting.offer(lib, [four], yes, out, False) == 1
    assert lib.get_album(four)["collection"] == "A"


def test_offer_without_anybody_to_ask_changes_nothing_and_says_so(lib):
    import io

    from bdnex.ui import inheriting

    one, two = add(lib, 1), add(lib, 2)
    lib.edit_album(one, {"collection": "A"})
    out = io.StringIO()
    assert inheriting.offer(lib, [two], None, out, False) == 0
    assert "check --inherit" in out.getvalue() and lib.get_album(two)["collection"] is None


def test_offer_warns_on_a_conflict_and_changes_nothing(lib):
    import io

    from bdnex.ui import inheriting

    one, two, new = add(lib, 1), add(lib, 2), add(lib, 3)
    lib.edit_album(one, {"collection": "A"})
    lib.edit_album(two, {"collection": "B"})
    out, asked = io.StringIO(), Answers()
    assert inheriting.offer(lib, [new], asked, out, False) == 0
    assert asked.asked == [] and "several collections" in out.getvalue() and lib.get_album(new)["collection"] is None


def test_check_inherit_lists_and_fix_asks(tmp_path, monkeypatch, capsys):
    import io

    import yaml

    from bdnex.ui import check_cmd, prompts

    db = tmp_path / "lib.sqlite"
    conf = tmp_path / "bdnex.yaml"
    conf.write_text(yaml.safe_dump({"config_version": 2, "library": str(db)}))
    monkeypatch.setenv("BDNEX_CONFIG", str(conf))
    with Library(db) as library:
        one, two = add(library, 1), add(library, 2)
        library.edit_album(one, {"collection": "A"})
    out = io.StringIO()
    assert check_cmd.run(["--inherit"], out=out) == 1
    assert "Nains" in out.getvalue() and "\"A\"" in out.getvalue()
    with Library(db) as library:
        assert library.get_album(two)["collection"] is None  # listing changed nothing
    asked = Answers(True)
    monkeypatch.setattr(prompts, "can_ask", lambda: True)
    monkeypatch.setattr(prompts, "new_prompter", lambda **kw: asked)
    assert check_cmd.run(["--inherit", "--fix"], out=io.StringIO()) == 0
    with Library(db) as library:
        assert library.get_album(two)["collection"] == "A"


def test_the_import_offers_the_new_albums_of_its_report(lib):
    import io
    from types import SimpleNamespace

    from bdnex.importer.session import ImportResult, TAGGED, ALREADY
    from bdnex.ui import import_cmd

    one, two, new = add(lib, 1), add(lib, 2), add(lib, 3)
    lib.edit_album(one, {"collection": "A"})
    report = SimpleNamespace(results=[ImportResult("/x/3.cbz", TAGGED, album_id=new), ImportResult("/x/2.cbz", ALREADY, album_id=two)])
    asked = Answers(True)
    import_cmd._inherit(SimpleNamespace(), lib, report, asked, io.StringIO())
    assert lib.get_album(new)["collection"] == "A"
    assert lib.get_album(two)["collection"] is None  # an album the run did not add is not touched
