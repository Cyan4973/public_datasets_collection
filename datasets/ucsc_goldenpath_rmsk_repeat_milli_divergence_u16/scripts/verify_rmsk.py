#!/usr/bin/env python3
"""Independent verifier for ucsc_goldenpath_rmsk_repeat_milli_divergence_u16.

Re-derives every sample from the local downloads with a separate decoder path
(external `gzip -dc` pipe, its own schema scan and chromosome filter) and
compares byte for byte with the emitted samples. Also checks download pins,
index rows, value range, degeneracy and manifest totals.
"""
import argparse
import hashlib
import json
import os
import re
import statistics
import struct
import subprocess
import sys
import tomllib

DATASET_ID = "ucsc_goldenpath_rmsk_repeat_milli_divergence_u16"
SERIES_ID = "rmsk_milli_div_u16"
MAIN = re.compile(r"chr(?:\d+[A-Z]?|\d+[LR]|[XYZW])")
MIN_ROWS = 1000
FILL_LIMIT = 0.80


def fail(msg):
    print(f"VERIFY FAIL: {msg}", file=sys.stderr)
    sys.exit(1)


def load_assemblies(path):
    lines = [l.rstrip("\n").split("\t") for l in open(path, encoding="utf-8")
             if l.strip() and not l.startswith("#")]
    head = lines[0]
    out = []
    for parts in lines[1:]:
        parts += [""] * (len(head) - len(parts))
        out.append(dict(zip(head, parts)))
    return out


def columns_from_sql(path):
    text = open(path, encoding="latin-1").read()
    body = text.split("CREATE TABLE `rmsk` (", 1)[1].split("\n)", 1)[0]
    return re.findall(r"^\s+`([A-Za-z_]\w*)`\s+[a-z]", body, re.M)


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            b = fh.read(1 << 23)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def rederive(gz, cols):
    ci = {c: i for i, c in enumerate(cols)}
    idiv, iname, istart = ci["milliDiv"], ci["genoName"], ci["genoStart"]
    need = max(idiv, iname, istart) + 1
    out = {}
    prev = {}
    proc = subprocess.Popen(["gzip", "-dc", gz], stdout=subprocess.PIPE, bufsize=1 << 20)
    for line in proc.stdout:
        f = line.split(b"\t", need)
        if len(f) < need or line.count(b"\t") != len(cols) - 1:
            fail(f"{gz}: malformed row {line[:120]!r}")
        name = f[iname].decode()
        if MAIN.fullmatch(name) is None:
            continue
        v = int(f[idiv])
        s = int(f[istart])
        if not 0 <= v <= 1000:
            fail(f"{gz}: {name} milliDiv {v} outside 0..1000")
        if s < prev.get(name, 0) - 1000:
            fail(f"{gz}: {name} genoStart drops more than 1000 bp below running max at {s}")
        prev[name] = max(s, prev.get(name, 0))
        out.setdefault(name, []).append(v)
    if proc.wait() != 0:
        fail(f"{gz}: gzip -dc exited {proc.returncode}")
    return {k: v for k, v in out.items() if len(v) >= MIN_ROWS}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--recipe-dir", required=True)
    args = ap.parse_args()
    root = args.data_root
    dl = os.path.join(root, "downloads", DATASET_ID)
    index_path = os.path.join(root, "index", DATASET_ID, "samples.jsonl")
    if not os.path.isfile(index_path):
        fail("missing samples.jsonl; run build.sh")
    rows = [json.loads(l) for l in open(index_path)]
    by_key = {}
    for r in rows:
        for k, want in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "uint"),
                        ("bit_width", 16), ("endianness", "little"), ("element_size_bytes", 2)):
            if r.get(k) != want:
                fail(f"index row {r.get('sample_path')}: {k}={r.get(k)!r} != {want!r}")
        key = (r["assembly"], r["chrom"])
        if key in by_key:
            fail(f"duplicate index row {key}")
        by_key[key] = r

    asms = load_assemblies(os.path.join(args.recipe_dir, "scripts", "assemblies.tsv"))
    seen = 0
    sizes = []
    total_bytes = 0
    global_min, global_max = 65535, 0
    for a in asms:
        db = a["assembly"]
        gz = os.path.join(dl, db, "rmsk.txt.gz")
        if os.path.getsize(gz) != int(a["file_size"]):
            fail(f"{db}: download size differs from pin")
        digest = sha256(gz)
        if a["sha256"] and digest != a["sha256"]:
            fail(f"{db}: download sha256 {digest} differs from pin")
        cols = columns_from_sql(os.path.join(dl, db, "rmsk.sql"))
        ref = rederive(gz, cols)
        if len(ref) != int(a["expected_main_chroms"]):
            fail(f"{db}: re-derived {len(ref)} main chromosomes, pinned {a['expected_main_chroms']}")
        for chrom, vals in ref.items():
            r = by_key.get((db, chrom))
            if r is None:
                fail(f"{db}/{chrom}: no index row")
            seen += 1
            p = os.path.join(root, r["sample_path"])
            blob = open(p, "rb").read()
            n = len(vals)
            if blob != struct.pack(f"<{n}H", *vals):
                fail(f"{db}/{chrom}: sample bytes differ from re-derivation")
            if r["value_count"] != n or r["sample_size_bytes"] != 2 * n or os.path.getsize(p) != 2 * n:
                fail(f"{db}/{chrom}: index counts wrong")
            if r.get("sha256") != hashlib.sha256(blob).hexdigest():
                fail(f"{db}/{chrom}: index sha256 wrong")
            stored = struct.unpack(f"<{n}H", blob)
            lo, hi = min(stored), max(stored)
            if r["min"] != lo or r["max"] != hi:
                fail(f"{db}/{chrom}: index min/max {r['min']}/{r['max']} != stored {lo}/{hi}")
            counts = {}
            for v in stored:
                counts[v] = counts.get(v, 0) + 1
            top = max(counts.values())
            if len(counts) < 20:
                fail(f"{db}/{chrom}: only {len(counts)} distinct values (degenerate)")
            if top / n >= FILL_LIMIT:
                fail(f"{db}/{chrom}: one value fills {top / n:.3f}")
            global_min, global_max = min(global_min, lo), max(global_max, hi)
            sizes.append(n)
            total_bytes += 2 * n
        print(f"{db}: {len(ref)} chromosomes, {sum(len(v) for v in ref.values())} values match")
    if seen != len(rows):
        fail(f"index has {len(rows)} rows, re-derived {seen}")
    if sum(sizes) < 10000 or statistics.median(sizes) < 1000:
        fail("below acceptance floor")
    if total_bytes > 1_000_000_000:
        fail("primary output above 1 GB")
    if global_max <= 255:
        fail("values never leave the 8-bit range (hollow width)")

    manifest = tomllib.load(open(os.path.join(args.recipe_dir, "manifest.toml"), "rb"))
    ser = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(ser) != 1:
        fail("manifest series missing")
    if ser[0]["sample_count"] != len(rows) or ser[0]["total_size_bytes"] != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {ser[0]['sample_count']}/{ser[0]['total_size_bytes']} "
             f"!= realized {len(rows)}/{total_bytes}")
    print(f"verify ok: samples={len(rows)} values={sum(sizes)} bytes={total_bytes} "
          f"median={statistics.median(sizes)} range={global_min}..{global_max}")


if __name__ == "__main__":
    main()
