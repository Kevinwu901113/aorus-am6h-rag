"""Release reviewed facts as the model writes, leaving uncertain content for final review."""
import re
from time import perf_counter_ns
from types import SimpleNamespace

from . import fields, gaps, gate, generation, live, missing, stream_policy, support
from .validate_facts import norm, unsupported


CUE = re.compile(r"(?i)\d+(?:\.\d+)?\s*(?:ghz|mhz|hz|gb|tb|wh|w|kg|mm|nits?|hx|p)(?![a-z])|"
                 r"(?i:fhd|wqxga|pcie\s*gen\s*[45]|hdmi|displayport|gddr[67]|usb4|[1-9]\d{2,3}\s*[x×]\s*\d{3,4})|"
                 r"(?i:rtx\s*\d{4}(?:\s*ti)?|[bB][x-zX-Z]h|thunderbolt\s*[45]|"
                 r"hdmi\s*2\.1|microsd|uhs-ii|so-dimm|ddr5|wi-fi\s*[67]|oled|windows\s*11)")
LABEL = re.compile(r"(?i)(?:\b(?:cpu|gpu|vram|ram|ssd|battery|adapter|display|panel|keyboard|camera|webcam|"
                   r"processor|screen|resolution|weight|memory|storage|power supply|refresh rate)\b|"
                   r"電池|處理器|顯示卡|重量|螢幕|鍵盤|記憶體|變壓器|刷新率|解析度|更新率|攝影機|左側|右側)")
UNSAFE = re.compile(r"(?i)\b(?:if|unless|may|could|instead|unsupported|not|except|possibly)\b|"
                    r"推測|估計|不一定|沒有|未提供|不支援|無法|並非|假設|未列|應該|或許")
# Keep a complete subject and its constraining context in each independent unit.
CONT = re.compile(r"(?i)^(?:[（(+=]|[，,]?\s*(?:may\b|varies|depending|subject to|up to|with\b|"
                  r"only\b|actual\b|except|but\b|or\b|and\b|including|依|但|實際|由於|僅|最高|因|含|需|限|或|若))")


def source_plan(question, selected, docs):
    """Only use the two renderers used by the normal final answer checks."""
    if live._PRIVATE.search(question) or gate._RETRACT.search(question):
        return ""
    plan = live._binding(question, selected, docs)
    if plan:
        return plan
    # Do not guess what a draft repair would do. Accept only a projection
    # returned by the existing field review for an otherwise valid answer.
    seed = dict(answer="", action="answer", reason="no_conflict_found",
                flags=[], calc_used=False, changed=False)
    item = fields.review(question, selected, "answer", "", None, "", seed)
    return item["answer"] if item["reason"] == "bound_fields" else ""


def boundaries(plan):
    # e.g. "A. B." or an independent list of complete, typed values.
    for end in live._ends(plan):
        before, after = plan[:end].strip(), plan[end:].strip()
        if not after or CONT.match(after) or not before:
            continue
        if after.startswith((",", "，")) and not (CUE.search(after) or LABEL.search(after)
                or re.search(r"(?i)\d+\s*[x×]|n-key|microphone|wifi|bluetooth", after)):
            continue
        if re.search(r"(?:\bup to|[×=:+/]|最高|最大|支援|以及|依據)\s*$", before, re.I):
            continue
        yield end


def signal_for(signal, part):
    if not signal.strip() or len(signal.strip()) < 3 or re.search(r"\d\.?$", signal):
        return False
    for side in fields._SIDES.values():
        if re.search(side, part, re.I) and not re.search(side, signal, re.I):
            return False
    # Do not activate another SKU on a shared GPU label.
    model = re.findall(r"(?i)rtx\s*\d{4}(?:\s*ti)?|\bb[xyz]h\b", part)
    if model and not any(norm(m) in norm(signal) for m in model):
        return False
    typed = {norm(m[0]) for m in CUE.finditer(signal)}
    if typed & {norm(m[0]) for m in CUE.finditer(part)}:
        return True
    return bool(LABEL.search(signal) and
                any(re.search(c, signal, re.I) and re.search(c, part, re.I)
                    for c in live.TOPIC.values()))


class _UnitGate(gate.SentenceGate):
    """A verified prefix never authorizes or constrains a later edit to the draft."""
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.units = None
        self.enhanced = False
        self.next_offset = 0
        self.stopped = False

    def eligible(self, body):
        if (not self.bound or self.committed or self.stopped or
            self.hold_reason not in (None, "await_complete_fact") or
            live.MISSING.search(body) or live._PRIVATE.search(body) or
            gate.unsafe(body) or gate._RETRACT.search(body) or gate._GAP.search(body)
            or UNSAFE.search(body)):
            return False
        return True

    def approve(self, value):
        body = value.strip()
        return (bool(body) and gate.checked("A|" + body, self.question, list(self.selected))
                == ("answer", body, "protocol"))

    def extra(self, body):
        if not self.eligible(body):
            return
        signal = body[self.next_offset:]
        if not (LABEL.search(signal) or CUE.search(signal)):
            return
        if self.units is None:
            self.plan = source_plan(self.question, self.selected, self.docs)
            self.units = list(boundaries(self.plan)) if self.plan and self.approve(self.plan) else []
        if not self.units:
            return
        end = self.units[0]
        piece = self.plan[len(self.bound.prefix):end]
        if not signal_for(signal, piece):
            return
        if unsupported(norm(body), self.bound.evidence, norm(self.question)):
            return
        # Check both the whole draft so far and exactly what the user would see.
        if not all(self.approve(z) for z in (body, self.plan[:end], piece)):
            return
        self.bound.prefix = self.plan[:end]
        self.enhanced = True
        self.units.pop(0)
        self.next_offset = len(body)
        self.hold_reason = None
        self.write(piece, "unit")

    def write(self, text, stage):
        # Keep the original bound-prefix mechanism. finalize() must run
        # independently and the final result must contain this exact prefix.
        super().write(text, "bound" if stage == "unit" else stage)
        if stage == "unit":
            self.writes[-1]["stage"] = "unit"

    def probe(self, draft):
        match = gate._ANSWER.match(draft)
        body = draft[match.end():] if match else ""
        if self.enhanced:
            if self._last_draft == draft:
                return
            if not draft.startswith(self._last_draft) or not match or not self.eligible(body):
                self.stopped = True
            self._last_draft = draft
            self.last_body_ns = perf_counter_ns()
            if not self.stopped:
                self.extra(body)
            return
        # Keep all existing safety waits, including unresolved attributes,
        # dependent comparisons and calculations. Try an independent projection
        # only when the old gate has not committed any text yet.
        super().probe(draft)
        if body and not self.writes:
            self.extra(body)


class _WaitForReview(Exception):
    """Cancel a proposed write before its first byte leaves the gate."""


_FIRST_END = re.compile(r"[；;。]|[,，](?!\d)|\.(?=\s)")


def _compact(text):
    return re.sub(r"\s+", "", text.casefold())


class ConservativeGate(_UnitGate):
    """Per-request state only. Never inspect future frames or change a released prefix."""

    def __init__(self, question, selected, emit, hold=False, ordered=False, calculation=None):
        super().__init__(question, selected, emit, hold, ordered)
        self.records = support.fields(self.docs) if selected else {}
        self.calculation = calculation
        self.decisions = []
        self.examined = False
        self.suspended = False
        if selected and (reasons := stream_policy.risk(question)):
            self.suspended = True
            self.hold_reason = "risk_review"
            self.decisions.append(["hold_R", reasons])

    def probe(self, draft):
        if self.suspended:
            if self._last_draft != draft:
                self.last_body_ns = perf_counter_ns()
                self._last_draft = draft
        else:
            previous = self.bound.prefix if self.bound else ""
            try:
                super().probe(draft)
            except _WaitForReview:
                # The renderer advances its cursor before requesting a write.
                if self.bound:
                    self.bound.prefix = previous
                self.suspended = True

        # Only try one extra first fact when the usual sentence/field path must wait.
        if (self.examined or self.writes or not draft.startswith("A|")
                or self.hold_reason not in ("await_complete_fact", "hold_Q",
                                            "await_calculation", "await_full_context")
                or (self.suspended and self.hold_reason != "hold_Q")
                or not _FIRST_END.search(draft)):
            return
        self.examined = True
        pick = self._first_fact(draft[2:].strip())
        if not pick:
            return
        method, prefix = pick
        if not self.bound:
            # Calculations have no live field cursor. Only finish() reads this prefix.
            self.bound = SimpleNamespace(prefix="")
        if self.committed or self.bound.prefix:
            return
        self.suspended = True
        self.bound.prefix = prefix
        try:
            self.write(prefix, "bound")
        except _WaitForReview:
            self.bound.prefix = ""
            return
        self.decisions.append(["extra_first", method, len(draft)])

    def _first_fact(self, body):
        q, sel = self.question, self.selected
        wanted, unknown = gate.targets(gate.review_question(q), self.docs)
        if (live._PRIVATE.search(q) or gate._RETRACT.search(q) or unknown or not wanted
                or missing.hold(q, sel) or gaps.hold(q, sel)
                or support.conflict(norm(q), support.fields(wanted))):
            return
        cut = _FIRST_END.search(body)
        if not cut:
            return
        unit = body[:cut.start()].strip()
        if (not self.approve(unit) or not self.approve(body) or gate._GAP.search(body)
                or live.MISSING.search(body) or live._PRIVATE.search(body)
                or gate._RETRACT.search(body) or UNSAFE.search(body)
                or unit.count("(") != unit.count(")")):
            return
        plan = self.calculation["answer"] if self.calculation else source_plan(q, sel, self.docs)
        ends = list(boundaries(plan))
        if not ends or not self.approve(plan):
            return
        first = plan[:ends[0]]
        held = set(stream_policy.qualifiers(first, self.records))
        # Agreement with the full approved fact, or its labelled value with a complete unit.
        if not held and self.approve(first) and (
                _compact(first) == _compact(unit) or
                (_compact(first.split(": ", 1)[-1]) == _compact(unit) and not re.search(r"\d$", first))):
            return ("计算首项同文" if self.calculation else "来源首项同文", first)
        # A quantity alone does not establish which property the user requested.
        if held and not self.calculation and len(wanted) > 1:
            owner, _ = gate.targets(unit, self.docs)
            values = gate.quantities(unit)
            if set(owner) == held and values and values <= gate.quantities(first):
                for end in ends[1:]:
                    prefix = plan[:end]
                    if (not stream_policy.qualifiers(prefix, self.records)
                            and self.approve(prefix) and prefix.endswith(("。", "."))):
                        return "同源限定合并", prefix

    def write(self, text, stage):
        if stage in {"sentence", "unit", "bound"} and text:
            span = self.committed + text if stage == "sentence" else self.bound.prefix
            if needed := stream_policy.qualifiers(span, self.records):
                self.decisions.append(["hold_Q", sorted(needed)])
                self.hold_reason = "hold_Q"
                raise _WaitForReview()
        super().write(text, stage)

    def finish(self, action, text):
        if self.selected and action == "answer" and (needed := stream_policy.qualifiers(text, self.records)):
            en = generation.locale(self.question) == "en"
            notes = dict.fromkeys(val if en else self.records[k]["qualifier"] for k, val in needed.items())
            suffix = " ".join(t for t in notes if t)
            separator = " " if text.endswith(("。", ".")) else ". " if en else "。"
            proposed = text + separator + suffix
            if suffix and self.approve(proposed):
                self.decisions.append(["qualify_Q", sorted(needed)])
                text = proposed
            else:
                self.decisions.append(["reject_Q", sorted(needed)])
                action = "insufficient"
                text = generation.fixed(action, self.question)
        return super().finish(action, text)
