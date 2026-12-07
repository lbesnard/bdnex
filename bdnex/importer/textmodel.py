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

import logging
import os
import threading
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
