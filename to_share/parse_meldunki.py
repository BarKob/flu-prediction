"""
Parse PZH "Meldunki Epidemiologiczne - grypa" PDFs (old and new layouts) into ONE tidy CSV.

    python parse_meldunki.py                 # same as: pdfs/ -o meldunki.csv  (VS Code "Run" button works)
    python parse_meldunki.py pdfs/ -o meldunki.csv
    python parse_meldunki.py --debug pdfs/G_05_07.pdf      # print the text the parser sees

Requires:  pip install pandas pdfplumber

Output CSV columns (nothing else):
    source_file, period_start, period_end, days, region, cases, inc_week_per100k
  - region: 16 voivodeships (upper case, like e-zdrowie) + POLSKA (national row)
  - cases: number of cases + suspected cases in the reporting period
  - inc_week_per100k: incidence converted to cases per 100k per WEEK
Age groups, week-to-week change, population estimates etc. are deliberately dropped.

Robustness (old layouts are unverified - the checks decide what is accepted):
  * dates read from the PDF header (3 phrasings tried), never from the file name
  * region names matched case-insensitively, tolerant of spaces around the hyphen
  * table = first page whose rows pass all checks (so hospital/death tables are never used)
  * column order and unit of the incidence (per day / per period / per week) are DETECTED
    by requiring that the implied population of Poland is 36-40M
  * a file is only accepted if: 16 regions + Poland found, implied regional populations
    are plausible (0.7-6M), regions sum to Poland (1%). Failed files are NOT written to the
    CSV; they are listed in parse_log.txt with the reason.
Only reports overlapping 1 Dec - 21 Feb are kept (--window-start-month 10: from 1 Oct) (the window ISO-week inputs and
weeks 3-7 targets can touch); use --all-periods to keep everything that parses.
"""
import argparse
import glob
import os
import re
import subprocess
import unicodedata
from datetime import date

import pandas as pd

REGIONS = ["Dolnośląskie", "Kujawsko-Pomorskie", "Lubelskie", "Lubuskie", "Łódzkie",
           "Małopolskie", "Mazowieckie", "Opolskie", "Podkarpackie", "Podlaskie",
           "Pomorskie", "Śląskie", "Świętokrzyskie", "Warmińsko-Mazurskie",
           "Wielkopolskie", "Zachodniopomorskie"]
MONTH_PREFIX = [("stycz", 1), ("lut", 2), ("mar", 3), ("kwie", 4), ("maj", 5), ("czerw", 6),
                ("lip", 7), ("sierp", 8), ("wrze", 9), ("paźdz", 10), ("pazdz", 10),
                ("listop", 11), ("grud", 12)]
_STRAY = str.maketrans({c: None for c in "´˛˙˘ˇ¨¸`"})   # accents some old PDFs emit as separate glyphs


def norm(text):
    """ASCII-fold Polish text; also repairs 'Dolnos´la˛skie'-style broken accents."""
    text = text.translate(_STRAY).replace("ł", "l").replace("Ł", "L")
    text = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in text if unicodedata.category(ch) != "Mn")


W = r"([A-Za-zĄĆĘŁŃÓŚŹŻąćęłńóśźż]+)"
PATS = [(n.upper(), re.compile(r"^\s*" + r"\s*-\s*".join(map(re.escape, norm(n).split("-"))) + r"(?!\w)", re.I))
        for n in REGIONS + ["POLSKA"]]
NUMTOK = re.compile(r"^-?\d+(?:[.,]\d+)?$")


def month_num(word):
    w = (word or "").casefold()
    return next((m for p, m in MONTH_PREFIX if w.startswith(p)), None)


# ---------------------------------------------------------------- dates
def parse_dates(text):
    """Return (start, end) dates of the reporting period, or None."""
    pats = [
        # "od 23 do 31 grudnia 2022 r."  /  "od 28 grudnia 2004 r. do 3 stycznia 2005 r."
        (rf"od\s+(\d{{1,2}})(?:\s+{W})?(?:\s+(\d{{4}}))?\s*(?:r\.?)?\s+do\s+(\d{{1,2}})\s+{W}\s+(\d{{4}})", "words"),
        # "od 01.01.2005 do 07.01.2005"
        (r"od\s+(\d{1,2})[./-](\d{1,2})(?:[./-](\d{4}))?\s*(?:r\.?)?\s+do\s+(\d{1,2})[./-](\d{1,2})[./-](\d{4})", "numeric"),
        # header strip: "Rok: 2022 ... Okres: 23 - 31 grudzien"
        (rf"Okres:\s*(\d{{1,2}})(?:\s+{W})?\s*[–—-]\s*(\d{{1,2}})\s+{W}", "strip"),
    ]
    text = norm(text)
    try:
        m = re.search(pats[0][0], text, re.I)
        if m:
            d1, mo1, y1, d2, mo2, y2 = m.groups()
            em = month_num(mo2)
            sm = month_num(mo1) if mo1 else em
            if em and sm:
                ey = int(y2)
                sy = int(y1) if y1 else ey - (1 if sm > em else 0)
                return date(sy, sm, int(d1)), date(ey, em, int(d2))
        m = re.search(pats[1][0], text, re.I)
        if m:
            d1, m1, y1, d2, m2, y2 = m.groups()
            d1, m1, d2, m2, y2 = int(d1), int(m1), int(d2), int(m2), int(y2)
            y1 = int(y1) if y1 else y2 - (1 if m1 > m2 else 0)
            return date(y1, m1, d1), date(y2, m2, d2)
        m = re.search(pats[2][0], text, re.I)
        ry = re.search(r"Rok:\s*(\d{4})", text)
        if m and ry:
            d1, mo1, d2, mo2 = m.groups()
            em = month_num(mo2)
            sm = month_num(mo1) if mo1 else em
            ey = int(ry.group(1))
            if em and sm:
                return date(ey - (1 if sm > em else 0), sm, int(d1)), date(ey, em, int(d2))
    except ValueError:
        return None
    return None


WINDOW_START_MONTH = 12   # --window-start-month 10 keeps Oct-Nov reports too


def in_window(start, end):
    """Overlaps (1st of WINDOW_START_MONTH .. 21 Feb) of any season?"""
    for y in (start.year - 1, start.year):
        if start <= date(y + 1, 2, 21) and end >= date(y, WINDOW_START_MONTH, 1):
            return True
    return False


# ---------------------------------------------------------------- table
def tok_val(t):
    if NUMTOK.match(t):
        return float(t.replace(",", "."))
    if t in ("-", "–", "—"):
        return 0.0
    return None  # '.', 'x', text


def table_rows(page_text):
    rows = {}
    for line in norm(page_text).splitlines():
        for name, pat in PATS:
            m = pat.match(line)
            if m:
                vals = [tok_val(t) for t in line[m.end():].split()]
                if len(vals) >= 2 and vals[0] is not None and vals[1] is not None:
                    rows.setdefault(name, vals)
                break
    return rows


def check_table(rows, days):
    """Return (ok, info). info: dict with layout + reason; on success rows -> list of tuples."""
    if len(rows) != 17:
        return False, {"why": f"{len(rows)} of 17 rows found"}
    pol = rows["POLSKA"]
    layout = None
    for swapped in (False, True):
        for unit, fac in (("daily", days), ("period", 1.0), ("weekly", days / 7)):
            c, i = (pol[1], pol[0]) if swapped else (pol[0], pol[1])
            if c > 0 and i > 0 and 36e6 <= c / (i * fac) * 1e5 <= 40e6:
                layout = (swapped, unit, fac)
                break
        if layout:
            break
    if not layout:
        return False, {"why": "Poland's implied population not 36-40M under any column/unit hypothesis"}
    swapped, unit, fac = layout
    out, bad = [], []
    for name, v in rows.items():
        c, i = (v[1], v[0]) if swapped else (v[0], v[1])
        lo, hi = (0.7e6, 6.0e6) if c >= 100 else (0.3e6, 12e6)   # tiny counts: incidence rounding
        if name != "POLSKA" and c > 0 and i > 0 and not lo <= c / (i * fac) * 1e5 <= hi:
            bad.append(name)
        wk = i * 7 if unit == "daily" else (i * 7 / days if unit == "period" else i)
        out.append((name, c, wk))
    if bad:
        return False, {"why": f"implausible implied population in: {', '.join(bad)}"}
    reg_sum = sum(c for n, c, _ in out if n != "POLSKA")
    pol_c = next(c for n, c, _ in out if n == "POLSKA")
    if abs(reg_sum - pol_c) > 0.01 * pol_c:
        return False, {"why": f"regions sum {reg_sum:.0f} != Poland {pol_c:.0f}"}
    age = ""
    if len(pol) >= 7 and not swapped:   # informational: age groups add up to the total?
        tol = 0.002 * pol[0] + 2
        new_ok = len(pol) >= 10 and abs(sum(pol[k] for k in (3, 5, 7, 9)) - pol[0]) <= tol
        old_ok = abs(pol[3] + pol[6] - pol[0]) <= tol            # old layout: 0-14 and 15+
        age = " age-sum:" + ("ok" if new_ok or old_ok else "?")
    return True, {"rows": out, "layout": f"{unit}{' swapped' if swapped else ''}{age}"}


def parse_pages(pages):
    """pages: list of page texts. Returns (status, payload)."""
    head = pages[0] if pages else ""
    dates = parse_dates(head) or parse_dates("\n".join(pages))
    if not dates:
        return "FAIL", {"why": "period dates not found in header"}
    start, end = dates
    days = (end - start).days + 1
    if not 1 <= days <= 16:
        return "FAIL", {"why": f"odd period length {days} days ({start}..{end})"}
    reasons = []
    for k, pg in enumerate(pages):
        ok, info = check_table(table_rows(pg), days)
        if ok:
            return "OK", {"start": start, "end": end, "days": days, **info, "page": k + 1}
        reasons.append(f"p{k + 1}: {info['why']}")
    return "FAIL", {"why": "no valid table; " + "; ".join(reasons[:3])}


PDFTOTEXT = None   # optional: path to poppler's pdftotext, used only if pdfplumber is missing


def pdf_pages(path):
    """Text of each page. Uses pdfplumber (pip install pdfplumber); falls back to pdftotext."""
    try:
        import pdfplumber
    except ImportError:
        pdfplumber = None
    if pdfplumber is not None:
        with pdfplumber.open(path) as pdf:
            return [(pg.extract_text() or "") for pg in pdf.pages]
    try:
        txt = subprocess.run([PDFTOTEXT or "pdftotext", "-layout", path, "-"], capture_output=True,
                             text=True, check=True).stdout
    except FileNotFoundError:
        raise RuntimeError("no PDF reader found: run  pip install pdfplumber") from None
    return txt.split("\f")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("paths", nargs="*", default=["pdfs"],
                    help="PDF files and/or folders (default: ./pdfs)")
    ap.add_argument("-o", "--out", default="meldunki.csv")
    ap.add_argument("--all-periods", action="store_true", help="do not restrict to 1 Dec - 21 Feb")
    ap.add_argument("--window-start-month", type=int, default=12,
                    help="first month of the kept window (default 12 = December; use 10 to keep Oct-Nov reports)")
    ap.add_argument("--pdftotext", default=None,
                    help="only needed if pdfplumber is not installed: path to poppler's pdftotext")
    ap.add_argument("--debug", action="store_true", help="print page-1 text of the given PDFs and exit")
    a = ap.parse_args()
    global PDFTOTEXT, WINDOW_START_MONTH
    PDFTOTEXT = a.pdftotext
    WINDOW_START_MONTH = a.window_start_month

    files = []
    for p in a.paths:
        files += sorted(glob.glob(os.path.join(p, "*.pdf"))) if os.path.isdir(p) else [p]

    if a.debug:
        for f in files:
            print("=====", f)
            print(pdf_pages(f)[0])
        return

    recs, log, n_ok, n_skip, n_fail = [], [], 0, 0, 0
    for f in files:
        name = os.path.basename(f)
        try:
            status, info = parse_pages(pdf_pages(f))
        except Exception as e:  # pdftotext missing/corrupt file
            status, info = "FAIL", {"why": f"{type(e).__name__}: {e}"}
        if status == "FAIL":
            n_fail += 1
            log.append(f"FAIL  {name}: {info['why']}")
            continue
        if not a.all_periods and not in_window(info["start"], info["end"]):
            n_skip += 1
            log.append(f"skip  {name}: {info['start']}..{info['end']} outside Dec-Feb window")
            continue
        n_ok += 1
        log.append(f"ok    {name}: {info['start']}..{info['end']} ({info['days']} d) "
                   f"layout={info['layout']} page={info['page']}")
        for region, cases, wk in info["rows"]:
            recs.append(dict(source_file=name, period_start=info["start"], period_end=info["end"],
                             days=info["days"], region=region, cases=int(round(cases)),
                             inc_week_per100k=round(wk, 2)))

    df = pd.DataFrame(recs)
    if len(df):
        before = len(df)
        df = df.drop_duplicates(["period_start", "period_end", "region"]).sort_values(
            ["period_start", "region"]).reset_index(drop=True)
        if len(df) < before:
            log.append(f"note: dropped {before - len(df)} duplicate rows (same period in several files)")
    df.to_csv(a.out, index=False)
    with open("parse_log.txt", "w", encoding="utf-8") as fh:
        fh.write("\n".join(log))

    print(f"{len(files)} PDFs: {n_ok} accepted, {n_skip} skipped (outside window), {n_fail} FAILED")
    print(f"-> {a.out}: {len(df)} rows; details in parse_log.txt")
    for l in log:
        if l.startswith("FAIL"):
            print(l)
    if len(df):
        per = df[df.region == "POLSKA"].copy()
        per["season_target"] = per.period_end.map(lambda d: d.year if d.month <= 2 else d.year + 1)
        print("\nreports kept per target year (Dec of year-1 + Jan/Feb):")
        print(per.groupby("season_target").size().to_string())


if __name__ == "__main__":
    main()