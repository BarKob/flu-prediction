"""
Download the OCTOBER-NOVEMBER PZH reports (weekly since October) for the autumn part of every season.

  2000-2006 : numbered reports 27-34   (35-38 = December, already downloaded; 32-34 may exist)
  2007-2023 : letter codes 10A-10D and 11A-11D

Same URL templates and conventions as scrape_pzh_all.py; saves into the same ./pdfs folder, skips
files you already have, lists missing ones at the end (missing_autumn.txt).

    python scrape_pzh_autumn.py            # then:  python parse_meldunki.py pdfs/ -o meldunki_autumn.csv --window-start-month 10
    python scrape_pzh_autumn.py --dry-run
Needs internet + `pip install requests`.
"""
import argparse, os, time
import requests

BASE = "https://wwwold.pzh.gov.pl/oldpage/epimeld/grypa/{year}/G_{yy}_{code}.pdf"
NUMBERED = [f"{n:02d}" for n in range(27, 35)]
LETTERS = [f"{m}{l}" for m in ("10", "11") for l in "ABCD"]


def plan():
    return [(y, NUMBERED if y <= 2006 else LETTERS) for y in range(2000, 2024)]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="pdfs")
    ap.add_argument("--delay", type=float, default=1.0)
    ap.add_argument("--insecure", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    jobs = [(y, c) for y, codes in plan() for c in codes]
    if a.dry_run:
        print(BASE.format(year=jobs[0][0], yy="00", code=jobs[0][1]), "...", len(jobs), "files in total")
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
                    open(path, "wb").write(r.content)
                    ok = True
                break
            except requests.RequestException as e:
                print(f"  retry {attempt + 1}: {url}: {e}")
                time.sleep(2)
        if ok:
            got += 1; print("ok     ", url)
        else:
            missing.append(f"G_{yy}_{code}"); print("MISSING", url)
        time.sleep(a.delay)
    print(f"\nDownloaded {got} new files. Missing: {len(missing)}")
    if missing:
        print(", ".join(missing))
        open("missing_autumn.txt", "w").write("\n".join(missing))


if __name__ == "__main__":
    main()