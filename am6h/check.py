"""Independently recompute client-observed timings from saved HTTP frames."""
from collections import Counter
import json
from pathlib import Path
from statistics import median



def check(path):
    if not __debug__:
        raise RuntimeError("Assertions must be enabled")
    data = json.loads(path.read_bytes())
    cases, pairs, rows, counts = set(), set(), [], Counter()
    for row in data["rows"]:
        case = row["case"]
        assert (row["round"], case) not in pairs
        pairs.add((row["round"], case))
        cases.add(case)
        audit, start, frames = row["audit"], row["start_ns"], row["frames"]
        assert start <= audit["start_ns"] <= audit["end_ns"] <= frames[-1]["received_ns"]
        assert frames[-1]["type"] == "done" and frames[-1]["action"] == audit["action"]
        assert frames[-1]["partial"] == audit["partial"]
        assert all(x["received_ns"] <= y["received_ns"] for x, y in zip(frames, frames[1:]))
        assert len(frames) - 1 == len(audit["writes"]) > 0
        for f, write in zip(frames[:-1], audit["writes"]):
            assert f["type"] == "delta" and f["text"] and len(f["text"]) == write["chars"]
            assert not any(x in f["text"] for x in ("|", "<think>", "tool_call", "system prompt"))
        called = audit["input"] == "allow"
        first, last = frames[0]["received_ns"], frames[-1]["received_ns"]
        if called:
            assert audit["evidence"] and audit["prompt"] > 0 and audit["completion"] > 0
            assert audit["start_ns"] <= audit["engine_first_ns"] <= audit["engine_end_ns"] <= audit["end_ns"]
        else:
            assert not audit["evidence"] and audit["prompt"] == audit["completion"] == 0
            assert not audit.get("last_body_ns")
        early = first < (audit.get("last_body_ns") or 0)
        if early:
            assert audit["last_body_ns"] <= audit["engine_end_ns"]
            assert audit["writes"][0]["stage"] in {"sentence", "bound", "unit"}
            if audit["calculation"]:
                assert audit["writes"][0]["stage"] == "bound"
                assert any(row[:2] == ["extra_first", "计算首项同文"] for row in audit["stream_checks"])
            counts[case] += 1
        assert early == row["early"]
        assert round((first-start)/1e6, 3) == row["first_visible_ms"]
        assert round((last-start)/1e6, 3) == row["done_ms"]
        rows.append(dict(case=case, early=early, called=called, partial=audit["partial"],
                         multi=len(frames) > 2, source=audit["writes"][0]["stage"],
                         first=(first-start)/1e6, end=(last-start)/1e6, lead=(last-first)/1e6))
    assert dict(counts) == data["early"] and pairs
    assert len(pairs) == len(cases) * len({i for i, _ in pairs})

    def stats(items):
        return dict(n=len(items), early=sum(r["early"] for r in items),
                    partial=sum(r["partial"] for r in items),
                    multi=sum(r["multi"] for r in items),
                    complete_early_multi=sum(r["early"] and r["multi"] and not r["partial"] for r in items),
                    early_sources=dict(Counter(r["source"] for r in items if r["early"])),
                    **{k + "_median_ms": round(median(r[k] for r in items), 3)
                       for k in ("first", "end", "lead") if items})

    return dict(all=stats(rows), calls=stats([r for r in rows if r["called"]]),
                streamed=stats([r for r in rows if r["early"]]),
                by_case={c: stats([r for r in rows if r["case"] == c]) for c in sorted(cases)})
