#!/usr/bin/env python3
"""Independent verification of the MTBLS13213 1r samples.

Usage: verify_samples.py DATA_ROOT RECIPE_DIR [--members TSV] [--ranges DIR]

Does not import the build helper. For every pinned sample it re-reads the
fetched range A / range B, walks the ZIP local headers itself, inflates
<id>/pdata/1/1r, <id>/pdata/1/procs and <id>/acqus with raw DEFLATE, checks
CRC32/sizes against members.tsv, re-checks the selection rule with its own
parameter parser, and compares the 65,536 decoded int32 values with the
emitted sample byte-for-byte. It also re-checks every index field, rejects
constant / degenerate / duplicate spectra, and checks the manifest's
sample_count and total_size_bytes against the realized output.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import struct
import sys
import tomllib
import zlib
from pathlib import Path

DATASET_ID = "metabolights_mtbls13213_bruker700_urine_noesy_1r_spectrum_i32"
SERIES = "urine_noesy_1r_i32"
N = 65536


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


def inflate_at(buf: bytes, pos: int, name: str, csz: int, usz: int, crc: int) -> tuple[bytes, int]:
    """Inflate the member whose local header is at pos; return (data, end of record)."""
    if buf[pos:pos + 4] != b"PK\x03\x04":
        fail(f"{name}: no local header at {pos}")
    flags, method = struct.unpack_from("<HH", buf, pos + 6)
    nl, xl = struct.unpack_from("<HH", buf, pos + 26)
    if buf[pos + 30:pos + 30 + nl].decode("utf-8") != name or method != 8:
        fail(f"{name}: local header name/method mismatch")
    start = pos + 30 + nl + xl
    d = zlib.decompressobj(-15)
    data = d.decompress(buf[start:start + csz]) + d.flush()
    if not d.eof or d.unused_data or len(data) != usz or zlib.crc32(data) != crc:
        fail(f"{name}: inflate/CRC/size mismatch")
    end = start + csz
    if flags & 8:
        if buf[end:end + 4] == b"PK\x07\x08":
            end += 4
        if struct.unpack_from("<III", buf, end) != (crc, csz, usz):
            fail(f"{name}: data descriptor mismatch")
        end += 12
    return data, end


def param(text: str, key: str) -> str:
    m = re.search(r"^##\$" + re.escape(key) + r"=[ \t]*(.*?)[ \t]*$", text, re.M)
    if not m:
        fail(f"parameter {key} missing")
    return m.group(1)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("data_root")
    ap.add_argument("recipe_dir")
    ap.add_argument("--members", default="")
    ap.add_argument("--ranges", default="")
    args = ap.parse_args()
    root = Path(args.data_root)
    recipe = Path(args.recipe_dir)
    ranges = Path(args.ranges or root / "downloads" / DATASET_ID / "ranges")
    lines = open(args.members or recipe / "members.tsv", encoding="utf-8").read().splitlines()
    head = lines[0].split("\t")
    members = {}
    for line in lines[1:]:
        r = dict(zip(head, line.split("\t")))
        members[r["id"]] = r
    I = lambda r, k: int(r[k])  # noqa: E731

    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(l) for l in index_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    by_id = {}
    for row in rows:
        if row.get("sample_id") in by_id:
            fail(f"duplicate index row {row.get('sample_id')}")
        by_id[row.get("sample_id")] = row
    if set(by_id) != set(members):
        fail(f"index ids != members.tsv ids ({len(by_id)} vs {len(members)})")
    sample_dir = root / "samples" / DATASET_ID / SERIES
    on_disk = sorted(p.name for p in sample_dir.iterdir())
    if on_disk != sorted(f"{s}.i32" for s in members):
        fail("sample directory contents differ from members.tsv")
    if sorted(p.name for p in (root / "samples" / DATASET_ID).iterdir()) != [SERIES]:
        fail("unexpected series directories")

    digests = set()
    total = 0
    for sid, m in sorted(members.items(), key=lambda kv: int(kv[0])):
        a = (ranges / f"{sid}.a").read_bytes()
        b = (ranges / f"{sid}.b").read_bytes()
        if len(a) != I(m, "range_a_end") - I(m, "range_a_start") + 1 or len(b) != I(m, "acqus_end") - I(m, "acqus_off") + 1:
            fail(f"{sid}: range lengths")
        r1, _ = inflate_at(a, 0, f"{sid}/pdata/1/1r", I(m, "r1_csz"), 4 * N, int(m["r1_crc"], 16))
        procs, pend = inflate_at(a, I(m, "procs_off") - I(m, "range_a_start"), f"{sid}/pdata/1/procs",
                                 I(m, "procs_csz"), I(m, "procs_usz"), int(m["procs_crc"], 16))
        if pend != len(a):
            fail(f"{sid}: range A does not end at the procs record end")
        acqus, bend = inflate_at(b, 0, f"{sid}/acqus", I(m, "acqus_csz"), I(m, "acqus_usz"), int(m["acqus_crc"], 16))
        if bend != len(b):
            fail(f"{sid}: range B does not end at the acqus record end")
        pt, at = procs.decode("latin-1"), acqus.decode("latin-1")
        if (param(pt, "SI"), param(pt, "DTYPP"), param(pt, "BYTORDP")) != ("65536", "0", "0"):
            fail(f"{sid}: procs SI/DTYPP/BYTORDP")
        if param(at, "PULPROG") != "<noesygppr1d>" or param(at, "SOLVENT") != "<urine>":
            fail(f"{sid}: acqus PULPROG/SOLVENT")
        if not 700.0 <= float(param(at, "SFO1")) <= 700.3:
            fail(f"{sid}: SFO1")
        nc = int(param(pt, "NC_proc"))

        sample = (sample_dir / f"{sid}.i32").read_bytes()
        if sample != r1:
            fail(f"{sid}: sample bytes differ from the decoded 1r")
        vals = struct.unpack(f"<{N}i", sample)
        lo, hi = min(vals), max(vals)
        distinct = len(set(vals))
        if lo == hi or distinct < 1000 or max(abs(lo), abs(hi)) < (1 << 20):
            fail(f"{sid}: constant/degenerate spectrum")
        top = max(vals.count(lo), vals.count(hi), vals.count(0))
        if top > N // 4:
            fail(f"{sid}: one value fills > 25%")
        dg = hashlib.sha256(sample).hexdigest()
        if dg in digests:
            fail(f"{sid}: duplicate payload")
        digests.add(dg)
        row = by_id[sid]
        expect = {
            "dataset_id": DATASET_ID, "series_id": SERIES, "numeric_kind": "int", "bit_width": 32,
            "endianness": "little", "element_size_bytes": 4, "sample_size_bytes": 4 * N, "value_count": N,
            "sample_path": f"samples/{DATASET_ID}/{SERIES}/{sid}.i32", "min": lo, "max": hi,
            "distinct_values": distinct, "nc_proc": nc, "sha256": dg, "source_crc32": m["r1_crc"],
        }
        for k, v in expect.items():
            if row.get(k) != v:
                fail(f"{sid}: index {k}={row.get(k)!r} expected {v!r}")
        total += len(sample)

    manifest = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s.get("role") == "primary"]
    if len(series) != 1 or series[0]["id"] != SERIES:
        fail("manifest primary series")
    s = series[0]
    if args.members:
        print(f"(subset mode: manifest totals not compared) samples={len(rows)} bytes={total}")
    elif s["sample_count"] != len(rows) or s["total_size_bytes"] != total:
        fail(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} != {len(rows)}/{total}")
    print(f"verify ok: {len(rows)} samples, {total} bytes, {len(rows) * N} int32 values")
    return 0


if __name__ == "__main__":
    sys.exit(main())
