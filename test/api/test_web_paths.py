"""The Paths page: templates and rules checked, shown on the library, and saved into the configuration file."""

import pytest
import yaml

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

from api.test_web_features import HEADERS, client, env  # noqa: E402,F401
from bdnex import config_template  # noqa: E402
from bdnex.library import Library  # noqa: E402


@pytest.fixture
def conf(tmp_path, env):
    path = tmp_path / "bdnex.yaml"
    path.write_text("# my notes\n" + path.read_text() + "paths:\n  series: 'Series/$series/$series - T$volume:02 - $title'   # mine\n  rules: []   # none yet\nwrite:\n  pdf: tag\n")
    return path


def body(series="Series/$series/$series - T$volume:02 - $title", oneshot="OneShot/$title", rules=()):
    return {"series": series, "oneshot": oneshot, "rules": list(rules)}


def test_the_page_gets_the_templates_in_use_and_what_a_template_may_use(env, conf):
    settings, book, album = env
    got = client(settings).get("/api/paths").json()
    assert got["series"] == settings.paths.series and got["rules"] == []
    assert "category" in got["variables"] and "ifdef" in got["functions"]


def test_a_wrong_template_or_rule_is_reported_where_it_is_and_nothing_is_computed(env, conf):
    settings, book, album = env
    web = client(settings)
    shown = web.post("/api/paths/preview", json=body(series="Series/$serie/$title", oneshot="  ",
                                                      rules=[{"match": [], "template": "X/$title"}, {"match": ["kind:oneshot"], "template": "Y/$nope"}])).json()
    assert shown["ok"] is False
    where = {e["where"]: e["message"] for e in shown["errors"]}
    assert "$serie" in where["series"] and where["oneshot"] == "a template is needed" and "rule 1" in where and "rule 2" in where
    assert "files" not in shown


def test_the_preview_shows_where_files_go_and_how_a_category_changes_it(env, conf):
    settings, book, album = env
    web = client(settings)
    plain = web.post("/api/paths/preview", json=body()).json()
    assert plain["ok"] and plain["files"] >= 1 and plain["uses_category"] is False
    with_category = body(series="%ifdef{category,$category,Series}/$series/$series - T$volume:02 - $title")
    before = web.post("/api/paths/preview", json=with_category).json()
    assert before["uses_category"] is True and before["no_category"] >= 1
    assert "Series" in {f["folder"] for f in before["folders"]}
    with Library.for_settings(settings) as lib:
        lib.edit_album(album, {"category": "Manga"})
    after = web.post("/api/paths/preview", json=with_category).json()
    assert "Manga" in {f["folder"] for f in after["folders"]} and after["no_category"] == before["no_category"] - 1
    manga = next(f for f in after["folders"] if f["folder"] == "Manga")
    assert manga["moves"] >= 1 and manga["examples"][0]["to"].startswith("Manga/")


def test_a_rule_sends_the_albums_it_matches_to_its_own_template(env, conf):
    settings, book, album = env
    rule = {"match": ["kind:series"], "template": "Comics/$series/$title"}
    shown = client(settings).post("/api/paths/preview", json=body(rules=[rule])).json()
    assert shown["ok"] and "Comics" in {f["folder"] for f in shown["folders"]}


def test_the_preview_changes_nothing_on_disk_or_in_the_settings(env, conf):
    settings, book, album = env
    before = (conf.read_text(), settings.paths.series, book)
    client(settings, allow_changes=True).post("/api/paths/preview", json=body(series="Elsewhere/$series/$title"))
    assert (conf.read_text(), settings.paths.series, book) == before


def test_saving_needs_the_same_gates_and_writes_the_file_keeping_comments_and_the_backup(env, conf):
    settings, book, album = env
    rules = [{"match": ["kind:oneshot", "category:comics"], "template": "Comics/OneShot/$title"}]
    ask = body(series="%ifdef{category,$category,Series}/$series/$series - T$volume:02 - $title", rules=rules)
    assert client(settings).post("/api/paths", json=ask, headers=HEADERS).status_code == 403  # changes are off
    web = client(settings, allow_changes=True)
    assert web.post("/api/paths", json=ask).status_code == 403  # no header
    assert web.post("/api/paths", json=body(series="Series/$nope"), headers=HEADERS).status_code == 400
    done = web.post("/api/paths", json=ask, headers=HEADERS)
    assert done.status_code == 200 and done.json()["stored"] is True
    text = conf.read_text()
    assert text.startswith("# my notes\n") and "# mine" in text and "pdf: tag" in text  # what is not touched stays
    saved = yaml.safe_load(text)["paths"]
    assert saved["series"].startswith("%ifdef{category") and saved["rules"] == [{"match": ["kind:oneshot", "category:comics"], "template": "Comics/OneShot/$title"}]
    assert settings.paths.series.startswith("%ifdef{category") and len(settings.paths.rules) == 1  # the running server follows
    assert (conf.parent / "bdnex.yaml.bak").exists()


def test_set_rules_replaces_the_block_keeps_the_comment_and_adds_a_missing_section():
    text = "library: x\npaths:\n  series: 'A/$series'\n  rules:   # mine\n    - match: [\"a:b\"]\n      template: \"old\"\n  missing_field: ask\nwrite:\n  pdf: tag\n"
    out = config_template.set_rules(text, [{"match": ["kind:oneshot"], "template": "New/$title"}])
    data = yaml.safe_load(out)
    assert data["paths"]["rules"] == [{"match": ["kind:oneshot"], "template": "New/$title"}] and data["paths"]["missing_field"] == "ask"
    assert "# mine" in out and out.count("old") == 0 and data["write"]["pdf"] == "tag"
    assert yaml.safe_load(config_template.set_rules(out, []))["paths"]["rules"] == []
    fresh = yaml.safe_load(config_template.set_rules("library: x\n", [{"match": ["a:b", "c:d e"], "template": "T"}]))
    assert fresh["paths"]["rules"] == [{"match": ["a:b", "c:d e"], "template": "T"}]


def test_the_series_decides_the_folder_when_a_family_gives_the_collection():
    from bdnex.config import build_settings
    from bdnex.organizer.template import form_fields_used

    for template, families, expected in (("$collection/$title", True, True), ("$collection/$title", False, False), ("$title", True, False)):
        paths = build_settings({"config_version": 2, "paths": {"series": template, "oneshot": "$title", "families": families}})[0].paths
        assert ("series" in form_fields_used(paths)) is expected


def test_the_fields_your_templates_use_are_given_to_the_forms(env, conf):
    from bdnex.organizer.template import form_fields_used

    settings, book, album = env
    plain = form_fields_used(settings.paths)
    assert {"kind", "series", "title", "volume"} <= plain and "category" not in plain
    web = client(settings, allow_changes=True)
    web.post("/api/paths", json=body(series="%ifdef{category,$category,Series}/$series/$title",
                                     rules=[{"match": ["^genre:humour", "author:uderzo"], "template": "Humour/$publisher/$title"}]), headers=HEADERS)
    used = form_fields_used(settings.paths)
    assert {"category", "genres", "writer", "artist", "publisher"} <= used  # a template, a rule's terms, `$authors`
    assert set(web.get(f"/api/albums/{album}").json()["path_fields"]) == set(used)
    fid = None
    with Library.for_settings(settings, readonly=True) as lib:
        fid = lib.get_file(book)["id"]
    assert set(web.post("/api/browse/bulk/form", json={"file_ids": [fid]}).json()["path_fields"]) == set(used)
