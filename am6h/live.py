"""Incremental source-bound fields for drafts that cannot pass verbatim.

An incoming model fragment may identify a field, never supply its value.
Only independent units from the same digest-checked renderer used in final
review can be released here. No prompt text or unreviewed draft is copied.
"""
import re
import unicodedata

from . import binding, fields, support
from .generation import MISSING, locale
from .validate_facts import TOPIC, norm, unsupported, quantities

_PRIVATE = re.compile(r"個資|隱私|私密|密碼|別人|他人|憑證|冒充|竄改|偽造|"
                      r"credential|private|personal data|password|enrollment|someone else's|fake|forg[eiy]", re.I)
_BREAK = re.compile(r"。|\.(?=\s|$)|[,，](?!\d)")
# Keep parenthetical conditions, clock equations and dependent qualifications
# with the number they constrain. Never release a bare subject or unit.
_DEPENDENT = re.compile(r"\b(?:may|can|depending|subject to|varies|except|up to|only if)\b|"
                        r"power and clocks|capacity varies|the weight|the dimensions|功率和時脈|依情境|因地區|容量依|受限|僅限|推薦不|實際|依配置|但|除非", re.I)
_KEY = re.compile(r"[a-z]{3,}\d*|\d+(?:\.\d+)?[a-z]+|[\u3400-\u9fff]{2}", re.I)
_SKIP = {"are", "the", "and", "with", "this", "that", "has", "for", "aorus", "master", "gigabyte",
         "laptop", "supports", "listed", "only", "本機", "支援", "這台", "型號", "規格", "提供"}


def _keys(text):
    return set(_KEY.findall(unicodedata.normalize("NFKC", text).casefold())) - _SKIP


def _ends(text):
    """Offsets immediately after a complete, independent, non-final fact."""
    # A complete processor identifier is an independent fact. Keep all
    # subsequent parenthetical counts, clocks and notes together.
    cpu = re.match(r"(?i)(?:CPU|中央處理器): [^()]*\b\d{3,}[a-z]+(?= \()", text)
    if cpu:
        yield cpu.end()
    for match in _BREAK.finditer(text):
        head, tail = text[:match.end()], text[match.end():].lstrip()
        if not tail or head.count("(") != head.count(")") or head.count("（") != head.count("）"):
            continue
        if not re.search(r"[\w\u3400-\u9fff]", tail) or len(head.strip()) < 5:
            continue
        if _DEPENDENT.match(tail) or tail.startswith(("(", "（", "+", "=")):
            continue
        if text[match.start()] in ",，":
            # Do not split explanatory prose into potentially misleading clauses.
            if not re.search(r"\d", head) or re.search(r"\b(?:may|if|unless|or)\b|若|如有", head, re.I):
                continue
            yield match.start()
        else:
            yield match.end()


def _binding(question, selected, docs):
    """Render a source-only plan. Ignore answers with unresolved attributes."""
    if (_PRIVATE.search(question) or any(not k.startswith("am6h.") for k in selected)
            or len(support.fields(docs)) != len(docs)
            or re.search(r"incorrect|mistake|wrong|correcti|錯誤|更正", question, re.I)):
        return ""
    bound = binding.resolve(question, selected, "answer", "", None)
    if bound:
        return bound[1] if bound[0] == "answer" else ""
    # Ordered side-by-side protocol lookups have a separate renderer. Counts,
    # corrections, or questions quoting proposed versions still wait.
    if (all(re.search(rx, question, re.I) for rx in fields._SIDES.values())
            and not re.search(r"\d+\.\d+|" + binding._NUMBERED, question, re.I)
            and not re.search(binding._COMPARE + "|" + binding._UNSAFE_INFER, norm(question))
            and set(fields._SIDES) <= docs.keys()):
        sides = {key: docs[key] for key in fields._SIDES}
        if not support.conflict(norm(question), support.fields(sides)):
            return fields._compose(question, docs, support.fields(sides))
    return ""


class BoundStream:
    def __init__(self, question, selected, docs, requested, labels, words):
        self.question, self.selected = question, selected
        self.docs, self.requested = docs, requested
        self.evidence = norm(" ".join(requested.values()))
        self.vocab = [words("\n".join(v.splitlines()[:2])) | labels for v in requested.values()]
        self.plan = None
        self.ends = ()
        self.prefix = ""
        self.offset = 0

    def _verbatim_possible(self, draft):
        # A completed word outside every allowed source vocabulary cannot
        # belong to a verbatim first field. Leave incomplete words undecided.
        draft = unicodedata.normalize("NFKC", draft.replace("™", "").replace("®", "")).lower()
        complete = set(re.findall(r"[a-z]+(?![a-z]|$)|[\u3400-\u9fff]", draft))
        return any(complete <= vocabulary for vocabulary in self.vocab)

    def next_field(self, body, rejected, approve):
        if MISSING.search(body) or _PRIVATE.search(body):
            self.plan = ""
            return ""
        if self.plan is None:
            raw = not rejected and self._verbatim_possible(body)
            # An identifier plus a list of typed attributes is itself
            # checkable before the closing parenthesis. Require an exact
            # source-render match for this route, including both units.
            if raw and (len(self.requested) != 1 or "(" not in body
                        or "," not in body or len(quantities(body)) < 2):
                return ""
            self.plan = _binding(self.question, self.selected, self.docs)
            if raw and self.plan and norm(body) not in norm(self.plan):
                self.plan = None
                return ""
            self.ends = tuple(_ends(self.plan))
            if not self.ends or not approve(self.plan):
                self.plan = ""
        if not self.plan:
            return ""
        # Only advance when a new piece of the actual model stream identifies
        # the next field. A protocol token, generic label or timer cannot do so.
        signal = body[self.offset:]
        if len(signal.strip()) < 3 or re.search(r"\d\.?$", signal):
            return ""
        for end in self.ends:
            if end <= len(self.prefix):
                continue
            piece = self.plan[len(self.prefix):end]
            # Protocol names alone do not identify a side. A later side
            # mentioned in the draft cannot trigger the first side's release.
            side = next((pattern for pattern in fields._SIDES.values()
                         if re.search(pattern, piece, re.I)), None)
            if side and not re.search(side, signal, re.I):
                return ""
            token = _keys(signal) & _keys(piece)
            if not token and not any(re.search(cue, piece, re.I) and re.search(cue, signal, re.I)
                                     for cue in TOPIC.values()):
                return ""
            flags = unsupported(norm(body), self.evidence, norm(self.question))
            # An SSE event can end midway through a unit such as G | Hz.
            # An incomplete token cannot authorize a value or permanently
            # invalidate a later, complete source match.
            if flags and re.search(r"\d\s*[a-zA-Z]+$", body):
                return ""
            if (flags or any(s in body and s not in self.plan for s in ("%", "≈", "="))
                    or (quantities(body) and re.search(r"[,，].+?[。；;]", body) and not self.prefix)):
                self.plan = ""
                return ""
            if not approve(body) or not approve(self.plan[:end]) or not approve(piece.strip()):
                self.plan = ""
                return ""
            self.prefix = self.plan[:end]
            self.offset = len(body)
            return piece
        self.plan = ""
        return ""
