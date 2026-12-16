"""Extract and audit the official AM6H spec section. Standard library only."""
import hashlib
import json
import re
from html.parser import HTMLParser

from .config import DATA

RAW = DATA / "raw"
URL = "https://www.gigabyte.com/tw/Laptop/AORUS-MASTER-16-AM6H/sp"
PRODUCT = "AORUS MASTER 16 AM6H"
SNAPSHOT_SHA = "9528608252c252552a35f721c96ffff5e9c654f8537f8abbfae18884f8111e0f"
VARIANTS = ("BZH", "BYH", "BXH")
FIELDS = dict(zip("os cpu gpu panel ram ssd keys ports audio net camera tpm battery adapter dimensions weight color".split(),
                  "作業系統 中央處理器 顯示晶片 顯示器 記憶體 儲存裝置 鍵盤種類 連接埠 音效 通訊 視訊鏡頭 安全裝置 電池 變壓器 尺寸 重量 顏色".split(),
                  strict=True))


def require(condition, explanation):
    if not condition:
        raise ValueError(explanation)


def sha(blob):
    return hashlib.sha256(blob).hexdigest()


def json_bytes(obj, lines=False):
    if lines:
        text = "".join(json.dumps(x, ensure_ascii=False, separators=(",", ":")) + "\n" for x in obj)
    else:
        text = json.dumps(obj, ensure_ascii=False, indent=2) + "\n"
    return text.encode("utf-8")


class Section(HTMLParser):
    """Capture table cell text and original source ranges, including inline notes."""
    targets = {"spec-title", "spec-desc", "multiple-title", "product-title", "gbt-cm-note-item"}

    def __init__(self, html):
        super().__init__()
        self.html = html
        self.offsets = [0] + [m.end() for m in re.finditer("\n", html)]
        self.items = {t: [] for t in self.targets | {"desktop-cell"}}
        self.active = None
        self.feed(html)
        self.close()
        require(self.active is None, "Truncated source")

    def char_offset(self):
        line, col = self.getpos()
        return self.offsets[line-1] + col

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        classes = values.get("class", "").split()
        key = next((t for t in classes if t in self.targets), None)
        if "spec-item-list" in classes and "data-spec-row" in values:
            key = "desktop-cell"
        if key:
            require(self.active is None, f"Unexpected nesting at {self.getpos()}")
            self.active = {"tag": tag, "depth": 1, "key": key,
                           "index": values.get("data-spec-row"), "start": self.char_offset(), "pieces": []}
        elif self.active:
            if tag == self.active["tag"]:
                self.active["depth"] += 1
            if tag in ("br", "p"):
                self.active["pieces"].append("\n")

    def handle_data(self, data):
        if self.active:
            self.active["pieces"].append(data)

    def handle_endtag(self, tag):
        item = self.active
        if not item or tag != item["tag"]:
            return
        item["depth"] -= 1
        if item["depth"]:
            return
        begin, end = item["start"], self.char_offset() + len(tag) + 3
        fragment = self.html[begin:end]
        lines = [s.strip() for s in "".join(item["pieces"]).splitlines() if s.strip()]
        self.items[item["key"]].append(dict(index=item["index"], lines=lines,
            char_range=[begin, end], html_sha256=sha(fragment.encode())))
        self.active = None


def extract(html, manifest):
    sections = Section(html).items
    labels = [x["lines"] for x in sections["multiple-title"]]
    names = [x["lines"] for x in sections["product-title"]]
    require(labels == [[name] for name in FIELDS.values()], "Changed field order or missing title")
    require(names == [[f"AORUS MASTER 16 {s}"] for s in VARIANTS], "Model headers changed")
    cells = sections["desktop-cell"]
    require(len(cells) == len(FIELDS) * len(VARIANTS), "Expected three complete columns")
    require([x["lines"] for x in sections["spec-title"]] == labels, "Mobile title mismatch")
    mobile = sections["spec-desc"]
    require(len(mobile) == len(FIELDS), "Missing mobile default rows")
    rows = {}
    for col, model in enumerate(VARIANTS):
        for r, (key, label) in enumerate(FIELDS.items()):
            cell = cells[col * len(FIELDS) + r]
            require(cell["index"] == str(r), f"{model} {key} row order")
            if col == 0:
                require(cell["lines"] == mobile[r]["lines"], f"Mobile/desktop mismatch {key}")
            row_id = f"{model}.{key}"
            rows[row_id] = dict(id=row_id, variant=model, field=key, label=label,
                                **cell)
    notes = []
    for i, item in enumerate(sections["gbt-cm-note-item"]):
        for j, line in enumerate(item["lines"]):
            key = f"note.{len(notes)+1}"
            rows[key] = dict(id=key, variant="ALL", field="notes", label="附註", **{
                **item, "lines": [line], "index": i, "line_in_item": j})
            notes.append(key)
    require(len(notes) == 7, "Missing page footnote")
    for key, row in rows.items():
        visible = re.sub(r"\s+", "", "".join(row["lines"]))
        row["visible_sha256"] = sha(visible.encode())
    mismatch = [key for key, row in rows.items()
                if manifest["visible_sha256"].get(key) != row["visible_sha256"]]
    require(set(rows) == set(manifest["visible_sha256"]) and not mismatch,
            f"Independent text check failed: {mismatch}")
    for field in FIELDS:
        unique = {rows[f"{v}.{field}"]["visible_sha256"] for v in VARIANTS}
        require(len(unique) == (3 if field == "gpu" else 1), f"Variant scope changed: {field}")
    return rows


def read_source():
    manifest = json.loads((RAW / "source.json").read_text(encoding="utf-8"))
    require(manifest["url"] == URL and manifest["product"] == PRODUCT, "Unexpected product or source")
    require(manifest["file"] == "am6h-tw.spec.html", "Unexpected raw filename")
    blob = (RAW / manifest["file"]).read_bytes()
    require(len(blob) == manifest["byte_count"] and sha(blob) == manifest["sha256"] == SNAPSHOT_SHA, "Snapshot changed")
    return manifest, extract(blob.decode("utf-8"), manifest)
