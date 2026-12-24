#!/usr/bin/env python3
"""Independent re-derivation and checks for the RSEM expected_count samples.

Does not import rsem_tsv.py: parses the raw bytes itself, converting each
expected_count token as integer fixed point (digits without the dot) / 100.0,
which is the correctly rounded binary64 of the same decimal and therefore
equals float(token).
"""
import argparse
import hashlib
import json
import math
import os
import struct
import sys
import tomllib

DATASET_ID = "encode_rsem_total_rnaseq_transcript_expected_count_f64"
SERIES_ID = "rsem_transcript_expected_count_f64"
N_ROWS = 207507
ID_ORDER_SHA256 = "0ba021a9bf009ddabc633f5007e117123d6b6f2baeab069a4689cd46d046d77c"
DIGITS = frozenset(b"0123456789")


def fail(msg):
    raise SystemExit(f"VERIFY FAIL: {msg}")


def token_to_cents(tok: bytes, where: str) -> int:
    # exactly <int>.<2 digits>, no sign, no leading zeros except "0"
    if len(tok) < 4 or tok[-3:-2] != b".":
        fail(f"{where}: bad token {tok!r}")
    ip, fp = tok[:-3], tok[-2:]
    if not ip or not set(ip) <= DIGITS or not set(fp) <= DIGITS or (len(ip) > 1 and ip[:1] == b"0"):
        fail(f"{where}: bad token {tok!r}")
    return int(ip) * 100 + int(fp)


def derive(path: str, where: str):
    data = open(path, "rb").read()
    lines = data.split(b"\n")
    if lines[-1] != b"":
        fail(f"{where}: no trailing newline")
    lines = lines[:-1]
    header = lines[0].split(b"\t")
    if header.count(b"expected_count") != 1 or len(header) != 19:
        fail(f"{where}: header {header[:6]}")
    col = header.index(b"expected_count")
    body = lines[1:]
    if len(body) != N_ROWS:
        fail(f"{where}: {len(body)} rows")
    h = hashlib.sha256()
    cents = []
    for i, line in enumerate(body):
        f = line.split(b"\t")
        if len(f) != 19:
            fail(f"{where}: row {i} has {len(f)} fields")
        h.update(f[0] + b"\t" + f[1] + b"\n")
        cents.append(token_to_cents(f[col], f"{where} row {i}"))
    if h.hexdigest() != ID_ORDER_SHA256:
        fail(f"{where}: transcript order changed")
    return [c / 100.0 for c in cents], cents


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
    if (ser["numeric_kind"], ser["bit_width"], ser["endianness"], ser.get("role")) != ("float", 64, "little", "primary"):
        fail("manifest series typing")

    src = []
    with open(os.path.join(a.recipe_dir, "sources.tsv"), encoding="utf-8") as fh:
        hdr = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            src.append(dict(zip(hdr, line.rstrip("\n").split("\t"))))
    if len({r["experiment"] for r in src}) != len(src) or len({r["biosample_term_name"] for r in src}) != len(src):
        fail("sources.tsv must hold one file per experiment and per biosample term")

    idx_path = os.path.join(a.data_root, "index", DATASET_ID, "samples.jsonl")
    idx = [json.loads(l) for l in open(idx_path, encoding="utf-8") if l.strip()]
    if len(idx) != len(src):
        fail(f"index has {len(idx)} rows, sources {len(src)}")
    sdir = os.path.join(a.data_root, "samples", DATASET_ID, SERIES_ID)
    on_disk = sorted(f for f in os.listdir(sdir) if f.endswith(".bin"))
    expect_names = sorted(f"{r['experiment']}.{r['accession']}.bin" for r in src)
    if on_disk != expect_names:
        fail("sample files on disk do not match sources.tsv")

    dl = os.path.join(a.data_root, "downloads", DATASET_ID, "files")
    seen = set()
    total_bytes = total_values = total_zeros = 0
    gmax = 0.0
    for r, row in zip(src, idx):
        acc = r["accession"]
        name = f"{r['experiment']}.{acc}.bin"
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{name}"
        req = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel, "numeric_kind": "float",
               "bit_width": 64, "float_format": "ieee754", "endianness": "little", "element_size_bytes": 8}
        for k, v in req.items():
            if row.get(k) != v:
                fail(f"{name}: index {k}={row.get(k)!r} != {v!r}")
        tsv = os.path.join(dl, acc + ".tsv")
        if os.path.getsize(tsv) != int(r["file_size"]):
            fail(f"{acc}: download size")
        vals, cents = derive(tsv, acc)
        expect = struct.pack("<%dd" % len(vals), *vals)
        got = open(os.path.join(a.data_root, rel), "rb").read()
        if got != expect:
            fail(f"{name}: bytes differ from independent re-derivation")
        stored = struct.unpack("<%dd" % (len(got) // 8), got)
        for v, c in zip(stored, cents):
            if not (math.isfinite(v) and v >= 0.0 and round(v * 100) == c and v == float(f"{c // 100}.{c % 100:02d}")):
                fail(f"{name}: value {v!r} off the 0.01 lattice")
        sha = hashlib.sha256(got).hexdigest()
        if sha in seen:
            fail(f"{name}: duplicate sample")
        seen.add(sha)
        zeros = sum(1 for v in stored if v == 0.0)
        distinct = len(set(stored))
        if len(set(stored)) < 2:
            fail(f"{name}: constant")
        if distinct < 1000 or zeros > 0.9 * len(stored):
            fail(f"{name}: degenerate distinct={distinct} zeros={zeros}")
        checks = {"sha256": sha, "sample_size_bytes": len(got), "value_count": len(stored), "min": min(stored),
                  "max": max(stored), "zero_count": zeros, "distinct_count": distinct}
        for k, v in checks.items():
            if row.get(k) != v:
                fail(f"{name}: index {k}={row.get(k)!r} != recomputed {v!r}")
        total_bytes += len(got)
        total_values += len(stored)
        total_zeros += zeros
        gmax = max(gmax, max(stored))
    if ser["sample_count"] != len(idx) or ser["total_size_bytes"] != total_bytes:
        fail(f"manifest totals {ser['sample_count']}/{ser['total_size_bytes']} != realized {len(idx)}/{total_bytes}")
    if total_bytes > 1_000_000_000:
        fail("primary output above 1 GB")
    print(f"verify ok samples={len(idx)} values={total_values} bytes={total_bytes} "
          f"zero_fraction={total_zeros / total_values:.4f} max={gmax}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
