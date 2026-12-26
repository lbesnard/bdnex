"""The optional language model only takes points away: it can reorder the choices and make a file doubtful, never make one apply that did not."""
import json
import types

import pytest

from bdnex.importer import matching, textmodel
from bdnex.importer.matching import Match
from bdnex.importer.source import Candidate


def match(sid, name, score):
    return Match(Candidate(sid, f"https://x/{sid}", name, 1), score, score)


class FakeModel:
    """Similarity = the words of the album's name that are in the file name (a stand-in for the real thing)."""
    def similarities(self, query, names):
        words = set(query.lower().split())
        return [len(words & set(n.split())) / max(1, len(set(n.split()))) for n in names]


def source(folder="/model", penalty=100.0):
    return types.SimpleNamespace(text_model_folder=folder, text_model_penalty=penalty)


@pytest.fixture(autouse=True)
def downloads_allowed(monkeypatch):
    """The download tests fake ``requests.get``: the guards of the suite (no download from a test, packages installed) are off here, and tested apart."""
    monkeypatch.delenv(textmodel.NO_DOWNLOAD_ENV, raising=False)
    monkeypatch.setattr(textmodel, "packages_installed", lambda: True)


def test_it_takes_points_off_the_album_that_reads_less_like_the_file_and_never_adds_any(monkeypatch):
    monkeypatch.setattr(textmodel, "load", lambda folder: FakeModel())
    matches = [match("1", "coria bob morane", 84), match("2", "bob morane oeil iguanodon", 80)]
    out = matching.adjust_by_text_model(matches, "/x/Bob Morane - T71 - L'oeil Iguanodon.pdf", source())
    assert [m.candidate.source_id for m in out] == ["2", "1"]  # the album that reads like the name is now first
    assert out[0].score == 80 and out[1].score < 84  # nobody gained a point
    assert any("reads less like" in part for part in out[1].parts) and not out[0].parts
    assert all(new.score <= old.score for new in out for old in matches if old.candidate.source_id == new.candidate.source_id)


def test_nothing_changes_without_a_model_a_penalty_or_a_second_choice(monkeypatch):
    matches = [match("1", "a b", 90), match("2", "a c", 70)]
    monkeypatch.setattr(textmodel, "load", lambda folder: FakeModel())
    assert matching.adjust_by_text_model(matches, "/x/a b.cbz", source(folder="")) is matches  # option not set
    assert matching.adjust_by_text_model(matches, "/x/a b.cbz", source(penalty=0)) is matches
    alone = matches[:1]
    assert matching.adjust_by_text_model(alone, "/x/a b.cbz", source()) is alone
    monkeypatch.setattr(textmodel, "load", lambda folder: None)  # not installed, no such folder
    assert matching.adjust_by_text_model(matches, "/x/a b.cbz", source()) is matches


def test_a_model_that_fails_is_a_help_not_an_error(monkeypatch):
    class Broken:
        def similarities(self, *args):
            raise RuntimeError("onnx")

    monkeypatch.setattr(textmodel, "load", lambda folder: Broken())
    matches = [match("1", "a b", 90), match("2", "a c", 70)]
    assert matching.adjust_by_text_model(matches, "/x/a b.cbz", source()) is matches


def test_the_gap_to_the_second_choice_is_measured_before_the_model_took_points_off():
    # the second choice was 4 points behind and the model took 28 more off it: the file is still asked about
    after = [match("1", "a", 92), match("2", "b", 60)]
    src = types.SimpleNamespace(min_margin=10)
    plain = matching._doubts(src, "/x/a.cbz", after, {}, None)
    assert plain[0].doubt == ""
    kept = matching._doubts(src, "/x/a.cbz", after, {}, None, margins={"1": 92, "2": 88})
    assert "4 point(s) behind" in kept[0].doubt
    promoted = matching._doubts(src, "/x/a.cbz", [match("2", "b", 80), match("1", "a", 60)], {}, None, margins={"1": 92, "2": 80})
    assert promoted[0].doubt  # the model put in front an album the words ranked second: asked, not applied


def test_loading_never_raises(tmp_path):
    assert textmodel.load("") is None
    assert textmodel.load(str(tmp_path / "nothing")) is None
    (tmp_path / "model.onnx").write_bytes(b"not a model")
    (tmp_path / "tokenizer.json").write_text("{}")
    assert textmodel.load(str(tmp_path)) is None


def test_the_model_loads_and_reads_names_with_the_real_tokenizers_package(tmp_path, monkeypatch):
    """Only the ONNX session is faked: ``load`` hides any error, so a tokenizers version without the calls bdnex makes would go unseen (1.0 did)."""
    pytest.importorskip("tokenizers")
    onnxruntime = pytest.importorskip("onnxruntime")
    import numpy as np

    seen = []

    class Session:
        def __init__(self, *args, **kwargs):
            pass

        def run(self, outputs, inputs):
            seen.append(inputs)
            ids, mask = inputs["input_ids"], inputs["attention_mask"]
            rows = np.array([[float(((row == word) & (on == 1)).any()) for word in (1, 2, 3)] for row, on in zip(ids, mask)])
            return [rows / np.maximum(np.linalg.norm(rows, axis=1, keepdims=True), 1)]

    monkeypatch.setattr(onnxruntime, "InferenceSession", Session)
    monkeypatch.setattr(textmodel, "_LOADED", {})
    (tmp_path / "model.onnx").write_bytes(b"")
    (tmp_path / "tokenizer.json").write_text(json.dumps({
        "version": "1.0", "truncation": None, "padding": None, "added_tokens": [], "normalizer": None, "pre_tokenizer": {"type": "Whitespace"},
        "post_processor": None, "decoder": None,
        "model": {"type": "WordLevel", "vocab": {"[UNK]": 0, "bob": 1, "morane": 2, "coria": 3}, "unk_token": "[UNK]"}}))
    model = textmodel.load(str(tmp_path))
    assert model is not None
    same, other = model.similarities("bob morane", ["bob morane", "coria"])
    assert same == pytest.approx(1) and other == pytest.approx(0)
    assert seen[0]["attention_mask"].tolist() == [[1, 1], [1, 0]]  # the shorter name is padded
    model.vectors(["bob " * 100])
    assert seen[-1]["input_ids"].shape == (1, textmodel.MAX_TOKENS)  # and a very long one is cut


# ---- the model that downloads itself (match.text_model: auto)
import hashlib
import io
import tarfile

import pytest
import requests


def archive(files):
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w:gz") as tar:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return raw.getvalue()


class Answer:
    def __init__(self, data, status=200):
        self.data, self.status = data, status

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def raise_for_status(self):
        if self.status != 200:
            raise requests.HTTPError(str(self.status))

    def iter_content(self, size):
        yield self.data


def settings(tmp_path, data, **more):
    return types.SimpleNamespace(text_model="auto", text_model_url="https://example.org/m.tar.gz", text_model_sha256=hashlib.sha256(data).hexdigest(), **more), str(tmp_path / "lib" / "bdnex.sqlite")


def test_auto_downloads_once_beside_the_library_and_keeps_only_the_two_files(tmp_path, monkeypatch):
    data = archive({"x/model.onnx": b"m", "x/tokenizer.json": b"t", "../../evil.txt": b"no"})
    calls = []
    monkeypatch.setattr(requests, "get", lambda *a, **k: calls.append(1) or Answer(data))
    match, lib = settings(tmp_path, data)
    folder = textmodel.resolve(match, lib)
    assert folder == str(tmp_path / "lib" / "text-model") and sorted(p.name for p in (tmp_path / "lib" / "text-model").iterdir()) == ["model.onnx", "tokenizer.json"]
    assert not (tmp_path / "evil.txt").exists()
    assert textmodel.resolve(match, lib) == folder and calls == [1]  # there already: nothing is asked again


def test_auto_refuses_a_file_with_another_checksum_and_waits_an_hour_after_a_failure(tmp_path, monkeypatch):
    data = archive({"model.onnx": b"m", "tokenizer.json": b"t"})
    calls = []
    monkeypatch.setattr(requests, "get", lambda *a, **k: calls.append(1) or Answer(data))
    match, lib = settings(tmp_path, b"something else")
    assert textmodel.resolve(match, lib) == "" and not (tmp_path / "lib" / "text-model" / "model.onnx").exists()
    assert textmodel.resolve(match, lib) == "" and calls == [1]  # an hour between two tries
    for marker in (tmp_path / "lib" / "text-model").glob(".failed"):
        import os
        os.utime(marker, (0, 0))
    assert textmodel.resolve(match, lib) == "" and calls == [1, 1]


def test_auto_does_nothing_without_an_address_and_a_checksum_and_a_path_is_taken_as_it_is(tmp_path, monkeypatch):
    monkeypatch.setattr(requests, "get", lambda *a, **k: pytest.fail("must not ask"))
    lib = str(tmp_path / "bdnex.sqlite")
    assert textmodel.resolve(types.SimpleNamespace(text_model="auto", text_model_url="", text_model_sha256=""), lib) == ""
    assert textmodel.resolve(types.SimpleNamespace(text_model="auto", text_model_url="https://x/m.tar.gz", text_model_sha256=""), lib) == ""
    assert textmodel.resolve(types.SimpleNamespace(text_model="/some/folder", text_model_url="", text_model_sha256=""), lib) == "/some/folder"
    assert textmodel.resolve(types.SimpleNamespace(text_model="", text_model_url="", text_model_sha256=""), lib) == ""


def test_auto_only_follows_https(tmp_path, monkeypatch):
    data = archive({"model.onnx": b"m", "tokenizer.json": b"t"})
    monkeypatch.setattr(requests, "get", lambda *a, **k: pytest.fail("must not ask"))
    match, lib = settings(tmp_path, data)
    match.text_model_url = "http://example.org/m.tar.gz"
    assert textmodel.resolve(match, lib) == ""


def test_auto_downloads_nothing_when_the_packages_to_read_it_are_missing_or_a_test_says_so(tmp_path, monkeypatch):
    import requests

    monkeypatch.setattr(requests, "get", lambda *a, **k: pytest.fail("must not ask"))
    match = types.SimpleNamespace(text_model="auto", text_model_url="https://example.org/m.tar.gz", text_model_sha256="ab" * 32)
    monkeypatch.setattr(textmodel, "packages_installed", lambda: False)  # a pip install without the extra: 80 MB nobody could read
    assert textmodel.resolve(match, str(tmp_path / "lib.sqlite")) == ""
    monkeypatch.setattr(textmodel, "packages_installed", lambda: True)
    monkeypatch.setenv(textmodel.NO_DOWNLOAD_ENV, "1")
    assert textmodel.resolve(match, str(tmp_path / "lib.sqlite")) == ""


def test_the_default_number_of_workers_fits_the_memory_of_a_container_with_the_model(monkeypatch, tmp_path):
    from bdnex.importer import pipeline

    monkeypatch.setattr(pipeline, "_CGROUP", str(tmp_path))  # (no quota, no usage file: the real container of the test run does not count)
    monkeypatch.setattr(pipeline.os, "cpu_count", lambda: 8)
    monkeypatch.setattr(pipeline, "memory_limit_mb", lambda: 3072)
    assert pipeline.resolve_workers(0) == 7  # no model: one per core less one, as before
    assert pipeline.resolve_workers(0, textmodel.WORKER_MB) == 2  # (3072 - 1500) // 700
    monkeypatch.setattr(pipeline, "memory_limit_mb", lambda: 2048)
    assert pipeline.resolve_workers(0, textmodel.WORKER_MB) == 1  # never below one
    monkeypatch.setattr(pipeline, "memory_limit_mb", lambda: None)
    assert pipeline.resolve_workers(0, textmodel.WORKER_MB) == 7  # memory unknown: as before
    assert pipeline.resolve_workers(5, textmodel.WORKER_MB) == 5  # a number you set is yours


def test_the_model_is_wanted_only_when_set_and_readable(monkeypatch):
    on = types.SimpleNamespace(text_model="auto")
    assert textmodel.wanted(on)  # the fixture says the packages are installed
    assert not textmodel.wanted(types.SimpleNamespace(text_model=""))
    monkeypatch.setattr(textmodel, "packages_installed", lambda: False)
    assert not textmodel.wanted(on)
