"""Build a DRAFT autoplant project from a hand-read connectivity CSV.
Equipment sizes are NOT on the P&IDs: kinds come from tag prefix and sizes are catalog defaults (flagged)."""
import csv, json, re, sys
src, out = sys.argv[1], sys.argv[2]
KIND = {"P": "pump", "R": "vessel_vertical", "V": "vessel_vertical", "X": "vessel_vertical",
        "GN": "vessel_vertical", "AC": "exchanger", "B": "pump", "E": "exchanger", "H": "exchanger", "F": "vessel_vertical"}
TAG = re.compile(r"^([A-Z]{1,2})-\d{3}[A-Z]?$")
rows = list(csv.DictReader(open(src)))
eq = {}
def tag(v):
    m = TAG.match(v)
    return m.group(1) if m else None
for r in rows:
    for k in ("from", "to"):
        v = r[k]
        if tag(v) and v not in eq:
            eq[v] = {"id": v, "kind": KIND.get(tag(v), "generic"), "area": "Unit 012 (DRAFT)"}
# lines I read as gas / vapour / dust carriers (no gravity head): everything into the blower KOD V-004, the cyclone and scrubber gas path, the filter-vessel V-014 gas path
GAS_TO = {"V-004", "X-003", "V-014"}
GAS_PAIRS = {("X-003", "GN-005A"), ("GN-005A", "X-005"), ("V-013", "X-003"), ("X-004", "V-014")}
lines, seen = [], set()
for r in rows:
    f, t = r["from"], r["to"]
    if f not in eq or t not in eq or f == t: continue
    key = (r["line_number"], f, t)
    if key in seen: continue
    seen.add(key)
    try: nps = float(r["nps"]) if r["nps"] else 2.0
    except ValueError: nps = 2.0
    m = re.search(r"-([A-Z]+)-012-", r["line_number"])
    lines.append({"id": f"L-{len(lines)+1:03d}", "from": f, "to": t, "nps": nps, "spec": "A1",
                  "service": "GAS" if (t in GAS_TO or (f, t) in GAS_PAIRS) else ("RELIEF" if re.search(r"psv|relief", r["note"], re.I) else "VENT" if re.search(r"vent|atmosphere", r["note"], re.I)
                              else "GAS" if re.search(r"\bgas\b|header", r["note"], re.I) else (m.group(1) if m else "process")), "valves": [],
                  "design_temp_c": 60, "design_pressure_bar": 10})
deg = {}
for l in lines:
    for k in ("from", "to"): deg[l[k]] = deg.get(l[k], 0) + 1
for e in eq.values():
    n = deg.get(e["id"], 0)
    if n > 5:   # hub equipment: assumed size grown so every connection gets a nozzle slot (ASSUMED, not on the P&ID)
        e["size"] = [1500 + 250 * n, 1500 + 250 * n, 3000 + 150 * n]
        e["kind"] = "vessel_vertical"
json.dump({"name": "IOCL unit 012 DRAFT (read by eye, sizes assumed)", "standard": "generic",
           "equipment": list(eq.values()), "lines": lines}, open(out, "w"), indent=1)
print(len(eq), "equipment,", len(lines), "lines ->", out)
