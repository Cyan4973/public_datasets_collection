#!/usr/bin/env python3
"""Deterministic station-day selection for the LAM raw time-gap recipe.

Input: the stations API snapshot and heads.tsv (tms, doy, http code, size,
ETag, Last-Modified) written by discover.sh. Output: sources.tsv.

Rules (all fixed, no randomness):
  1. Keep stations whose four 2024 files (DOYS) all answer 200.
  2. Drop a station if any of its four files was last modified more than
     MAX_LAG_DAYS after the measurement day (re-published files; the earlier
     LAM recipe found foreign shifted-layout rows in such files).
  3. Drop stations whose smallest file is below MIN_FILE_BYTES (about 7,000
     vehicles), so every station-day clears the 5,000-vehicle floor.
  4. Rank by summed size over the four days (descending, tie: tmsNumber) and
     greedily drop any station within MIN_SEPARATION_M of a better-ranked
     station already kept (co-located loggers record the same vehicles).
  5. Take N_STATIONS stations evenly spaced over the remaining ranking
     (index round(i * (n - 1) / (N_STATIONS - 1))), so busy urban motorways
     and quieter regional roads are both represented.
"""
import argparse
import datetime
import email.utils
import json
import math

DOYS = (73, 164, 255, 346)
MAX_LAG_DAYS = 30
MIN_FILE_BYTES = 600_000
MIN_SEPARATION_M = 250.0
N_STATIONS = 60


def haversine(a, b):
    lon1, lat1, lon2, lat2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 2 * 6371000.0 * math.asin(math.sqrt(h))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--stations", required=True)
    ap.add_argument("--heads", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    st = json.load(open(args.stations, encoding="utf-8"))
    info = {}
    for f in st["features"]:
        p = f["properties"]
        info[int(p["tmsNumber"])] = (p["name"], f["geometry"]["coordinates"][:2])

    heads = {}
    for line in open(args.heads, encoding="utf-8"):
        tms, doy, code, size, etag, lm = line.rstrip("\n").split("\t")
        if code != "200":
            continue
        day = datetime.date(2024, 1, 1) + datetime.timedelta(days=int(doy) - 1)
        lag = (email.utils.parsedate_to_datetime(lm).date() - day).days
        heads.setdefault(int(tms), {})[int(doy)] = (int(size), etag, lm, lag, day)

    cands = []
    for tms, days in heads.items():
        if tms not in info or set(days) != set(DOYS):
            continue
        if any(v[3] > MAX_LAG_DAYS or v[3] < 0 for v in days.values()):
            continue
        if any("-" in v[1] or len(v[1]) != 32 for v in days.values()):
            continue
        if min(v[0] for v in days.values()) < MIN_FILE_BYTES:
            continue
        cands.append((-sum(v[0] for v in days.values()), tms))
    cands.sort()

    kept = []
    for _, tms in cands:
        xy = info[tms][1]
        if any(haversine(xy, info[k][1]) < MIN_SEPARATION_M for k in kept):
            continue
        kept.append(tms)
    n = len(kept)
    if n < N_STATIONS:
        raise SystemExit(f"only {n} eligible stations")
    picks = [kept[round(i * (n - 1) / (N_STATIONS - 1))] for i in range(N_STATIONS)]
    assert len(set(picks)) == N_STATIONS

    total = 0
    with open(args.out, "w", encoding="utf-8") as fh:
        fh.write("tms_number\tstation_name\trank\tdate\tdoy\tfilename\tsize_bytes\tetag_md5\tlast_modified\turl\n")
        for tms in picks:
            rank = kept.index(tms) + 1
            for doy in DOYS:
                size, etag, lm, lag, day = heads[tms][doy]
                name = f"lamraw_{tms}_24_{doy}.csv"
                url = f"https://tie.digitraffic.fi/api/tms/v1/history/raw/{name}"
                fh.write(f"{tms}\t{info[tms][0]}\t{rank}\t{day.isoformat()}\t{doy}\t{name}\t{size}\t{etag}\t{lm}\t{url}\n")
                total += size
    print(f"eligible={len(cands)} after_separation={n} picked={N_STATIONS} files={N_STATIONS * len(DOYS)} bytes={total}")


if __name__ == "__main__":
    main()
