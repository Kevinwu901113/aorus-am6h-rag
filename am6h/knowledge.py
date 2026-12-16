"""Build stable, source-bound AM6H records. No model, network or index required."""
import json
import re
from .config import DATA
from .source import FIELDS, PRODUCT, URL, VARIANTS, json_bytes, read_source, require, sha

CHUNK_FILE = "knowledge/chunks.jsonl"
MANIFEST = "indexes/production_manifest.json"
KEYS = ("os cpu gpu.bzh gpu.byh gpu.bxh panel ram ssd keys left right audio net camera tpm "
        "battery adapter dimensions weight color notes").split()
NOTE_KEYS = ("hdmi_marks", "windows_availability", "regional_shipping", "actual_product",
             "performance_ceiling", "trademarks", "reserved_ram")
# The notes describe scope, not new performance guarantees. Per-field qualifiers
# below are deliberately separate from the literal, independently checked rows.
BOUNDS = {
    "os": ("列為系統選項，出貨依地區，商務推薦不代表預裝版本。", ["installed_os"]),
    "cpu": ("最高時脈不代表持續運作時脈。", ["base_ghz", "sustained_ghz"]),
    "gpu": ("功率為含 Dynamic Boost 的上限，實際功率與時脈依情境而變。", ["sustained_power_w", "game_fps"]),
    "panel": ("亮度為峰值。色域按原文記為 DCIP-3。", ["typical_nits", "touch", "external_monitor_limit"]),
    "ram": ("標示可擴充上限，系統保留會影響偵測容量。", ["installed_gb", "free_slots", "per_slot_max_gb"]),
    "ssd": ("容量上限依頁面總項記錄，出貨因地區而異。保固附註保留在原始列。", ["installed_tb", "per_slot_max_tb", "gen5_lanes", "free_slots"]),
    "keys": ("鍵程為上限。", ["switch_type", "layout"]),
    "left": ("PD 為協定版本，不能推定充電瓦數或配件實測相容性。", ["usb_c_pd_w", "charging_direction", "max_output_resolution"]),
    "right": ("PD 為協定版本，不能推定充電瓦數或配件實測相容性。", ["usb_c_pd_w", "charging_direction", "card_capacity_gb"]),
    "audio": ("功率按每個揚聲器標示。", ["codec_model"]),
    "net": ("介面標示不保證實際傳輸速度。", ["throughput", "wireless_card_model"]),
    "camera": ("僅限官網列出的鏡頭、麥克風與登入功能。", ["fps", "privacy_shutter"]),
    "tpm": ("列出韌體 TPM 與 Intel PTT。", ["tpm_version"]),
    "battery": ("容量不能換算成固定使用時間。", ["runtime_hours", "charging_minutes", "cells"]),
    "adapter": ("AC 變壓器額定功率不能代替 USB-C PD 功率。", ["usb_c_pd_w", "adapter_weight_kg"]),
    "dimensions": ("外形尺寸可能隨配置、製程及量測方式而變。", ["packaged_dimensions"]),
    "weight": ("約值，可能隨配置、製程及量測方式而變。", ["travel_weight_with_adapter_kg"]),
    "color": ("以實際交付為準。", ["color_code"]),
    "notes": ("附註適用於本頁，外部連結不擴大事實來源。", ["retail_price", "stock", "warranty_years"]),
}


def match(pattern, string):
    m = re.fullmatch(pattern, string)
    require(m is not None, f"Unexpected value {string!r}")
    return m.groups()


def fields(key, lines):
    value = lines[0]
    if key == "os":
        return dict(options=[value.split(" (")[0], *lines[1:]], business_recommendation=value.split(" (")[0])
    if key == "cpu":
        model, cache, ghz, cores, threads = match(r"(.+) \((\d+)MB cache, up to ([\d.]+) GHz, (\d+) cores, (\d+) threads\)", value)
        return dict(model=model, cache_mb=int(cache), max_ghz=float(ghz), cores=int(cores), threads=int(threads))
    if key == "gpu":
        size, kind = match(r"(\d+)GB (\w+)", lines[1])
        (power,) = match(r"(\d+)W Maximum Graphics Power with Dynamic Boost\*", lines[2])
        ai, base, oc = map(int, match(r"AI Boost : (\d+) MHz \((\d+) MHz Boost Clock \+ (\d+) MHz OC\)\*", lines[3]))
        require(ai == base + oc and lines[4] == "*May vary by scenario", "GPU note or clock mismatch")
        return dict(model=value, vram_gb=int(size), memory_type=kind, max_graphics_power_with_dynamic_boost_w=int(power),
                    ai_boost_mhz=ai, boost_clock_mhz=base, oc_mhz=oc, scenario_dependent=True)
    if key == "panel":
        listed_size, ratio = match(r'(\d+)" (\d+:\d+)', value)
        tech, standard, x, y, hz, ms, gamut, nits, ratio2 = match(
            r"(\w+) (\w+) \((\d+)×(\d+)\) (\d+)Hz, (\d+)ms, (.+?), (\d+)nits \(peak\), (.+)", lines[1])
        return dict(listed_size_in=int(listed_size), aspect=ratio, technology=tech, resolution_name=standard,
                    resolution_px=[int(x),int(y)], refresh_hz=int(hz), response_ms=int(ms), gamut_verbatim=gamut,
                    peak_nits=int(nits), contrast=ratio2, features=lines[2:])
    if key == "ram":
        size, kind, rate = match(r"Up to (\d+)GB (\w+) (\d+)MHz", value)
        count, form = match(r"\* (\d+)x (.+) sockets for expansion", lines[1])
        return dict(max_gb=int(size), memory_type=kind, rate_mhz=int(rate), sockets=int(count), form_factor=form)
    if key == "ssd":
        slots = []
        for t in lines[:2]:
            count, generation, lanes = match(r"(\d+)x PCIe Gen(\d)(?:x(\d+))? M\.2 slots?", t)
            slots.append(dict(count=int(count), pcie_gen=int(generation), lanes=int(lanes) if lanes else None, form="M.2"))
        size, tech = match(r"Up to (\d+)TB (.+)", lines[2])
        return dict(slots=slots, listed_max_tb=int(size), storage_type=tech, regional_variation=True,
                    shipping_note=lines[3], warranty_note=lines[4])
    if key == "keys":
        zones, travel, rollover = match(r"(\d+)-zone RGB Backlit Keyboard, Up to ([\d.]+)mm Key-travel \(Support (.+)\)", value)
        return dict(rgb_zones=int(zones), max_travel_mm=float(travel), rollover=rollover)
    if key in ("left","right"):
        require(value == key.title()+" Side:", "Connector side mismatch")
        ports = []
        for item in lines[1:]:
            count, port = match(r"(\d+) x (.+)", item)
            entry = dict(count=int(count), label=port)
            if port.startswith("Type-C"):
                tb, usb, dp, pd = match(r"Type-C with Thunderbolt™(\d+) \(support (USB\d+), DisplayPort™ ([\d.]+) and Power Delivery ([\d.]+)\)", port)
                entry.update(type="USB-C", thunderbolt=int(tb), usb=usb, displayport=dp, power_delivery=pd, pd_w=None)
            elif port.startswith("Type-A"):
                entry.update(type="USB-A", usb=port.split("support ")[1])
            elif port.startswith("HDMI"):
                entry.update(type="HDMI", version=port.split()[1])
            else:
                entry.update(type=port.split(" (")[0])
            ports.append(entry)
        return dict(side=key,ports=ports)
    if key == "audio":
        count, watts = match(r"(\d+)x (\d+)W speakers",value)
        return dict(speakers=int(count), watts_each=int(watts),features=lines[1:])
    if key == "net":
        gen, standard, streams = match(r"WIFI (\d+) \((.+) (\dx\d)\)", value)
        return dict(wifi_gen=int(gen), standard=standard, configuration=streams,
                    lan=lines[1].split(": ")[1], bluetooth=lines[2].split(" v")[1])
    if key == "camera":
        return dict(webcam=value, microphone=lines[1], authentication=lines[2])
    if key == "tpm":
        return dict(tpm=value.split(",")[0], technology=value.split("supports ")[1])
    if key == "battery":
        chemistry, wh = match(r"(.+) (\d+)Wh",value)
        return dict(chemistry=chemistry, capacity_wh=int(wh))
    if key == "adapter":
        watts, kind = match(r"(\d+)W (.+)",value)
        return dict(rated_w=int(watts), type=kind)
    if key == "dimensions":
        a, b, c, d = map(float,match(r"(\d+) x (\d+) x ([\d.]+)~([\d.]+) mm",value))
        return dict(first_mm=a,second_mm=b,thickness_range_mm=[c,d],note=lines[1])
    if key == "weight":
        return dict(approx_kg=float(match(r"~([\d.]+) kg",value)[0]),note=lines[1])
    if key == "color":
        return dict(name=value)
    if key == "notes":
        return dict(zip(NOTE_KEYS, lines, strict=True))
    raise ValueError(key)


def compile_knowledge():
    manifest, rows = read_source()
    chunks, records = [], {}
    for suffix in KEYS:
        key, _, variant = suffix.partition(".")
        models = [variant.upper()] if variant else list(VARIANTS)
        row_key = "ports" if key in ("left","right") else key
        ids = [f"{v}.{row_key}" for v in models] if key != "notes" else [f"note.{i}" for i in range(1,8)]
        lines = rows[ids[0]]["lines"]
        start, end = 0, len(lines)
        if row_key == "ports":
            pivot = lines.index("Right Side:")
            start, end = (0,pivot) if key=="left" else (pivot,len(lines))
        if key == "notes":
            content = [rows[k]["lines"][0] for k in ids]
            label = "頁面附註"
        else:
            content = lines[start:end]
            label = FIELDS[row_key] + {"left":"（左側）","right":"（右側）"}.get(key,"")
        fact = fields(key, content)
        qualifier, missing = BOUNDS[key]
        cid = f"am6h.{suffix}"
        refs = [dict(row_id=i, line_range=[start,end]) for i in ids]
        records[cid] = dict(field=key, label=label, variants=models, values=fact, qualifier=qualifier,
                            not_specified=missing, evidence=refs)
        # Keep shipping, legal and measurement notes. External URLs are labels only.
        body = " / ".join(content)
        if key == "ram":
            body += " / " + rows["note.7"]["lines"][0]
            refs.append(dict(row_id="note.7", line_range=[0,1]))
        text = f"{PRODUCT} [{' / '.join(models)}] {label}\n{body}\n{qualifier}"
        chunks.append(dict(id=cid, product="AM6H", variants=models, field=key, text=text, evidence=refs,
                           source_id=manifest["source_id"], source_url=URL, snapshot_sha256=manifest["sha256"],
                           production_allowed=True))
    spec = dict(schema_version=1, product=PRODUCT, variants=list(VARIANTS),
                source_id=manifest["source_id"], records=records)
    meta = dict(schema_version=1, product=PRODUCT, source_url=URL, captured_on=manifest["captured_on"],
                snapshot_sha256=manifest["sha256"], desktop_cells=51, fields_per_variant=17, notes=7,
                mobile_bzh_checks=17, independent_match_count=len(rows), chunks=len(chunks),
                range_convention="zero-based half-open; char_range in UTF-8 decoded HTML, line_range in normalized row.lines",
                raw_rows="raw/rows.jsonl", extraction="HTMLParser; desktop columns keyed by model headers and data-spec-row",
                unknown_semantics="Missing, not_specified and null are not negative capability claims.",
                field_labels=FIELDS)
    out = {"raw/rows.jsonl":list(rows.values()), "knowledge/specifications.json":spec,
           CHUNK_FILE:chunks, "knowledge/metadata.json":meta}
    out[MANIFEST] = dict(schema_version=1, product="AM6H", source_url=URL,
        source_sha256=manifest["sha256"], status="corpus_only", allowed_files=[CHUNK_FILE],
        sha256=sha(json_bytes(chunks,True)), count=len(chunks),
        records=[dict(id=c["id"], sha256=sha(json_bytes(c))) for c in chunks])
    return out


def load_production(root=DATA):
    """Exact path, manifest and source verification. Reject extra fields or records."""
    root = root.resolve()
    expected = compile_knowledge()
    for name in (MANIFEST, CHUNK_FILE):
        path = root / name
        require(path.resolve() == path and path.is_file(), f"Invalid production path: {name}")
        require(path.read_bytes() == json_bytes(expected[name], name.endswith(".jsonl")),
                f"Not the verified AM6H corpus: {name}")
    return expected[CHUNK_FILE]
