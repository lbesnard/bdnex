"""Train the small language model of ``match.text_model`` from a library whose files you have checked, and export it.

The model learns, from the files you confirmed by hand (``bdnex review``: the ``checked`` mark), which album names a file name looks like. Three steps;
the first runs in bdnex's own environment, the other two need ``torch``, ``sentence-transformers`` and ``onnx`` (a scratch environment, never bdnex's:
``uv venv v && uv pip install -p v --index-url https://download.pytorch.org/whl/cpu torch && uv pip install -p v sentence-transformers onnx onnxscript``):

    # 1. pairs (file name -> album name), with what the matcher chose wrongly as the hard negative; --hold-out keeps a quarter of the series out to measure
    BDNEX_CONFIG=my.yaml uv run python tools/eval_matching.py run results.json --checked
    BDNEX_CONFIG=my.yaml uv run python tools/text_model.py pairs results.json pairs.json [--hold-out]
    # 2. train (about 3 passes: 15 minutes on 14 cores for 4,000 files) and save
    v/bin/python tools/text_model.py train pairs.json model/ [--base sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2]
    # 3. export to ONNX, int8: model.onnx + tokenizer.json, the folder ``match.text_model`` points to
    v/bin/python tools/text_model.py export model/ onnx/

``pairs.json`` holds your file names: keep it, and the trained model (which can remember them), out of the repository.
"""
import argparse
import json
import os
import random
import re
import sys
import zlib


def series_of(url: str) -> str:
    slug = re.sub(r"-\d+$", "", re.sub(r"^BD-", "", re.sub(r"\.html$", "", url.rsplit("/", 1)[-1])))
    return re.split(r"-Tome-\d", slug, maxsplit=1)[0].lower()


def make_pairs(results_path: str, out_path: str, hold_out: bool) -> None:
    from bdnex.importer.matching import model_query
    from bdnex.importer.registry import create_source, offline_settings
    from bdnex.library import Library
    from bdnex.ui import context

    settings = context.settings()
    with Library.for_settings(settings, readonly=True) as library:
        source = create_source(settings.source, library, offline_settings(settings))
        by_id = {c.source_id: c for c in source._load_index()}
    pairs, random_state = [], random.Random(1)
    for entry in json.load(open(results_path)):
        album = by_id.get(entry["album"])
        if album is None:
            continue
        wrong = [by_id[m[0]] for m in entry["matches"] if m[0] != entry["album"] and m[0] in by_id]
        negative = random_state.choice(wrong) if wrong else random_state.choice(list(by_id.values()))
        held = hold_out and zlib.crc32(series_of(album.url).encode()) % 4 == 0
        pairs.append({"query": model_query(entry["path"]), "positive": album.name, "negative": negative.name, "test": held})
    json.dump(pairs, open(out_path, "w"))
    print(f"{len(pairs)} pairs, {sum(p['test'] for p in pairs)} held out for testing", file=sys.stderr)


def train(pairs_path: str, out_dir: str, base: str, epochs: int) -> None:
    import torch
    from datasets import Dataset
    from sentence_transformers import SentenceTransformer, SentenceTransformerTrainer, SentenceTransformerTrainingArguments, losses
    from sentence_transformers.training_args import BatchSamplers

    pairs = [p for p in json.load(open(pairs_path)) if not p["test"]]
    torch.set_num_threads(os.cpu_count() or 4)
    model = SentenceTransformer(base, device="cpu")
    model.max_seq_length = 48
    args = SentenceTransformerTrainingArguments(output_dir=out_dir + ".run", num_train_epochs=epochs, per_device_train_batch_size=32, learning_rate=3e-5,
                                                warmup_ratio=0.1, batch_sampler=BatchSamplers.NO_DUPLICATES, save_strategy="no", report_to="none", use_cpu=True)
    data = Dataset.from_dict({"anchor": [p["query"] for p in pairs], "positive": [p["positive"] for p in pairs], "negative": [p["negative"] for p in pairs]})
    SentenceTransformerTrainer(model=model, args=args, train_dataset=data, loss=losses.MultipleNegativesRankingLoss(model)).train()
    model.save(out_dir)
    print(f"trained on {len(pairs)} pairs -> {out_dir}", file=sys.stderr)


def export(model_dir: str, out_dir: str) -> None:
    import torch
    from onnxruntime.quantization import QuantType, quantize_dynamic
    from sentence_transformers import SentenceTransformer

    os.makedirs(out_dir, exist_ok=True)
    model = SentenceTransformer(model_dir, device="cpu")
    transformer, tokenizer = model[0].auto_model.eval(), model.tokenizer

    class Wrapped(torch.nn.Module):  # the encoder, the mean over the words and the unit length: one input, one vector
        def __init__(self):
            super().__init__()
            self.transformer = transformer  # a submodule: kept in a closure its weights are exported as constants that need a gradient, and the export fails

        def forward(self, input_ids, attention_mask):
            hidden = self.transformer(input_ids=input_ids, attention_mask=attention_mask).last_hidden_state
            mask = attention_mask.unsqueeze(-1).to(hidden.dtype)
            return torch.nn.functional.normalize((hidden * mask).sum(1) / mask.sum(1).clamp(min=1e-9), dim=-1)

    sample = tokenizer(["le loup 3", "bob morane l oeil de l iguanodon"], padding=True, return_tensors="pt")
    full = os.path.join(out_dir, "full.onnx")
    torch.onnx.export(Wrapped(), (sample["input_ids"], sample["attention_mask"]), full, input_names=["input_ids", "attention_mask"], output_names=["vector"],
                      dynamic_axes={"input_ids": {0: "b", 1: "t"}, "attention_mask": {0: "b", 1: "t"}, "vector": {0: "b"}}, opset_version=17, dynamo=False)
    quantize_dynamic(full, os.path.join(out_dir, "model.onnx"), weight_type=QuantType.QInt8)
    os.remove(full)
    tokenizer.backend_tokenizer.save(os.path.join(out_dir, "tokenizer.json"))
    print({name: os.path.getsize(os.path.join(out_dir, name)) // 1024 // 1024 for name in os.listdir(out_dir)}, "MiB", file=sys.stderr)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="step", required=True)
    one = sub.add_parser("pairs")
    one.add_argument("results")
    one.add_argument("out")
    one.add_argument("--hold-out", action="store_true")
    two = sub.add_parser("train")
    two.add_argument("pairs")
    two.add_argument("out")
    two.add_argument("--base", default="sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2")
    two.add_argument("--epochs", type=int, default=3)
    three = sub.add_parser("export")
    three.add_argument("model")
    three.add_argument("out")
    args = parser.parse_args()
    if args.step == "pairs":
        make_pairs(args.results, args.out, args.hold_out)
    elif args.step == "train":
        train(args.pairs, args.out, args.base, args.epochs)
    else:
        export(args.model, args.out)


if __name__ == "__main__":
    main()
