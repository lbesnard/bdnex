"""`tools/eval_matching.py report` lists every file whose name says another volume than its album."""
import importlib.util
import json
import os

from bdnex.importer import confirm

HERE = os.path.dirname(__file__)
spec = importlib.util.spec_from_file_location("eval_matching", os.path.join(HERE, "..", "tools", "eval_matching.py"))
eval_matching = importlib.util.module_from_spec(spec)
spec.loader.exec_module(eval_matching)


def entry(path: str, score: float = 50.0, now: str = "", **album) -> dict:
    """A result as `run` writes it, with the reason `confirm.assess` really gives."""
    found = confirm.assess(path, album)
    return {"path": path, "album": "1", "verdict": found.verdict, "reason": found.reason, "doubt": "", "matches": [["1", score]],
            **({"now": now} if now else {})}


def report(tmp_path, capsys, entries: list[dict]) -> str:
    results = tmp_path / "results.json"
    results.write_text(json.dumps(entries))
    eval_matching.report(str(results))
    return capsys.readouterr().out.split("every file whose name says another volume than its album: ")[1]


def test_every_volume_mismatch_is_listed_with_its_path_whatever_its_score(tmp_path, capsys):
    wrong = [entry(f"/c/Nains/Nains - T{n:02}.cbz", score=n * 5.0, series="Nains", title="Redwin", volume=90) for n in range(1, 21)]
    fine = entry("/c/Nains/Nains - T30.cbz", series="Nains", title="Redwin", volume=30)
    listed = report(tmp_path, capsys, [*wrong, fine])
    assert listed.startswith("20\n")
    for n in range(1, 21):  # more than the 12 of the sample above, and those under 90 too
        assert f"the file says tome {n}, the album is tome 90: /c/Nains/Nains - T{n:02}.cbz\n" in listed
    assert "T30" not in listed


def test_a_mismatch_with_the_same_title_is_listed_apart(tmp_path, capsys):
    listed = report(tmp_path, capsys, [entry("/c/Joe - T08 - Les pirates du Bengale.cbz", series="Joe", title="Les pirates du Bengale", volume=85),
                                       entry("/c/Vie - T09.cbz", series="Vie", title="Travail", volume=10)])
    link, numbering = listed.split("perhaps only the numbering differs: 1")
    assert "/c/Vie - T09.cbz" in link and "/c/Joe" not in link and "/c/Joe - T08" in numbering


def test_a_renamed_file_is_listed_where_it_is_now(tmp_path, capsys):
    listed = report(tmp_path, capsys, [entry("Vie - T09.cbz", now="Vie/Tome 10.cbz", series="Vie", title="Travail", volume=10)])
    assert "tome 10: Vie/Tome 10.cbz\n" in listed


def test_no_mismatch_says_so(tmp_path, capsys):
    assert report(tmp_path, capsys, [entry("/c/Vie - T09.cbz", series="Vie", title="Travail", volume=9)]).strip() == "0"
