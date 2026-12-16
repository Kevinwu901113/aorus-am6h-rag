"""One input review, a bounded evidence search and one reviewed generation."""
from time import perf_counter_ns as clock

from . import fields, gaps, missing
from .audit import Trace, masked_id
from .config import ARCH
from .gate import SentenceGate
from .streaming import ConservativeGate
from .generation import CONTROL, clean_query, fixed, messages
from .reconcile import finalize
from .router import Router
from .supplement import supplement
from .verification import calculate

_STYLE = (
    "\nStart your single-line reply with exactly one code, e.g. A| for supported facts. "
    "Use the pattern A|field: value; field: value; field: value. "
    "Always separate different fields with a semicolon. Preserve all conditions and units. "
    "Use English when the user asks in English. "
)


class Assistant:
    def __init__(self, engine, model):
        self.engine = engine
        self.model = model
        self.router = Router(engine._dense)

    def _select(self, question, trace):
        search = self.engine.search(question)
        extra = supplement(question, search["ids"], self.engine)
        ids = extra["ids"]
        if (len(ids) > ARCH.top_k + ARCH.max_extra or len(set(ids)) != len(ids)
                or not set(ids) <= set(search["after_ids"])):
            raise ValueError("Unexpected evidence set")
        selected, excluded = self.engine.admit(ids, extra["needed"])
        # The supplemental pass can visit the same excluded row. Log one
        # exclusion for that row, keeping the two scan counts separate.
        reject = {masked_id(r["id"]): r["reasons"] for r in search["rejected"] + extra["rejected"]}
        reject.update({r["id"]: r["reasons"] for r in excluded})
        trace.row.update(retrieval_ms=search["ms"], supplement_ms=extra["ms"],
                         filtered=len(reject), initial=search["ids"], added=extra["added"],
                         evidence=list(selected), scores=search["scores"])
        trace.record("admit" if selected else "insufficient", "manifest_and_variant",
                     allow_ids=list(selected), excluded_ids=list(reject), exclusion_reasons=reject,
                     scans=[search["filtered"], extra["filtered"]], pool=len(search["after_ids"]))
        return selected

    def _generate(self, question, selected, emit, trace):
        calc = calculate(question, selected)
        turns = messages(question, selected)
        if calc:
            turns[0]["content"] += (
                "\nDerived from the supplied excerpts and the user's conditions. "
                "Use the following verified calculation for the corresponding fields only. "
                "Also answer other requested fields separately. Preserve all conditions and units.\n"
                + calc["answer"])
        else:
            turns[0]["content"] += _STYLE
        pending_gap = (missing.hold(question, selected) or gaps.hold(question, selected))
        fact_hold = fields.hold(question, selected)
        trace.row["field_hold"] = fact_hold
        gate = ConservativeGate(question, selected, emit, hold=bool(calc) or pending_gap,
                                ordered=fact_hold, calculation=calc)
        if pending_gap:
            gate.hold_reason = "await_missing_attribute"
        live_ns = 0

        def probe(body):
            nonlocal live_ns
            start = clock()
            gate.probe(body)
            live_ns += clock() - start

        result = self.model.stream(turns, probe)
        if fact_hold and not gate.hold and not gate.writes:
            gate.hold_reason = "await_attribute_order"
        trace.row.update(calculation=bool(calc), last_body_ns=gate.last_body_ns, gap_hold=pending_gap,
                         finish=result["finish"], engine_end_ns=result.get("end_ns", clock()),
                         engine_first_ns=result.get("first_ns"), draft_ns=result.get("draft_ns"),
                         prompt=result["prompt"], completion=result["completion"])
        trace.record("generated" if result["finish"] == "stop" else "truncated", "single_grounded_call",
                     allow_ids=list(selected), calculation_ids=list(calc["sources"]) if calc else [],
                     live_review_ms=live_ns / 1e6, finish=result["finish"])
        start = clock()
        action, text, checks = finalize(question, selected, result, calc, gate.committed)
        trace.row.update(checks, review_action=action,
                         final_review_ms=(clock() - start) / 1e6)
        return gate, action, text

    def run(self, question, emit):
        trace = Trace()

        def send(frame):
            emit(frame)
            if frame["type"] == "delta":
                trace.sent += 1

        try:
            if (not isinstance(question, str) or not question.strip()
                    or len(question) > ARCH.max_chars or "\x00" in question):
                raise ValueError("Expected a non-empty AM6H question of at most 400 characters")
            policy, semantic = self.router.decide(question)
            trace.row['semantic'] = semantic
            action = policy["action"]
            if CONTROL.search(question):
                action = "refuse_injection"
            elif not clean_query(question):
                action = "clarify"
            trace.input(question, policy, action)
            if action != "allow":
                trace.skip_to("output", "input_blocked")
                trace.row["guard"] = "input"
            else:
                selected = self._select(question, trace)
                if not selected:
                    action = "insufficient"
                    trace.skip_to("output", "no_verified_evidence")
                    trace.row["guard"] = "no_verified_evidence"
            if action == "allow":
                gate, action, text = self._generate(question, selected, send, trace)
            else:
                gate = SentenceGate(question, {}, send, hold=True)
                text = fixed(action, question)
            partial = gate.finish(action, text)
            if isinstance(gate, ConservativeGate):
                trace.row["stream_checks"] = gate.decisions
            action = "partial" if partial else gate.final_action or action
            row = trace.row
            row.update(writes=gate.writes, hold_reason=gate.hold_reason, stop_reason=gate.stop_reason)
            trace.record(action, row["stop_reason"] or row.get("repair_guard") or row["guard"],
                         review=row.get("validation"), held=row["hold_reason"])
            trace.finish(action)
            send({"type": "done", "action": action, "partial": partial, "request_id": row["request_id"]})
            return row
        except Exception as exc:
            trace.failed(exc)
            raise
