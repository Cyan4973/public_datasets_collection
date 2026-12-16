#!/usr/bin/env python3
"""Resolve the pinned WISPR-Inner L1 frame set (sources.tsv). Authoring-time only.

download.sh never runs this; it documents how the pinned S3 keys were chosen.

  scan    For each Parker Solar Probe perihelion of 2020-09..2022-12 (encounters 6-14),
          list the day prefixes sdac/psp_wispr/fits/L1/YYYYMMDD/ from
          perihelion day - HALF_WINDOW_DAYS to + HALF_WINDOW_DAYS (anonymous S3
          ListObjectsV2, following continuation tokens), keep V1 keys of exactly
          FILE_SIZE bytes with a single-part MD5 ETag, group them by day and _NNNN
          filename suffix (an onboard code, not the detector identifier), range-read
          the 20,160-byte FITS header of the middle file of each group, and for the
          groups whose header says DETECTOR=1 and NBIN=4 range-read the headers of
          up to HEADERS_PER_GROUP evenly spaced files. Header facts and the regime verdict go to
          pool.tsv in the cache directory.
  select  From the header-regime passes (DETECTOR=1, NBIN=4, 960x1024, BITPIX 32,
          BSCALE 1, BZERO 0, NSUMEXP 5, LOW gain, V1, lossless, no zero pixels, ...), keep
          per encounter up to PER_ENCOUNTER frames that lie within
          SELECT_WINDOW_H hours of perihelion, chosen at evenly spaced positions of
          the time-sorted passing list; write sources.tsv.

All network access is curl (subprocess), so the ~/.curlrc proxy applies.
"""

from __future__ import annotations

import argparse
import concurrent.futures as cf
import csv
import datetime as dt
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parent))
import wispr_fits as W  # noqa: E402

# Perihelion times (UTC) of PSP encounters 6-14 (NASA/JHUAPL mission timeline). Encounters 4
# and 5 (2020-01-29, 2020-06-07) were scanned too, but their inner frames used the HIGH camera
# gain (GAINCMD 12, OFFSET 2240), a different DN scale; the pinned regime is the LOW gain used
# from encounter 6 on, so they are left out.
PERIHELIA = {
    "E06": "2020-09-27T09:16",
    "E07": "2021-01-17T17:40",
    "E08": "2021-04-29T08:48",
    "E09": "2021-08-09T19:11",
    "E10": "2021-11-21T08:23",
    "E11": "2022-02-25T15:38",
    "E12": "2022-06-01T22:51",
    "E13": "2022-09-06T06:04",
    "E14": "2022-12-11T13:16",
}
HALF_WINDOW_DAYS = 2
SELECT_WINDOW_H = 36.0
PER_ENCOUNTER = 18
HEADERS_PER_GROUP = 20

FACT_KEYS = ["DATE-OBS", "XPOSURE", "NSUMEXP", "OBS_MODE", "OBJECT", "TARGET", "STUDY_ID",
             "DETECTOR", "NBIN", "COMPRESS", "DATAZER", "DATASAT", "DATAMIN", "DATAMAX",
             "DATAMDN", "DATAP90", "DATAP95", "DATAP99", "DSUN_OBS", "VERS_CAL", "CREATOR"]
POOL_FIELDS = ["encounter", "key", "size_bytes", "md5_etag", "last_modified", "hours_from_perihelion",
               *FACT_KEYS, "problems"]
SOURCE_FIELDS = ["filename", "key", "size_bytes", "md5_etag", "last_modified", "encounter",
                 "hours_from_perihelion", "date_obs", "xposure", "obs_mode", "object", "study_id",
                 "datamin", "datamax", "datamdn", "datap99", "datasat", "dsun_obs"]


def curl(args: list[str]) -> bytes:
    proc = subprocess.run(
        ["curl", "--fail", "--silent", "--show-error", "--location",
         "--retry", "4", "--retry-delay", "3", "--max-time", "120", *args],
        capture_output=True)
    if proc.returncode != 0:
        raise RuntimeError(f"curl {' '.join(args)} failed: {proc.stderr.decode()[:300]}")
    return proc.stdout


def list_day(day: dt.date) -> list[dict]:
    prefix = f"{W.PREFIX}{day:%Y%m%d}/"
    out, token = [], None
    while True:
        url = f"{W.BUCKET}/?list-type=2&max-keys=1000&prefix={quote(prefix)}"
        if token:
            url += "&continuation-token=" + quote(token, safe="")
        text = curl([url]).decode()
        for block in re.findall(r"<Contents>(.*?)</Contents>", text, re.S):
            get = lambda tag: (re.search(rf"<{tag}>(.*?)</{tag}>", block) or [None, ""])[1]
            out.append({"key": get("Key"), "size_bytes": int(get("Size") or 0),
                        "md5_etag": get("ETag").replace("&quot;", "").strip('"'),
                        "last_modified": get("LastModified")})
        m = re.search(r"<NextContinuationToken>(.*?)</NextContinuationToken>", text)
        if not m:
            return out
        token = m.group(1)


def peri(enc: str) -> dt.datetime:
    return dt.datetime.fromisoformat(PERIHELIA[enc])


def scan(cache: Path) -> None:
    cache.mkdir(parents=True, exist_ok=True)
    days = []
    for enc in PERIHELIA:
        d0 = peri(enc).date()
        days += [(enc, d0 + dt.timedelta(days=i)) for i in range(-HALF_WINDOW_DAYS, HALF_WINDOW_DAYS + 1)]
    with cf.ThreadPoolExecutor(8) as ex:
        listings = list(ex.map(lambda ed: list_day(ed[1]), days))
    groups: dict = {}
    n_listed = n_ok = 0
    for (enc, day), objs in zip(days, listings):
        n_listed += len(objs)
        for o in objs:
            m = W.KEY_RE.match(o["key"])
            if m and o["size_bytes"] == W.FILE_SIZE and re.fullmatch(r"[0-9a-f]{32}", o["md5_etag"]):
                groups.setdefault((enc, day, m.group(4)), []).append({**o, "encounter": enc})
                n_ok += 1
    print(f"days={len(days)} listed={n_listed} v1_full_size={n_ok} day_suffix_groups={len(groups)}",
          flush=True)

    def facts(o: dict) -> dict:
        path = cache / (o["key"].rsplit("/", 1)[1] + ".hdr")
        if not path.exists() or path.stat().st_size != W.HEADER_SIZE:
            path.write_bytes(curl(["--range", f"0-{W.HEADER_SIZE - 1}", f"{W.BUCKET}/{o['key']}"]))
        try:
            h, _hist, off = W.parse_header(path.read_bytes())
        except ValueError as e:
            return {**o, "hours_from_perihelion": "", "problems": f"header: {e}"}
        problems = W.regime_problems(h)
        if off != W.HEADER_SIZE:
            problems.append(f"data offset {off}")
        if not W.key_matches_header(o["key"], h):
            problems.append("key/header identity mismatch")
        t = dt.datetime.fromisoformat(str(h.get("DATE-OBS"))[:19])
        hrs = (t - peri(o["encounter"])).total_seconds() / 3600
        return {**o, **{k: h.get(k, "") for k in FACT_KEYS},
                "hours_from_perihelion": f"{hrs:.3f}", "problems": "; ".join(problems)}

    # Stage 1: one header per (day, filename suffix) tells which suffix carries the
    # inner-telescope binned frames that day (the suffix is an onboard code, not the detector).
    for g in groups.values():
        g.sort(key=lambda o: o["key"])
    with cf.ThreadPoolExecutor(12) as ex:
        firsts = list(ex.map(facts, [g[len(g) // 2] for g in groups.values()]))
    inner = [k for k, f in zip(groups, firsts)
             if f.get("DETECTOR") == 1 and f.get("NBIN") == 4.0]
    # Stage 2: up to HEADERS_PER_GROUP evenly spaced headers from each inner-binned group.
    candidates = []
    for k in inner:
        g = groups[k]
        n = len(g)
        candidates += g if n <= HEADERS_PER_GROUP else \
            [g[(2 * i + 1) * n // (2 * HEADERS_PER_GROUP)] for i in range(HEADERS_PER_GROUP)]
    print(f"inner_binned_groups={len(inner)} headers={len(candidates)}", flush=True)
    with cf.ThreadPoolExecutor(12) as ex:
        rows = list(ex.map(facts, candidates))
    rows.sort(key=lambda r: r["key"])
    with open(cache / "pool.tsv", "w", newline="") as fh:
        w = csv.DictWriter(fh, POOL_FIELDS, delimiter="\t", lineterminator="\n", extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    print(f"header_pass={sum(1 for r in rows if not r['problems'])} of {len(rows)}", flush=True)


def select(cache: Path, out: Path) -> None:
    rows = list(csv.DictReader(open(cache / "pool.tsv", newline=""), delimiter="\t"))
    kept = []
    for enc in PERIHELIA:
        passing = sorted((r for r in rows if r["encounter"] == enc and not r["problems"]
                          and abs(float(r["hours_from_perihelion"])) <= SELECT_WINDOW_H),
                         key=lambda r: r["DATE-OBS"])
        n = len(passing)
        if n <= PER_ENCOUNTER:
            picks = passing
        else:
            picks = [passing[(2 * i + 1) * n // (2 * PER_ENCOUNTER)] for i in range(PER_ENCOUNTER)]
        print(f"{enc} passing={n} kept={len(picks)}", flush=True)
        kept += picks
    with open(out, "w", newline="") as fh:
        w = csv.DictWriter(fh, SOURCE_FIELDS, delimiter="\t", lineterminator="\n")
        w.writeheader()
        for r in kept:
            w.writerow({
                "filename": r["key"].rsplit("/", 1)[1], "key": r["key"], "size_bytes": r["size_bytes"],
                "md5_etag": r["md5_etag"], "last_modified": r["last_modified"],
                "encounter": r["encounter"], "hours_from_perihelion": r["hours_from_perihelion"],
                "date_obs": r["DATE-OBS"], "xposure": r["XPOSURE"], "obs_mode": r["OBS_MODE"],
                "object": r["OBJECT"], "study_id": r["STUDY_ID"], "datamin": r["DATAMIN"],
                "datamax": r["DATAMAX"], "datamdn": r["DATAMDN"], "datap99": r["DATAP99"],
                "datasat": r["DATASAT"], "dsun_obs": r["DSUN_OBS"]})
    print(f"selected={len(kept)} bytes={len(kept) * W.FILE_SIZE}", flush=True)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["scan", "select"])
    ap.add_argument("--cache", type=Path, required=True)
    ap.add_argument("--out", type=Path)
    a = ap.parse_args()
    if a.mode == "scan":
        scan(a.cache)
    else:
        select(a.cache, a.out)


if __name__ == "__main__":
    main()
