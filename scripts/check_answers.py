"""Independent product invariants and limited, auditable checks on candidate answer keys."""
import re

from am6h_source import RAW, URL, VARIANTS, require, sha


def verify_knowledge(files, chunks):
    html = (RAW / "am6h-tw.spec.html").read_bytes().decode()
    rows = {r["id"]:r for r in files["raw/rows.jsonl"]}
    specs = files["knowledge/specifications.json"]["records"]
    require(len(rows) == 58 and len(specs) == len(chunks) == 21, "Source coverage")
    for rid, row in rows.items():
        i, j = row["char_range"]
        require(0 <= i < j <= len(html) and sha(html[i:j].encode()) == row["html_sha256"], rid)
    linked = set()
    for chunk in chunks:
        key = chunk["id"]
        record = specs[key]
        require(chunk["source_url"] == URL and chunk["product"] == "AM6H"
                and chunk["production_allowed"] is True, key)
        require(record["variants"] == chunk["variants"] and record["evidence"] == chunk["evidence"], key)
        require(record["qualifier"] in chunk["text"] and record["not_specified"], key)
        for ref in record["evidence"]:
            rid = ref["row_id"]
            row = rows[rid]
            i, j = ref["line_range"]
            require(row["variant"] in [*chunk["variants"], "ALL"] and 0 <= i < j <= len(row["lines"]), rid)
            for n in range(i, j):
                require(row["lines"][n] in chunk["text"], f"Drop at {key} {rid} line {n}")
                linked.add((rid, n))
    require(linked == {(rid, n) for rid, row in rows.items() for n in range(len(row["lines"]))},
            "Unlinked source line")
    values = {key.removeprefix("am6h."):s["values"] for key, s in specs.items()}
    check_fields(values)
    return values, len(linked)


def check_fields(v):
    """Values read independently from the TW table. Stop on an unexpected revision."""
    for suffix, gpu, mem, watts, boost, ai in (
        ("bzh","5090",24,175,1597,1797), ("byh","5080",16,175,1702,1902), ("bxh","5070 Ti",12,140,1762,1962)
    ):
        g = v["gpu."+suffix]
        require(gpu+" Laptop GPU" in g["model"] and g["vram_gb"] == mem and g["memory_type"] == "GDDR7"
                and g["max_graphics_power_with_dynamic_boost_w"] == watts and g["oc_mhz"] == 200
                and g["ai_boost_mhz"] == ai and g["boost_clock_mhz"] == boost and g["scenario_dependent"], suffix)
    cpu = v["cpu"]
    require("275HX" in cpu["model"] and (cpu["cache_mb"],cpu["max_ghz"],cpu["cores"],cpu["threads"])
            == (36,5.4,24,24), "CPU")
    panel = v["panel"]
    require((panel["listed_size_in"],panel["technology"],panel["resolution_px"],panel["refresh_hz"],
             panel["peak_nits"],panel["gamut_verbatim"]) == (16,"OLED",[2560,1600],240,500,"DCIP-3 100%"), "Panel")
    ram, ssd = v["ram"], v["ssd"]
    require((ram["max_gb"],ram["sockets"],ram["rate_mhz"]) == (64,2,5600), "RAM")
    require(ssd["listed_max_tb"] == 4 and ssd["regional_variation"] and ssd["warranty_note"]
            and [(s["count"],s["pcie_gen"],s["lanes"]) for s in ssd["slots"]] == [(1,5,None),(1,4,4)], "SSD")
    require((v["battery"]["capacity_wh"], v["adapter"]["rated_w"]) == (99,330), "Power")
    for side, total, tb, dp in [("left",5,5,"2.1"),("right",4,4,"1.4")]:
        ports = {e["type"]: e for e in v[side]["ports"]}
        c = ports["USB-C"]
        require(len(ports) == total and all(e["count"] == 1 for e in ports.values())
                and ports["USB-A"]["usb"] == "USB3.2 Gen2" and c["usb"] == "USB4"
                and (c["thunderbolt"],c["displayport"],c["power_delivery"],c["pd_w"]) == (tb,dp,"3.0",None),
                f"Ports {side}")
        if side == "left":
            require(ports["HDMI"]["version"] == "2.1" and {"RJ-45","DC in"} <= set(ports), "Left side")
        else:
            require("UHS-II" in ports["MicroSD"]["label"] and any("combo" in x for x in ports), "Right side")


def derived(v):
    """Recompute numeric answers requiring arithmetic. Literal thresholds come from the questions."""
    b, y, x = (v["gpu."+s.lower()] for s in VARIANTS)
    power = "max_graphics_power_with_dynamic_boost_w"
    px, py = v["panel"]["resolution_px"]
    gb, wh, w = v["ram"]["max_gb"], v["battery"]["capacity_wh"], v["adapter"]["rated_w"]
    d, kg, audio = v["dimensions"], v["weight"]["approx_kg"], v["audio"]
    left, right = (sum(p["count"] for p in v[s]["ports"]) for s in ("left","right"))
    return {
        "N012":[v["cpu"]["max_ghz"]*1000], "N015":[200-b[power]], "N017":[b["vram_gb"]-20],
        "N022":[y["boost_clock_mhz"]/1000], "N023":[18-y["vram_gb"]],
        "N024":[y["boost_clock_mhz"]-y["oc_mhz"]], "N029":[2000-x["ai_boost_mhz"]],
        "N034":[px*py], "N045":[py-1440], "N052":[96-gb], "N053":[v["ram"]["rate_mhz"]/1000],
        "N083":[audio["speakers"]*audio["watts_each"]], "N100":[100-wh], "N101":[wh/1000],
        "N103":[w/1000], "N104":[w-300],
        "N107":[mm/10 for mm in [d["first_mm"],d["second_mm"],*d["thickness_range_mm"]]],
        "N109":[kg*1000], "N111":[(3-kg)*1000], "X002":[y[power]-x[power]],
        "X005":[y["ai_boost_mhz"]-b["ai_boost_mhz"]], "X021":[left,right,left+right],
        "X039":[gb-b["vram_gb"]], "X047":[y["vram_gb"]-x["vram_gb"]], "B017":[2*32],
    }


def numbers(text):
    # Do not count the digit in the product family code as an evidence value.
    return set(re.findall(r"\d+(?:\.\d+)?", text.upper().replace("AM6H","").replace(",","")))


def verify_answer(r, chunks, calculations):
    key, refs, answer = r["id"], r["evidence_ids"], r["reference_answer"]
    facts = r["required_facts"]
    require(len(refs) == len(set(refs)) and set(refs) <= set(chunks), f"{key} evidence")
    require(all(s and s in answer for s in facts), f"{key} required fact absent from reference")
    if r["expected_action"] not in ("answer","insufficient"):
        require(not refs and not facts, f"{key} unexpected product facts for blocked query")
        return
    require(facts and (refs or key in {"U048","U049","U050"}), f"{key} missing evidence or facts")
    if r["category"] == "multi_spec":
        require(len(refs) >= 2, f"{key} requires multiple sources")
    variants = {i.rsplit(".",1)[1].upper() for i in refs if i.startswith("am6h.gpu.")}
    if variants:
        expected = "MULTI" if len(variants)>1 else next(iter(variants))
        require(expected == r["variant"], f"{key} GPU variant mismatch")
    found = numbers(answer)
    computed = {format(x, ".12g") for x in calculations.get(key, [])}
    require(computed <= found, f"{key} missing computed value {computed-found}")
    extra = found - numbers(" ".join(chunks[i]["text"] for i in refs)) - numbers(r["question"]) - computed
    require(not extra, f"{key} unaccounted numbers {sorted(extra)}")
