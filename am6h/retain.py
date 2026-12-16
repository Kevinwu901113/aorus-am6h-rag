"""Protect the meaning of verified fields across successive rewriting stages.

The model and every earlier draft nominate candidates only. Restoration uses
the record joined by both ID and digest, never a phrase extracted from a user.
"""
import re
from . import review, support
from .generation import locale, MISSING
from .validate_facts import has, norm, targets
from . import fields
from .binding import _OMIT


def compact(t):
    return re.sub(r"[^\w.]+","",norm(t)).strip(".")


def _atoms(key, row, source, en):
    """Triads of an evidence landmark, source-based text, and a role marker."""
    v=row["values"]
    if key=="notes":
        # The note translation table only reads the exact approved document.
        for cue in ("upgrade","theoretic","disclaimer","reserved","region","trademark"):
            record=fields._notes(cue,v,en)
            if record and "http" not in record:
                yield record,record,""
    elif key=="net":
        for role,value in [
            ("LAN",f'LAN {v["lan"]}'),
            ("Wi-Fi",f'Wi-Fi {v["wifi_gen"]} ({v["standard"]} {v["configuration"]})'),
            ("Bluetooth",f'Bluetooth {v["bluetooth"]}')]:
            yield value,value,role
    elif key=="panel":
        for name in v["features"]:
            yield name,name,""
    elif key=="os":
        for name in v["options"]:
            yield name,("Listed OS option " if en else "系統選項 ")+name,""
    elif key in ("camera","tpm","audio","ram"):
        # Atomic clauses must not be split between a value and its condition.
        for span in source.splitlines()[1].split(" / "):
            clean=span.strip(" *")
            if len(clean)<7 or "http" in clean or re.search(r"[\u3400-\u9fff]",clean) and en:
                continue
            if key=="ram" and "系統" not in clean:
                continue
            yield clean,clean,""


def retain(question,selected,earlier,current):
    """Restore only a *lost* complete source fact on the requested subject."""
    if not earlier or earlier==current or _OMIT.search(question):
        return current
    docs=review._sources(selected)
    rows=support.fields(docs)
    if len(selected)!=len(rows) or rows.keys()!=docs.keys():
        return current
    en=locale(question)=="en"
    requested,_=targets(question,docs)
    old,new=map(compact,(earlier,current))
    extras=[]
    for key in rows:
        if key not in requested and key!="notes":
            continue
        for phrase,output,role in _atoms(key,rows[key],docs[key],en):
            token=compact(phrase)
            if not token or token not in old or token in new:
                continue
            # Require an independent label, not a substring of another
            # protocol or a negated feature. Avoid duplicating a new value.
            if role and re.search(r"(?i)(?<![a-z])"+re.escape(role)+r"\b",current):
                continue
            if key in ("panel","os","audio","camera","tpm") and has(
                    r"未列|無法|沒有|未提供|不支援|unsupported|missing|notlisted|doesnot|unknown",old):
                continue
            if output not in extras:
                extras.append(output)
    return review._join([current,*extras],en) if extras else current


def role_fix(question,selected,text,committed):
    """A unit, capability or protocol is not transferable to a sibling slot.

    Check only explicit label-value pairs. Preserve their separators, valid
    neighbours, the complete committed prefix and any qualifying prose.
    """
    if _OMIT.search(question) or not text.startswith(committed):
        return text
    docs=review._sources(selected)
    records=support.fields(docs)
    if len(selected)!=len(records):
        return text
    wanted,_=targets(question,docs)
    en=locale(question)=="en"
    # Only unambiguous, positive, standalone labels are repairable. The
    # replacement value is derived from the same owner as the label.
    schema={}
    for k in wanted:
        v=records[k]["values"]
        if k=="keys":
            schema[k]=[
                (r"N[- ]?Key(?: rollover)?|rollover|多鍵同按",r"n[- ]?key|rollover|多鍵|support|支援",
                 ("supports " if en else "支援 ")+v["rollover"]),
                (r"key travel|鍵程",r"\d\s*mm|鍵程|travel",
                 ("up to " if en else "最高 ")+f'{v["max_travel_mm"]} mm'),
                (r"backlight|lighting|鍵盤背光",r"rgb|zone|背光",f'{v["rgb_zones"]}-zone RGB'),
            ]
        if k=="net":
            schema[k]=[
                (r"wi[- ]?fi|wlan|無線區域網路",r"802\.11|wi[- ]?fi|wlan",f'Wi-Fi {v["wifi_gen"]} ({v["standard"]} {v["configuration"]})'),
                (r"bluetooth|藍牙",r"bluetooth|藍牙",str(v["bluetooth"])),
                (r"lan|ethernet|有線網路",r"ethernet|\blan\b|有線網路",v["lan"])
            ]
        if k=="cpu":
            schema[k]=[
                (r"cores?|核心數",r"cores?|核心",str(v["cores"])),
                (r"threads?|執行緒數",r"threads?|執行緒",str(v["threads"])),
                (r"cache|快取",r"\d\s*mb|cache|快取",f'{v["cache_mb"]} MB'),
                (r"maximum frequency|最高時脈",r"\d\s*ghz",f'{v["max_ghz"]} GHz')
            ]
    for group,label,positive,value in [(g,*slot) for g in schema.values() for slot in g]:
        siblings=[p for _,p,_ in group if p!=positive]
        regex=r"(?im)(^|[;；。])([ \t]*(?:"+label+r")[ \t]*[:：=][ \t]*)([^;；。\n,，]{1,60}?)(?=\.?$|[;；。])"
        def revise(m):
            body=m[3]
            if (m.start(3)<len(committed) or has(positive,body) or
                    sum(has(other,body) for other in siblings)!=1 or
                    has(r"未|不|沒有|無法|missing|unknown|not|except|without|[?？]|[,，:/]",body)):
                return m[0]
            return m[1]+m[2]+value
        text=re.sub(regex,revise,text)
    return text


def recover_gap(question,selected,raw,body):
    """A draft disclaimer is usable only with independent schema support."""
    if (not MISSING.search(raw) or MISSING.search(body) or _OMIT.search(question)
            or has(r"donotestablish|doesnotestablish|未確認|不保證",norm(body))):
        return None
    docs=review._sources(selected)
    if len(support.fields(docs))!=len(selected):
        return None
    _,labels,_,_=review._plan(question,docs)
    names=[k for k in labels if k in support.ABSENT or k in support.OTHER]
    if not names:
        return None
    en=locale(question)=="en"
    return review._join([body,review._unlisted(names,en)],en)
