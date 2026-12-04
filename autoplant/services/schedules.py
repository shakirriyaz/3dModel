"""CSV schedules of the plant services."""
from __future__ import annotations


def tables(prj) -> dict:
    s = prj.services or {}
    out = {}
    out["instrument_index"] = [{"tag": i["tag"], "type": i["type"], "description": i["desc"], "owner": i["owner"], "line": i["line"], "service": i.get("service", ""),
                                "x_mm": (i["pos"] or [None] * 3)[0], "y_mm": (i["pos"] or [None] * 3)[1], "z_mm": (i["pos"] or [None] * 3)[2], "access": i["access"], "junction_box": i.get("jb", ""),
                                "cable": f"CI-{i['tag']}" if i["electrical"] and i.get("jb") else "", "ex": "Ex ia" if i["electrical"] else "", "note": i["note"]} for i in s.get("instruments", [])]
    out["junction_box_schedule"] = [{"id": j["id"], "x_mm": j["pos"][0], "y_mm": j["pos"][1], "instruments": len(j["instruments"]), "pairs_with_spare": j["multicable_pairs"], "protection": j["ex"],
                                     "tags": " ".join(j["instruments"])} for j in s.get("junction_boxes", [])]
    ele = s.get("electrical") or {}
    out["load_list"] = [{"tag": m["tag"], "equipment": m["equipment"], "kW": m["kw"], "volt": m["volt"], "full_load_A": m["full_load_a"], "starter": m["starter"], "ex": m["ex"], "basis": m["basis"]} for m in ele.get("motors", [])]
    out["cable_schedule"] = [{"tag": c["tag"], "kind": c["kind"], "from": c["from"], "to": c["to"], "size": c.get("size", ""), "voltage": c.get("volt", ""), "current_A": c.get("current_a", ""),
                              "length_m": c.get("length_m", ""), "vd_running_pct": c.get("vd_run_pct", ""), "vd_starting_pct": c.get("vd_start_pct", ""),
                              "route": c.get("tray_path") or (c["route"] if isinstance(c.get("route"), str) else "")} for c in ele.get("cables", [])]
    tr = (s.get("trays") or {}).get("trays", [])
    out["tray_schedule"] = [{"id": t["id"], "kind": t["kind"], "role": t["role"], "width_mm": t["w"], "depth_mm": t["depth"], "length_m": t.get("length_m", ""), "cables": len(t["cables"]),
                             "fill_pct": t.get("fill_pct", ""), "load_kg_per_m": t.get("load_kg_m", ""), "serves": t.get("serves", "")} for t in tr]
    h = s.get("hvac") or {}
    rows = [{"item": u["id"], "type": f"package AHU ({u['role']})", "capacity": f"{u['kw']} kW", "flow_m3s": u["flow_m3s"], "note": f"fan {u['fan_kw']} kW"} for u in h.get("units", [])]
    rows += [{"item": d["id"], "type": d["kind"], "capacity": f"{d['w']:.0f} x {d['h']:.0f} mm", "flow_m3s": d["flow_m3s"], "note": f"{d['velocity_ms']} m/s"} for d in h.get("ducts", [])]
    rows += [{"item": f["id"], "type": "supply diffuser", "capacity": "", "flow_m3s": f["flow_m3s"], "note": f["room"]} for f in h.get("diffusers", [])]
    out["hvac_schedule"] = rows
    ug = s.get("underground") or {}
    rows = [{"item": d["id"], "type": f"drain {d['kind']}", "size": f"NPS {d['nps']}", "length_m": d["length_m"], "from": d["a"][:2] if d["kind"] == "collector" else d["path"][0][:2], "invert_end_mm": d["b"][2], "clash": " ".join(d["clash"])} for d in ug.get("drains", [])]
    rows += [{"item": m["id"], "type": m["kind"], "size": "", "length_m": "", "from": m["pos"][:2], "invert_end_mm": m["invert_mm"], "clash": ""} for m in ug.get("manholes", [])]
    fw = ug.get("firewater") or {}
    if fw:
        rows.append({"item": "FW-RING", "type": "fire-water ring main", "size": f"DN {fw['dn']}", "length_m": fw["length_m"], "from": "", "invert_end_mm": "", "clash": f"{fw['velocity_ms']} m/s"})
        rows += [{"item": h_["id"], "type": h_["kind"], "size": "", "length_m": "", "from": h_["pos"][:2], "invert_end_mm": "", "clash": ""} for h_ in fw["hydrants"]]
    db = ug.get("duct_bank") or {}
    if db:
        rows.append({"item": "DUCT-BANK", "type": f"cable duct bank {db['ways']} x {db['duct_od']} mm", "size": "", "length_m": db["length_m"], "from": "", "invert_end_mm": "", "clash": f"{db['pits']} pull pits"})
    e = ug.get("earthing") or {}
    if e:
        rows.append({"item": "EARTH-RING", "type": e["conductor"], "size": "", "length_m": e["length_m"], "from": "", "invert_end_mm": "", "clash": f"{e['rods']} rods"})
    out["underground_schedule"] = rows
    out["foundation_schedule"] = [{"id": f["id"], "for": f["for"], "size_mm": f["side_mm"], "load_kN": f["load_kN"], "top_mm": f["hi"][2], "bottom_mm": f["lo"][2]} for f in ug.get("foundations", [])]
    sy = s.get("instrument_systems") or {}
    out["hookup_schedule"] = [{"tag": h["tag"], "hookup": h["hookup"], "tubing_m": h["tubing_m"], "limit_m": h["tube_limit_m"], "components": "; ".join(f"{n} x {q}" if not n.endswith("(m)") else f"{n}: {q}" for n, q in h["components"]), "ok": h["ok"]} for h in sy.get("hookups", [])]
    out["instrument_datasheets"] = sy.get("datasheets", [])
    out["io_list"] = [{k: r[k] for k in ("tag", "system", "signal", "card", "channel", "jb", "desc")} for r in sy.get("io_list", [])]
    out["io_cards"] = [{"group": k, **v} for k, v in (sy.get("io_cards") or {}).items()]
    out["cause_and_effect"] = (sy.get("sis") or {}).get("ce", [])
    out["analysers"] = [{"tag": a["tag"], "line": a["line"], "shelter_x": a["shelter"][0], "shelter_y": a["shelter"][1], "sample_line_m": a["sample_m"], "ok": a["ok"]} for a in sy.get("analysers", [])]
    out["psv_hookup"] = [{"line": p["line"], "inlet_mm": p["inlet_mm"], "tail_nps": p["tail_nps"], "tail_clear": p["tail_clear"]} for p in sy.get("psv", [])]
    pr = s.get("protection") or {}
    out["protection_schedule"] = [{"tag": m["tag"], "kW": m["kw"], "volt": m["volt"], "starter": m["starter"], "settings": "; ".join(f"{k} {v}" for k, v in m["settings"].items()), "isc_kA": m["isc_ka"], "cable": m["cable_size"],
                                   "min_mm2_thermal": m["min_size_thermal_mm2"], "upgraded": m["upgraded"], "earth_loop_ok": m["earth_loop_ok"]} for m in pr.get("motors", [])]
    out["earth_fault_loop"] = pr.get("earth_loop", [])
    out["termination_schedule"] = pr.get("terminations", [])
    out["local_control_stations"] = [{"id": l["id"], "motor": l["motor"], "x_mm": l["pos"][0], "y_mm": l["pos"][1], "functions": l["functions"], "distance_m": l["distance_m"]} for l in s.get("lcs", [])]
    out["heat_tracing_schedule"] = [{k: h[k] for k in ("id", "line", "maintain_c", "ambient_c", "required_w_m", "rating_w_m", "traces", "length_m", "max_circuit_m", "circuits", "kw")} for h in s.get("heat_tracing", [])]
    hz = s.get("hazardous") or {}
    out["hazardous_zones"] = [{"equipment": z["equipment"], "zone": z["zone"], "gas_group": z["gas_group"], "temp_class": z["temp_class"], "lo": z["lo"], "hi": z["hi"]} for z in hz.get("zones", [])]
    out["ex_equipment_list"] = hz.get("devices", [])
    out["tray_bom"] = (s.get("trays") or {}).get("bom", [])
    out["tray_fittings"] = [{"kind": f["kind"], "x_mm": f["at"][0], "y_mm": f["at"][1], "z_mm": f["at"][2], "width_mm": f["width"], "radius_mm": f["radius_mm"], "trays": " ".join(f["trays"])} for f in (s.get("trays") or {}).get("fittings", [])]
    return out
