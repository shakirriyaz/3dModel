"""DEXPI 2.x (2.0 / 2.0.1) reader - the generic `<Model><Object type="Plant/...">` XML of the current DEXPI specification (not the older Proteus 4.x schema read by io_dexpi).

Equipment: `Plant/ProcessEquipment.*` objects with nozzles (tag from TagName).  Piping: PipingNetworkSystems whose segments share items (nozzles, tees, valves, reducers, off-page
connectors) form one network; the flow direction is taken from the segments' source -> target (DEXPI records it), so a network that goes from equipment A to equipment B becomes a line
A -> B, further equipment terminals become branches tee'd into it, a single equipment terminal with an off-page connector or blind end becomes a stub to the boundary.
Size: nominal diameter (DN / NPS representation) of the system; class: PipingClassCode; service: FluidCode; valves: from the items on the segments."""
from __future__ import annotations
import re
import xml.etree.ElementTree as ET
from .model import Project, Equipment, Nozzle, Line
from .catalog import PIPE_OD

VALVES = (("Safety", "relief"), ("Relief", "relief"), ("Check", "check"), ("Ball", "ball"), ("Globe", "globe"), ("Butterfly", "butterfly"), ("Gate", "gate"), ("Plug", "ball"), ("Valve", "gate"))


def _safe(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9_\-]", "_", str(s))


def _data(o, prop):
    for d in o.findall("Data"):
        if d.get("property") == prop and len(d):
            c = d[0]
            return (c.text or c.get("data") or "").strip()
    return ""


def _kind(cls: str) -> str:
    c = cls.lower()
    if "pump" in c:
        return "pump"
    if "heatexchanger" in c or "heater" in c or "cooler" in c or "condenser" in c or "reboiler" in c:
        return "exchanger"
    if "tank" in c:
        return "tank"
    if "column" in c:
        return "column"
    if "vessel" in c or "drum" in c or "separator" in c:
        return "vessel_vertical"
    return "generic"


def _valve(cls: str):
    for key, name in VALVES:
        if key.lower() in cls.lower():
            return name
    return None


def _nps(text: str, kind: str):
    m = re.search(r"\d+(?:\.\d+)?", text or "")
    if not m:
        return None
    x = float(m.group())
    inch = (kind or "").upper().startswith("NPS") or "in" in (text or "").lower() or '"' in (text or "")
    return min(PIPE_OD, key=lambda k: abs(k - (x if inch and x <= 48 else x / 25.4)))


def load_dexpi2(path: str) -> Project:
    root = ET.parse(path).getroot()
    ids = {o.get("id"): o for o in root.iter("Object") if o.get("id")}
    parent = {c: p for p in root.iter() for c in p}
    notes: list[str] = []
    # ---- equipment and nozzles
    equipment: list[Equipment] = []
    nozzle_of: dict[str, tuple[str, str]] = {}
    used = set()
    for o in root.iter("Object"):
        t = o.get("type") or ""
        if not t.startswith("Plant/ProcessEquipment.") or o.find("./Components[@property='Nozzles']") is None:
            continue
        anc, nested = parent.get(o), False
        while anc is not None:
            if anc.tag == "Object" and (anc.get("type") or "").startswith("Plant/ProcessEquipment."):
                nested = True
                break
            anc = parent.get(anc)
        if nested:
            continue
        tag = _safe(_data(o, "TagName") or o.get("id"))
        while tag in used:
            tag += "_"
        used.add(tag)
        eq = Equipment(id=tag, kind=_kind(t.split(".")[-1]))
        for n in o.findall("./Components[@property='Nozzles']/Object"):
            nid = _safe(_data(n, "SubTagName") or n.get("id"))
            eq.nozzles.append(Nozzle(id=nid))
            nozzle_of[n.get("id")] = (tag, nid)
        equipment.append(eq)
    if not equipment:
        raise ValueError("No equipment found - unsupported DEXPI dialect?")
    # ---- networks: segments sharing items
    segs = [o for o in root.iter("Object") if o.get("type") == "Plant/Piping.PipingNetworkSegment"]
    parent_sys = {}
    for s in segs:
        p = parent.get(s)
        while p is not None and not (p.tag == "Object" and p.get("type") == "Plant/Piping.PipingNetworkSystem"):
            p = parent.get(p)
        parent_sys[s] = p
    uf = {id(s): id(s) for s in segs}

    def find(a):
        while uf[a] != a:
            uf[a] = uf[uf[a]]
            a = uf[a]
        return a
    owner: dict[str, int] = {}
    seg_refs = {}
    for s in segs:
        refs = {"src": None, "dst": None, "items": []}
        for r in s.findall("References"):
            tgt = r.get("objects", "").lstrip("#")
            if r.get("property") == "SourceItem":
                refs["src"] = tgt
            elif r.get("property") == "TargetItem":
                refs["dst"] = tgt
        refs["items"] = [i.get("id") for i in s.findall("./Components[@property='Items']/Object") if i.get("id")]
        for c in s.findall("./Components[@property='Connections']/Object"):
            for r in c.findall("References"):
                if r.get("property") in ("SourceItem", "TargetItem"):
                    refs["items"].append(r.get("objects", "").lstrip("#"))
        seg_refs[id(s)] = refs
        for it in {refs["src"], refs["dst"]} | set(refs["items"]):
            if not it or it in nozzle_of:
                continue                                      # equipment nozzles end a network (they do not join two networks)
            if it in owner:
                uf[find(id(s))] = find(owner[it])
            else:
                owner[it] = id(s)
    groups: dict[int, list] = {}
    for s in segs:
        groups.setdefault(find(id(s)), []).append(s)
    lines: list[Line] = []
    used_ids: set[str] = set()
    assumed = 0
    for key in sorted(groups, key=lambda k: min(_data(parent_sys[s], "LineNumber") if parent_sys[s] is not None else "" for s in groups[k])):
        ss = groups[key]
        sources, targets, boundary, valves = [], [], 0, []
        for s in ss:
            r = seg_refs[id(s)]
            for end, lst in ((r["src"], sources), (r["dst"], targets)):
                if end in nozzle_of and nozzle_of[end] not in lst:
                    lst.append(nozzle_of[end])
                elif end in ids and ((ids[end].get("type") or "").endswith("OffPageConnector") or "BlindFlange" in (ids[end].get("type") or "") or "Cap" in (ids[end].get("type") or "")):
                    boundary += 1
            for it in r["items"] + [r["src"] or "", r["dst"] or ""]:
                o = ids.get(it)
                v = _valve((o.get("type") or "").split(".")[-1]) if o is not None and (o.get("type") or "").startswith("Plant/Piping.") else None
                if v and it not in {x[0] for x in valves}:
                    valves.append((it, v))
        terms = sources + [t for t in targets if t not in sources]
        if not terms:
            continue
        sysel = parent_sys[ss[0]]
        biggest = max(ss, key=lambda s: _nps(_data(s, "NominalDiameterRepresentation"), _data(s, "NominalDiameterTypeRepresentation")) or 0)
        nps = _nps(_data(biggest, "NominalDiameterRepresentation") or (_data(sysel, "NominalDiameterRepresentation") if sysel is not None else ""),
                   _data(biggest, "NominalDiameterTypeRepresentation") or "DN")
        if nps is None:
            nps, assumed = 4.0, assumed + 1
        num = _data(sysel, "LineNumber") if sysel is not None else ""
        lid = _safe(num or f"L{key}")
        while lid in used_ids:
            lid += "_"
        used_ids.add(lid)
        spec = _data(biggest, "PipingClassCode") or (_data(sysel, "PipingClassCode") if sysel is not None else "") or "A1"
        service = _data(biggest, "FluidCode") or (_data(sysel, "FluidCode") if sysel is not None else "")
        refs = lambda t: f"{t[0]}.{t[1]}"
        vl = [v for _, v in valves]
        up = sources[0] if sources else None
        down = next((t for t in targets if t != up), None)
        if up and down:
            lines.append(Line(id=lid, **{"from": refs(up)}, to=refs(down), nps=nps, spec=spec, service=service, valves=vl))
            extra = [t for t in terms if t not in (up, down)]
        elif len(terms) >= 2:
            lines.append(Line(id=lid, **{"from": refs(terms[0])}, to=refs(terms[1]), nps=nps, spec=spec, service=service, valves=vl))
            extra = terms[2:]
        else:
            lines.append(Line(id=lid, **{"from": refs(terms[0])}, to="@FREE", nps=nps, spec=spec, service=service, valves=vl))
            extra = []
        for j, t in enumerate(extra, 1):
            lines.append(Line(id=f"{lid}-B{j}", **{"from": refs(t)}, to="@" + lid, nps=min(nps, 2.0), spec=spec, service=service))
    if not lines:
        raise ValueError("No piping networks with nozzles found")
    if any(l.branch_of for l in lines):
        notes.append("branch line sizes assumed as min(header NPS, 2) - the P&ID file gives no branch size")
    if assumed:
        notes.append(f"{assumed} piping network(s) had no nominal diameter in the file; NPS 4 assumed")
    touched = {t.split(".")[0] for l in lines for t in (l.from_, l.to) if not t.startswith("@")}
    equipment = [e for e in equipment if e.id in touched]
    prj = Project(name=root.get("name") or "dexpi", equipment=equipment, lines=lines)
    prj.notes = notes + ["read from a DEXPI 2.x model (flow direction from the file); equipment sizes and positions are assumed"]
    return prj
