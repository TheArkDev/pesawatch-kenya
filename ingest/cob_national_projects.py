#!/usr/bin/env python3
"""National development projects (FY2025/26) from the 'Projects Implementation Status' tables of the national report.

Each State Department's chapter has a table like 'Table 4.4: <State Department> Projects Implementation Status' with:
project name, expected start (d.m.yy), expected end, source of funds, value of the project, funding in FY2025/26,
expenditure in FY2025/26, cumulative expenditure to 30 June 2026 (all KSh millions) and percentage of completion.
Names wrap over several lines, so this reuses the word-position name logic from cob_national_votes.py.
Nothing is written to D1. Output: reports/cob_national_projects.json and the job summary.
Per-row checks (no table totals exist): cumulative expenditure <= project value, completion 0-100, dates parse.
"""
import json
import os
import re

import pdfplumber
from pypdf import PdfReader

import cob_national_votes as nv

PAGE_FROM, PAGE_TO = 90, 340
DATE_RE = re.compile(r"^\d{1,2}\.\d{1,2}\.\d{2,4}$")
AMT_RE = re.compile(r"^\(?-?\d[\d,]*(?:\.\d+)?\)?$|^[-\u2013\u2014]$")
TITLE_RE = re.compile(r"Table\s+\d+\.\d+:\s+(.{3,220}?)\s+Projects?\s+Implementation\s+Status", re.I | re.S)
ROW_TOL = 3.5


def parse_date(tok):
    m = re.match(r"^(\d{1,2})\.(\d{1,2})\.(\d{2,4})$", tok or "")
    if not m:
        return None
    d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
    y = y if y > 99 else (2000 + y if y <= 49 else 1900 + y)
    if not (1 <= d <= 31 and 1 <= mo <= 12):
        return None
    return f"{y:04d}-{mo:02d}-{d:02d}"


def page_titles(page):
    """(y, department) for each 'Projects Implementation Status' title on the page."""
    lines = page.extract_text_lines(return_chars=False)
    out = []
    for i, ln in enumerate(lines):
        t = ln["text"]
        if re.match(r"\s*Table\s+\d+\.\d+:", t):
            joined = " ".join(l["text"] for l in lines[i:i + 3])
            m = TITLE_RE.search(re.sub(r"\s+", " ", joined))
            if m:
                out.append(((ln["top"] + ln["bottom"]) / 2.0, re.sub(r"\s+", " ", m.group(1)).strip()))
    return out


def page_projects(page, state):
    words = page.extract_words(x_tolerance=1.5, y_tolerance=2, keep_blank_chars=False, extra_attrs=["fontname", "size"])
    for w in words:
        w["yc"] = (w["top"] + w["bottom"]) / 2.0
    exp = [w for w in words if w["text"].lower() == "expected"]
    if exp:
        state["x0"] = min(w["x0"] for w in exp) - 3
    x0 = state.get("x0")
    if x0 is None:
        return []
    titles = page_titles(page)
    if titles:
        state["title"] = titles[-1][1]
    data = sorted((w for w in words if w["x0"] >= x0 - 1), key=lambda w: w["yc"])
    clusters = []
    for w in data:
        if clusters and abs(clusters[-1][-1]["yc"] - w["yc"]) <= ROW_TOL:
            clusters[-1].append(w)
        else:
            clusters.append([w])
    clusters = [c for c in clusters if sum(1 for w in c if DATE_RE.match(w["text"])) >= 1 and len(c) >= 5]
    if not clusters:
        return []
    rows, used = [], set()
    for c in clusters:
        cells = sorted(c, key=lambda w: w["x0"])
        used |= {id(w) for w in cells}
        toks = [w["text"] for w in cells]
        dates = [t for t in toks if DATE_RE.match(t)][:2]
        after = toks[toks.index(dates[-1]) + 1:] if dates else toks
        amounts, source, in_amounts = [], [], False
        for t in after:                     # source-of-funds words come first, then the numbers
            if not in_amounts and AMT_RE.match(t):
                in_amounts = True
            (amounts if in_amounts else source).append(t)
        title = state.get("title")
        above = [ty for ty, dep in titles if ty < sum(w["yc"] for w in c) / len(c)]
        if titles and above:
            title = [dep for ty, dep in titles if ty == max(above)][0]
        rows.append({"yc": sum(w["yc"] for w in cells) / len(cells), "dates": dates, "source": " ".join(source).strip(),
                     "amounts": amounts, "frags": [], "title": title})
    name_right = x0 - 1
    name_words = [w for w in words if id(w) not in used and w["x1"] <= name_right + 1 and not re.fullmatch(r"\d+", w["text"])]
    name_words.sort(key=lambda w: (w["yc"], w["x0"]))
    lines = []
    for w in name_words:
        if lines and abs(lines[-1]["yc"] - w["yc"]) <= nv.LINE_TOL:
            lines[-1]["words"].append(w)
        else:
            lines.append({"yc": w["yc"], "words": [w]})
    for ln in lines:
        ln["text"] = " ".join(w["text"] for w in sorted(ln["words"], key=lambda w: w["x0"]))
        ln["bold"] = any("bold" in (w.get("fontname") or "").lower() for w in ln["words"])
    spacing = sorted(b["yc"] - a["yc"] for a, b in zip(lines, lines[1:]) if 7 < b["yc"] - a["yc"] < 25)
    line_h = spacing[len(spacing) // 4] if spacing else 10.0
    rest = []
    for ln in lines:
        near = min(rows, key=lambda r: abs(r["yc"] - ln["yc"]))
        if abs(near["yc"] - ln["yc"]) <= nv.LINE_TOL + 1.0:
            near["frags"].append((ln["yc"], ln["text"]))
            near["own_text"] = (near.get("own_text", "") + " " + ln["text"]).strip()
        elif not ln["bold"] and not re.match(r"(?i)^(source|note)\b", ln["text"]) and not re.match(r"(?i)^table\b", ln["text"]):
            rest.append(ln)
    if not nv.assign_by_blocks(rows, rest, line_h):
        nv.split_names(rows, rest, line_h)
    out = []
    for r in rows:
        frags = [t for _, t in sorted(r["frags"])]
        out.append({"title": r["title"], "name": nv.join_name(frags), "name_lines": frags, "start_raw": (r["dates"] + [None, None])[0],
                    "end_raw": (r["dates"] + [None, None])[1], "source": r["source"], "amounts_raw": r["amounts"], "yc": round(r["yc"], 1)})
    return out


def finish(p):
    a = [nv.to_float(x) for x in p["amounts_raw"]]
    p["start"], p["end"] = parse_date(p.pop("start_raw")), parse_date(p.pop("end_raw"))
    flags = []
    if len(a) >= 5:
        value, funding, exp_fy, cum, pct = a[-5:]
    else:
        value = funding = exp_fy = cum = pct = None
        flags.append("amounts_missing")
    p.update(value_mn=value, funding_fy_mn=funding, expenditure_fy_mn=exp_fy, cumulative_mn=cum, pct_complete=pct)
    if value is not None and cum is not None and cum > value * 1.001 + 0.01:
        flags.append("cumulative_exceeds_value")
    if pct is not None and not (0 <= pct <= 100):
        flags.append("pct_out_of_range")
    if p["start"] is None or p["end"] is None:
        flags.append("date_unreadable")
    elif p["end"] < p["start"]:
        flags.append("end_before_start")
    p["flags"] = flags
    return p


def extract(path):
    reader = PdfReader(path)
    n = min(PAGE_TO, len(reader.pages))
    cands = []
    for i in range(PAGE_FROM, n + 1):
        try:
            txt = reader.pages[i - 1].extract_text(extraction_mode="layout") or ""
        except TypeError:
            txt = reader.pages[i - 1].extract_text() or ""
        if len(re.findall(r"\b\d{1,2}\.\d{1,2}\.\d{2,4}\b", txt)) >= 2 or re.search(r"Projects?\s+Implementation\s+Status", txt, re.I):
            cands.append(i)
    state, projects = {}, []
    with pdfplumber.open(path) as pdf:
        for pg in cands:
            try:
                rows = page_projects(pdf.pages[pg - 1], state)
            except Exception as e:  # noqa: BLE001
                rows = []
                projects.append({"page": pg, "error": f"{type(e).__name__}: {str(e)[:120]}"})
            for r in rows:
                r["page"] = pg
                projects.append(finish(r))
    return projects, cands


def main():
    from cob_national_profile import get_pdf
    os.makedirs("reports", exist_ok=True)
    path, sha = get_pdf()
    projects, cands = extract(path)
    good = [p for p in projects if "error" not in p]
    by_dept = {}
    for p in good:
        by_dept.setdefault(p["title"] or "(no title)", []).append(p)
    res = {"pdf_sha256": sha, "candidate_pages": cands, "projects": projects}
    with open("reports/cob_national_projects.json", "w", encoding="utf-8") as f:
        json.dump(res, f, indent=1, ensure_ascii=False)
    import csv
    with open("reports/projects_review.csv", "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["page", "department", "name", "start", "end", "source", "value_mn", "funding_fy_mn", "expenditure_fy_mn", "cumulative_mn", "pct_complete", "flags"])
        for p in good:
            w.writerow([p["page"], p["title"], p["name"], p["start"], p["end"], p["source"], p["value_mn"], p["funding_fy_mn"],
                        p["expenditure_fy_mn"], p["cumulative_mn"], p["pct_complete"], ",".join(p["flags"])])
    flagged = [p for p in good if p["flags"]]
    lines = ["## National projects", "", f"- {len(good)} projects across {len(by_dept)} departments ({len(cands)} candidate pages); "
             f"{len(flagged)} with row flags",
             f"- total project value (KSh million): {round(sum(p['value_mn'] or 0 for p in good), 2):,}; cumulative expenditure: "
             f"{round(sum(p['cumulative_mn'] or 0 for p in good), 2):,}"]
    for dep, ps in list(by_dept.items())[:60]:
        lines.append(f"  - {dep[:70]}: {len(ps)} projects")
    text = "\n".join(lines)
    print(text)
    pth = os.environ.get("GITHUB_STEP_SUMMARY")
    if pth:
        with open(pth, "a", encoding="utf-8") as f:
            f.write(text + "\n")


if __name__ == "__main__":
    main()
