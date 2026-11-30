#!/usr/bin/env python3
"""Independent verification of the RBSP-A REPT L3 FEDU samples.

Re-derives every sample from the cached block runs with code separate from
the build path. It locates FEDU by its own zVDR chain walk, walks the VXR
tree recursively, inflates each CVVR with gzip.decompress, and filters spin
records with struct over FILLVAL bit patterns. It then byte-compares each
sample and recomputes every index field. It also rejects NaN, inf, negative,
fill, constant, short, low-diversity (< 25% distinct nonzero values),
zero-dominated (>= 95%) and duplicate samples. Finally it checks year coverage, the skip list and the manifest
totals.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import math
import struct
import sys
import tomllib
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

import rept  # noqa: E402  (constants and the pinned source list only)
from cdfrange import SparseSource  # noqa: E402  (byte access to cached runs only)

REC = rept.REC_VALUES
REC_BYTES = REC * 8
FILL_BITS = struct.pack("<d", -1e31)
YEARS = {str(y) for y in range(2013, 2020)}


class VerifyError(Exception):
    pass


def be(fmt: str, b: bytes, off: int = 0):
    return struct.unpack_from(">" + fmt, b, off)


def independent_fedu(src: SparseSource) -> bytes:
    """Decode FEDU without cdfrange.CDF: CDR -> GDR -> zVDR chain -> VXR tree."""
    if src.read(0, 8) != bytes.fromhex("cdf300010000ffff"):
        raise VerifyError("not an uncompressed CDF v3 file")

    def record(off: int, rtype: int, limit: int | None = None) -> bytes:
        size, typ = be("qi", src.read(off, 12))
        if typ != rtype:
            raise VerifyError(f"record at {off} type {typ} != {rtype}")
        return src.read(off, size if limit is None else min(size, limit))

    cdr = record(8, 1, 36)
    gdr_off, _ver, _rel, enc, flags = be("qiiii", cdr, 12)
    if enc != 6 or not flags & 1:
        raise VerifyError(f"encoding {enc} flags {flags}")
    gdr = record(gdr_off, 2, 28)
    z_off = be("q", gdr, 20)[0]
    seen = set()
    while z_off:
        if z_off in seen:
            raise VerifyError("zVDR loop")
        seen.add(z_off)
        vdr = record(z_off, 8)
        name = vdr[12 + 72:12 + 72 + 256].split(b"\0", 1)[0]
        if name == b"FEDU":
            break
        z_off = be("q", vdr, 12)[0]
    else:
        raise VerifyError("FEDU not found")
    dtype, max_rec, vxr = be("iiq", vdr, 20)
    ndims = be("i", vdr, 12 + 72 + 256)[0]
    dims = list(be(f"{ndims}i", vdr, 12 + 72 + 256 + 4))
    if dtype != 45 or dims != [17, 12]:
        raise VerifyError(f"FEDU dtype {dtype} dims {dims}")
    pieces: list[tuple[int, int, int]] = []

    def walk(off: int, depth: int) -> None:
        while off:
            if depth > 16:
                raise VerifyError("VXR depth")
            x = record(off, 6)
            nxt, n, used = be("qii", x, 12)
            firsts = be(f"{n}i", x, 28)
            lasts = be(f"{n}i", x, 28 + 4 * n)
            offs = be(f"{n}q", x, 28 + 8 * n)
            for k in range(used):
                typ = be("qi", src.read(offs[k], 12))[1]
                if typ == 6:
                    walk(offs[k], depth + 1)
                else:
                    pieces.append((firsts[k], lasts[k], offs[k]))
            off = nxt

    walk(vxr, 0)
    pieces.sort()
    out = bytearray()
    expect = 0
    for first, last, off in pieces:
        if first > max_rec:
            break
        if first != expect:
            raise VerifyError(f"record coverage breaks at {expect}")
        r = record(off, 13)
        csize = be("q", r, 16)[0]
        data = gzip.decompress(r[24:24 + csize])
        if len(data) != (last - first + 1) * REC_BYTES:
            raise VerifyError(f"CVVR at {off}: {len(data)} bytes for records {first}..{last}")
        n_keep = min(last, max_rec) - first + 1
        out += data[:n_keep * REC_BYTES]
        expect = last + 1
    if len(out) != (max_rec + 1) * REC_BYTES:
        raise VerifyError(f"FEDU decoded {len(out)} bytes, expected {(max_rec + 1) * REC_BYTES}")
    return bytes(out)


def filter_records(raw: bytes) -> tuple[bytes, int, int]:
    kept = bytearray()
    dropped = fill = 0
    for r in range(len(raw) // REC_BYTES):
        rec = raw[r * REC_BYTES:(r + 1) * REC_BYTES]
        nfill = sum(1 for i in range(0, REC_BYTES, 8) if rec[i:i + 8] == FILL_BITS)
        if nfill:
            dropped += 1
            fill += nfill
        else:
            kept += rec
    return bytes(kept), dropped, fill


def check_values(data: bytes, label: str) -> dict:
    n = len(data) // 8
    vals = struct.unpack(f"<{n}d", data)
    zeros = 0
    for x in vals:
        if x != x or math.isinf(x):
            raise VerifyError(f"{label}: NaN/inf present")
        if x < 0.0:
            raise VerifyError(f"{label}: negative or fill value {x!r} present")
        if x == 0.0:
            zeros += 1
    distinct = len(set(vals))
    nonzero = n - zeros
    if n < rept.MIN_SAMPLE_VALUES or n % REC:
        raise VerifyError(f"{label}: {n} values (short or not whole 17x12 records)")
    if distinct < 2:
        raise VerifyError(f"{label}: constant sample")
    if zeros / n >= 0.95:
        raise VerifyError(f"{label}: zero fraction {zeros / n:.3f} is degenerate")
    if nonzero == 0 or len(set(v for v in vals if v)) < 0.25 * nonzero:
        raise VerifyError(f"{label}: nonzero values are low-diversity")
    return {"min": min(vals), "max": max(vals), "zero_fraction": round(zeros / n, 6),
            "distinct_values": distinct, "nonzero_values": nonzero}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--downloads", type=Path, required=True)
    ap.add_argument("--recipe-dir", type=Path, required=True)
    ap.add_argument("--data-root", type=Path, required=True)
    a = ap.parse_args()
    rows = rept.load_sources(a.recipe_dir)
    index_path = a.data_root / "index" / rept.DATASET_ID / "samples.jsonl"
    index = [json.loads(line) for line in index_path.read_text().splitlines() if line.strip()]
    by_date = {r["date"]: r for r in index}
    if len(by_date) != len(index):
        raise VerifyError("duplicate dates in index")
    stats = json.loads((a.data_root / "filtered" / rept.DATASET_ID / "ingest_stats.json").read_text())
    skipped = {s["date"] for s in stats["skipped_days"]}
    hashes = set()
    years = set()
    total_bytes = 0
    for row in rows:
        src = SparseSource(rept.day_dir(a.downloads, row), row["size"], rept.BLOCK)
        raw = independent_fedu(src)
        kept, dropped, fill = filter_records(raw)
        label = row["date"]
        if len(kept) // 8 < rept.MIN_SAMPLE_VALUES:
            if label not in skipped or label in by_date:
                raise VerifyError(f"{label}: below-floor day not recorded as skipped")
            continue
        if label in skipped or label not in by_date:
            raise VerifyError(f"{label}: sample missing from index")
        ir = by_date[label]
        path = a.data_root / ir["sample_path"]
        data = path.read_bytes()
        if data != kept:
            raise VerifyError(f"{label}: sample bytes differ from independent re-derivation")
        st = check_values(data, label)
        expect = {
            "dataset_id": rept.DATASET_ID, "series_id": rept.SERIES_ID, "numeric_kind": "float",
            "bit_width": 64, "float_format": "ieee754", "endianness": "little",
            "element_size_bytes": 8, "sample_size_bytes": len(data), "value_count": len(data) // 8,
            "sample_shape": [len(data) // REC_BYTES, 17, 12], "source_key": row["key"],
            "source_version": row["version"], "source_variable": "FEDU",
            "source_records": len(raw) // REC_BYTES, "kept_records": len(data) // REC_BYTES,
            "dropped_fill_records": dropped, "fill_values_dropped": fill,
            "real_values_in_dropped_records": dropped * REC - fill,
            "sha256": hashlib.sha256(data).hexdigest(), **st,
            "sample_path": f"samples/{rept.DATASET_ID}/{rept.SERIES_ID}/{label[:4]}/"
                           f"rbspa_rept_l3_fedu_{label}_{row['version']}.bin",
        }
        for k, v in expect.items():
            if ir.get(k) != v:
                raise VerifyError(f"{label}: index field {k} = {ir.get(k)!r}, expected {v!r}")
        if ir["sha256"] in hashes:
            raise VerifyError(f"{label}: duplicate sample")
        hashes.add(ir["sha256"])
        years.add(label[:4])
        total_bytes += len(data)
        print(f"ok {label} records={expect['kept_records']}/{expect['source_records']} "
              f"zero_fraction={st['zero_fraction']} max={st['max']:.6g}")
    if set(by_date) - {r["date"] for r in rows}:
        raise VerifyError("index lists days outside sources.tsv")
    if years != YEARS:
        raise VerifyError(f"years covered {sorted(years)} != 2013..2019")
    manifest = tomllib.loads((a.recipe_dir / "manifest.toml").read_text())
    series = [s for s in manifest["series"] if s["id"] == rept.SERIES_ID][0]
    if series["sample_count"] != len(index) or series["total_size_bytes"] != total_bytes:
        raise VerifyError(f"manifest totals {series['sample_count']}/{series['total_size_bytes']} "
                          f"!= realized {len(index)}/{total_bytes}")
    # Control: whole file decoded independently must match the range decode.
    ctrl = next(r for r in rows if r["date"] == rept.CONTROL_DATE)
    whole = rept.control_path(a.downloads, ctrl).read_bytes()
    if hashlib.md5(whole).hexdigest() != ctrl["etag"]:
        raise VerifyError("control file MD5 != pinned ETag")

    class Whole:
        def read(self, off, n):
            if off < 0 or off + n > len(whole):
                raise VerifyError("control read outside file")
            return whole[off:off + n]

    src = SparseSource(rept.day_dir(a.downloads, ctrl), ctrl["size"], rept.BLOCK)
    if independent_fedu(Whole()) != independent_fedu(src):
        raise VerifyError("control day: whole-file decode != range decode")
    print(f"verify: {len(index)} samples, {total_bytes} bytes, years {sorted(years)}, "
          f"skipped {sorted(skipped)}; control OK")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except VerifyError as exc:
        raise SystemExit(f"VERIFY FAILED: {exc}")
