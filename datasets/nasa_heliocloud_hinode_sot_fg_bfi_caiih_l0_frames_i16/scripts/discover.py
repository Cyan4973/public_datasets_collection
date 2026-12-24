#!/usr/bin/env python3
"""Authoring-time resolver for sources.tsv (run via discover.sh; never by download/build).

Calendar rule: for every 1st and 15th day of each month from 2008-01-01 to 2016-03-15, list
sdac/hinode/sot/level0/YYYY/MM/DD/FG/ (ListObjectsV2, continuation-token paging), keep keys
FG<date>_<time>.<n>.fits of exactly 4,216,320 bytes (2048x1024 primary + DUMP extension),
sort them by time, and range-read the 14,400-byte primary header of each in time order
(batches of 16) until the first one passes the header regime of hinode_fg.regime_problems.
That frame is pinned for the day (at most one frame per day). Days without a regime frame
within the first MAX_HEADERS candidates are recorded as no-hit. All network I/O uses curl.
"""

from __future__ import annotations

import csv
import json
import re
import subprocess
import sys
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hinode_fg as F  # noqa: E402

BUCKET = "https://gov-nasa-hdrl-data1.s3.amazonaws.com"
MAX_HEADERS = 192
BATCH = 16
FIELDS = ["filename", "key", "size_bytes", "md5_etag", "last_modified", "date_obs", "exptime",
          "xcen", "ycen", "bitsppi", "bytecnti", "saa", "hlz", "headers_scanned"]


def curl(args: list[str], binary: bool = False):
    r = subprocess.run(["curl", "--silent", "--show-error", "--fail", "--location", "--retry", "5",
                        "--retry-delay", "3", "--retry-all-errors", "--max-time", "120", *args],
                       capture_output=True)
    if r.returncode != 0:
        raise RuntimeError(f"curl failed {args[-1]}: {r.stderr.decode(errors='replace')}")
    return r.stdout if binary else r.stdout.decode()


def list_all(prefix: str) -> list[dict]:
    out, token = [], None
    while True:
        q = {"list-type": "2", "prefix": prefix, "max-keys": "1000"}
        if token:
            q["continuation-token"] = token
        x = curl([f"{BUCKET}/?{urllib.parse.urlencode(q)}"])
        for m in re.finditer(r"<Contents>(.*?)</Contents>", x, re.S):
            c = m.group(1)
            out.append({
                "key": re.search(r"<Key>(.*?)</Key>", c).group(1),
                "size": int(re.search(r"<Size>(\d+)</Size>", c).group(1)),
                "etag": re.search(r"<ETag>(.*?)</ETag>", c).group(1).replace("&quot;", "").strip('"'),
                "last_modified": re.search(r"<LastModified>(.*?)</LastModified>", c).group(1),
            })
        t = re.search(r"<NextContinuationToken>(.*?)</NextContinuationToken>", x)
        if "<IsTruncated>true</IsTruncated>" in x and t:
            token = t.group(1).replace("&amp;", "&")
        else:
            return out


def header(key: str) -> dict:
    blob = curl(["--range", f"0-{F.HEADER_PROBE_BYTES - 1}", f"{BUCKET}/{key}"], binary=True)
    h, off = F.parse_cards(blob, 0)
    h["_data_offset"] = off
    return h


def resolve_day(day: str) -> dict:
    objs = [o for o in list_all(f"sdac/hinode/sot/level0/{day}/FG/")
            if o["size"] == F.FILE_SIZE and F.KEY_RE.match(o["key"])]
    objs.sort(key=lambda o: o["key"].rsplit("/", 1)[1])
    rec = {"day": day, "candidates": len(objs), "scanned": 0, "hit": None}
    with ThreadPoolExecutor(BATCH) as ex:
        for b in range(0, min(len(objs), MAX_HEADERS), BATCH):
            chunk = objs[b:b + BATCH]
            hs = list(ex.map(lambda o: header(o["key"]), chunk))
            for j, (o, h) in enumerate(zip(chunk, hs)):
                rec["scanned"] = b + j + 1
                if (h["_data_offset"] == F.DATA_OFFSET and not F.regime_problems(h)
                        and F.key_matches_header(o["key"], h)
                        and re.fullmatch(r"[0-9a-f]{32}", o["etag"])):
                    rec["hit"] = {
                        "filename": o["key"].rsplit("/", 1)[1], "key": o["key"], "size_bytes": o["size"],
                        "md5_etag": o["etag"], "last_modified": o["last_modified"],
                        "date_obs": h["DATE_OBS"], "exptime": h["EXPTIME"], "xcen": h.get("XCEN", ""),
                        "ycen": h.get("YCEN", ""), "bitsppi": h.get("BITSPPI", ""),
                        "bytecnti": h.get("BYTECNTI", ""), "saa": h.get("SAA", ""), "hlz": h.get("HLZ", ""),
                        "headers_scanned": b + j + 1,
                    }
                    return rec
    return rec


def main() -> None:
    recipe = Path(__file__).resolve().parents[1]
    days = [f"{y}/{m:02d}/{d:02d}" for y in range(2008, 2017) for m in range(1, 13) for d in (1, 15)
            if (y, m) <= (2016, 3)]
    with ThreadPoolExecutor(4) as ex:
        recs = list(ex.map(resolve_day, days))
    hits = [r["hit"] for r in recs if r["hit"]]
    with open(recipe / "sources.tsv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS, delimiter="\t", lineterminator="\n")
        w.writeheader()
        for h in hits:
            w.writerow(h)
    report = {
        "rule": "first header-regime frame (time order) on the 1st and 15th of each month, 2008-01..2016-03",
        "days": len(days), "days_with_candidates": sum(1 for r in recs if r["candidates"]),
        "days_hit": len(hits), "headers_read": sum(r["scanned"] for r in recs),
        "max_headers_per_day": MAX_HEADERS,
        "per_day": [{k: (r[k] if k != "hit" else (r["hit"] or {}).get("filename")) for k in r} for r in recs],
    }
    (recipe / "discover_report.json").write_text(json.dumps(report, indent=1) + "\n")
    print(json.dumps({k: v for k, v in report.items() if k != "per_day"}))


if __name__ == "__main__":
    main()
