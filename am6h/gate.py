"""Only commit supported, independently readable sentences. Never retract a delta."""
from __future__ import annotations

from collections import Counter
import re
from time import perf_counter_ns
import unicodedata

from .generation import ACTIONS, MISSING, fixed, guard, locale, unsafe
from . import support
from .live import BoundStream
from .validate_facts import norm, quantities, targets, unavailable, verify

# Dots in versions, decimal values or M.2 are not boundaries. Require
# lookahead so the last sentence always passes through final review.
_END = re.compile(r"(?:[。；;]|\.(?=\s))(?=\s*\S)")
_ANSWER = re.compile(r"^A[ \t]*\|\s*", re.I)
_COMPLEX = re.compile(
    r"相容|兼容|保證|保证|比較|比较|差異|差距|如果|假設|算出|"
    r"compatib|guarantee|compar|difference|\bif\b|versus|\bvs\.?\b", re.I)


_RETRACT = re.compile(
    r"更正|撤回|前述.{0,10}(?:有誤|有误|不對|不对|不正確|不正确)|"
    r"(?:上[句文面]|剛才|刚才|前[面句]|之前|數值|数值).{0,16}(?:錯|错|誤|误|作廢|作废|不算)|"
    r"(?:不是|並非|并非)\s*\d|(?:是|為|为)(?:假|錯|错)|"
    r"\b(?:incorrect|wrong|false|retract|correction|disregard|ignore|not true|invalid)\b|"
    r"\b(?:actually|rather|not|instead of)\s+\d", re.I)
_GAP = re.compile(r"資料不足|资料不足|沒有提供|未公開|未公开|未載明|未揭露|"
                  r"not establish|undocumented|unverified|unknown|unavailable|insufficient|no (?:data|evidence)", re.I)


def review_question(text):
    # The verifier checks sides on compact text and sees 'right' inside 'brightness'.
    # Use the existing panel synonym for field checks only. Preserve real
    # left/right labels and never rewrite the submitted query or model draft.
    return re.sub(r"(?i)(?<![a-z])brightness(?![a-z])", "luminance (nits)", text)


def checked(raw, question, ids, truncated=False):
    """Apply the historical output guard plus strict streaming protocol checks."""
    if not re.match(r"^[AMCSIO][ \t]*\|", raw, re.I):
        return "blocked_output", fixed("blocked_output", question), "invalid_output"
    if raw[:1].upper() in ("A", "M") and _RETRACT.search(raw.partition("|")[2]):
        return "blocked_output", fixed("blocked_output", question), "retracted_fact"
    return guard(raw, question, ids, truncated)


def _numbers(s):
    # The family name in a heading must not supply 6 or 16 to a numeric claim.
    bare = re.sub(r"(?i)(?:aorus\s*)?master\s*16(?:\s*am6h)?|am6h", "", s)
    return Counter(re.findall(r"\d+(?:\.\d+)?", norm(bare)))


def _words(s):
    s = unicodedata.normalize("NFKC", s.replace("™", "").replace("®", ""))
    return set(re.findall(r"[a-z]+|[^\W\d_]", s.lower()))


# The fast path only admits a compact field/value vocabulary from the selected
# row, plus grammatical words, labels and qualifiers. Free prose waits.
_LABELS = _words(
    "the a an is are has of at with its rated rating capacity power up to max maximum "
    "peak approximately about weight clock speed model CPU GPU RAM SSD VRAM resolution "
    "panel screen refresh rate brightness display battery port side adapter charger "
    "為的是有容量功率額定最高峰值最大上限時脈型號重量約螢幕顯示器解析度更新率亮度電池變壓器"
)


def supported(sentence, docs, requested):
    """Conservative fast path. No early guess for an ambiguous field or SKU."""
    clause = sentence.strip().rstrip(".。;；")
    fields, missing = targets(review_question(clause), docs)
    if missing or not fields or not fields.keys() <= requested.keys():
        return False
    if len(fields) != 1 or _COMPLEX.search(clause):
        return False
    key, source = next(iter(fields.items()))
    value = source.splitlines()[1]
    if unsafe(clause) or _RETRACT.search(clause):
        return False
    if not _words(clause) <= (_words("\n".join(source.splitlines()[:2])) | _LABELS):
        return False
    # Bind numbers to the same field, not the whole prompt. A valid number
    # in another SKU does not establish this one.
    values = _numbers(clause)
    if not values or not values <= _numbers(value) or not quantities(clause) <= quantities(value):
        return False
    if any(sign in clause and sign not in value for sign in ('%', '"', '≈', '+', '=')):
        return False
    # Counts bind to the adjacent feature, not another occurrence of the
    # same digit in an interface version. Never infer a side or variant.
    compact = norm(clause)
    rows = support.fields(fields)
    if key in rows and (support.conflict(compact, rows)
                        or support.extra_checks(key, rows[key], compact, compact)):
        return False
    if key in ("left", "right"):
        if not re.search("左|left" if key == "left" else "右|right", compact):
            return False
        for count in re.findall(r"\d+x(?:hdmi|type[ac]|rj45|microsd|audio|dcin|usb|thunderbolt)", compact):
            if count not in norm(value):
                return False
    if key.startswith("gpu.") and not re.search(r"b[xyz]h|rtx\d+", compact):
        return False
    if key in ("battery", "adapter") and quantities(clause) != quantities(value):
        return False
    verdict = verify(review_question(clause), "answer", clause, {"am6h." + key: source})
    return (verdict["reason"] == "no_conflict_found" and not verdict["changed"]
            and not verdict["flags"])


class SentenceGate:
    def __init__(self, question, selected, emit, hold=False, ordered=False):
        self.question = question
        self.selected = selected
        self.emit = emit
        self.docs = {k.removeprefix("am6h."): v for k, v in selected.items()}
        self.requested, missing = targets(review_question(question), self.docs)
        self.hold_reason = self.stop_reason = self.final_action = None
        records = support.fields(self.requested)
        raw_only = False
        if not selected:
            self.hold_reason = "no_evidence_stream"
        elif hold:
            self.hold_reason = "await_calculation"
        elif missing or not self.requested:
            self.hold_reason = "unresolved_fields"
        elif _COMPLEX.search(question) or unavailable(norm(question), norm("\n".join(selected.values()))):
            self.hold_reason = "await_full_context"
        elif len(records) != len(self.requested):
            self.hold_reason = "await_source_review"
        elif support.conflict(norm(question), records):
            # A missing property on one subject need not hide an unrelated,
            # independently verified fact on a different requested row.
            safe = {k: v for k, v in self.requested.items()
                    if not support.unknown(norm(question), records[k])}
            if ordered or not safe:
                self.hold_reason = "await_attribute_review"
            else:
                self.requested = safe
                raw_only = True
        if ordered and not self.hold and len(self.requested) < 2:
            self.hold_reason = "await_attribute_order"
        self.ordered = ordered
        self.bound = None if self.hold or raw_only else BoundStream(
            question, selected, self.docs, self.requested, _LABELS, _words)
        self.committed = ""
        self.writes = []
        self.line_break = False
        self.last_body_ns = self._last_draft = None

    @property
    def hold(self):
        return self.hold_reason is not None

    def write(self, text, stage):
        if text:
            # Keep an exact internal prefix, but render field separators as
            # newlines. Never display a dangling separator after a safe stop.
            visible = text
            if self.line_break and stage != "partial_notice":
                visible = "\n" + visible.lstrip()
            self.line_break = stage == "sentence" and visible.endswith((";", "；"))
            if self.line_break:
                visible = visible[:-1]
            visible = re.sub(r"[;；]\s*", "\n", visible)
            self.emit({"type": "delta", "text": visible})
            self.writes.append({"stage": stage, "chars": len(visible), "sent_ns": perf_counter_ns()})
            if stage != "bound":
                self.committed += text

    def probe(self, draft):
        """The engine passes a cumulative snapshot. Returning None requests the next frame."""
        if self._last_draft == draft:
            return
        if self._last_draft and not draft.startswith(self._last_draft):
            self.hold_reason = "draft_changed"
        self._last_draft = draft
        self.last_body_ns = perf_counter_ns()
        if self.final_action is not None or (self.hold and not (
                self.hold_reason == "await_complete_fact" and self.bound and not self.committed)):
            return
        match = _ANSWER.match(draft)
        if not match:
            self.hold_reason = "no_answer_prefix"
            return
        body = draft[match.end():]
        if not body.startswith(self.committed):
            self.hold_reason = "draft_changed"
            return
        if self.ordered:
            if self.bound:
                self._prepare(body)
            return
        if self.bound and not self.committed and (self.bound.prefix or not _END.search(body) or self.hold):
            self._prepare(body)
            if self.bound.prefix or self.hold:
                return
        while boundary := _END.search(body, len(self.committed)):
            if unsafe(body) or _RETRACT.search(body):
                self.hold_reason = "unsafe_context"
                return
            prefix = body[:boundary.end()]
            new = prefix[len(self.committed):]
            if not supported(new, self.docs, self.requested):
                self.hold_reason = "await_complete_fact"
                if self.bound and not self.committed:
                    self._prepare(body)
                return
            for part in (new.strip(), prefix):
                action, text, reason = checked("A|" + part, self.question, list(self.selected))
                if (action, text, reason) != ("answer", part, "protocol"):
                    self.hold_reason = "segment_guard"
                    return
            self.write(new, "sentence")

    def _prepare(self, body):
        if unsafe(body) or _RETRACT.search(body) or _GAP.search(body):
            self.hold_reason = "unsafe_context"
            return

        def approve(text):
            return checked("A|" + text, self.question, list(self.selected)) == ("answer", text, "protocol")

        part = self.bound.next_field(body, self.hold or self.ordered, approve)
        if part:
            self.write(part, "bound")
            self.hold_reason = None

    def _tail_conflicts(self, prefix, tail):
        # Review repeated fields even if the full evidence pool contains all
        # of their numbers. Other fields and qualified gaps are independent.
        prior, _ = targets(review_question(prefix), self.docs)
        for part in _END.split(tail):
            fields, _ = targets(review_question(part), self.docs)
            if len(fields) != 1 or not fields.keys() & prior.keys():
                continue
            row = next(iter(fields.values()))
            if not quantities(part) <= quantities(row.splitlines()[1]):
                return True
        return False

    def finish(self, action, text):
        """Review the final candidate after all repairs and emit only its new suffix."""
        if self.final_action is not None:
            raise RuntimeError("Already finalized")
        # Only a verbatim prefix constrains draft editing. A source-bound
        # prefix must instead match the independently reviewed final result.
        prefix = self.committed or (self.bound.prefix if self.bound else "")
        if action == "insufficient" and not self.selected:
            text = fixed(action, self.question)
        elif action in ("answer", "insufficient"):
            tag = "A|" if action == "answer" else "M|"
            reviewed, safe, reason = checked(tag + text, self.question, list(self.selected))
            if reviewed != action or safe != text or reason != "protocol":
                self.stop_reason = "retracted_fact" if reason == "retracted_fact" else "final_output_guard"
            elif prefix:
                tail = text[len(prefix):]
                if not text.startswith(prefix):
                    self.stop_reason = "prefix_changed"
                elif action == "insufficient" and not (MISSING.search(tail) or _GAP.search(tail)):
                    self.stop_reason = "unexplained_gap"
                elif (not self.committed and tail and prefix[-1] not in "。."
                      and tail[0] not in ",，。.;； (（\n"):
                    self.stop_reason = "prefix_extended"
                elif self._tail_conflicts(prefix, tail):
                    self.stop_reason = "conflicting_fact"
        else:
            if action not in (*ACTIONS.values(), "blocked_output", "clarify"):
                action = "blocked_output"
            text = fixed(action, self.question)
            if prefix:
                self.stop_reason = "guard_after_commit"
        if self.stop_reason and prefix:
            note = ("\n其餘內容未通過完整檢查，僅顯示已核對的部分。"
                    if locale(self.question) == "zh-Hant"
                    else "\nOnly the verified part is shown. The rest could not be confirmed.")
            self.final_action = "partial"
            self.write(note, "partial_notice")
            return True
        if self.stop_reason:
            action = "blocked_output"
            text = fixed(action, self.question)
        self.final_action = action
        self.write(text[len(prefix):], "final")
        return False
