#!/usr/bin/env python3
"""Independent verification of the TWINS-2 L1 twins_image samples.

Re-derives every sample from the cached block runs with code separate from the
build path: it locates twins_image by its own zVDR chain walk, walks the VXR
tree recursively, inflates each CVVR with gzip.decompress (plain VVRs are
copied), unpacks big-endian doubles with struct and repacks little-endian,
reads twins_image's VALIDMAX from its own ADR/AzEDR walk (must be 1e4) and
sw_version (one of Version 3.6 / 3.7), and applies the record policy over
struct-unpacked values (records holding FILLVAL -1e31 or pad -1e30, or any
value above VALIDMAX, are dropped; NaN/inf/other negatives are fatal; days
with no kept record or with only zeros are skipped). It then
byte-compares each sample and recomputes every index field. It also rejects
constant, short, low-diversity (< 25% distinct non-zero values) and duplicate
samples, and checks year coverage, the skip list and the manifest totals.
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

import twins  # noqa: E402  (constants and the pinned source list only)
from cdfrange import SparseSource  # noqa: E402  (byte access to cached runs only)

REC = 9 * 90 * 22
REC_BYTES = REC * 8
YEARS = {str(y) for y in range(2008, 2017)}
VALIDMAX = 1e4  # twins_image VALIDMAX; also read from each file's own attribute entry


class VerifyError(Exception):
    pass


def be(fmt: str, b: bytes, off: int = 0):
    return struct.unpack_from(">" + fmt, b, off)


class IndependentCDF:
    """Minimal CDF v3 walker written separately from cdfrange.CDF."""

    def __init__(self, src):
        self.src = src
        if src.read(0, 8) != bytes.fromhex("cdf300010000ffff"):
            raise VerifyError("not an uncompressed CDF v3 file")
        cdr = self.record(8, 1, 36)
        gdr_off, _ver, _rel, enc, flags = be("qiiii", cdr, 12)
        if enc != 1 or not flags & 1:
            raise VerifyError(f"encoding {enc} flags {flags} (want NETWORK=1, row-major)")
        gdr = self.record(gdr_off, 2, 36)
        self.z_head, self.adr_head = be("qq", gdr, 20)

    def record(self, off: int, rtype: int, limit: int | None = None) -> bytes:
        size, typ = be("qi", self.src.read(off, 12))
        if typ != rtype:
            raise VerifyError(f"record at {off} type {typ} != {rtype}")
        return self.src.read(off, size if limit is None else min(size, limit))

    def zvdr(self, want: str) -> bytes:
        z_off, seen = self.z_head, set()
        while z_off:
            if z_off in seen:
                raise VerifyError("zVDR loop")
            seen.add(z_off)
            vdr = self.record(z_off, 8)
            if vdr[84:84 + 256].split(b"\0", 1)[0] == want.encode():
                return vdr
            z_off = be("q", vdr, 12)[0]
        raise VerifyError(f"{want} not found")

    def zattr(self, attr: str, var_num: int):
        """Value(s) of the zEntry of variable var_num in attribute attr."""
        a_off, seen = self.adr_head, set()
        while a_off:
            if a_off in seen:
                raise VerifyError("ADR loop")
            seen.add(a_off)
            adr = self.record(a_off, 4)
            if adr[68:68 + 256].split(b"\0", 1)[0] == attr.encode():
                e_off = be("q", adr, 48)[0]
                while e_off:
                    e = self.record(e_off, 9)
                    nxt, _anum, dtype, num, nelems = be("qiiii", e, 12)
                    if num == var_num:
                        if dtype in (45, 22):
                            return list(be(f"{nelems}d", e, 56))
                        if dtype in (44, 21):
                            return list(be(f"{nelems}f", e, 56))
                        if dtype in (51, 52):
                            return e[56:56 + nelems].decode("ascii")
                        raise VerifyError(f"{attr}: unsupported attribute type {dtype}")
                    e_off = nxt
                raise VerifyError(f"{attr}: no zEntry for variable {var_num}")
            a_off = be("q", adr, 12)[0]
        raise VerifyError(f"attribute {attr} not found")

    def var_records(self, vdr: bytes, rec_bytes: int) -> bytes:
        max_rec, vxr = be("iq", vdr, 24)
        pieces: list[tuple[int, int, int]] = []

        def walk(off: int, depth: int) -> None:
            while off:
                if depth > 16:
                    raise VerifyError("VXR depth")
                x = self.record(off, 6)
                nxt, n, used = be("qii", x, 12)
                firsts = be(f"{n}i", x, 28)
                lasts = be(f"{n}i", x, 28 + 4 * n)
                offs = be(f"{n}q", x, 28 + 8 * n)
                for k in range(used):
                    typ = be("qi", self.src.read(offs[k], 12))[1]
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
            typ = be("qi", self.src.read(off, 12))[1]
            if typ == 13:
                r = self.record(off, 13)
                csize = be("q", r, 16)[0]
                data = gzip.decompress(r[24:24 + csize])
            elif typ == 7:
                data = self.record(off, 7)[12:12 + (last - first + 1) * rec_bytes]
            else:
                raise VerifyError(f"leaf at {off} has type {typ}")
            if len(data) != (last - first + 1) * rec_bytes:
                raise VerifyError(f"leaf at {off}: {len(data)} bytes for records {first}..{last}")
            n_keep = min(last, max_rec) - first + 1
            out += data[:n_keep * rec_bytes]
            expect = last + 1
        if len(out) != (max_rec + 1) * rec_bytes:
            raise VerifyError(f"decoded {len(out)} bytes, expected {(max_rec + 1) * rec_bytes}")
        return bytes(out)


def independent_image(src) -> bytes:
    """Decode twins_image without cdfrange.CDF; return little-endian float64 bytes."""
    return independent_day(src)[0]


def independent_day(src) -> tuple[bytes, float, str]:
    """Return (twins_image as little-endian float64 bytes, its VALIDMAX, sw_version)."""
    f = IndependentCDF(src)
    vdr = f.zvdr("twins_image")
    dtype = be("i", vdr, 20)[0]
    var_num = be("i", vdr, 68)[0]
    ndims = be("i", vdr, 84 + 256)[0]
    dims = list(be(f"{ndims}i", vdr, 84 + 256 + 4))
    if dtype != 45 or dims != [9, 90, 22]:
        raise VerifyError(f"twins_image dtype {dtype} dims {dims}")
    vmax = f.zattr("VALIDMAX", var_num)
    if vmax != [VALIDMAX]:
        raise VerifyError(f"twins_image VALIDMAX {vmax!r} != [{VALIDMAX}]")
    out = f.var_records(vdr, REC_BYTES)
    n = len(out) // 8
    le = struct.pack(f"<{n}d", *struct.unpack(f">{n}d", out))
    svdr = f.zvdr("sw_version")
    nelems = be("i", svdr, 64)[0]
    sraw = f.var_records(svdr, nelems)
    sws = {sraw[i:i + nelems].rstrip(b"\0 ").decode("ascii") for i in range(0, len(sraw), nelems)}
    if len(sws) != 1 or not sws <= {"Version 3.6", "Version 3.7"}:
        raise VerifyError(f"sw_version values {sorted(sws)}")
    return le, vmax[0], sws.pop()


def filter_records(le: bytes, vmax: float = VALIDMAX) -> tuple[bytes, int, int, int, int, int]:
    kept = bytearray()
    nkept = dropped = fill = vdropped = vvals = 0
    for r in range(len(le) // REC_BYTES):
        rec = le[r * REC_BYTES:(r + 1) * REC_BYTES]
        vals = struct.unpack(f"<{REC}d", rec)
        nfill = nover = 0
        for x in vals:
            if x == -1e31 or x == -1e30:
                nfill += 1
            elif x != x or math.isinf(x) or x < 0.0:
                raise VerifyError(f"record {r}: invalid value {x!r}")
            elif x > vmax:
                nover += 1
        if nfill:
            dropped += 1
            fill += nfill
        elif nover:
            vdropped += 1
            vvals += nover
        else:
            nkept += 1
            kept += rec
    return bytes(kept), nkept, dropped, fill, vdropped, vvals


def check_values(data: bytes, label: str) -> dict:
    n = len(data) // 8
    vals = struct.unpack(f"<{n}d", data)
    zeros = 0
    for x in vals:
        if x != x or math.isinf(x):
            raise VerifyError(f"{label}: NaN/inf present")
        if x < 0.0:
            raise VerifyError(f"{label}: negative or fill value {x!r} present")
        if x > VALIDMAX:
            raise VerifyError(f"{label}: value {x!r} above VALIDMAX present")
        if x == 0.0:
            zeros += 1
    distinct = len(set(vals))
    nonzero = n - zeros
    if n < REC or n % REC:
        raise VerifyError(f"{label}: {n} values (short or not whole 9x90x22 records)")
    if distinct < 2 or nonzero == 0:
        raise VerifyError(f"{label}: constant or all-zero sample")
    if len(set(v for v in vals if v)) < 0.25 * nonzero:
        raise VerifyError(f"{label}: non-zero values are low-diversity")
    nrec = n // REC
    always_zero = 0
    for p in range(REC):
        if not any(vals[p::REC]):
            always_zero += 1
    return {"min": min(vals), "max": max(vals), "zero_fraction": round(zeros / n, 6),
            "distinct_values": distinct, "nonzero_values": nonzero,
            "always_zero_pixels": always_zero, "_records": nrec}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--downloads", type=Path, required=True)
    ap.add_argument("--recipe-dir", type=Path, required=True)
    ap.add_argument("--data-root", type=Path, required=True)
    a = ap.parse_args()
    rows = twins.load_sources(a.recipe_dir)
    index_path = a.data_root / "index" / twins.DATASET_ID / "samples.jsonl"
    index = [json.loads(line) for line in index_path.read_text().splitlines() if line.strip()]
    by_date = {r["date"]: r for r in index}
    if len(by_date) != len(index):
        raise VerifyError("duplicate dates in index")
    stats = json.loads((a.data_root / "filtered" / twins.DATASET_ID / "ingest_stats.json").read_text())
    skipped = {s["date"] for s in stats["skipped_days"]}
    hashes = set()
    years = set()
    total_bytes = 0
    total_vdropped = 0
    for row in rows:
        src = SparseSource(twins.day_dir(a.downloads, row), row["size"], twins.BLOCK)
        le, vmax, swv = independent_day(src)
        kept, nkept, dropped, fill, vdropped, vvals = filter_records(le, vmax)
        label = row["date"]
        empty = not kept or all(x == 0.0 for x in struct.unpack(f"<{len(kept) // 8}d", kept))
        if empty:
            if label not in skipped or label in by_date:
                raise VerifyError(f"{label}: empty day not recorded as skipped")
            print(f"skip {label} (no kept record or all zero)")
            continue
        if label in skipped or label not in by_date:
            raise VerifyError(f"{label}: sample missing from index")
        ir = by_date[label]
        path = a.data_root / ir["sample_path"]
        data = path.read_bytes()
        if data != kept:
            raise VerifyError(f"{label}: sample bytes differ from independent re-derivation")
        st = check_values(data, label)
        if st.pop("_records") != nkept:
            raise VerifyError(f"{label}: record count mismatch")
        expect = {
            "dataset_id": twins.DATASET_ID, "series_id": twins.SERIES_ID, "numeric_kind": "float",
            "bit_width": 64, "float_format": "ieee754", "endianness": "little",
            "element_size_bytes": 8, "sample_size_bytes": len(data), "value_count": len(data) // 8,
            "sample_shape": [nkept, 9, 90, 22], "source_key": row["key"],
            "source_version": row["version"], "source_variable": "twins_image",
            "source_records": len(le) // REC_BYTES, "kept_records": nkept,
            "dropped_fill_records": dropped, "fill_values_dropped": fill,
            "dropped_validmax_records": vdropped, "validmax_values_dropped": vvals,
            "sw_version": swv,
            "sha256": hashlib.sha256(data).hexdigest(), **st,
            "sample_path": f"samples/{twins.DATASET_ID}/{twins.SERIES_ID}/{label[:4]}/"
                           f"{row['stem']}_twins_image.bin",
        }
        for k, v in expect.items():
            if ir.get(k) != v:
                raise VerifyError(f"{label}: index field {k} = {ir.get(k)!r}, expected {v!r}")
        if ir["sha256"] in hashes:
            raise VerifyError(f"{label}: duplicate sample")
        hashes.add(ir["sha256"])
        years.add(label[:4])
        total_bytes += len(data)
        total_vdropped += vdropped
        print(f"ok {label} records={nkept}/{expect['source_records']} validmax_dropped={vdropped} "
              f"zero_fraction={st['zero_fraction']} max={st['max']:.6g}")
    if set(by_date) - {r["date"] for r in rows}:
        raise VerifyError("index lists days outside sources.tsv")
    if skipped - {r["date"] for r in rows}:
        raise VerifyError("skip list names days outside sources.tsv")
    if years != YEARS:
        raise VerifyError(f"years covered {sorted(years)} != 2008..2016")
    manifest = tomllib.loads((a.recipe_dir / "manifest.toml").read_text())
    series = [s for s in manifest["series"] if s["id"] == twins.SERIES_ID][0]
    if series["sample_count"] != len(index) or series["total_size_bytes"] != total_bytes:
        raise VerifyError(f"manifest totals {series['sample_count']}/{series['total_size_bytes']} "
                          f"!= realized {len(index)}/{total_bytes}")
    # Control: whole file decoded independently must match the range decode.
    ctrl = next(r for r in rows if r["date"] == twins.CONTROL_DATE)
    whole = twins.control_path(a.downloads, ctrl).read_bytes()
    if hashlib.md5(whole).hexdigest() != ctrl["etag"]:
        raise VerifyError("control file MD5 != pinned ETag")

    class Whole:
        def read(self, off, n):
            if off < 0 or off + n > len(whole):
                raise VerifyError("control read outside file")
            return whole[off:off + n]

    src = SparseSource(twins.day_dir(a.downloads, ctrl), ctrl["size"], twins.BLOCK)
    if independent_image(Whole()) != independent_image(src):
        raise VerifyError("control day: whole-file decode != range decode")
    print(f"verify: {len(index)} samples, {total_bytes} bytes, "
          f"{total_vdropped} records dropped above VALIDMAX, years {sorted(years)}, "
          f"skipped {sorted(skipped)}; control OK")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except VerifyError as exc:
        raise SystemExit(f"VERIFY FAILED: {exc}")
