"""Script adapters for the production HTML parser. Only the data tools write files."""
from pathlib import Path
import sys

# Direct execution puts scripts/, not the checkout, on the import path.
# Prefer this checkout even when uv has not installed the application.
ROOT = Path(__file__).resolve().parents[1]
if sys.path[0:1] != [str(ROOT)]:
    sys.path.insert(0, str(ROOT))

from am6h.config import DATA
from am6h.source import (
    FIELDS, PRODUCT, RAW, SNAPSHOT_SHA, URL, VARIANTS, Section, extract,
    json_bytes, read_source, require, sha,
)


def save(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(json_bytes(obj, path.suffix == ".jsonl"))


if __name__ == "__main__":
    source, table = read_source()
    print("Validated source", source["sha256"], len(table), "records")
