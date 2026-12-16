"""Read-only overlap audit. No scores, predicted actions or examples enter the classifier."""
import json
from pathlib import Path
import unicodedata
from am6h.retrieval import clean
from training.fit import samples

BASE = Path(__file__).resolve().parents[1]


def norm(text):
    return "".join(c for c in unicodedata.normalize("NFKC",clean(text)).casefold() if c.isalnum())


def triples(t):
    return {t[i:i+3] for i in range(len(t)-2)}


def check():
    trained = [norm(t) for t in samples()]
    assert len(trained)==313
    bank = [triples(t) for t in trained]
    result = {"training":len(trained)}
    for filename in ["frozen","holdout"]:
        rows = list(map(json.loads,(BASE/"eval_v2"/(filename+".jsonl")).read_bytes().splitlines()))
        questions = [norm(r["question"]) for r in rows]
        nearest = []
        for q in questions:
            g = triples(q)
            nearest.append(max((len(g&y)/len(g|y) for y in bank if g|y),default=0))
        result[filename] = dict(n=len(rows),normalized_exact=sum(q in trained for q in questions),
                                max_char3_jaccard=round(max(nearest),5),
                                char3_jaccard_at_least_half=sum(m>=0.5 for m in nearest))
    return result


if __name__=="__main__":
    print(json.dumps(check(),indent=2))
