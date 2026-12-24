#!/usr/bin/env python3
"""Independent verification of the Forel-Ule uint8 samples.

usage: fu_verify.py DATA_ROOT RECIPE_DIR

Does not import fu_h5. For each pinned month it re-reads the v1 B-tree node at
the pinned address straight from the range files, requires its single entry
to point at the pinned chunk (size, address, filter mask 0, offsets 0), checks
the chunk SHA-256 against downloads/<id>/chunks.sha256, inflates it, counts
the distinct float32 bit patterns (each must be NaN or an exact integer
0..21), maps every value by bit pattern (NaN -> 255) and requires byte
equality with the sample. Then it checks the sample index rows, the manifest
totals, and rejects constant, duplicated or degenerate samples.
"""
import collections
import hashlib
import json
import math
import os
import re
import struct
import sys
import tomllib
import zlib
from array import array

DATASET_ID = "pangaea_pitarch2019_occci_monthly_forel_ule_index_u8"
SERIES_ID = "forel_ule_index_u8"
NVAL = 1 * 4320 * 8640


def fail(msg):
    print(f"VERIFY FAIL: {msg}", file=sys.stderr)
    sys.exit(1)


def read_at(mdir, addr, n):
    for name in os.listdir(mdir):
        m = re.match(r"^r_(\d+)_(\d+)\.bin$", name)
        if m and int(m.group(1)) <= addr and addr + n <= int(m.group(2)) + 1:
            with open(os.path.join(mdir, name), "rb") as fh:
                fh.seek(addr - int(m.group(1)))
                return fh.read(n)
    fail(f"{mdir}: bytes {addr}+{n} not present")


def pattern_code(bits):
    v = struct.unpack("<f", struct.pack("<I", bits))[0]
    if math.isnan(v):
        return 255
    if math.isinf(v) or v != int(v) or not (0 <= v <= 21):
        return None
    if bits == 0x80000000:  # -0.0 is not a stored FU class
        return None
    return int(v)


def main(data_root, recipe_dir):
    with open(os.path.join(recipe_dir, "manifest.toml"), "rb") as fh:
        man = tomllib.load(fh)
    series = [s for s in man["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(man["series"]) != 1:
        fail("manifest must declare exactly the one primary series")
    ser = series[0]
    pinned = []
    with open(os.path.join(recipe_dir, "months.tsv"), encoding="utf-8") as fh:
        head = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            if line.strip():
                pinned.append(dict(zip(head, line.rstrip("\n").split("\t"))))
    dl = os.path.join(data_root, "downloads", DATASET_ID)
    recorded = dict(reversed(l.split()) for l in open(os.path.join(dl, "chunks.sha256"), encoding="utf-8"))
    idx_path = os.path.join(data_root, "index", DATASET_ID, "samples.jsonl")
    rows = [json.loads(l) for l in open(idx_path, encoding="utf-8") if l.strip()]
    by_path = {r["sample_path"]: r for r in rows}
    if len(rows) != len(pinned) or len(by_path) != len(rows):
        fail(f"index has {len(rows)} rows for {len(pinned)} pinned months")
    out_dir = os.path.join(data_root, "samples", DATASET_ID, SERIES_ID)
    on_disk = sorted(f for f in os.listdir(out_dir))
    if on_disk != sorted(f"{p['month']}.bin" for p in pinned):
        fail(f"sample directory content {on_disk[:5]}... does not match pinned months")
    total = 0
    digests = set()
    union = collections.Counter()
    for p in pinned:
        month = p["month"]
        mdir = os.path.join(dl, "ranges", month)
        bt = int(p["btree_addr"])
        node = read_at(mdir, bt, 24 + 2 * 40 + 8)
        if node[:4] != b"TREE" or node[4] != 1 or node[5] != 0 or struct.unpack_from("<H", node, 6)[0] != 1:
            fail(f"{month}: B-tree node at {bt} is not a single-entry chunk leaf")
        csize, fmask = struct.unpack_from("<II", node, 24)
        offs = struct.unpack_from("<4Q", node, 32)
        caddr = struct.unpack_from("<Q", node, 64)[0]
        if (csize, caddr) != (int(p["chunk_bytes"]), int(p["chunk_addr"])) or fmask or any(offs):
            fail(f"{month}: B-tree entry ({csize}, {caddr}, {fmask}, {offs}) != pinned chunk")
        comp = read_at(mdir, caddr, csize)
        sha = hashlib.sha256(comp).hexdigest()
        if sha != recorded.get(month) or p.get("chunk_sha256", "-") not in ("-", "", sha):
            fail(f"{month}: chunk sha256 mismatch")
        raw = zlib.decompressobj().decompress(comp)
        if len(raw) != 4 * NVAL:
            fail(f"{month}: chunk inflates to {len(raw)} bytes")
        words = array("I")
        words.frombytes(raw)
        if sys.byteorder != "little":
            words.byteswap()
        counts = collections.Counter(words)
        lut = {}
        for bits in counts:
            code = pattern_code(bits)
            if code is None:
                fail(f"{month}: value bits 0x{bits:08x} are neither NaN nor an integer 0..21")
            lut[bits] = code
        expected = bytes(map(lut.__getitem__, words))
        spath = os.path.join(out_dir, f"{month}.bin")
        with open(spath, "rb") as fh:
            got = fh.read()
        if got != expected:
            fail(f"{month}: sample bytes differ from independent re-derivation")
        rel = os.path.relpath(spath, data_root)
        row = by_path.get(rel)
        if row is None:
            fail(f"{month}: no index row for {rel}")
        hist = collections.Counter(got)
        miss = hist.get(255, 0)
        valid = [k for k in hist if k != 255]
        checks = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint",
            "bit_width": 8, "endianness": "little", "element_size_bytes": 1,
            "sample_size_bytes": len(got), "value_count": len(got), "missing_value": 255,
            "missing_count": miss, "min": min(hist), "max": max(hist),
            "valid_min": min(valid), "valid_max": max(valid), "distinct_values": len(hist),
            "sha256": hashlib.sha256(got).hexdigest(), "source_chunk_sha256": sha,
            "source_file": p["file_name"],
        }
        for k, v in checks.items():
            if row.get(k) != v:
                fail(f"{month}: index {k}={row.get(k)!r} != {v!r}")
        if len(got) != NVAL:
            fail(f"{month}: {len(got)} values")
        if len(got) - miss < 1_000_000 or len(valid) < 10:
            fail(f"{month}: degenerate ({len(got) - miss} valid pixels, {len(valid)} classes)")
        if hist.most_common(1)[0][1] == len(got):
            fail(f"{month}: constant sample")
        if checks["sha256"] in digests:
            fail(f"{month}: duplicate sample")
        digests.add(checks["sha256"])
        union.update(hist)
        total += len(got)
        print(f"{month} ok missing={miss / len(got):.4f} classes={len(valid)}", flush=True)
    if ser.get("role") != "primary" or ser.get("bit_width") != 8 or ser.get("numeric_kind") != "uint":
        fail("manifest series metadata wrong")
    if ser.get("sample_count") != len(rows) or ser.get("total_size_bytes") != total:
        fail(f"manifest sample_count/total_size_bytes {ser.get('sample_count')}/{ser.get('total_size_bytes')} != {len(rows)}/{total}")
    if total > 1_000_000_000:
        fail("primary output exceeds 1 GB")
    print(f"verify ok: {len(rows)} samples, {total} bytes, union classes "
          f"{sorted(k for k in union if k != 255)}, overall missing {union[255] / total:.4f}")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
