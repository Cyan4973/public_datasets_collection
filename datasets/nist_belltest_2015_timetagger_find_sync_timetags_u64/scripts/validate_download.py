#!/usr/bin/env python3
"""Semantic validation of the pinned NIST Bell-test find_sync zips.

  validate_download.py inventory SOURCES          check sources.tsv shape
  validate_download.py file SOURCES KEY PATH      validate one downloaded zip
  validate_download.py summary SOURCES DIR        all present + inventory json

A zip passes only if: exact pinned size, MD5 equal to the pinned S3 ETag
(all objects are single-part), exactly one member with the pinned name,
member CRC-32 correct (zipfile read), member length a positive multiple of
24 bytes (<QQQ> records: channel, timetag, transfer number), and the last
record is a channel-64 wall-clock marker whose second word is a valid
2015-09-18..2015-09-20 YYYYMMDDhhmmss stamp.
"""
import datetime
import hashlib
import json
import struct
import sys
import zipfile
from pathlib import Path

HEADER = ["station", "date", "run", "member", "key", "bytes", "md5"]
EXPECTED_ROWS = 77


def load(sources):
    lines = Path(sources).read_text().splitlines()
    if lines[0].split("\t") != HEADER:
        raise SystemExit(f"bad sources header: {lines[0]!r}")
    rows = []
    for ln in lines[1:]:
        f = ln.split("\t")
        if len(f) != len(HEADER):
            raise SystemExit(f"bad sources row: {ln!r}")
        r = dict(zip(HEADER, f))
        r["bytes"] = int(r["bytes"])
        rows.append(r)
    return rows


def stamp_ok(v):
    s = str(v)
    if len(s) != 14:
        return False
    try:
        d = datetime.datetime.strptime(s, "%Y%m%d%H%M%S")
    except ValueError:
        return False
    return datetime.datetime(2015, 9, 18) <= d < datetime.datetime(2015, 9, 21)


def check_file(row, path):
    path = Path(path)
    size = path.stat().st_size
    if size != row["bytes"]:
        return f"size {size} != {row['bytes']}"
    h = hashlib.md5()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    if h.hexdigest() != row["md5"]:
        return f"md5 {h.hexdigest()} != {row['md5']}"
    try:
        with zipfile.ZipFile(path) as z:
            infos = z.infolist()
            if len(infos) != 1 or infos[0].filename != row["member"]:
                return f"members {[i.filename for i in infos]} != [{row['member']}]"
            data = z.read(infos[0])  # verifies CRC-32
    except (zipfile.BadZipFile, OSError) as exc:
        return f"zip error: {exc}"
    if not data or len(data) % 24:
        return f"member length {len(data)} not a positive multiple of 24"
    ch, tag, _xfer = struct.unpack_from("<QQQ", data, len(data) - 24)
    if ch != 64 or not stamp_ok(tag):
        return f"last record ({ch}, {tag}) is not a 2015-09-18..20 wall-clock marker"
    return None


def main():
    mode = sys.argv[1]
    rows = load(sys.argv[2])
    if mode == "inventory":
        if len(rows) != EXPECTED_ROWS:
            raise SystemExit(f"sources rows {len(rows)} != {EXPECTED_ROWS}")
        keys = [r["key"] for r in rows]
        if len(set(keys)) != len(keys) or len({r["md5"] for r in rows}) != len(rows):
            raise SystemExit("duplicate key or md5 in sources")
        for r in rows:
            exp = f"belldata/rawdata_from_servers/{r['station']}/{r['date']}/{r['member']}.zip"
            if r["key"] != exp or r["member"].split(".")[1] != {"alice": "T1", "bob": "T2"}[r["station"]]:
                raise SystemExit(f"inconsistent row {r}")
        print(f"inventory=ok rows={len(rows)} bytes={sum(r['bytes'] for r in rows)}")
    elif mode == "file":
        key, path = sys.argv[3], sys.argv[4]
        row = next((r for r in rows if r["key"] == key), None)
        if row is None:
            raise SystemExit(f"unknown key {key}")
        err = check_file(row, path)
        if err:
            print(f"INVALID {key}: {err}", file=sys.stderr)
            sys.exit(1)
        print(f"valid {key}")
    elif mode == "summary":
        d = Path(sys.argv[3])
        inv = []
        for r in rows:
            p = d / r["station"] / r["date"] / (r["member"] + ".zip")
            if not p.is_file() or p.stat().st_size != r["bytes"]:
                raise SystemExit(f"missing or wrong-size {p}")
            inv.append({"key": r["key"], "bytes": r["bytes"], "md5": r["md5"],
                        "sha256": hashlib.sha256(p.read_bytes()).hexdigest()})
        (d / "download_inventory.json").write_text(json.dumps(inv, indent=1) + "\n")
        print(f"summary=ok files={len(inv)} bytes={sum(x['bytes'] for x in inv)}")
    else:
        raise SystemExit(f"unknown mode {mode}")


if __name__ == "__main__":
    main()
