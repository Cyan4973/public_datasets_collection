#!/usr/bin/env python3
"""Independent re-derivation and checks for the narrowPeak fold-enrichment samples.

Does not import narrowpeak.py: inflates the gzip members with zlib directly,
splits raw bytes, and converts each signalValue token as integer fixed point
(digits without the dot) / 100000, which (Python int/int true division is
correctly rounded) is the correctly rounded binary64 of the same decimal and
therefore equals float(token).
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
import zlib

DATASET_ID = "encode_histone_h3k4me3_macs2_narrowpeak_fold_enrichment_f64"
SERIES_ID = "h3k4me3_narrowpeak_summit_fold_enrichment_f64"
EXPECTED_FILES = 522
SCALE = 100000
DIGITS = frozenset(b"0123456789")


def fail(msg):
    raise SystemExit(f"VERIFY FAIL: {msg}")


def inflate_all_members(data: bytes, where: str) -> bytes:
    out = []
    while data:
        d = zlib.decompressobj(wbits=31)
        out.append(d.decompress(data))
        if not d.eof:
            fail(f"{where}: truncated gzip stream")
        data = d.unused_data
        # tolerate trailing zero padding only
        if data and not data.lstrip(b"\x00"):
            break
    return b"".join(out)


def token_to_fixed(tok: bytes, where: str) -> int:
    # exactly <int>.<5 digits>, no sign, no leading zeros except "0"
    if len(tok) < 7 or tok[-6:-5] != b".":
        fail(f"{where}: bad token {tok!r}")
    ip, fp = tok[:-6], tok[-5:]
    if not ip or not set(ip) <= DIGITS or not set(fp) <= DIGITS or (len(ip) > 1 and ip[:1] == b"0"):
        fail(f"{where}: bad token {tok!r}")
    return int(ip) * SCALE + int(fp)


def derive(path: str, where: str):
    raw = inflate_all_members(open(path, "rb").read(), where)
    if not raw.endswith(b"\n"):
        fail(f"{where}: no trailing newline")
    fixed = []
    for i, line in enumerate(raw[:-1].split(b"\n")):
        f = line.split(b"\t")
        if len(f) != 10:
            fail(f"{where}: row {i} has {len(f)} fields")
        if not f[0].startswith(b"chr") or not f[1].isdigit() or not f[2].isdigit() or int(f[1]) >= int(f[2]):
            fail(f"{where}: row {i} bad interval")
        fixed.append(token_to_fixed(f[6], f"{where} row {i}"))
    return [q / SCALE for q in fixed], fixed


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe-dir", required=True)
    ap.add_argument("--data-root", required=True)
    a = ap.parse_args()

    man = tomllib.loads(open(os.path.join(a.recipe_dir, "manifest.toml"), encoding="utf-8").read())
    series = [s for s in man["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(man["series"]) != 1:
        fail("manifest must declare exactly the one primary series")
    ser = series[0]
    if (ser["numeric_kind"], ser["bit_width"], ser["endianness"], ser.get("role"), ser.get("float_format")) != (
            "float", 64, "little", "primary", "ieee754"):
        fail("manifest series typing")

    src = []
    with open(os.path.join(a.recipe_dir, "sources.tsv"), encoding="utf-8") as fh:
        hdr = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            src.append(dict(zip(hdr, line.rstrip("\n").split("\t"))))
    if len(src) != EXPECTED_FILES:
        fail(f"sources.tsv has {len(src)} rows")
    if len({r["experiment"] for r in src}) != len(src) or len({r["accession"] for r in src}) != len(src):
        fail("sources.tsv must hold one file per experiment")
    if [r["experiment"] for r in src] != sorted(r["experiment"] for r in src):
        fail("sources.tsv not sorted by experiment")
    for r in src:
        if not r["analysis"].startswith("ENCODE4 v"):
            fail(f"{r['accession']}: non-ENCODE4 analysis {r['analysis']!r}")

    idx_path = os.path.join(a.data_root, "index", DATASET_ID, "samples.jsonl")
    idx = [json.loads(l) for l in open(idx_path, encoding="utf-8") if l.strip()]
    if len(idx) != len(src):
        fail(f"index has {len(idx)} rows, sources {len(src)}")
    sdir = os.path.join(a.data_root, "samples", DATASET_ID, SERIES_ID)
    on_disk = sorted(f for f in os.listdir(sdir) if not f.startswith("."))
    expect_names = sorted(f"{r['experiment']}.{r['accession']}.bin" for r in src)
    if on_disk != expect_names:
        fail("sample files on disk do not match sources.tsv")

    dl = os.path.join(a.data_root, "downloads", DATASET_ID, "files")
    seen = set()
    total_bytes = total_values = 0
    gmin, gmax = math.inf, 0.0
    counts = []
    for r, row in zip(src, idx):
        acc = r["accession"]
        name = f"{r['experiment']}.{acc}.bin"
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{name}"
        req = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel, "numeric_kind": "float",
               "bit_width": 64, "float_format": "ieee754", "endianness": "little", "element_size_bytes": 8}
        for k, v in req.items():
            if row.get(k) != v:
                fail(f"{name}: index {k}={row.get(k)!r} != {v!r}")
        gz = os.path.join(dl, acc + ".bed.gz")
        if os.path.getsize(gz) != int(r["file_size"]):
            fail(f"{acc}: download size")
        h = hashlib.md5()
        h.update(open(gz, "rb").read())
        if h.hexdigest() != r["md5sum"]:
            fail(f"{acc}: download md5")
        vals, fixed = derive(gz, acc)
        expect = struct.pack("<%dd" % len(vals), *vals)
        got = open(os.path.join(a.data_root, rel), "rb").read()
        if got != expect:
            fail(f"{name}: bytes differ from independent re-derivation")
        stored = struct.unpack("<%dd" % (len(got) // 8), got)
        for v, q in zip(stored, fixed):
            if not (math.isfinite(v) and v >= 0.0 and round(v * SCALE) == q
                    and v == float(f"{q // SCALE}.{q % SCALE:05d}")):
                fail(f"{name}: value {v!r} off the 1e-5 lattice")
        sha = hashlib.sha256(got).hexdigest()
        if sha in seen:
            fail(f"{name}: duplicate sample")
        seen.add(sha)
        distinct = len(set(stored))
        if distinct < 2:
            fail(f"{name}: constant")
        if len(stored) < 1000 or distinct < 100:
            fail(f"{name}: degenerate peaks={len(stored)} distinct={distinct}")
        top = collections.Counter(stored).most_common(1)[0][1]
        if top > 0.8 * len(stored):
            fail(f"{name}: one value fills >80%")
        checks = {"sha256": sha, "sample_size_bytes": len(got), "value_count": len(stored), "min": min(stored),
                  "max": max(stored), "distinct_count": distinct}
        for k, v in checks.items():
            if row.get(k) != v:
                fail(f"{name}: index {k}={row.get(k)!r} != recomputed {v!r}")
        total_bytes += len(got)
        total_values += len(stored)
        counts.append(len(stored))
        gmin = min(gmin, min(stored))
        gmax = max(gmax, max(stored))
    if ser["sample_count"] != len(idx) or ser["total_size_bytes"] != total_bytes:
        fail(f"manifest totals {ser['sample_count']}/{ser['total_size_bytes']} != realized {len(idx)}/{total_bytes}")
    if total_bytes > 1_000_000_000:
        fail("primary output above 1 GB")
    counts.sort()
    print(f"verify ok samples={len(idx)} values={total_values} bytes={total_bytes} "
          f"peaks_min={counts[0]} peaks_median={counts[len(counts) // 2]} peaks_max={counts[-1]} "
          f"value_min={gmin} value_max={gmax}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
