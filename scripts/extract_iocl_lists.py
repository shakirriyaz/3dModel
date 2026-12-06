"""Equipment list and line list from the project PDFs (text and tables only; no connectivity).
Usage: python scripts/extract_iocl_lists.py EQUIPMENT_LIST.pdf PID.pdf OUTDIR"""
import csv, os, re, sys, collections
import fitz


def clean(s):
    return re.sub(r"\s+", " ", (s or "").replace("\n", " ")).strip()


def num(s, key):
    m = re.search(key + r"\s*[:=]?\s*([\d.]+)", s or "")
    return float(m.group(1)) if m else None


def equipment(path):
    rows, doc = [], fitz.open(path)
    for pno, page in enumerate(doc, 1):
        for t in page.find_tables():
            tb = t.extract()
            head = [clean(c).lower() for c in tb[0]]
            body = tb[1:] if head and head[0].startswith("s") and "tag" in " ".join(head) else tb
            if "tag" not in " ".join(head):          # continuation table: reuse the previous header
                head = getattr(equipment, "last", head)
                body = tb
            equipment.last = head
            for r in body:
                if len(r) != len(head) or not re.search(r"\d", clean(r[2] if len(r) > 2 else "")):
                    continue
                d = dict(zip(head, [clean(c) for c in r]))
                tag = d.get("tag no.", "")
                if not tag:
                    continue
                rows.append((pno, head, d))
    return rows


def classify(tag):
    m = re.search(r"-([A-Z]+)-", tag)
    return {"R": "reactor", "C": "column", "P": "pump", "TK": "tank", "V": "vessel", "E": "exchanger", "EH": "electric heater", "EA": "air cooler",
            "CF": "filter (package)", "SM": "static mixer (package)", "X": "package", "WFE": "wiped film evaporator"}.get(m.group(1) if m else "", "other")


def build_equipment(path):
    out = []
    for pno, head, d in equipment(path):
        tag = re.sub(r"\s+", "", d["tag no."].split(" ")[0]) if False else d["tag no."]
        m = re.match(r"(284-\s?[A-Z]+-\d+)\s*(.*)$", tag)
        base = re.sub(r"\s", "", m.group(1)) if m else tag
        spares = re.sub(r"\s", "", m.group(2)) if m else ""
        dims = " ".join(d.get(k, "") for k in head if k.startswith("dim") or "height" in k or "dia" in k or k.startswith("capacity"))
        r = {"tag": base, "units": spares, "class": classify(base), "service": d.get("service", ""), "type": d.get("type", "") or d.get("orientation", ""),
             "source_page": pno, "dimensions_text": dims}
        r["diameter_mm"] = num(dims, r"(?:Dia|Shell ID)")
        r["height_or_length_mm"] = num(dims, r"(?:Ht|Height|Tan-to-Tan Height|L|Tube Len)")
        flow = d.get("rated flow m3/hr / head, m", "")
        mm = re.match(r"([\d.]+)\s*/\s*([\d.]+)", flow)
        r["flow_m3h"], r["head_m"] = (float(mm.group(1)), float(mm.group(2))) if mm else (None, None)
        r["duty_gcal_h"] = d.get("duty (gcal/hr)", "") or None
        r["moc"] = d.get("moc", "")
        r["notes"] = ""
        if r["class"] == "tank":
            r["notes"] = "dimensions in the source are 'Dia:8 Height:5' with no unit - metres assumed (200 m3)"
            r["diameter_mm"], r["height_or_length_mm"] = 8000.0, 5000.0
        if r["class"] == "vessel" and "horizontal" in r["type"].lower():
            r["notes"] = "horizontal; Dia / L as given" + ("; boot: " + dims.split("Boot:")[1] if "Boot:" in dims else "")
        if r["class"] == "package" and "x" in d.get("capacity", ""):
            r["notes"] = d["capacity"]
        out.append(r)
    # wiped film evaporators: the table row has no dimensions, the text line does
    out = [r for r in out if not r["tag"].startswith("WFE")]
    for page in fitz.open(path):
        for m in re.finditer(r"(WFE-\d)\s*\n?\s*Dimension\s+([\d.]+)x([\d.]+)x([\d.]+)", page.get_text()):
            out.append({"tag": m.group(1), "units": "", "class": "wiped film evaporator", "service": "Wiped Film Evaporator", "type": "package", "source_page": 5, "dimensions_text": f"{m.group(2)}x{m.group(3)}x{m.group(4)} (LxWxH, unit not stated - metres assumed)",
                        "diameter_mm": None, "height_or_length_mm": float(m.group(4)) * 1000, "flow_m3h": None, "head_m": None, "duty_gcal_h": None, "moc": "", "notes": "unit assumed metres"})
    return out


LINE = re.compile(r'^(X|[\d.]+)?"?-([A-Z]{1,4})-(\d{3})-(\d{4})-([A-Z]\d{1,2}[A-Z])(-[A-Z]{1,3})?$')


def build_lines(path):
    doc = fitz.open(path)
    found = collections.defaultdict(lambda: {"sizes": set(), "pages": set(), "insul": set()})
    tags = collections.defaultdict(set)
    for pno, page in enumerate(doc, 1):
        text = page.get_text()
        for b in page.get_text("dict")["blocks"]:
            for ln in b.get("lines", []):
                s = clean("".join(sp["text"] for sp in ln["spans"]))
                m = LINE.match(s.replace('" -', '"-').replace(" ", ""))
                if m:
                    size, svc, area, seq, cls, ins = m.groups()
                    k = (svc, area, seq, cls)
                    found[k]["pages"].add(pno)
                    if size:
                        found[k]["sizes"].add(size)
                    if ins:
                        found[k]["insul"].add(ins.strip("-"))
        for t in re.findall(r"\b(?:[A-Z]{1,3})-\d{3}\s?[A-C]?\b", text):
            tags[pno].add(re.sub(r"\s", "", t))
    rows = []
    for (svc, area, seq, cls), v in sorted(found.items(), key=lambda kv: (kv[0][1], kv[0][2], kv[0][0])):
        sizes = sorted(v["sizes"], key=lambda x: (x == "X", float(x) if x != "X" else 99))
        known = [s for s in sizes if s != "X"]
        nps = known[0] if known else ""
        flags = []
        if not known:
            flags.append("size not given (X or missing)")
        if len(known) > 1:
            flags.append("different sizes on different sheets: " + "/".join(known))
        if nps and float(nps) <= 0.75 and svc in ("P", "FL", "SL", "N", "WDM", "CWS", "CWR", "WCR"):
            flags.append("NPS <= 0.75 on a process / utility line - check (draft drawing)")
        eqs = sorted({t for p in v["pages"] for t in tags[p] if re.match(r"(V|P|E|R|C|GN|H|EA|EH)-", t) and t not in ("P-012", "H-012")})
        rows.append({"line_number": f'{nps or "X"}"-{svc}-{area}-{seq}-{cls}' + ("-" + "/".join(sorted(v["insul"])) if v["insul"] else ""), "nps": nps, "service_code": svc, "area": area, "sequence": seq,
                     "piping_class": cls, "insulation_code": "/".join(sorted(v["insul"])), "sheets": " ".join(str(p) for p in sorted(v["pages"])), "equipment_on_sheets": " ".join(eqs), "flags": "; ".join(flags)})
    return rows


def write(path, rows):
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


if __name__ == "__main__":
    eq_pdf, pid_pdf, out = sys.argv[1:4]
    os.makedirs(out, exist_ok=True)
    eqs, lines = build_equipment(eq_pdf), build_lines(pid_pdf)
    write(f"{out}/equipment_list.csv", eqs)
    write(f"{out}/line_list.csv", lines)
    try:
        import openpyxl
        wb = openpyxl.Workbook()
        for name, rows in (("Equipment", eqs), ("Lines", lines)):
            ws = wb.active if name == "Equipment" else wb.create_sheet()
            ws.title = name
            ws.append(list(rows[0]))
            for r in rows:
                ws.append([r[k] for k in rows[0]])
        wb.save(f"{out}/equipment_and_lines.xlsx")
    except ImportError:
        pass
    print(len(eqs), "equipment rows,", len(lines), "lines")
