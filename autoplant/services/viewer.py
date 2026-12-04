"""Plant-services layers for the 3D viewer: {layer: {label, boxes: [[lo, hi, colour]], paths: [[points, radius, colour]]}}."""
from __future__ import annotations
from .trays import _tray_box, _drop_box


def _duct_box(d):
    a, b = d["a"], d["b"]
    alongx = abs(a[0] - b[0]) >= abs(a[1] - b[1])
    lo = [min(a[0], b[0]) - (0 if alongx else d["w"] / 2), min(a[1], b[1]) - (d["w"] / 2 if alongx else 0), a[2] - d["h"] / 2]
    hi = [max(a[0], b[0]) + (0 if alongx else d["w"] / 2), max(a[1], b[1]) + (d["w"] / 2 if alongx else 0), a[2] + d["h"] / 2]
    return [lo, hi]


def layers(prj) -> dict:
    s = prj.services or {}
    if not s:
        return {}
    L = {}
    ins = {"label": "instruments", "boxes": [], "paths": []}
    for i in s.get("instruments", []):
        if i.get("body"):
            col = "#ff4d4d" if i["access"] == "none" else {"GD": "#e8892b", "FD": "#e8452b", "MCP": "#d62b2b", "XV": "#b05fd6", "AT": "#6fd0c0"}.get(i["type"], "#2fb4a8")
            ins["boxes"].append([i["body"][0], i["body"][1], col])
            if i.get("post"):
                ins["boxes"].append([i["post"][0], i["post"][1], "#7f8794"])
            c = [(i["body"][0][k] + i["body"][1][k]) / 2 for k in range(3)]
            ins["paths"].append([[i["tap"], c], 8, "#2fb4a8"])
    for j in s.get("junction_boxes", []):
        if j.get("body"):
            ins["boxes"].append([j["body"][0], j["body"][1], "#e0a030"])
    for a in (s.get("instrument_systems") or {}).get("analysers", []):
        ins["boxes"].append([a["shelter_box"][0], a["shelter_box"][1], "#cfd8dc"])
    for l in s.get("lcs", []):
        ins["boxes"].append([l["body"][0], l["body"][1], "#4caf50"])
    for h in s.get("heat_tracing", []):
        if h.get("body"):
            ins["boxes"].append([h["body"][0], h["body"][1], "#ff9f43"])
    for m in (s.get("electrical") or {}).get("masts", []):
        ins["boxes"].append([m["body"][0], m["body"][1], "#c9c24a"])
    L["instruments"] = ins
    tr = {"label": "cable trays", "boxes": [], "paths": []}
    for t in (s.get("trays") or {}).get("trays", []):
        col = "#d94f4f" if t["kind"] == "power" else "#4f8fd9"
        if t["role"] == "drop":
            c = [(t["a"][0] + t["b"][0]) / 2, (t["a"][1] + t["b"][1]) / 2]
            b = _drop_box((c[0], c[1], 0), t["a"][2], t["b"][2], 250.0)
        else:
            b = _tray_box(t["a"], t["b"], t["w"], t["depth"])
        tr["boxes"].append([list(b[0]), list(b[1]), col])
    for sp in (s.get("trays") or {}).get("supports", []):
        tr["boxes"].append([sp["lo"], sp["hi"], "#7f8794"])
    L["trays"] = tr
    b = s.get("building")
    if b:
        bl = {"label": "substation / control building", "boxes": [], "paths": []}
        lo, hi = b["lo"], b["hi"]
        t_ = 200.0
        for wlo, whi in (([lo[0], lo[1], 0], [hi[0], lo[1] + t_, hi[2]]), ([lo[0], hi[1] - t_, 0], [hi[0], hi[1], hi[2]]), ([lo[0], lo[1], 0], [lo[0] + t_, hi[1], hi[2]]), ([hi[0] - t_, lo[1], 0], [hi[0], hi[1], hi[2]])):
            bl["boxes"].append([wlo, whi, "#8c97a6"])
        bl["boxes"].append([[lo[0], lo[1], -150.0], [hi[0], hi[1], 0.0], "#59606b"])
        r = b["rooms"][0]
        bl["boxes"].append([[r["hi"][0] - t_ / 2, lo[1], 0], [r["hi"][0] + t_ / 2, hi[1], hi[2]], "#a0a9b6"])
        L["building"] = bl
        hv = s.get("hvac") or {}
        h = {"label": "HVAC", "boxes": [], "paths": []}
        for u in hv.get("units", []):
            h["boxes"].append([u["lo"], u["hi"], "#7fc4d9" if u["role"] == "duty" else "#a9b8c0"])
        for d in hv.get("ducts", []):
            h["boxes"].append([*_duct_box(d), "#c8d3dc"])
        for f in hv.get("diffusers", []):
            p = f["pos"]
            h["boxes"].append([[p[0] - 200, p[1] - 200, p[2] - 40], [p[0] + 200, p[1] + 200, p[2]], "#eef3f6"])
        L["hvac"] = h
    hz = s.get("hazardous") or {}
    if hz.get("zones"):
        zl = {"label": "hazardous zones (placeholder)", "boxes": [], "paths": []}
        for z in hz["zones"]:
            lo, hi = z["lo"], z["hi"]
            col = "#ff5252" if z["zone"] == 1 else "#ffd24d"
            c = [[lo[0], lo[1]], [hi[0], lo[1]], [hi[0], hi[1]], [lo[0], hi[1]]]
            for k in range(4):
                a, b = c[k], c[(k + 1) % 4]
                zl["paths"].append([[[a[0], a[1], lo[2]], [b[0], b[1], lo[2]]], 20.0, col])
                zl["paths"].append([[[a[0], a[1], hi[2]], [b[0], b[1], hi[2]]], 20.0, col])
                zl["paths"].append([[[a[0], a[1], lo[2]], [a[0], a[1], hi[2]]], 20.0, col])
        L["hazardous"] = zl
    ug = s.get("underground") or {}
    u = {"label": "underground (drains, fire water, duct bank, earth)", "boxes": [], "paths": []}
    for d in ug.get("drains", []):
        pts = d.get("path") or [d["a"], d["b"]]
        u["paths"].append([pts, 55.0 if d["kind"] == "lateral" else 110.0, "#4f6f8f"])
    for m in ug.get("manholes", []):
        p = m["pos"]
        u["boxes"].append([[p[0] - 600, p[1] - 600, m["invert_mm"]], [p[0] + 600, p[1] + 600, 60.0], "#8a8f99"])
    sp_ = ug.get("sump")
    if sp_:
        p = sp_["pos"]
        u["boxes"].append([[p[0] - 1500, p[1] - 1500, sp_["invert_mm"]], [p[0] + 1500, p[1] + 1500, 100.0], "#6f7a88"])
    fw = ug.get("firewater") or {}
    if fw:
        u["paths"].append([fw["ring"], fw["dn"] / 2, "#e04a3a"])
        for h_ in fw["hydrants"]:
            p = h_["pos"]
            u["paths"].append([[[p[0], p[1], -1000.0], [p[0], p[1], 900.0]], 60.0, "#e04a3a"])
    db = ug.get("duct_bank") or {}
    if db:
        u["paths"].append([db["path"], 150.0, "#e0a030"])
        for br in db.get("branches", []):
            u["paths"].append([[[br["from"][0], br["from"][1], -600.0], [br["to"][0], br["to"][1], -600.0]], 90.0, "#e0a030"])
    if ug.get("earthing"):
        u["paths"].append([ug["earthing"]["ring"], 18.0, "#59c25a"])
    L["underground"] = u
    f = {"label": "foundations", "boxes": [[x["lo"], x["hi"], "#9a9486"] for x in ug.get("foundations", [])], "paths": []}
    L["foundations"] = f
    return L
