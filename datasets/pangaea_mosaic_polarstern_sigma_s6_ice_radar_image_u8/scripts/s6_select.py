#!/usr/bin/env python3
"""Selection of Sigma S6 ice-radar images from the five PANGAEA leg data matrices.

Usage:
  s6_select.py check-license <textfile>...
  s6_select.py select <out.tsv> <pangaea_id>=<textfile> ...
  s6_select.py compare <derived.tsv> <pinned files.tsv>

Rule (deterministic, documented in README.md):
  * parse each leg's ?format=textfile data matrix (skip the /* ... */ header,
    columns Date/Time, Latitude, Longitude, Binary);
  * keep only canonical names S6_OUT0_YYYYMMDD_HHMMSS.tif whose stamp equals
    the Date/Time column (drops '..._copying' and '.S6_...tif.XXXXXX' temp
    names that the matrices also list), de-duplicated;
  * day index = days since 2019-10-02 (first MOSAiC radar day); keep even
    day indices only ("every second day");
  * on each kept day pick the image closest to 12:00:00 UTC (ties -> earlier);
  * days without any canonical image are skipped, never padded.
"""
import datetime as dt
import re
import sys

LEGS = [
    ("929434", "PS122/1"),
    ("929435", "PS122/2"),
    ("929438", "PS122/3"),
    ("929439", "PS122/4"),
    ("929440", "PS122/5"),
]
EPOCH = dt.date(2019, 10, 2)
NAME_RE = re.compile(r"^S6_OUT0_(\d{8})_(\d{6})\.tif$")
LICENSE_LINE = ("License:\tCreative Commons Attribution 4.0 International (CC-BY-4.0) "
                "(URI: https://creativecommons.org/licenses/by/4.0/)")
COLUMNS = ["seq", "leg", "pangaea_id", "date_time", "latitude", "longitude",
           "filename", "url", "size_bytes"]
# The pinned files.tsv carries a 10th column with the SHA-256 of each TIFF.
PINNED_COLUMNS = COLUMNS + ["sha256"]
HEX = set("0123456789abcdef")


def read_matrix(path):
    rows = []
    in_header = False
    seen_cols = False
    with open(path, encoding="utf-8") as fh:
        for i, line in enumerate(fh):
            line = line.rstrip("\n")
            if i == 0:
                if not line.startswith("/*"):
                    raise SystemExit(f"{path}: missing /* header")
                in_header = True
                continue
            if in_header:
                if line.startswith("*/"):
                    in_header = False
                continue
            if not seen_cols:
                if line.split("\t") != ["Date/Time", "Latitude", "Longitude", "Binary"]:
                    raise SystemExit(f"{path}: unexpected columns {line!r}")
                seen_cols = True
                continue
            if not line:
                continue
            p = line.split("\t")
            if len(p) != 4:
                raise SystemExit(f"{path}: bad row {line!r}")
            rows.append(p)
    if not seen_cols or not rows:
        raise SystemExit(f"{path}: no data rows")
    return rows


def check_license(path):
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    if LICENSE_LINE not in text:
        raise SystemExit(f"{path}: CC-BY-4.0 license line not found")
    if "Ice radar raw data (sigma S6 ice radar) of RV POLARSTERN" not in text:
        raise SystemExit(f"{path}: not a Sigma S6 ice radar dataset")


def select(pairs):
    picks = []
    for pid, path in pairs:
        leg = dict(LEGS)[pid]
        check_license(path)
        rows = read_matrix(path)
        canon = {}
        for t, lat, lon, name in rows:
            m = NAME_RE.match(name)
            if not m:
                continue
            ts = dt.datetime.strptime(t, "%Y-%m-%dT%H:%M:%S")
            if ts.strftime("%Y%m%d%H%M%S") != m.group(1) + m.group(2):
                continue
            canon[name] = (ts, lat, lon)
        byday = {}
        for name, (ts, lat, lon) in canon.items():
            byday.setdefault(ts.date(), []).append((ts, lat, lon, name))
        for day, items in byday.items():
            if (day - EPOCH).days % 2:
                continue
            noon = dt.datetime.combine(day, dt.time(12, 0, 0))
            items.sort(key=lambda r: (abs((r[0] - noon).total_seconds()), r[0]))
            ts, lat, lon, name = items[0]
            picks.append((ts, leg, pid, lat, lon, name))
    picks.sort()
    days = [p[0].date() for p in picks]
    if len(set(days)) != len(days):
        raise SystemExit("a day is covered by two legs")
    out = []
    for i, (ts, leg, pid, lat, lon, name) in enumerate(picks):
        out.append([str(i), leg, pid, ts.strftime("%Y-%m-%dT%H:%M:%S"), lat, lon, name,
                    f"https://download.pangaea.de/dataset/{pid}/files/{name}", ""])
    return out


def read_tsv(path):
    with open(path, encoding="utf-8") as fh:
        lines = [l.rstrip("\n").split("\t") for l in fh if l.strip()]
    if lines[0] not in (COLUMNS, PINNED_COLUMNS):
        raise SystemExit(f"{path}: bad header {lines[0]}")
    for r in lines[1:]:
        if len(r) != len(lines[0]):
            raise SystemExit(f"{path}: bad row {r}")
    return lines[0], lines[1:]


def main(argv):
    if len(argv) < 2:
        raise SystemExit(__doc__)
    cmd = argv[1]
    if cmd == "check-license":
        for p in argv[2:]:
            check_license(p)
            print(f"license ok: {p}")
    elif cmd == "select":
        out = argv[2]
        pairs = [a.split("=", 1) for a in argv[3:]]
        if sorted(p for p, _ in pairs) != sorted(p for p, _ in LEGS):
            raise SystemExit("need all five legs")
        rows = select(pairs)
        with open(out, "w", encoding="utf-8") as fh:
            fh.write("\t".join(COLUMNS) + "\n")
            for r in rows:
                fh.write("\t".join(r) + "\n")
        print(f"selected {len(rows)} images -> {out}")
    elif cmd == "compare":
        _, a = read_tsv(argv[2])
        hb, b = read_tsv(argv[3])
        if hb != PINNED_COLUMNS:
            raise SystemExit(f"{argv[3]}: pinned table must have the sha256 column")
        strip = lambda rows: [r[:8] for r in rows]
        if strip(a) != strip(b):
            for x, y in zip(strip(a), strip(b)):
                if x != y:
                    print("first difference:", x, "vs", y)
                    break
            raise SystemExit(f"re-derived selection ({len(a)}) != pinned files.tsv ({len(b)})")
        for r in b:
            if not r[8].isdigit():
                raise SystemExit(f"unpinned size for {r[6]}")
            if len(r[9]) != 64 or not set(r[9]) <= HEX:
                raise SystemExit(f"unpinned sha256 for {r[6]}")
        print(f"selection matches pinned files.tsv: {len(b)} images")
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main(sys.argv)
