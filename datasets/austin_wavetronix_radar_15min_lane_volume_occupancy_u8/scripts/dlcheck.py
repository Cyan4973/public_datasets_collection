#!/usr/bin/env python3
"""Download-time validation for austin_wavetronix_radar_15min_lane_volume_occupancy_u8.

Subcommands:
  meta <view.json>                 licence, version pin and column types
  detids                           print pinned detector ids, one per line
  groups <groups.json>             download-time GROUP BY detid must equal the pins
  det <file.csv.gz> <detid>        validate one per-detector CSV response
  totals <dir> <summary.json>      every detector file present; write summary
"""
import csv
import gzip
import hashlib
import io
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PINNED = os.path.join(HERE, "pinned_detectors.tsv")
ROWS_UPDATED_AT = 1631190607
LIMIT = 200000
HEADER = ["row_id", "year", "month", "day", "hour", "minute", "volume", "occupancy"]
INT_RE = re.compile(r"^(\d+)(?:\.0+)?$")
ROWID_RE = re.compile(r"^[0-9a-f]{32}$")


def die(msg):
    print("FATAL: " + msg, file=sys.stderr)
    sys.exit(1)


def load_pins():
    pins = {}
    with open(PINNED) as fh:
        head = fh.readline().rstrip("\n").split("\t")
        if head != ["detid", "rows", "sum_volume", "sum_occupancy", "max_volume", "max_occupancy"]:
            die("bad pinned header")
        for line in fh:
            p = line.rstrip("\n").split("\t")
            pins[int(p[0])] = tuple(int(x) for x in p[1:])
    return pins


def as_int(s):
    m = INT_RE.match(s)
    if not m:
        return None
    return int(m.group(1))


def cmd_meta(path):
    with open(path) as fh:
        d = json.load(fh)
    if d.get("id") != "i626-g7ub":
        die("view id mismatch")
    if d.get("licenseId") != "PUBLIC_DOMAIN" or (d.get("license") or {}).get("name") != "Public Domain":
        die("licence is not Public Domain: %r %r" % (d.get("licenseId"), d.get("license")))
    if d.get("rowsUpdatedAt") != ROWS_UPDATED_AT:
        die("rowsUpdatedAt %r != pinned %d" % (d.get("rowsUpdatedAt"), ROWS_UPDATED_AT))
    types = {c["fieldName"]: c["dataTypeName"] for c in d.get("columns", [])}
    want = {"row_id": "text", "detid": "number", "year": "number", "month": "number", "day": "number",
            "hour": "number", "minute": "number", "volume": "number", "occupancy": "number"}
    for k, v in want.items():
        if types.get(k) != v:
            die("column %s type %r != %r" % (k, types.get(k), v))
    print("meta ok: licence=Public Domain rowsUpdatedAt=%d" % ROWS_UPDATED_AT)


def cmd_detids():
    for k in sorted(load_pins()):
        print(k)


def cmd_groups(path):
    pins = load_pins()
    with open(path) as fh:
        rows = json.load(fh)
    got = {}
    for r in rows:
        f = lambda k: int(float(r[k]))
        got[int(r["detid"])] = (f("n"), f("sv"), f("so"), f("mv"), f("mo"))
    if got != pins:
        diff = sorted(set(got.items()) ^ set(pins.items()))[:10]
        die("download-time GROUP BY detid differs from pinned values: %r" % diff)
    print("groups ok: %d detectors, %d rows" % (len(got), sum(v[0] for v in got.values())))


def parse_detector_file(path):
    """Return list of (key_tuple, row_id, volume, occupancy); raises on any violation."""
    with gzip.open(path, "rb") as gz:
        text = io.TextIOWrapper(gz, encoding="utf-8", newline="")
        reader = csv.reader(text)
        head = next(reader, None)
        if head != HEADER:
            raise ValueError("bad header %r" % (head,))
        out = []
        for n, row in enumerate(reader, 2):
            if len(row) != 8:
                raise ValueError("line %d: %d fields" % (n, len(row)))
            if not ROWID_RE.match(row[0]):
                raise ValueError("line %d: bad row_id %r" % (n, row[0]))
            vals = [as_int(x) for x in row[1:]]
            if any(v is None for v in vals):
                raise ValueError("line %d: non-integer field in %r" % (n, row))
            y, mo, d, h, mi, vol, occ = vals
            if not (2017 <= y <= 2021 and 1 <= mo <= 12 and 1 <= d <= 31 and 0 <= h <= 23 and 0 <= mi <= 59):
                raise ValueError("line %d: bad time fields %r" % (n, row))
            if not (0 <= vol <= 255 and 0 <= occ <= 255):
                raise ValueError("line %d: value out of uint8 range %r" % (n, row))
            out.append(((y, mo, d, h, mi), row[0], vol, occ))
    return out


def cmd_det(path, detid):
    detid = int(detid)
    pins = load_pins()
    if detid not in pins:
        die("detid %d not pinned" % detid)
    try:
        rows = parse_detector_file(path)
    except (ValueError, OSError, EOFError, UnicodeDecodeError) as exc:
        die("%s: %s" % (path, exc))
    n = len(rows)
    if n >= LIMIT:
        die("detid %d: %d rows reached $limit %d (truncation)" % (detid, n, LIMIT))
    prev = None
    for i, r in enumerate(rows):
        k = (r[0], r[1])
        if prev is not None and not (prev < k):
            die("detid %d: row %d not in strict (year,month,day,hour,minute,row_id) order" % (detid, i))
        prev = k
    stats = (n, sum(r[2] for r in rows), sum(r[3] for r in rows),
             max(r[2] for r in rows), max(r[3] for r in rows))
    if stats != pins[detid]:
        die("detid %d: rows/sums/max %r != pinned %r" % (detid, stats, pins[detid]))
    print(n)


def cmd_totals(dirpath, summary_path):
    pins = load_pins()
    files = []
    total = 0
    for detid in sorted(pins):
        p = os.path.join(dirpath, "det_%03d.csv.gz" % detid)
        if not os.path.isfile(p):
            die("missing %s" % p)
        h = hashlib.sha256()
        with open(p, "rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
        sz = os.path.getsize(p)
        total += sz
        files.append({"detid": detid, "file": os.path.basename(p), "size_bytes": sz,
                      "sha256": h.hexdigest(), "rows": pins[detid][0]})
    extra = sorted(n for n in set(os.listdir(dirpath)) - {f["file"] for f in files}
                   if not n.endswith(".bad"))
    if extra:
        die("unexpected files in %s: %r" % (dirpath, extra[:5]))
    summary = {"detectors": len(files), "rows": sum(f["rows"] for f in files),
               "bytes": total, "files": files}
    with open(summary_path, "w") as fh:
        json.dump(summary, fh, indent=1)
    print("totals ok: %d detector files, %d rows, %d bytes" % (len(files), summary["rows"], total))


def main(argv):
    if len(argv) < 2:
        die(__doc__)
    cmd, args = argv[1], argv[2:]
    if cmd == "meta" and len(args) == 1:
        cmd_meta(*args)
    elif cmd == "detids" and not args:
        cmd_detids()
    elif cmd == "groups" and len(args) == 1:
        cmd_groups(*args)
    elif cmd == "det" and len(args) == 2:
        cmd_det(*args)
    elif cmd == "totals" and len(args) == 2:
        cmd_totals(*args)
    else:
        die("bad usage\n" + __doc__)


if __name__ == "__main__":
    main(sys.argv)
