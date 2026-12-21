#!/usr/bin/env python3
"""Independent re-derivation of every GALEX GR6 MIS NUV sample.

Deliberately does not import galex_fits: it decompresses with zlib (not the gzip
module), walks header cards with its own parser, byte-swaps by slice interleave
(not array.byteswap), recomputes statistics with different primitives, and checks
the index, totals, coverage and manifest counts.
"""
import argparse
import array
import hashlib
import json
import os
import re
import sys
import tomllib
import zlib

DATASET_ID = "mast_galex_gr6_mis_nuv_visit_intensity_map_f32"
SERIES_ID = "galex_gr6_mis_nuv_visit_intensity_f32"
N = 3840
NBYTES = N * N * 4
REQUIRED_INDEX = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width",
                  "endianness", "element_size_bytes", "sample_size_bytes", "value_count"]


def die(msg):
    print(f"VERIFY FAIL {msg}", file=sys.stderr)
    sys.exit(1)


def gunzip(path):
    with open(path, "rb") as fh:
        comp = fh.read()
    d = zlib.decompressobj(31)
    out = d.decompress(comp) + d.flush()
    if not d.eof:
        die(f"{path}: gzip stream incomplete")
    return out


def header_cards(buf):
    """Return ({keyword: raw value text}, data offset) using a regex card parser."""
    kv = {}
    pos = 0
    pat = re.compile(r"^([A-Z0-9_-]{1,8})\s*=\s*('(?:[^']|'')*'|[^/]*)")
    while pos < len(buf):
        card = buf[pos:pos + 80].decode("ascii")
        pos += 80
        if card.startswith("END") and card[3:].strip() == "":
            return kv, ((pos + 2879) // 2880) * 2880
        m = pat.match(card)
        if m and card[8] == "=":
            kv.setdefault(m.group(1), m.group(2).strip().strip("'").strip())
    die("no END card")


def swap_interleave(raw):
    out = bytearray(len(raw))
    out[0::4] = raw[3::4]
    out[1::4] = raw[2::4]
    out[2::4] = raw[1::4]
    out[3::4] = raw[0::4]
    return bytes(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--recipe-dir", required=True)
    args = ap.parse_args()
    data = args.data_dir
    with open(os.path.join(args.recipe_dir, "manifest.toml"), "rb") as fh:
        man = tomllib.load(fh)
    series = [s for s in man["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(man["series"]) != 1:
        die("manifest must declare exactly the one primary series")
    ms = series[0]

    with open(os.path.join(args.recipe_dir, "sources.tsv"), encoding="utf-8") as fh:
        head = fh.readline().rstrip("\n").split("\t")
        sources = [dict(zip(head, l.rstrip("\n").split("\t"))) for l in fh if l.strip()]
    plan = {}
    with open(os.path.join(data, "downloads", DATASET_ID, "download_plan.tsv"), encoding="utf-8") as fh:
        fh.readline()
        for l in fh:
            p = l.rstrip("\n").split("\t")
            plan[p[0]] = p[3]

    with open(os.path.join(data, "index", DATASET_ID, "samples.jsonl"), encoding="utf-8") as fh:
        index = [json.loads(l) for l in fh if l.strip()]
    if len(index) != len(sources):
        die(f"index rows {len(index)} != sources {len(sources)}")
    by_name = {r["source_name"]: r for r in index}
    if len(by_name) != len(index):
        die("duplicate source_name in index")

    out_dir = os.path.join(data, "samples", DATASET_ID, SERIES_ID)
    on_disk = sorted(f for f in os.listdir(out_dir))
    expected_files = sorted(os.path.basename(r["sample_path"]) for r in index)
    if on_disk != expected_files:
        die(f"sample directory content differs from index: {set(on_disk) ^ set(expected_files)}")

    total = 0
    zeros_all = 0
    hashes = set()
    tiles = set()
    for src in sources:
        name = src["name"]
        rec = by_name.get(name)
        if rec is None:
            die(f"{name} missing from index")
        for k in REQUIRED_INDEX:
            if k not in rec:
                die(f"{name} index lacks {k}")
        if (rec["dataset_id"], rec["series_id"], rec["numeric_kind"], rec["bit_width"], rec["endianness"],
                rec["element_size_bytes"], rec["sample_size_bytes"], rec["value_count"]) != (
                DATASET_ID, SERIES_ID, "float", 32, "little", 4, NBYTES, N * N):
            die(f"{name} index typing/size fields wrong")
        gz = os.path.join(data, "downloads", DATASET_ID, "nd_int", name)
        with open(gz, "rb") as fh:
            gz_sha = hashlib.sha256(fh.read()).hexdigest()
        if os.path.getsize(gz) != int(src["object_size"]) or gz_sha != plan.get(name) or gz_sha != rec["source_gz_sha256"]:
            die(f"{name} download size/sha256 mismatch")
        buf = gunzip(gz)
        kv, off = header_cards(buf)
        checks = {
            "BITPIX": "-32", "NAXIS": "2", "NAXIS1": str(N), "NAXIS2": str(N), "BAND": "1",
            "MPSTYPE": "MIS", "VISIT": "1", "TILE": src["tile"], "DIRECT": "1", "GRISM": "0",
        }
        for k, v in checks.items():
            if kv.get(k) != v:
                die(f"{name} header {k}={kv.get(k)!r} expected {v!r}")
        if float(kv.get("BSCALE", "1")) != 1.0 or float(kv.get("BZERO", "0")) != 0.0 or "BLANK" in kv:
            die(f"{name} scaling/BLANK present")
        exptime = float(kv["EXPTIME"])
        if not (1300.0 <= exptime <= 1800.0) or exptime != rec["exptime_s"]:
            die(f"{name} EXPTIME {exptime} outside window or != index")
        if off != int(src["header_bytes"]):
            die(f"{name} data offset {off} != pinned {src['header_bytes']}")
        expect = swap_interleave(buf[off:off + NBYTES])
        if len(expect) != NBYTES:
            die(f"{name} truncated data unit")
        spath = os.path.join(data, rec["sample_path"])
        with open(spath, "rb") as fh:
            got = fh.read()
        if got != expect:
            die(f"{name} sample bytes differ from independent decode")
        sha = hashlib.sha256(got).hexdigest()
        if sha != rec["sample_sha256"] or sha in hashes:
            die(f"{name} sample sha mismatch or duplicate")
        hashes.add(sha)
        tiles.add(src["tile"])

        bits = array.array("I")
        bits.frombytes(got)
        if sys.byteorder != "little":
            bits.byteswap()
        distinct = set(bits)
        nonfinite = sum(1 for b in distinct if (b >> 23) & 0xFF == 0xFF)
        if nonfinite:
            nonfinite = sum(1 for b in bits if (b >> 23) & 0xFF == 0xFF)
        neg_patterns = [b for b in distinct if b >> 31 and (b & 0x7FFFFFFF) and (b >> 23) & 0xFF != 0xFF]
        fl = array.array("f")
        fl.frombytes(got)
        if sys.byteorder != "little":
            fl.byteswap()
        zeros = fl.count(0.0)  # counts +0.0 and -0.0
        finite = [v for v in fl if v == v and abs(v) != float("inf")] if nonfinite else fl
        vmin, vmax = min(finite), max(finite)
        if zeros != rec["zero_count"] or len(distinct) != rec["distinct_bit_patterns"] \
                or nonfinite != rec["nonfinite_count"] or vmin != rec["min"] or vmax != rec["max"]:
            die(f"{name} statistics differ from index: zeros {zeros}/{rec['zero_count']} "
                f"distinct {len(distinct)}/{rec['distinct_bit_patterns']} min {vmin}/{rec['min']} max {vmax}/{rec['max']}")
        if (neg_patterns and rec["negative_count"] == 0) or (not neg_patterns and rec["negative_count"] != 0):
            die(f"{name} negative-value bookkeeping inconsistent")
        if zeros / (N * N) > 0.80 or len(distinct) < 10000 or vmin == vmax or nonfinite / (N * N) > 0.01 \
                or rec["negative_count"] / (N * N) > 0.01:
            die(f"{name} degenerate or out-of-policy sample")
        total += len(got)
        zeros_all += zeros
        print(f"ok {name} zero_frac={zeros / (N * N):.4f} distinct={len(distinct)} min={vmin!r} max={vmax!r}")

    if len(tiles) != len(sources):
        die("tiles are not distinct")
    glats = [float(s["glat"]) for s in sources]
    if not (min(glats) < 0 < max(glats)):
        die("selection does not span both galactic hemispheres")
    if ms["sample_count"] != len(index) or ms["total_size_bytes"] != total:
        die(f"manifest counts {ms['sample_count']}/{ms['total_size_bytes']} != realized {len(index)}/{total}")
    if total > 1_000_000_000:
        die("primary output exceeds 1 GB")
    print(f"verified samples={len(index)} bytes={total} zero_fraction={zeros_all / (len(index) * N * N):.4f}")


if __name__ == "__main__":
    main()
