"""
One scraper for all PZH "Meldunki Epidemiologiczne - grypa" PDFs needed for the contest.

  2000      : numbered, end of year only (32-38); Jan-Feb 2000 has no preceding December
  2001-2006 : numbered by report number, zero-padded:  .../grypa/2005/G_05_07.pdf
              reports 01-10 (Jan-Feb) and 32-38 (end of year)
  2007-2022 : letter-coded:                            .../grypa/2022/G_22_12D.pdf
              12A-12D (Dec), 01A-01D (Jan), 02A-02C (Feb)
  2023      : Jan and Feb only (01A-01D, 02A-02C); later data comes from e-zdrowie

Usage:
    python scrape_pzh_all.py                 # everything into ./pdfs
    python scrape_pzh_all.py --dry-run       # only print what would be downloaded
    python scrape_pzh_all.py --insecure      # if the old host gives SSL errors
Re-running is safe: valid existing files are skipped; missing ones are listed at the end
and saved to missing.txt. Needs internet + `pip install requests`.
"""
import argparse
import os
import time

import requests

BASE = "https://wwwold.pzh.gov.pl/oldpage/epimeld/grypa/{year}/G_{yy}_{code}.pdf"
NUMBERED = [f"{n:02d}" for n in list(range(1, 11)) + list(range(32, 39))]
NUMBERED_DEC_ONLY = [f"{n:02d}" for n in range(32, 39)]   # 2000: no Dec 1999 to pair Jan-Feb with
DEC = ["12A", "12B", "12C", "12D"]
JANFEB = ["01A", "01B", "01C", "01D", "02A", "02B", "02C"]


def plan():
    """Return list of (year, code) to download."""
    jobs = []
    for year in range(2000, 2024):
        if year == 2000:
            codes = NUMBERED_DEC_ONLY
        elif year <= 2006:
            codes = NUMBERED
        elif year <= 2022:
            codes = DEC + JANFEB
        else:  # 2023: Jan/Feb only
            codes = JANFEB
        jobs += [(year, c) for c in codes]
    return jobs


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="pdfs")
    ap.add_argument("--delay", type=float, default=1.0, help="seconds between requests")
    ap.add_argument("--insecure", action="store_true", help="skip SSL verification")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()

    jobs = plan()
    if a.dry_run:
        for y, c in jobs[:3] + jobs[-3:]:
            print(BASE.format(year=y, yy=f"{y % 100:02d}", code=c))
        print(f"... {len(jobs)} files in total")
        return

    os.makedirs(a.out, exist_ok=True)
    s = requests.Session()
    s.headers["User-Agent"] = "Mozilla/5.0 (university contest data collection)"
    s.verify = not a.insecure

    missing, got = [], 0
    for year, code in jobs:
        yy = f"{year % 100:02d}"
        path = os.path.join(a.out, f"G_{yy}_{code}.pdf")
        if os.path.exists(path) and os.path.getsize(path) > 1000:
            continue
        url = BASE.format(year=year, yy=yy, code=code)
        ok = False
        for attempt in range(3):
            try:
                r = s.get(url, timeout=30)
                if r.status_code == 200 and r.content[:4] == b"%PDF":
                    with open(path, "wb") as f:
                        f.write(r.content)
                    ok = True
                break  # 404 / HTML page: retrying won't help
            except requests.RequestException as e:
                print(f"  retry {attempt + 1}: {url}: {e}")
                time.sleep(2)
        if ok:
            got += 1
            print("ok     ", url)
        else:
            missing.append(f"G_{yy}_{code}")
            print("MISSING", url)
        time.sleep(a.delay)

    print(f"\nDownloaded {got} new files. Missing: {len(missing)}")
    if missing:
        print(", ".join(missing))
        with open("missing.txt", "w") as f:
            f.write("\n".join(missing))


if __name__ == "__main__":
    main()