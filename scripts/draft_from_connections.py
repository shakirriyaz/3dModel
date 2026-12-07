"""Build a DRAFT autoplant project from a hand-read connectivity CSV.
Equipment sizes are NOT on the P&IDs: kinds come from tag prefix and sizes are catalog defaults (flagged)."""
import csv, json, re, sys
src, out = sys.argv[1], sys.argv[2]
inv = sys.argv[3] if len(sys.argv) > 3 else None      # optional: inventory CSV read from an engineer model (tag,nozzles,supports,motor,agitator,platform)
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
if inv:
    nwd = {r["tag"]: r for r in csv.DictReader(open(inv))}
    for t, r in nwd.items():                                  # items in the engineer model that no P&ID sheet I read shows: added, not connected
        if t not in eq and tag(t) and t + "A" not in eq and t + "A" not in nwd:   # (a bare P-004 / V-003 is the A/B group node, not a machine)
            eq[t] = {"id": t, "kind": KIND.get(tag(t), "generic"), "area": "Unit 012 (DRAFT)", "description": "in the engineer model, not on the P&ID sheets read: NOT CONNECTED"}
    have = {k for l in lines for k in (l["from"], l["to"])}
    for t in sorted(eq):                                       # standby B of an A/B pair: same connections as A (assumed parallel train)
        m = re.match(r"^(.*\d)B$", t)
        a = m.group(1) + "A" if m else None
        if a and a in eq and t not in have and a in have and "NOT CONNECTED" in eq[t].get("description", ""):
            for l in [x for x in lines if a in (x["from"], x["to"])]:
                lines.append({**l, "id": f"L-{len(lines)+1:03d}", "from": t if l["from"] == a else l["from"], "to": t if l["to"] == a else l["to"]})
            eq[t]["description"] = f"standby of {a}: connections copied from {a} (ASSUMED parallel train)"
    for t, e in eq.items():
        r = nwd.get(t)
        if r:
            bits = [f"{r['nozzles']} nozzles in the engineer model"] + [w for w in ("motor", "agitator", "platform") if r[w] == "True"]
            e["description"] = (e.get("description", "") + " | " if e.get("description") else "") + ", ".join(bits)
json.dump({"name": "IOCL unit 012 DRAFT (read by eye, sizes assumed)", "standard": "generic",
           "equipment": list(eq.values()), "lines": lines}, open(out, "w"), indent=1)
print(len(eq), "equipment,", len(lines), "lines ->", out)
