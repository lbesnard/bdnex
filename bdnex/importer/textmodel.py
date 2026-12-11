"""A small language model that says how much a file name looks like an album's name: an optional second opinion for the matcher.

The word match (``Bedetheque.candidates``) cannot tell ``Bob Morane T71 L'oeil de l'Iguanodon`` from ``coria 1tt bob morane`` when
the words of the series are all it counts. A model trained on file names and the albums they were confirmed to be (``tools/text_model.py``)
reads the whole name: what is left of the series, the title, the volume. It is used to *take points away* from the candidates it finds unlike the
file name (:func:`bdnex.importer.matching.adjust_by_text_model`), never to add any, so it can reorder the choices and ask about more files, and
can never make a file apply unasked that did not before.

It runs on the CPU through ONNX (``pip install "bdnex[text-model]"``: onnxruntime and tokenizers) from a folder with ``model.onnx`` and ``tokenizer.json``
(``match.text_model``). Without the option, the folder, or the two packages, nothing changes: :func:`load` returns None and the matcher is the word match alone.
"""
from __future__ import annotations

import hashlib
import io
import logging
import os
import tarfile
import threading
import time
from typing import Optional

logger = logging.getLogger(__name__)

MAX_TOKENS = 48       # a file name or an album name is short; the longer ones are cut
CACHE_MAX = 200_000   # vectors of album names kept (a name is read once per run, whatever the number of files that look at it)


class TextModel:
    def __init__(self, folder: str):
        import numpy as np
        import onnxruntime
        from tokenizers import Tokenizer

        self._np = np
        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = 2  # a match is one short sentence: more threads cost more than they save
        options.log_severity_level = 3
        self._session = onnxruntime.InferenceSession(os.path.join(folder, "model.onnx"), options, providers=["CPUExecutionProvider"])
        self._tokenizer = Tokenizer.from_file(os.path.join(folder, "tokenizer.json"))
        self._tokenizer.enable_truncation(MAX_TOKENS)
        self._tokenizer.enable_padding()
        self._cache: dict[str, "object"] = {}
        self._pid = os.getpid()
        self._lock = threading.Lock()

    def vectors(self, texts: list[str]):
        """Unit vectors (one row per text)."""
        np = self._np
        encoded = self._tokenizer.encode_batch(list(texts))
        ids = np.array([e.ids for e in encoded], dtype=np.int64)
        mask = np.array([e.attention_mask for e in encoded], dtype=np.int64)
        return self._session.run(["vector"], {"input_ids": ids, "attention_mask": mask})[0]

    def similarities(self, query: str, names: list[str]) -> list[float]:
        """Cosine (about 0 to 1) of the file name with each album name."""
        with self._lock:
            missing = [n for n in dict.fromkeys(names) if n not in self._cache]
            if missing:
                if len(self._cache) > CACHE_MAX:
                    self._cache.clear()
                for name, vector in zip(missing, self.vectors(missing)):
                    self._cache[name] = vector
            wanted = self._cache
            q = self.vectors([query])[0]
            return [float(q @ wanted[n]) for n in names]


FILES = ("model.onnx", "tokenizer.json")
DOWNLOAD_MAX = 400 * 1024 * 1024   # bytes: the model is about 130 MB unpacked, 80 MB packed; a larger answer is not it
NO_DOWNLOAD_ENV = "BDNEX_NO_TEXT_MODEL_DOWNLOAD"  # the tests set it: nothing is downloaded behind a test's back
RETRY_AFTER = 3600                 # seconds between two tries after a failed download (a down server must not be asked at every command)


def _complete(folder: str) -> bool:
    return all(os.path.isfile(os.path.join(folder, name)) for name in FILES)


WORKER_MB = 700  # memory a worker process needs with the model (measured: the matcher 270 MB, the tokenizer 290, the session 140, the cache)


def wanted(match) -> bool:
    """The model will be used (set, and the packages are there): the pool of workers is sized for it."""
    return bool((match.text_model or "").strip()) and packages_installed()


def packages_installed() -> bool:
    import importlib.util

    return all(importlib.util.find_spec(name) is not None for name in ("onnxruntime", "tokenizers"))


def resolve(match, library_path: str, say=None) -> str:
    """The folder of the model for ``match.text_model``: a path as it is, or ``auto``: ``text-model`` beside the library (a Docker volume keeps it),
    downloaded once from ``match.text_model_url`` when it is not there, and only if the file is the one ``match.text_model_sha256`` names.
    "" when there is no model (not set, nowhere to get it from, the download failed): the matcher goes on without. Never raises."""
    chosen = (match.text_model or "").strip()
    if chosen != "auto":
        return os.path.expanduser(chosen)
    folder = os.path.join(os.path.dirname(os.path.abspath(os.path.expanduser(str(library_path)))), "text-model")
    if _complete(folder):
        return folder
    url, digest = (match.text_model_url or "").strip(), (match.text_model_sha256 or "").strip().lower()
    if not url or not digest or os.environ.get(NO_DOWNLOAD_ENV):
        return ""
    if not packages_installed():
        logger.debug("the language model is not downloaded: pip install \"bdnex[text-model]\" first")
        return ""  # 80 MB that could not be read
    marker = os.path.join(folder, ".failed")
    try:
        if os.path.exists(marker) and time.time() - os.path.getmtime(marker) < RETRY_AFTER:
            return ""
        if say:
            say("bdnex: downloading the language model that helps the matcher (about 80 MB, once)...")
        download(url, digest, folder)
        return folder
    except Exception as err:  # optional: the matcher goes on without it, and asks again in an hour
        logger.warning("the language model could not be downloaded (%s): the word match is used alone", err)
        try:
            os.makedirs(folder, exist_ok=True)
            open(marker, "w").close()
            os.utime(marker)
        except OSError:
            pass
        return ""


def download(url: str, sha256: str, folder: str) -> None:
    """Fetch the archive (``.tar.gz`` with ``model.onnx`` and ``tokenizer.json``), check its checksum, and keep only those two files. Raises when anything is wrong."""
    import requests

    if not url.startswith("https://"):
        raise ValueError("the address of the model must be https")
    digest, data = hashlib.sha256(), io.BytesIO()
    with requests.get(url, stream=True, timeout=(10, 60), headers={"User-Agent": "bdnex-text-model"}) as answer:
        answer.raise_for_status()
        for chunk in answer.iter_content(1024 * 1024):
            digest.update(chunk)
            data.write(chunk)
            if data.tell() > DOWNLOAD_MAX:
                raise ValueError("the answer is larger than a model can be")
    if digest.hexdigest() != sha256:
        raise ValueError("the downloaded file is not the one expected (checksum)")
    data.seek(0)
    os.makedirs(folder, exist_ok=True)
    with tarfile.open(fileobj=data, mode="r:gz") as archive:
        for name in FILES:  # by name, never by the paths the archive holds
            member = next((m for m in archive.getmembers() if m.isfile() and os.path.basename(m.name) == name), None)
            if member is None:
                raise ValueError(f"{name} is not in the archive")
            part = os.path.join(folder, name + ".part")
            with open(part, "wb") as out:
                out.write(archive.extractfile(member).read())
            os.replace(part, os.path.join(folder, name))
    marker = os.path.join(folder, ".failed")
    if os.path.exists(marker):
        os.remove(marker)


_LOADED: dict[tuple[str, int], Optional[TextModel]] = {}  # (folder, process): a session made before a fork is not used by the child
_LOAD_LOCK = threading.Lock()


def load(folder: str) -> Optional[TextModel]:
    """The model in ``folder``, or None (off, no such folder, a package missing, a broken file). Loaded once per process; never raises."""
    folder = os.path.expanduser(folder or "")
    if not folder:
        return None
    key = (folder, os.getpid())
    with _LOAD_LOCK:
        if key not in _LOADED:
            try:
                if not (os.path.isfile(os.path.join(folder, "model.onnx")) and os.path.isfile(os.path.join(folder, "tokenizer.json"))):
                    raise FileNotFoundError("model.onnx and tokenizer.json are not both in " + folder)
                _LOADED[key] = TextModel(folder)
            except Exception as err:  # optional: the matcher goes on without it
                logger.warning("match.text_model %s is not used: %s", folder, err)
                _LOADED[key] = None
        return _LOADED[key]


def release() -> bool:
    """Let go of the loaded model: about 450 MB that a server would otherwise hold until it is restarted, for work it only does during an import. The
    next :func:`load` reads it again (under a second). Whoever is using it keeps it until they are done. True when there was one."""
    with _LOAD_LOCK:
        held = [key for key, model in _LOADED.items() if model is not None]  # (a failure to load is kept: not tried, and warned about, again and again)
        for key in held:
            del _LOADED[key]
        return bool(held)
