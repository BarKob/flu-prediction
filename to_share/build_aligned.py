#!/usr/bin/env python3
"""
Calendar-aligned weekly series for every season, PZH and e-zdrowie on the SAME date grid.

Why: contest weeks are ISO weeks, so their calendar position moves between seasons (input window starts 1-7 Dec,
target window 12-18 Jan). The 2027 windows are the late extreme: inputs 7 Dec 2026 - 3 Jan 2027 (ISO weeks 50-53),
targets 18 Jan - 21 Feb 2027 (ISO weeks 3-7). Here every season is cut into 7-day blocks that start on the SAME
calendar dates as 2027:  block j starts 7 Dec (Y-1) + 7*j.
   j = 0..3   input blocks   (7 Dec - 3 Jan)          j = 4,5  the two weeks in between (4-17 Jan)
   j = 6..10  target blocks  (18 Jan - 21 Feb)        j < 0 autumn,  j > 10 late winter / spring (e-zdrowie only)

How: re-binning conserves the totals. Each report (PZH 7-9 days, e-zdrowie 1 ISO week) contributes rate/7 per day;
the CUMULATIVE incidence is interpolated monotonically (PCHIP; linear if scipy is missing) and a block value is the
increase of the cumulative curve over the 7 days. Windows that coincide with a report give exactly its value, windows
in between are smooth interpolations (no step functions). A block touching a missing report (PZH region-reports
with 0 cases are treated as missing) or lying outside the data is NaN.

Run:  python build_aligned.py --meldunki meldunki_autumn.csv --ezdrowie "Raport_...xlsx" --out aligned_data
Outputs (in --out):
  aligned_long.csv      source, season, region (16 regions + POLSKA), j, block_start, value   (cases per 100k per week)
  aligned_contest.csv   one row per source/season/region: D1..D4 (input blocks), T1..T5 (target blocks), Dmean3, Dmean4, plus dates
  README.txt            the window definitions
"""
import argparse
import os
from datetime import date, timedelta

import numpy as np
import pandas as pd

try:
    from scipy.interpolate import PchipInterpolator
except ImportError:           # linear interpolation of the cumulative curve is the fallback
    PchipInterpolator = None

J_MIN, J_MAX = -9, 20
REG = ["DOLNOŚLĄSKIE", "KUJAWSKO-POMORSKIE", "LUBELSKIE", "LUBUSKIE", "ŁÓDZKIE", "MAŁOPOLSKIE", "MAZOWIECKIE",
       "OPOLSKIE", "PODKARPACKIE", "PODLASKIE", "POMORSKIE", "ŚLĄSKIE", "ŚWIĘTOKRZYSKIE", "WARMIŃSKO-MAZURSKIE",
       "WIELKOPOLSKIE", "ZACHODNIOPOMORSKIE"]


def anchor(Y):
    return date(Y - 1, 12, 7)


def rebin(periods, starts):
    """periods: list of (start_date, end_date_inclusive, weekly_rate or NaN), sorted. Returns 7-day block values."""
    segs, cur = [], []
    for s, e, r in periods:
        if r is None or np.isnan(r):
            if cur:
                segs.append(cur)
                cur = []
            continue
        if cur and s.toordinal() != cur[-1][1]:            # gap between reports
            segs.append(cur)
            cur = []
        cur.append((s.toordinal(), e.toordinal() + 1, float(r)))   # half-open [s, e+1)
    if cur:
        segs.append(cur)
    out = np.full(len(starts), np.nan)
    for seg in segs:
        x = np.array([seg[0][0]] + [p[1] for p in seg], float)
        C = np.concatenate([[0.0], np.cumsum([r / 7.0 * (e1 - s0) for s0, e1, r in seg])])
        f = PchipInterpolator(x, C) if (PchipInterpolator is not None and len(x) >= 3) else (lambda q, x=x, C=C: np.interp(q, x, C))
        for i, st in enumerate(starts):
            a = st.toordinal()
            b = a + 7
            if a >= x[0] and b <= x[-1]:
                out[i] = float(f(b) - f(a))
    return out


def load_pzh(path):
    m = pd.read_csv(path, parse_dates=["period_start", "period_end"])
    m.loc[(m.cases == 0) & (m.region != "POLSKA"), "inc_week_per100k"] = np.nan
    res = {}
    for r, g in m.groupby("region"):
        g = g.sort_values("period_start")
        res[r] = [(a.date(), b.date(), v) for a, b, v in zip(g.period_start, g.period_end, g.inc_week_per100k)]
    return res


def load_ez(path):
    t3 = pd.read_excel(path, sheet_name="Tabela 3", skiprows=5)
    t3 = t3[t3["Choroba"].astype(str).str.lower().str.contains("gryp")]
    t3 = t3.rename(columns={t3.columns[-1]: "inc"})
    t1 = pd.read_excel(path, sheet_name="Tabela 1", skiprows=5)
    t1 = t1[t1["Choroba"].astype(str).str.lower().str.contains("gryp")]
    t1 = t1.rename(columns={t1.columns[-1]: "inc"})
    res = {}
    for r, g in t3.groupby("Województwo"):
        g = g.sort_values(["Rok", "Numer tygodnia"])
        res[r] = [(date.fromisocalendar(int(y), int(w), 1), date.fromisocalendar(int(y), int(w), 7), v)
                  for y, w, v in zip(g["Rok"], g["Numer tygodnia"], g.inc)]
    g = t1.sort_values(["Rok", "Numer tygodnia"])
    res["POLSKA"] = [(date.fromisocalendar(int(y), int(w), 1), date.fromisocalendar(int(y), int(w), 7), v)
                     for y, w, v in zip(g["Rok"], g["Numer tygodnia"], g.inc)]
    return res


def build(src_name, series, seasons):
    rows = []
    for Y in seasons:
        starts = [anchor(Y) + timedelta(7 * j) for j in range(J_MIN, J_MAX + 1)]
        for reg, periods in series.items():
            vals = rebin(periods, starts)
            for j, st, v in zip(range(J_MIN, J_MAX + 1), starts, vals):
                if not np.isnan(v):
                    rows.append((src_name, Y, reg, j, st, v))
    return rows


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--meldunki", default="meldunki_autumn.csv")
    ap.add_argument("--ezdrowie", default=None)
    ap.add_argument("--out", default="aligned_data")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    rows = build("PZH", load_pzh(a.meldunki), range(2001, 2024))
    if a.ezdrowie:
        ez = load_ez(a.ezdrowie)
        rows += build("EZ", ez, [2024, 2025, 2026, 2027])
        # conservation check: re-binning onto the original ISO weeks must return the original values
        worst = 0.0
        for reg, per in ez.items():
            starts = [p[0] for p in per[10:60]]
            back = rebin(per, starts)
            worst = max(worst, np.nanmax(np.abs(back - np.array([p[2] for p in per[10:60]]))))
        print(f"conservation check (e-zdrowie re-binned onto its own ISO weeks): max abs difference = {worst:.2e}")
    L = pd.DataFrame(rows, columns=["source", "season", "region", "j", "block_start", "value"])
    L.to_csv(os.path.join(a.out, "aligned_long.csv"), index=False, float_format="%.4f")
    W = L.pivot_table(index=["source", "season", "region"], columns="j", values="value")
    C = pd.DataFrame(index=W.index)
    for i in range(4):
        C[f"D{i + 1}"] = W.get(i)
    for i in range(5):
        C[f"T{i + 1}"] = W.get(6 + i)
    C["Dmean3"] = C[["D1", "D2", "D3"]].mean(axis=1, skipna=False)          # mean of blocks j=0..2 (7-27 Dec)
    C["Dmean4"] = C[["D1", "D2", "D3", "D4"]].mean(axis=1, skipna=False)    # mean of blocks j=0..3 (7 Dec - 3 Jan)
    C = C.reset_index()
    C["input_start"] = C.season.map(lambda y: anchor(y))
    C["target_start"] = C.season.map(lambda y: anchor(y) + timedelta(42))
    C.to_csv(os.path.join(a.out, "aligned_contest.csv"), index=False, float_format="%.4f")
    with open(os.path.join(a.out, "README.txt"), "w", encoding="utf-8") as fh:
        fh.write(__doc__)
    full = C.dropna(subset=["D1", "D2", "D3", "D4", "T1", "T2", "T3", "T4", "T5"])
    print(f"long table: {len(L)} rows | seasons x regions with complete input+target blocks: {len(full)}")
    print(full.groupby(["source"]).season.nunique().to_string())


if __name__ == "__main__":
    main()