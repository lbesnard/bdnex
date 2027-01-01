"""examples/plugins/bnf.py over records the catalogue really gave (shortened)."""
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from bdnex import net
from bdnex.config import build_settings
from bdnex.importer import registry
from bdnex.importer.source import SourceError

ARK = "ark:/12148/"
DOUCE = [("010", "a978-2-7459-7860-8"), ("101", "afre"), ("200", "aDouce France", "bTexte imprimé", "eces paysages qu'on aime"), ("210", "aToulouse", "cMilan et demi", "dDL 2016"),
         ("215", "a1 vol. (124 p.)"), ("700", "aCollado", "bJoël", "4070"), ("701", "aBabeau", "bCamille", "4070")]
SPANISH = [("101", "aspa", "cfre"), ("200", "aBlacksad", "h[1]", "iUn lugar entre las sombras"), ("214", "aBarcelona", "cNorma", "d2014"), ("461", "tBlacksad", "v1")]
TOME = [("010", "a978-2-205-21328-7"), ("101", "afre"), ("200", "aQuelque part entre les ombres"), ("214", "a[Paris]", "cDargaud", "dDL 2025"), ("214", "a91-Palaiseau", "cImpr. PPO graphic"),
        ("215", "a1 vol. (95 p.)"), ("461", "tBlacksad.", "v1"), ("700", "aDíaz Canales", "bJuan", "4070"), ("702", "aGuarnido", "bJuanjo", "4440"), ("702", "aX", "bY", "4730")]
NUMBERED = [("101", "afre"), ("200", "aLes Nains", "h3", "iAaron"), ("210", "cSoleil", "d2016")]


def answer(**records):
    def record(ark, fields):
        return f'<mxc:record id="{ARK}{ark}">' + "".join(
            f'<mxc:datafield tag="{tag}">' + "".join(f'<mxc:subfield code="{p[0]}">{p[1:]}</mxc:subfield>' for p in parts) + "</mxc:datafield>" for tag, *parts in fields) + "</mxc:record>"
    return ('<srw:searchRetrieveResponse xmlns:srw="http://www.loc.gov/zing/srw/" xmlns:mxc="info:lc/xmlns/marcxchange-v2">'
            + "".join(record(*item) for item in records.items()) + "</srw:searchRetrieveResponse>").encode()


@pytest.fixture
def bnf(monkeypatch, tmp_path):
    settings = build_settings({"config_version": 2, "library": str(tmp_path / "lib.sqlite")})[0]
    registry.plugins_folder().mkdir(parents=True)
    shutil.copy(Path(__file__).parents[2] / "examples" / "plugins" / "bnf.py", registry.plugins_folder())
    sources, problems = registry.load_address_sources(settings)
    assert not problems
    source = sources["bnf"]
    source.asked, source.says = [], answer()
    monkeypatch.setattr(net, "get", lambda url, **_: source.asked.append(url) or SimpleNamespace(status_code=200, content=source.says))
    return source


def test_a_book_found_by_its_words_is_read_without_another_request(bnf):
    bnf.says = answer(cb1q=DOUCE)
    hit, = bnf.search('Douce France : "Ces paysages" qu’on aime')
    assert (hit.label, hit.detail) == ("Douce France : ces paysages qu'on aime", "Collado, Joël; Babeau, Camille · Milan et demi · 2016") and bnf.claims(hit.address)
    album = bnf.album(hit.address, "a.cbr")
    assert len(bnf.asked) == 1 and "qu%27on" in bnf.asked[0] and bnf.asked[0].count("%22") == 4  # (the quotes of the question, none of the person's)
    assert (album.source_id, album.series, album.volume, album.isbn, album.pages, album.language, album.year) == ("cb1q", None, None, "978-2-7459-7860-8", 124, "fr", 2016)
    assert album.credits == {"Writer": ["Collado, Joël", "Babeau, Camille"]} and "cb1q" in album.cover_url


def test_a_volume_has_its_series_its_number_and_who_drew_it_and_the_french_edition_comes_first(bnf):
    bnf.says = answer(cb2s=SPANISH, cb3t=TOME, cb4n=NUMBERED)
    hits = bnf.search("Blacksad - T01 - Quelque part")
    assert "T01" not in bnf.asked[0]  # the catalogue has it in a field of its own
    assert [hit.label for hit in hits] == ["Blacksad - T01 - Quelque part entre les ombres", "Les Nains - T03 - Aaron", "Blacksad - T01 - Un lugar entre las sombras"]
    album = bnf.album(hits[0].address, "a.cbz")
    assert (album.title, album.series.name, album.volume, album.publisher) == ("Quelque part entre les ombres", "Blacksad", 1, "Dargaud")  # (not the printer)
    assert album.credits == {"Writer": ["Díaz Canales, Juan"], "Penciller": ["Guarnido, Juanjo"]}
    spanish = bnf.album(hits[2].address, "a.cbz")
    assert spanish.language is None and spanish.series.source_id == album.series.source_id  # one series


def test_a_pasted_address_is_asked_for_and_an_unknown_one_is_said(bnf):
    bnf.says = answer(cb3t=TOME)
    assert bnf.album("https://catalogue.bnf.fr/ark:/12148/cb3t", "a.cbz").volume == 1 and len(bnf.asked) == 1
    bnf.says = answer()
    with pytest.raises(SourceError, match="no such book"):
        bnf.album("https://catalogue.bnf.fr/ark:/12148/cb9z", "a.cbz")
    assert bnf.search(" - ") == [] and len(bnf.asked) == 2  # no word: nothing to ask
