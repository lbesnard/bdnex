"""bdnex missing: the albums of your series you do not have, as a shopping list; --new: what a series got lately."""

import csv
import datetime
import io
import json

import pytest

from bdnex.library import AlbumInfo, Library, SeriesInfo
from bdnex.ui import missing_cmd
from test_series import library_with_series  # noqa: F401  (Complete / Foo / Bar, as `bdnex series` is tested)


def missing(*argv):
    out = io.StringIO()
    return missing_cmd.run(list(argv), out=out), out.getvalue()


def test_the_default_list_groups_the_missing_volumes_by_series(library_with_series):
    code, text = missing()
    assert code == 0
    assert "Foo  missing 2" in text and "T02  Titre 2" in text and "T03  Titre 3" in text and "T01" not in text  # volume 1 is owned
    assert "Complete" not in text  # nothing is missing there
    assert "1 series have no album list yet" in text  # Bar: its page was never read


def test_a_list_has_one_line_per_album_to_print(library_with_series):
    code, text = missing("--as", "list")
    assert text.splitlines() == ["Foo T02  Titre 2", "Foo T03  Titre 3"]


def test_markdown_is_a_checklist_and_csv_and_json_are_data(library_with_series):
    assert missing("--as", "markdown")[1].splitlines()[0].startswith("- [ ] Foo T02  Titre 2 ([page](https://www.bedetheque.com/")
    rows = list(csv.reader(io.StringIO(missing("--as", "csv")[1])))
    assert rows[0] == ["series", "volume", "title", "url"] and rows[1][:3] == ["Foo", "2", "Titre 2"]
    assert [r["volume"] for r in json.loads(missing("--as", "json")[1])] == [2, 3]


def test_words_choose_the_series_and_nothing_missing_is_said(library_with_series):
    assert "Nothing missing" in missing("complete")[1]
    assert missing("foo", "--as", "list")[1].count("\n") == 2


def test_albums_without_a_volume_are_left_out_unless_asked(library_with_series):
    with Library(library_with_series / "lib.sqlite") as lib:
        extra = {"albums": [{"source_id": "21", "volume": 1, "title": "Un", "url": "u1"},
                            {"source_id": "90", "volume": None, "title": "Hors serie", "url": "u90"}]}
        lib.add_series(SeriesInfo("b", "2", "Foo", extra=extra))
    assert "Hors serie" not in missing("--as", "list")[1]
    assert "Foo special  Hors serie" in missing("--as", "list", "--specials")[1]


def test_new_albums_are_dated_when_a_series_page_is_read_again(library_with_series):
    old = [{"source_id": str(i), "volume": i % 10, "title": f"Titre {i % 10}", "url": f"u{i}"} for i in (21, 22, 23)]
    new = old + [{"source_id": "24", "volume": 4, "title": "Titre 4", "url": "u24"}]
    with Library(library_with_series / "lib.sqlite") as lib:
        lib.add_series(SeriesInfo("b", "2", "Foo", extra={"albums": new}))
        albums = {a["source_id"]: a for a in lib.series_overview(["foo"])[0]["missing"]}
        assert albums["24"]["seen"] == datetime.date.today().isoformat()
        assert "seen" not in albums["22"]  # what the first read listed is not new
        lib.add_series(SeriesInfo("b", "2", "Foo", extra={"albums": new}))  # read again, nothing more: the date stays
        assert lib.series_overview(["foo"])[0]["missing"][-1]["seen"] == datetime.date.today().isoformat()
    assert missing("--new", "--as", "list")[1].splitlines() == ["Foo T04  Titre 4"]


def test_an_old_date_is_not_new(library_with_series):
    long_ago = (datetime.date.today() - datetime.timedelta(days=400)).isoformat()
    with Library(library_with_series / "lib.sqlite") as lib:
        extra = {"albums": [{"source_id": "21", "volume": 1, "title": "Un", "url": "u1"},
                            {"source_id": "55", "volume": 5, "title": "Cinq", "url": "u5", "seen": long_ago}]}
        lib.add_series(SeriesInfo("b", "2", "Foo", extra=extra))  # 55 is dated today by this read: make it old by hand
        row = lib.conn.execute("SELECT id, extra FROM series WHERE name = 'Foo'").fetchone()
        data = json.loads(row["extra"])
        for album in data["albums"]:
            if album["source_id"] == "55":
                album["seen"] = long_ago
        lib.conn.execute("UPDATE series SET extra = ? WHERE id = ?", (json.dumps(data), row["id"]))
        lib.conn.commit()
    assert "Nothing new" in missing("--new")[1]
    assert "Foo T05  Cinq" in missing("--as", "list")[1]  # still missing, just not new


def test_no_library_is_said(monkeypatch, tmp_path, capsys):
    import yaml
    conf = tmp_path / "bdnex.yaml"
    conf.write_text(yaml.safe_dump({"config_version": 2, "library": str(tmp_path / "none.sqlite")}))
    monkeypatch.setenv("BDNEX_CONFIG", str(conf))
    assert missing_cmd.run([], out=io.StringIO()) == 1
