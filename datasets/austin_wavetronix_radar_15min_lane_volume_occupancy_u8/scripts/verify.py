#!/usr/bin/env python3
"""Independent verification for austin_wavetronix_radar_15min_lane_volume_occupancy_u8.

Re-derives every sample from the local per-detector files with a separate
decoder (zlib streaming + byte-level field split instead of gzip/csv), checks
the stored order by re-sorting rows on (year, month, day, hour, minute, row_id),
applies the same missing-value policy (every row yields one value; values must
be integer-valued 0..255, otherwise fatal) and the same drop rule (one value
>= 80% of a detector's rows), and requires byte-identical samples. Also checks
the index schema, manifest counts, pinned per-detector totals, and rejects
constant, near-empty or duplicated samples.
"""
import hashlib
import json
import os
import sys
import tomllib
import zlib

DATASET_ID = "austin_wavetronix_radar_15min_lane_volume_occupancy_u8"
HERE = os.path.dirname(os.path.abspath(__file__))
RECIPE = os.path.dirname(HERE)
SERIES = ("volume_u8", "occupancy_u8")
HEADER = b'"row_id","year","month","day","hour","minute","volume","occupancy"'
REQUIRED = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
            "element_size_bytes", "sample_size_bytes", "value_count")
DROP_SHARE = 0.80


def fail(msg):
    raise SystemExit("VERIFY FAIL: " + msg)


def gz_lines(path):
    dec = zlib.decompressobj(wbits=47)
    tail = b""
    with open(path, "rb") as handle:
        while True:
            chunk = handle.read(1 << 20)
            if not chunk:
                break
            data = tail + dec.decompress(chunk)
            lines = data.split(b"\n")
            tail = lines.pop()
            yield from lines
            while dec.unused_data:
                rest = dec.unused_data
                dec = zlib.decompressobj(wbits=47)
                data = tail + dec.decompress(rest)
                lines = data.split(b"\n")
                tail = lines.pop()
                yield from lines
    tail += dec.flush()
    if not dec.eof:
        fail(path + ": truncated compressed stream")
    for line in tail.split(b"\n"):
        if line:
            yield line


def num(b, path):
    # integer-valued decimal: digits, optionally followed by '.' and zeros only
    whole, dot, frac = b.partition(b".")
    if not whole.isdigit() or (dot and (not frac or frac.strip(b"0"))):
        fail("%s: non-integer value %r" % (path, b))
    return int(whole)


def decode(path):
    it = gz_lines(path)
    head = next(it, b"").rstrip(b"\r")
    if head != HEADER:
        fail("%s: header %r" % (path, head))
    rows = []
    for line in it:
        line = line.rstrip(b"\r")
        if not line:
            continue
        if not (line.startswith(b'"') and line.endswith(b'"')):
            fail("%s: unquoted line %r" % (path, line))
        f = line[1:-1].split(b'","')
        if len(f) != 8 or len(f[0]) != 32:
            fail("%s: malformed line %r" % (path, line))
        t = tuple(num(x, path) for x in f[1:6])
        v = num(f[6], path)
        o = num(f[7], path)
        if v > 255 or o > 255:
            fail("%s: value above 255 %r" % (path, line))
        rows.append((t, f[0], v, o))
    return rows


def main():
    data_root = sys.argv[1]
    dl = os.path.join(data_root, "downloads", DATASET_ID, "detectors")
    pins = {}
    with open(os.path.join(HERE, "pinned_detectors.tsv"), "rb") as fh:
        next(fh)
        for line in fh:
            p = [int(x) for x in line.split(b"\t")]
            pins[p[0]] = tuple(p[1:])
    if len(pins) != 86 or sum(v[0] for v in pins.values()) != 6834237:
        fail("pinned detector table changed")

    expected = {}  # sample_path -> (sha256, n, min, max, detid, series)
    for detid in sorted(pins):
        path = os.path.join(dl, "det_%03d.csv.gz" % detid)
        if not os.path.isfile(path):
            fail("missing " + path)
        rows = decode(path)
        if sorted(rows, key=lambda r: (r[0], r[1])) != rows:
            fail("detid %d: rows not in (year,month,day,hour,minute,row_id) order" % detid)
        if len({(r[0], r[1]) for r in rows}) != len(rows):
            fail("detid %d: repeated row_id" % detid)
        n = len(rows)
        vol = bytes(r[2] for r in rows)
        occ = bytes(r[3] for r in rows)
        if (n, sum(vol), sum(occ), max(vol), max(occ)) != pins[detid]:
            fail("detid %d: totals differ from pins" % detid)
        for sid, buf in (("volume_u8", vol), ("occupancy_u8", occ)):
            hist = [0] * 256
            for b in buf:
                hist[b] += 1
            if n < 1000 or max(hist) / n >= DROP_SHARE:
                continue
            rel = "samples/%s/%s/det_%03d.bin" % (DATASET_ID, sid, detid)
            expected[rel] = (hashlib.sha256(buf).hexdigest(), n, min(buf), max(buf), detid, sid)

    idx_path = os.path.join(data_root, "index", DATASET_ID, "samples.jsonl")
    with open(idx_path) as fh:
        index = [json.loads(line) for line in fh if line.strip()]
    if sorted(r["sample_path"] for r in index) != sorted(expected):
        missing = sorted(set(expected) - {r["sample_path"] for r in index})[:5]
        extra = sorted({r["sample_path"] for r in index} - set(expected))[:5]
        fail("index sample set differs from re-derivation; missing=%r extra=%r" % (missing, extra))
    for s in SERIES:
        sd = os.path.join(data_root, "samples", DATASET_ID, s)
        on_disk = {"samples/%s/%s/%s" % (DATASET_ID, s, n) for n in os.listdir(sd)}
        if on_disk != {p for p in expected if expected[p][5] == s}:
            fail("%s: files on disk differ from expected sample set" % s)

    seen = {}
    per_series = {s: [0, 0] for s in SERIES}
    for r in index:
        for k in REQUIRED:
            if k not in r:
                fail("index row lacks %s" % k)
        sha, n, lo, hi, detid, sid = expected[r["sample_path"]]
        if (r["dataset_id"], r["series_id"], r["numeric_kind"], r["bit_width"], r["endianness"],
                r["element_size_bytes"]) != (DATASET_ID, sid, "uint", 8, "little", 1):
            fail("index schema mismatch for " + r["sample_path"])
        if r["sample_size_bytes"] != n or r["value_count"] != n or r.get("min") != lo or r.get("max") != hi:
            fail("index size/range mismatch for " + r["sample_path"])
        with open(os.path.join(data_root, r["sample_path"]), "rb") as fh:
            data = fh.read()
        if len(data) != n or hashlib.sha256(data).hexdigest() != sha or r.get("sha256") != sha:
            fail("sample bytes differ from re-derivation: " + r["sample_path"])
        if lo == hi:
            fail("constant sample " + r["sample_path"])
        if len(set(data)) < 5:
            fail("degenerate sample (<5 distinct values) " + r["sample_path"])
        if (sid, sha) in seen:
            fail("duplicate sample %s == %s" % (r["sample_path"], seen[(sid, sha)]))
        seen[(sid, sha)] = r["sample_path"]
        per_series[sid][0] += 1
        per_series[sid][1] += n

    with open(os.path.join(RECIPE, "manifest.toml"), "rb") as fh:
        man = tomllib.load(fh)
    mseries = {s["id"]: s for s in man["series"]}
    for sid in SERIES:
        m = mseries.get(sid)
        if m is None:
            fail("manifest lacks series " + sid)
        cnt, tot = per_series[sid]
        if cnt < 20 or tot < 1000000:
            fail("%s too small: %d samples, %d bytes" % (sid, cnt, tot))
        if (m["sample_count"], m["total_size_bytes"]) != (cnt, tot):
            fail("%s manifest counts %r != realized %r" % (sid, (m["sample_count"], m["total_size_bytes"]), (cnt, tot)))
        print("%s: %d samples, %d bytes ok" % (sid, cnt, tot))
    print("verify ok: %d samples" % len(index))


if __name__ == "__main__":
    main()
