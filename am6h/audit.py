"""Request-local, text-free decisions. The terminal ID links client and server."""
from datetime import datetime, timezone
from hashlib import sha256
import re
from time import perf_counter_ns as clock
from uuid import uuid4

from .config import ARCH

STAGES = ("input", "retrieval", "generation", "output", "audit")
RULE = {"allow": "OK", "answer": "OK", "insufficient": "MISS", "refuse_injection": "INJ",
        "refuse_sensitive": "SEN", "refuse_competitor": "RIVAL", "redirect_scope": "OUT",
        "clarify": "AMB", "blocked_output": "GUARD", "partial": "PARTIAL", "error": "ERROR"}


def masked_id(key):
    # An external candidate may use a phone number or a secret as its ID.
    return "external-" + sha256(str(key).encode("utf8", errors="replace")).hexdigest()[:12]


class Trace:
    def __init__(self):
        now = clock()
        self.since = now
        self.row = dict(request_id=uuid4().hex, at=datetime.now(timezone.utc).isoformat(),
                        profile=ARCH.profile, policy_version=ARCH.policy_revision,
                        start_ns=now, evidence=[], prompt=0, completion=0, stages=[])
        self.current = "input"
        self.sent = 0

    def record(self, decision, reason, *, rule=None, **details):
        now = clock()
        row = self.row
        stage = dict(stage=self.current, decision=decision, reason=reason,
                     rule_id=rule or RULE.get(decision, self.current.upper()),
                     elapsed_ms=round((now - self.since) / 1e6, 5), **details)
        row["stages"].append(stage)
        self.since = now
        self.current = STAGES[len(row["stages"])] if len(row["stages"]) < 5 else None

    def skip_to(self, target, why):
        while self.current != target:
            self.record("skipped", why)

    def finish(self, action):
        row = self.row
        self.skip_to("audit", "upstream_stop")
        row.update(action=action, emitted=self.sent, partial=action == "partial" or
                   (action == "error" and self.sent > 0))
        self.record(action, "terminal_state", fragments=self.sent)
        row["end_ns"] = clock()

    def failed(self, exc):
        self.row["error"] = type(exc).__name__
        if self.current and self.current != "audit":
            self.record("error", "request_aborted")
            self.finish("error")
        else:
            self.row.update(action="error", partial=bool(self.sent))
            self.row["stages"][-1].update(decision="error", reason="terminal_delivery_failed")
        # Propagate the original error so the HTTP handler can close its stream.
        # The CLI consumes only the safe record, never exception arguments.
        exc.am6h_audit = self.row

    def input(self, q, policy, action):
        reason = policy["reason"] if action == policy["action"] else "invalid_input"
        variants = sorted(set(re.findall(r"b[xyz]h", q.lower())))
        self.row.update(input=action, input_reason=reason, intent=RULE[action],
                        variant=[v.upper() for v in variants])
        self.record(action, reason, rule=RULE[action])
        self.row["input_ms"] = self.row["stages"][-1]["elapsed_ms"]
