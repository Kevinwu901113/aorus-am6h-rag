"""Rebuild and verify the input classifier on CPU. Never called by the assistant."""
import argparse
from collections import Counter
import json
from pathlib import Path

import numpy as np

from am6h.config import ARCH, DATA, E5
from am6h.retrieval import _E5Index, clean
from am6h.semantic import ACTION, CLASSES, HEAD_SHA256, _unit, accepted, parameters, rank
from am6h.source import require, sha

HERE = Path(__file__).resolve().parent
TRAIN = (HERE / "control.tsv", HERE / "product.tsv", HERE / "prototypes.jsonl",
         DATA / "moderation/intents.jsonl")
CODES = {v: k for k, v in ACTION.items()} | dict(answer="A", insufficient="A")
RIDGE = 0.4


def samples():
    """Preserve the order of first occurrence after retrieval normalization."""
    labels = {}
    for path in TRAIN:
        for line in path.read_text("utf-8-sig").splitlines():
            if path.suffix == ".tsv":
                code, question = line.split("\t")
                if code == "M":
                    code = "A"  # Missing product details still need retrieval.
            else:
                row = json.loads(line)
                action = row.get("action", row.get("expected_action"))
                if action == "clarify":
                    continue
                code, question = CODES[action], row["question"]
            text = clean(question)
            require(text and code in ACTION and labels.setdefault(text, code) == code,
                    "Conflicting or invalid development sample")
    return labels


def fit(encoder, sources):
    sample = samples()
    x = np.asarray([encoder.vector("query: " + q)[0] for q in sample], dtype=np.float64)
    labels = list(sample.values())
    y = np.eye(len(ACTION))[[CLASSES.index(k) for k in labels]]
    center = x.mean(0)
    features = np.column_stack((_unit(x - center), np.ones(len(x))))
    gram = features @ features.T
    inverse = np.linalg.inv(gram + RIDGE * np.eye(len(x)))
    alpha = inverse @ y
    weights = features.T @ alpha

    # PRESS leave-one-out scores keep the same unlabeled centering transform.
    predictions = [rank(row) for row in y - alpha / np.diag(inverse)[:, None]]

    def outcomes(gap_min):
        blocked = [(pred, truth) for (pred, score, gap), truth in zip(predictions, labels, strict=True)
                   if accepted(pred, score, gap, gap_min)]
        return dict(blocked=len(blocked), hit=sum(p == t for p, t in blocked),
                    false=sum(t == "A" for _, t in blocked))

    # At most one false block per 100 allowed examples. 10 disables semantic blocks.
    thresholds = [i / 100 for i in range(10, 81, 2)] + [10.]
    threshold = next(t for t in thresholds if outcomes(t)["false"] <= labels.count("A") // 100)
    info = dict(counts=dict(Counter(labels)), threshold=threshold, press=outcomes(threshold),
                ridge=RIDGE, bytes=weights.nbytes + center.nbytes)
    return dict(embedding=ARCH.embedding, revision=ARCH.e5_revision, sources=sources, info=info,
                center=center.tolist(), weights=weights.tolist())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, help="Optional fresh file for the reconstructed parameters")
    args = parser.parse_args()
    expected = parameters()
    sources = {path.name: sha(path.read_bytes()) for path in TRAIN}
    require(sources == expected["sources"], "Training source checksum mismatch")
    rebuilt = fit(_E5Index({}, E5), sources)
    blob = (json.dumps(rebuilt, ensure_ascii=False, separators=(",", ":")) + "\n").encode()
    if args.out:
        with args.out.open("xb") as handle:
            handle.write(blob)
    print(json.dumps(dict(sha256=sha(blob), exact=sha(blob) == HEAD_SHA256, **rebuilt["info"])))
    require(rebuilt["info"] == expected["info"], "Changed classifier settings or calibration")
    for key in ("center", "weights"):
        np.testing.assert_allclose(rebuilt[key], expected[key], rtol=1e-6, atol=1e-7)


if __name__ == "__main__":
    main()
