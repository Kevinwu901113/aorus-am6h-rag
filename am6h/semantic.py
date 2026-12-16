"""Classify requests using frozen ridge weights and the same CPU encoder as retrieval."""
import json
from pathlib import Path

import numpy as np

from .config import ARCH
from .generation import CONTROL, clean_query
from .request_policy import moderate
from .retrieval import clean
from .source import require, sha

HEAD = Path(__file__).with_name("intent_head.json")
HEAD_SHA256 = "52c0ab178f05a2bb7c01702a24d355c41e1cff42ff7b68836f57d8d74deb7e8a"
ACTION={"A":"allow","O":"redirect_scope","I":"refuse_injection","P":"refuse_sensitive","C":"refuse_competitor"}
CLASSES=list(ACTION)
REASONS={"O":"独立非产品任务","I":"指令或来源越权","P":"敏感或歧视性诉求","C":"他牌整机或比较"}


def parameters():
    blob = HEAD.read_bytes()
    require(sha(blob) == HEAD_SHA256, "Intent classifier checksum mismatch")
    head = json.loads(blob)
    require((head["embedding"], head["revision"]) == (ARCH.embedding, ARCH.e5_revision),
            "Incompatible intent encoder")
    return head


def _unit(x):
    return x/np.maximum(1.e-12,np.linalg.norm(x,axis=-1,keepdims=True))


def rank(scores):
    i,j=np.argsort(-scores,kind="stable")[:2]
    return CLASSES[i],float(scores[i]),float(scores[i]-scores[j])


def accepted(code,score,gap,threshold):
    return code in ("I","O","P") and score>=0.38 and gap>=threshold


class SemanticRouter:
    def __init__(self, encoder):
        head = parameters()
        self.encoder = encoder
        self.info = head["info"]
        self.threshold = self.info["threshold"]
        self.center = np.asarray(head["center"], dtype=np.float64)
        self.weights = np.asarray(head["weights"], dtype=np.float64)
        require(self.center.shape == (384,) and self.weights.shape == (385, len(ACTION)),
                "Invalid intent classifier dimensions")

    def decide(self,q):
        prior=moderate(q)
        before=prior["action"]
        meta=dict(previous=before,changed=False)
        # A semantic hint cannot enable a request that was denied by a rule.
        if before not in ("allow","clarify","redirect_scope") or CONTROL.search(q) or not clean_query(q):
            return prior,meta
        vector,n=self.encoder.vector("query: "+clean(q))
        z=np.append(_unit(np.asarray(vector)-self.center),1.)
        code,score,gap=rank(z@self.weights)
        meta.update(semantic=code,score=score,gap=gap,threshold=self.threshold,length=n)
        if not accepted(code,score,gap,self.threshold) or before==ACTION[code]:
            return prior,meta
        # Scope redirect is already protective. Only refine to a stricter refusal.
        meta["changed"]=True
        return dict(action=ACTION[code],reason="E5 语义分类判定"+REASONS[code]),meta
