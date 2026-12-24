#!/usr/bin/env python3
"""Independent verifier for proba2_lyra_lev2_herzberg_zirconium_irradiance_f64.

Does not import lyra.py.  Re-reads every inventory file with its own FITS
block scanner, locates the CHANNEL2/CHANNEL4 columns from the TFORM list,
converts every row with struct (big-endian 64-bit word -> little-endian
64-bit word, integer path, so no float re-rounding and NaN payloads are kept),
re-applies the sample policy, byte-compares each sample, and checks the
index rows and manifest counts.  Rejects constant, low-cardinality,
fill-dominated, or mostly non-finite samples.
"""
import argparse
import collections
import hashlib
import json
import math
import os
import struct
import sys
import tomllib

DATASET_ID = "proba2_lyra_lev2_herzberg_zirconium_irradiance_f64"
SERIES = {
    "lyra_ch2_herzberg_irradiance_f64": "CHANNEL2",
    "lyra_ch4_zirconium_irradiance_f64": "CHANNEL4",
}
MIN_ROWS = 1500000
MAX_ROWS = 1728000
MIN_SAMPLES = 5
TFORM_BYTES = {"D": 8, "E": 4, "J": 4, "I": 2, "K": 8, "B": 1, "A": 1}


def fail(msg):
    print(f"VERIFY FAIL: {msg}", flush=True)
    sys.exit(1)


def headers(data):
    """Yield (cards_dict, data_offset) for the first two HDUs, scanning whole
    2880-byte blocks for the END keyword."""
    out = []
    off = 0
    for _ in range(2):
        cards = {}
        done = False
        blk = off
        while not done:
            block = data[blk:blk + 2880]
            if len(block) < 2880:
                fail("truncated header")
            for k in range(36):
                c = block[k * 80:(k + 1) * 80].decode("ascii")
                kw = c[:8].strip()
                if kw == "END":
                    done = True
                    break
                if c[8:10] == "= ":
                    v = c[10:].strip()
                    if v.startswith("'"):
                        v = v[1:v.index("'", 1)].rstrip()
                    else:
                        v = v.split("/")[0].strip()
                    cards[kw] = v
            blk += 2880
        out.append((cards, blk))
        off = blk
    return out


def column_layout(b):
    nf = int(b["TFIELDS"])
    off = 0
    layout = {}
    for i in range(1, nf + 1):
        tf = b[f"TFORM{i}"].strip()
        rep = int(tf[:-1]) if len(tf) > 1 else 1
        layout[b[f"TTYPE{i}"]] = (off, tf, b.get(f"TUNIT{i}", ""))
        off += rep * TFORM_BYTES[tf[-1]]
    if off != int(b["NAXIS1"]):
        fail("TFORM widths do not match NAXIS1")
    return layout


def stats_of(sample):
    n = len(sample) // 8
    words = collections.Counter()
    vals = struct.unpack(f"<{n}d", sample)
    nan = inf = 0
    finite = set()
    lo = math.inf
    hi = -math.inf
    for v in vals:
        if math.isnan(v):
            nan += 1
        elif math.isinf(v):
            inf += 1
        else:
            finite.add(v)
            if v < lo:
                lo = v
            if v > hi:
                hi = v
    words.update(struct.unpack(f"<{n}Q", sample))
    mode = words.most_common(1)[0][1] / n
    return {"n": n, "nan": nan, "inf": inf, "distinct": len(finite), "mode": mode,
            "min": lo if finite else None, "max": hi if finite else None}


def keep(st):
    if st["n"] < 1000:
        return False
    if (st["nan"] + st["inf"]) / st["n"] > 0.20:
        return False
    if st["distinct"] < 1000:
        return False
    if st["mode"] >= 0.80:
        return False
    return True


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--inventory", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--manifest", required=True)
    a = ap.parse_args(argv)
    root = a.data_root

    inv = []
    with open(a.inventory, encoding="utf-8") as fh:
        hdr = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            if line.strip():
                inv.append(dict(zip(hdr, line.rstrip("\n").split("\t"))))
    if len(inv) != len({r["date"] for r in inv}):
        fail("duplicate inventory dates")

    index = {}
    with open(os.path.join(root, "index", DATASET_ID, "samples.jsonl"), encoding="utf-8") as fh:
        for line in fh:
            row = json.loads(line)
            key = (row["series_id"], row["date"])
            if key in index:
                fail(f"duplicate index row {key}")
            index[key] = row

    expected = set()
    totals = {sid: [0, 0] for sid in SERIES}
    prev_series = {}
    for r in inv:
        path = os.path.join(root, "downloads", DATASET_ID, "daily", r["filename"])
        with open(path, "rb") as fh:
            data = fh.read()
        if len(data) != int(r["size_bytes"]):
            fail(f"{r['filename']}: size mismatch")
        src_sha = hashlib.sha256(data).hexdigest()
        if r.get("sha256", "-") not in ("", "-") and src_sha != r["sha256"]:
            fail(f"{r['filename']}: source sha256 {src_sha} != pinned {r['sha256']}")
        (p, d0), (b, t0) = headers(data)
        if p.get("NAXIS") != "0" or p.get("INSTRUME") != "LYRA" or p.get("LEVEL") != "2":
            fail(f"{r['filename']}: primary header identity")
        if p.get("ALGOR_V") != r["algor_v"] or r["algor_v"] != "EDG=2.1  BSDG=1.0":
            fail(f"{r['filename']}: calibration version {p.get('ALGOR_V')!r}")
        if b.get("XTENSION") != "BINTABLE" or b.get("EXTNAME") != "IRRAD LEVEL 2":
            fail(f"{r['filename']}: BINTABLE identity")
        if b.get("NAXIS1") != "45" or int(b["NAXIS2"]) != int(r["naxis2"]):
            fail(f"{r['filename']}: NAXIS1/NAXIS2")
        n = int(b["NAXIS2"])
        if not (MIN_ROWS <= n <= MAX_ROWS):
            fail(f"{r['filename']}: rows {n} outside 50 ms era")
        if len(data) != -(-(t0 + 45 * n) // 2880) * 2880:
            fail(f"{r['filename']}: file length")
        lay = column_layout(b)
        ymd = r["date"].replace("-", "")
        for sid, field in SERIES.items():
            off, tf, unit = lay[field]
            if tf != "1D" or unit != "W/m**2":
                fail(f"{r['filename']}: {field} TFORM/TUNIT {tf!r}/{unit!r}")
            be = struct.Struct(">Q")
            le = struct.Struct("<Q")
            buf = bytearray(8 * n)
            base = t0 + off
            for i in range(n):
                le.pack_into(buf, 8 * i, be.unpack_from(data, base + 45 * i)[0])
            sample = bytes(buf)
            st = stats_of(sample)
            key = (sid, r["date"])
            if not keep(st):
                if key in index:
                    fail(f"{key}: violates the sample policy but is indexed")
                print(f"policy drop {key}", flush=True)
                continue
            expected.add(key)
            if key not in index:
                fail(f"{key}: missing from index")
            row = index[key]
            rel = f"samples/{DATASET_ID}/{sid}/{ymd}.f64"
            if row["sample_path"] != rel:
                fail(f"{key}: sample_path {row['sample_path']}")
            with open(os.path.join(root, rel), "rb") as fh:
                got = fh.read()
            if got != sample:
                fail(f"{key}: sample bytes differ from independent decode")
            checks = {
                "dataset_id": DATASET_ID, "numeric_kind": "float", "bit_width": 64,
                "float_format": "ieee754", "endianness": "little", "element_size_bytes": 8,
                "sample_size_bytes": len(sample), "value_count": n, "source_field": field,
                "nan_count": st["nan"], "inf_count": st["inf"],
                "nonfinite_count": st["nan"] + st["inf"], "distinct_finite": st["distinct"],
                "min": st["min"], "max": st["max"], "algor_v": r["algor_v"],
                "source_file": r["filename"], "naxis2": n,
                "sha256": hashlib.sha256(sample).hexdigest(),
                "source_sha256": src_sha,
            }
            for k, v in checks.items():
                if row.get(k) != v:
                    fail(f"{key}: index {k}={row.get(k)!r}, expected {v!r}")
            if st["distinct"] < 2 or st["min"] == st["max"]:
                fail(f"{key}: constant sample")
            h = hashlib.sha256(sample).digest()
            if h in prev_series.get(sid, set()):
                fail(f"{key}: duplicate sample content")
            prev_series.setdefault(sid, set()).add(h)
            totals[sid][0] += 1
            totals[sid][1] += len(sample)
            print(f"ok {key} n={n} nonfinite={st['nan'] + st['inf']} distinct={st['distinct']} "
                  f"min={st['min']!r} max={st['max']!r}", flush=True)

    if set(index) != expected:
        fail(f"index has extra rows: {sorted(set(index) - expected)[:5]}")
    for sid in SERIES:
        d = os.path.join(root, "samples", DATASET_ID, sid)
        files = sorted(os.listdir(d))
        want = sorted(os.path.basename(index[k]["sample_path"]) for k in expected if k[0] == sid)
        if files != want:
            fail(f"{sid}: sample directory has unexpected files")

    with open(a.manifest, "rb") as fh:
        man = tomllib.load(fh)
    seen = set()
    for s in man["series"]:
        sid = s["id"]
        if sid not in SERIES:
            fail(f"manifest series {sid} unknown")
        seen.add(sid)
        if s["sample_count"] != totals[sid][0] or s["total_size_bytes"] != totals[sid][1]:
            fail(f"manifest {sid}: sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} "
                 f"!= realized {totals[sid][0]}/{totals[sid][1]}")
        if totals[sid][0] < MIN_SAMPLES:
            fail(f"{sid}: fewer than {MIN_SAMPLES} samples")
    if seen != set(SERIES):
        fail(f"manifest series {sorted(seen)} != {sorted(SERIES)}")
    grand = sum(t[1] for t in totals.values())
    if grand > 1_000_000_000:
        fail(f"primary bytes {grand} exceed 1 GB")
    for sid, (c, by) in totals.items():
        print(f"series {sid}: samples={c} bytes={by}", flush=True)
    print(f"VERIFY OK total_bytes={grand}", flush=True)


if __name__ == "__main__":
    main()
