"""Rebuild data with the exact chunker and manifest checks used by the assistant."""
if __package__:
    from .am6h_source import DATA, save
else:
    from am6h_source import DATA, save

from am6h.knowledge import (
    BOUNDS, CHUNK_FILE, KEYS, MANIFEST, NOTE_KEYS, compile_knowledge,
    fields, load_production, match,
)


if __name__ == "__main__":
    for path, obj in compile_knowledge().items():
        save(DATA / path, obj)
    print("Verified production chunks:", len(load_production()))
