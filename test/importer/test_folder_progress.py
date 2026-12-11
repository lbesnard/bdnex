from bdnex.importer.session import ImportSession


def test_a_big_folder_says_how_far_its_matching_is():
    """All the files of a folder are matched before the first one is decided: without a word the run looked stuck on file 1."""
    session = ImportSession.__new__(ImportSession)
    said = []
    session.progress = said.append
    group = [f"/comics/inbox/{i:02d}.cbz" for i in range(25)]
    ready: dict = {}
    session._read_folder(iter((path, []) for path in group), ready, group)
    assert set(ready) == set(group)
    assert "25 files" in said[0] and said[1:] == ["  ... 10/25", "  ... 20/25"]


def test_a_small_folder_says_nothing():
    session = ImportSession.__new__(ImportSession)
    session.progress = lambda text: (_ for _ in ()).throw(AssertionError(text))
    ready: dict = {}
    session._read_folder(iter([("a", [])]), ready, ["a"])
    assert ready == {"a": []}
