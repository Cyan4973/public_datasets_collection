#!/usr/bin/env python3
"""Independent re-derivation and checks for the hotspot2 DNase density samples.

Does not import hotspot2_peaks.py: inflates the gzip members with zlib
directly, splits raw bytes, and converts each column-7 token as an exact
rational (all digits without the dot) / 10**(fraction digits).  Python int/int
true division is correctly rounded, so this equals float(token).  Each stored
value must also print back to its token with "%.6g" (awk's default output
format used by hotspot2's density-peaks.bash).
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

DATASET_ID = "encode4_dnase_hotspot2_peak_density_signal_f64"
SERIES_ID = "dnase_hotspot2_peak_density_f64"
EXPECTED_FILES = 183
DIGITS = frozenset(b"0123456789")
FIXED = {3: b".", 4: b"0", 5: b".", 7: b"-1", 8: b"-1"}
MIN_ROWS = 1000
MIN_DISTINCT = 50
MAX_INT_FRACTION = 0.01
MAX_TOP_FRACTION = 0.8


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
        if data and not data.lstrip(b"\x00"):
            break
    return b"".join(out)


def token_value(tok: bytes, where: str):
    """Return (float value, significant digits, is_integer_token)."""
    if b"." in tok:
        ip, _, fp = tok.partition(b".")
        if not fp or fp[-1:] == b"0" or not set(fp) <= DIGITS:
            fail(f"{where}: bad fraction in {tok!r}")
    else:
        ip, fp = tok, b""
    if not ip or not set(ip) <= DIGITS or (len(ip) > 1 and ip[:1] == b"0"):
        fail(f"{where}: bad integer part in {tok!r}")
    digits = (ip + fp).lstrip(b"0")
    num = int(ip + fp)
    if num == 0:
        fail(f"{where}: zero density")
    return num / 10 ** len(fp), len(digits), not fp


def derive(path: str, where: str):
    raw = inflate_all_members(open(path, "rb").read(), where)
    if not raw.endswith(b"\n"):
        fail(f"{where}: no trailing newline")
    vals, toks = [], []
    n_int = 0
    for i, line in enumerate(raw[:-1].split(b"\n")):
        f = line.split(b"\t")
        if len(f) != 10:
            fail(f"{where}: row {i} has {len(f)} fields")
        if not f[0].startswith(b"chr") or not f[1].isdigit() or not f[2].isdigit() or int(f[1]) >= int(f[2]):
            fail(f"{where}: row {i} bad interval")
        for c, want in FIXED.items():
            if f[c] != want:
                fail(f"{where}: row {i} column {c + 1} = {f[c]!r}, expected {want!r}")
        if not f[9].isdigit():
            fail(f"{where}: row {i} column 10 not an integer")
        v, nsig, is_int = token_value(f[6], f"{where} row {i}")
        if nsig > 6:
            fail(f"{where}: row {i} token {f[6]!r} has {nsig} significant digits")
        n_int += is_int
        vals.append(v)
        toks.append(f[6])
    return vals, toks, n_int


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
    if [r["accession"] for r in src] != sorted(r["accession"] for r in src):
        fail("sources.tsv not sorted by accession")
    for r in src:
        if not r["analysis"].startswith("ENCODE4 v3.0.0"):
            fail(f"{r['accession']}: unexpected analysis {r['analysis']!r}")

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
    total_bytes = total_values = total_int = 0
    gmin, gmax = math.inf, 0.0
    counts, distincts = [], []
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
        if hashlib.md5(open(gz, "rb").read()).hexdigest() != r["md5sum"]:
            fail(f"{acc}: download md5")
        vals, toks, n_int = derive(gz, acc)
        expect = struct.pack("<%dd" % len(vals), *vals)
        got = open(os.path.join(a.data_root, rel), "rb").read()
        if got != expect:
            fail(f"{name}: bytes differ from independent re-derivation")
        stored = struct.unpack("<%dd" % (len(got) // 8), got)
        for v, t in zip(stored, toks):
            if not (math.isfinite(v) and v > 0.0) or ("%.6g" % v).encode() != t:
                fail(f"{name}: value {v!r} does not print back to token {t!r} with %.6g")
        sha = hashlib.sha256(got).hexdigest()
        if sha in seen:
            fail(f"{name}: duplicate sample")
        seen.add(sha)
        distinct = len(set(stored))
        if distinct < 2:
            fail(f"{name}: constant")
        if len(stored) < MIN_ROWS or distinct < MIN_DISTINCT:
            fail(f"{name}: degenerate peaks={len(stored)} distinct={distinct}")
        if n_int > MAX_INT_FRACTION * len(stored):
            fail(f"{name}: {n_int} integer-valued densities (raw-count regime)")
        top = collections.Counter(stored).most_common(1)[0][1]
        if top > MAX_TOP_FRACTION * len(stored):
            fail(f"{name}: one value fills >80%")
        checks = {"sha256": sha, "sample_size_bytes": len(got), "value_count": len(stored), "min": min(stored),
                  "max": max(stored), "distinct_count": distinct}
        for k, v in checks.items():
            if row.get(k) != v:
                fail(f"{name}: index {k}={row.get(k)!r} != recomputed {v!r}")
        total_bytes += len(got)
        total_values += len(stored)
        total_int += n_int
        counts.append(len(stored))
        distincts.append(distinct)
        gmin = min(gmin, min(stored))
        gmax = max(gmax, max(stored))
    if ser["sample_count"] != len(idx) or ser["total_size_bytes"] != total_bytes:
        fail(f"manifest totals {ser['sample_count']}/{ser['total_size_bytes']} != realized {len(idx)}/{total_bytes}")
    if total_bytes > 1_000_000_000:
        fail("primary output above 1 GB")
    counts.sort()
    distincts.sort()
    print(f"verify ok samples={len(idx)} values={total_values} bytes={total_bytes} "
          f"peaks_min={counts[0]} peaks_median={counts[len(counts) // 2]} peaks_max={counts[-1]} "
          f"distinct_min={distincts[0]} distinct_median={distincts[len(distincts) // 2]} distinct_max={distincts[-1]} "
          f"integer_valued={total_int} value_min={gmin} value_max={gmax}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
