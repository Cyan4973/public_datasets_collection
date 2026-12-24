#!/usr/bin/env python3
"""Strict pure-stdlib OpenType GPOS PairPos (lookup type 2) XAdvance extractor.

Used by build.sh (subcommand `build`) and for the synthetic parser self-test
(subcommand `selftest`). verify.sh uses an independent second decoder
(scripts/verify_kern.py) and does not import this module.

Per font (one static CFF .otf):
  * sfnt version must be 'OTTO' (CFF outlines); head.unitsPerEm must be 1000.
  * Walk GPOS LookupList in stored order. For every lookup of type 2, or type 9
    (Extension) whose every subtable has extensionLookupType 2, walk the
    subtables in stored order (resolving Extension wrappers).
  * Every PairPos subtable must have valueFormat1 == 0x0004 (XAdvance only) and
    valueFormat2 == 0. Anything else is fatal (never silently skipped).
  * Format 1: for each PairSet (coverage order) every PairValueRecord in stored
    order -> its valueRecord1.XAdvance.
  * Format 2: the full class1Count x class2Count Class2Record matrix, row-major,
    zeros included -> valueRecord1.XAdvance.
  * Values are big-endian int16 (FWORD) in the font, written little-endian.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import struct
import sys
import zipfile
from array import array
from pathlib import Path

VALUE_FIELDS = ("XPlacement", "YPlacement", "XAdvance", "YAdvance",
                "XPlaDevice", "YPlaDevice", "XAdvDevice", "YAdvDevice")


class GposError(Exception):
    pass


def u16(b: bytes, o: int) -> int:
    if o < 0 or o + 2 > len(b):
        raise GposError(f"u16 read out of range at {o} (len {len(b)})")
    return struct.unpack_from(">H", b, o)[0]


def i16(b: bytes, o: int) -> int:
    if o < 0 or o + 2 > len(b):
        raise GposError(f"i16 read out of range at {o} (len {len(b)})")
    return struct.unpack_from(">h", b, o)[0]


def u32(b: bytes, o: int) -> int:
    if o < 0 or o + 4 > len(b):
        raise GposError(f"u32 read out of range at {o} (len {len(b)})")
    return struct.unpack_from(">I", b, o)[0]


def value_record_size(fmt: int) -> int:
    if fmt & ~0xFF:
        raise GposError(f"reserved ValueFormat bits set: 0x{fmt:04x}")
    return 2 * bin(fmt).count("1")


def xadvance_offset(fmt: int) -> int:
    """Byte offset of XAdvance inside a ValueRecord with format fmt."""
    if not fmt & 0x0004:
        raise GposError("ValueFormat lacks XAdvance")
    return 2 * bin(fmt & 0x0003).count("1")


def table_directory(data: bytes) -> dict[str, tuple[int, int]]:
    if len(data) < 12:
        raise GposError("file too short for sfnt header")
    tag = data[:4]
    if tag != b"OTTO":
        raise GposError(f"not a CFF OpenType font (sfntVersion={tag!r})")
    num = u16(data, 4)
    tables = {}
    for i in range(num):
        rec = 12 + 16 * i
        t = data[rec:rec + 4].decode("latin-1")
        off = u32(data, rec + 8)
        ln = u32(data, rec + 12)
        if off + ln > len(data):
            raise GposError(f"table {t} extends past end of file")
        tables[t] = (off, ln)
    return tables


def coverage_count(t: bytes, off: int) -> int:
    fmt = u16(t, off)
    if fmt == 1:
        return u16(t, off + 2)
    if fmt == 2:
        n = u16(t, off + 2)
        total = 0
        prev_end = -1
        for r in range(n):
            s = u16(t, off + 4 + 6 * r)
            e = u16(t, off + 6 + 6 * r)
            idx = u16(t, off + 8 + 6 * r)
            if e < s or s <= prev_end or idx != total:
                raise GposError("malformed coverage range record")
            total += e - s + 1
            prev_end = e
        return total
    raise GposError(f"unknown coverage format {fmt}")


def classdef_max(t: bytes, off: int) -> int:
    fmt = u16(t, off)
    mx = 0
    if fmt == 1:
        n = u16(t, off + 4)
        for k in range(n):
            mx = max(mx, u16(t, off + 6 + 2 * k))
        return mx
    if fmt == 2:
        n = u16(t, off + 2)
        for r in range(n):
            mx = max(mx, u16(t, off + 8 + 6 * r))
        return mx
    raise GposError(f"unknown ClassDef format {fmt}")


def pairpos_values(t: bytes, st: int, out: array) -> tuple[int, int]:
    """Append XAdvance values of the PairPos subtable at absolute offset st.

    Returns (format, value_count)."""
    fmt = u16(t, st)
    vf1 = u16(t, st + 4)
    vf2 = u16(t, st + 6)
    if vf1 != 0x0004 or vf2 != 0:
        raise GposError(
            f"PairPos valueFormat1=0x{vf1:04x} valueFormat2=0x{vf2:04x}; "
            "only valueFormat1=0x0004 (XAdvance), valueFormat2=0 is accepted")
    s1 = value_record_size(vf1)
    s2 = value_record_size(vf2)
    xo = xadvance_offset(vf1)
    n0 = len(out)
    if fmt == 1:
        cov = st + u16(t, st + 2)
        count = u16(t, st + 8)
        if coverage_count(t, cov) != count:
            raise GposError("PairPos1 pairSetCount != coverage glyph count")
        rec = 2 + s1 + s2
        for k in range(count):
            ps = st + u16(t, st + 10 + 2 * k)
            n = u16(t, ps)
            prev = -1
            for j in range(n):
                r = ps + 2 + j * rec
                g2 = u16(t, r)
                if g2 <= prev:
                    raise GposError("PairSet secondGlyph not strictly ascending")
                prev = g2
                out.append(i16(t, r + 2 + xo))
    elif fmt == 2:
        cov = st + u16(t, st + 2)
        coverage_count(t, cov)
        cd1 = st + u16(t, st + 8)
        cd2 = st + u16(t, st + 10)
        c1 = u16(t, st + 12)
        c2 = u16(t, st + 14)
        if c1 == 0 or c2 == 0:
            raise GposError("PairPos2 with empty class matrix")
        if classdef_max(t, cd1) >= c1 or classdef_max(t, cd2) >= c2:
            raise GposError("PairPos2 ClassDef value >= class count")
        rec = s1 + s2
        base = st + 16
        end = base + c1 * c2 * rec
        if end > len(t):
            raise GposError("PairPos2 matrix extends past GPOS table")
        for k in range(c1 * c2):
            out.append(i16(t, base + k * rec + xo))
    else:
        raise GposError(f"unknown PairPos format {fmt}")
    return fmt, len(out) - n0


def extract_font(data: bytes) -> dict:
    tables = table_directory(data)
    if "head" not in tables or "GPOS" not in tables or "CFF " not in tables:
        raise GposError("missing head, CFF or GPOS table")
    ho, _ = tables["head"]
    if u32(data, ho + 12) != 0x5F0F3CF5:
        raise GposError("bad head magic")
    upem = u16(data, ho + 18)
    if upem != 1000:
        raise GposError(f"unitsPerEm={upem}, expected 1000")
    go, gl = tables["GPOS"]
    t = data[go:go + gl]
    major, minor = u16(t, 0), u16(t, 2)
    if major != 1 or minor not in (0, 1):
        raise GposError(f"unsupported GPOS version {major}.{minor}")
    ll = u16(t, 8)
    nlook = u16(t, ll)
    out = array("h")
    subtables = []
    seen = set()
    lookup_types = {}
    for li in range(nlook):
        lk = ll + u16(t, ll + 2 + 2 * li)
        ltype = u16(t, lk)
        nsub = u16(t, lk + 4)
        lookup_types[ltype] = lookup_types.get(ltype, 0) + 1
        resolved = []
        for si in range(nsub):
            st = lk + u16(t, lk + 6 + 2 * si)
            eff = ltype
            if ltype == 9:
                if u16(t, st) != 1:
                    raise GposError("unknown Extension format")
                eff = u16(t, st + 2)
                st = st + u32(t, st + 4)
                if eff == 9:
                    raise GposError("nested Extension subtable")
            resolved.append((eff, st))
        effs = {e for e, _ in resolved}
        if 2 not in effs:
            continue
        if effs != {2}:
            raise GposError(f"lookup {li} mixes PairPos with types {sorted(effs)}")
        for si, (_, st) in enumerate(resolved):
            if st in seen:
                raise GposError(f"PairPos subtable at {st} referenced twice")
            seen.add(st)
            fmt, n = pairpos_values(t, st, out)
            subtables.append({"lookup": li, "subtable": si, "lookup_type": ltype,
                              "format": fmt, "values": n})
    if not subtables:
        raise GposError("no PairPos lookups")
    return {"upem": upem, "values": out, "subtables": subtables,
            "lookup_types": lookup_types}


# --------------------------------------------------------------------------
# Synthetic self-test
# --------------------------------------------------------------------------

def _p16(*v: int) -> bytes:
    return struct.pack(">" + "H" * len(v), *v)


def _s16(*v: int) -> bytes:
    return struct.pack(">" + "h" * len(v), *v)


def _build_synthetic_font(gpos: bytes, upem: int = 1000, flavor: bytes = b"OTTO") -> bytes:
    head = bytearray(54)
    struct.pack_into(">I", head, 12, 0x5F0F3CF5)
    struct.pack_into(">H", head, 18, upem)
    cff = b"\x01\x00\x04\x02"
    tables = sorted([(b"CFF ", cff), (b"GPOS", gpos), (b"head", bytes(head))])
    n = len(tables)
    hdr = flavor + _p16(n, 0, 0, 0)
    off = 12 + 16 * n
    dirs = b""
    body = b""
    for tag, d in tables:
        dirs += tag + struct.pack(">III", 0, off + len(body), len(d))
        body += d + b"\0" * ((-len(d)) % 4)
    return hdr + dirs + body


def _synthetic_gpos(vf1: int = 4, vf2: int = 0) -> tuple[bytes, list[int]]:
    """GPOS with: lookup0 = SinglePos(type1, ignored); lookup1 = PairPos fmt1
    (direct); lookup2 = Extension(9) wrapping PairPos fmt2; lookup3 = PairPos
    fmt2 direct with a coverage format 2."""
    rs = value_record_size(vf1) + value_record_size(vf2)
    def vr(x: int) -> bytes:
        # build a ValueRecord with XAdvance = x and other fields = 7
        v1 = b""
        for bit in range(8):
            if vf1 & (1 << bit):
                v1 += _s16(x if bit == 2 else 7)
        v2 = b"".join(_s16(9) for bit in range(8) if vf2 & (1 << bit))
        return v1 + v2
    expected = []
    # PairPos format 1: coverage fmt1 glyphs [3, 5]; pairsets [(4,-30),(9,15)], [(1,0),(2,-5),(6,120)]
    sets = [[(4, -30), (9, 15)], [(1, 0), (2, -5), (6, 120)]]
    cov1 = _p16(1, 2, 3, 5)
    hdr_len = 10 + 2 * len(sets)
    ps_blobs = []
    for s in sets:
        ps_blobs.append(_p16(len(s)) + b"".join(_p16(g) + vr(x) for g, x in s))
        expected.extend(x for _, x in s)
    offs = []
    o = hdr_len
    for b in ps_blobs:
        offs.append(o)
        o += len(b)
    cov_off = o
    pp1 = _p16(1, cov_off, vf1, vf2, len(sets), *offs) + b"".join(ps_blobs) + cov1
    # PairPos format 2 (wrapped in Extension): 2 x 3 matrix
    mat = [[0, -40, 10], [-25, 0, 0]]
    c1, c2 = 2, 3
    body = b"".join(vr(x) for row in mat for x in row)
    cov = _p16(1, 2, 3, 8)
    cd1 = _p16(2, 1, 8, 8, 1)          # fmt2: glyph 8 -> class 1
    cd2 = _p16(1, 10, 3, 1, 2, 0)      # fmt1: start 10, glyphs 10..12 -> 1,2,0
    base = 16 + len(body)
    pp2 = _p16(2, base, vf1, vf2, base + len(cov), base + len(cov) + len(cd1), c1, c2) + body + cov + cd1 + cd2
    exp_mid = [x for row in mat for x in row]
    # PairPos format 2 direct with coverage fmt2: 1 x 2 matrix
    mat3 = [[-5, 35]]
    body3 = b"".join(vr(x) for row in mat3 for x in row)
    cov3 = _p16(2, 1, 20, 22, 0)
    cd1_3 = _p16(1, 20, 1, 0)
    cd2_3 = _p16(2, 1, 30, 31, 1)
    b3 = 16 + len(body3)
    pp3 = _p16(2, b3, vf1, vf2, b3 + len(cov3), b3 + len(cov3) + len(cd1_3), 1, 2) + body3 + cov3 + cd1_3 + cd2_3
    exp3 = [x for row in mat3 for x in row]
    # SinglePos format 1 (ignored)
    sp = _p16(1, 6, 4) + _p16(1, 1, 3)
    ext = _p16(1, 2) + struct.pack(">I", 8) + pp2

    def lookup(ltype: int, subs: list[bytes]) -> bytes:
        h = 6 + 2 * len(subs)
        offs = []
        o = h
        for s in subs:
            offs.append(o)
            o += len(s)
        return _p16(ltype, 0, len(subs), *offs) + b"".join(subs)
    lks = [lookup(1, [sp]), lookup(2, [pp1]), lookup(9, [ext]), lookup(2, [pp3])]
    ll_hdr = 2 + 2 * len(lks)
    offs = []
    o = ll_hdr
    for l in lks:
        offs.append(o)
        o += len(l)
    lookup_list = _p16(len(lks), *offs) + b"".join(lks)
    script_list = _p16(0)
    feature_list = _p16(0)
    hdr = 10
    gpos = _p16(1, 0, hdr, hdr + 2, hdr + 4) + script_list + feature_list + lookup_list
    return gpos, expected + exp_mid + exp3


def selftest() -> None:
    gpos, expected = _synthetic_gpos()
    font = _build_synthetic_font(gpos)
    r = extract_font(font)
    got = list(r["values"])
    assert got == expected, (got, expected)
    fm = [(s["lookup"], s["lookup_type"], s["format"], s["values"]) for s in r["subtables"]]
    assert fm == [(1, 2, 1, 5), (2, 9, 2, 6), (3, 2, 2, 2)], fm
    # value-record size from popcount: generic helper checks
    assert value_record_size(0x0004) == 2 and value_record_size(0x0005) == 4
    assert value_record_size(0x00FF) == 16 and xadvance_offset(0x0007) == 4
    # rejected configurations must fail loudly
    for kwargs, label in (({"vf1": 0x0005}, "XPlacement"), ({"vf1": 0x000C}, "YAdvance"),
                          ({"vf1": 0x0004, "vf2": 0x0004}, "valueFormat2")):
        g, _ = _synthetic_gpos(**kwargs)
        try:
            extract_font(_build_synthetic_font(g))
        except GposError:
            pass
        else:
            raise AssertionError(f"{label} configuration was not rejected")
    for bad, label in ((_build_synthetic_font(gpos, upem=2048), "upem"),
                       (_build_synthetic_font(gpos, flavor=b"\0\1\0\0"), "TrueType flavor")):
        try:
            extract_font(bad)
        except GposError:
            pass
        else:
            raise AssertionError(f"{label} was not rejected")
    print(f"selftest ok: {len(expected)} synthetic values over PairPos1, Extension->PairPos2, PairPos2; "
          "rejections ok (XPlacement, YAdvance, valueFormat2, upem, TrueType)")


# --------------------------------------------------------------------------
# Build
# --------------------------------------------------------------------------

def otf_members(zip_path: Path, prefix: str) -> list[tuple[str, bytes]]:
    zf = zipfile.ZipFile(zip_path)
    names = sorted(n for n in zf.namelist()
                   if n.startswith(prefix) and n.lower().endswith(".otf") and "/" not in n[len(prefix):])
    return [(n, zf.read(n)) for n in names]


def load_resources(recipe_dir: Path) -> list[dict]:
    rows = []
    for line in (recipe_dir / "scripts" / "resources.tsv").read_text().splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        rid, fname, size, sha, prefix, expected_otfs = line.split("\t")[:6]
        rows.append({"id": rid, "file": fname, "size": int(size), "sha256": sha,
                     "prefix": prefix, "expected_otfs": int(expected_otfs)})
    return rows


def build(args: argparse.Namespace) -> None:
    recipe = Path(args.recipe_dir)
    data_root = Path(args.data_root)
    dl = Path(args.downloads)
    series = args.series_id
    sample_dir = Path(args.samples_dir) / series
    index_path = Path(args.index)
    stats_path = Path(args.stats)
    if sample_dir.exists():
        for p in sample_dir.glob("*.bin"):
            p.unlink()
    sample_dir.mkdir(parents=True, exist_ok=True)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    seen_hash: dict[str, str] = {}
    rows = []
    stats = {"fonts": [], "duplicates_skipped": []}
    for res in load_resources(recipe):
        zp = dl / res["file"]
        h = hashlib.sha256(zp.read_bytes()).hexdigest()
        if zp.stat().st_size != res["size"] or h != res["sha256"]:
            raise SystemExit(f"FATAL: {zp} size/sha256 mismatch")
        members = otf_members(zp, res["prefix"])
        if len(members) != res["expected_otfs"]:
            raise SystemExit(f"FATAL: {zp}: {len(members)} OTF members, expected {res['expected_otfs']}")
        for name, data in members:
            fh = hashlib.sha256(data).hexdigest()
            if fh in seen_hash:
                stats["duplicates_skipped"].append({"member": f"{res['file']}:{name}", "same_as": seen_hash[fh]})
                continue
            seen_hash[fh] = f"{res['file']}:{name}"
            try:
                r = extract_font(data)
            except GposError as e:
                raise SystemExit(f"FATAL: {res['file']}:{name}: {e}")
            vals = r["values"]
            n = len(vals)
            if n < 1000:
                raise SystemExit(f"FATAL: {name}: only {n} values")
            stem = Path(name).stem
            out = sample_dir / f"{stem}.i16le.bin"
            le = array("h", vals)
            if sys.byteorder != "little":
                le.byteswap()
            raw = le.tobytes()
            out.write_bytes(raw)
            zeros = sum(1 for v in vals if v == 0)
            counts: dict[int, int] = {}
            for v in vals:
                counts[v] = counts.get(v, 0) + 1
            top_v, top_c = max(counts.items(), key=lambda kv: (kv[1], -kv[0]))
            f1 = sum(s["values"] for s in r["subtables"] if s["format"] == 1)
            f2 = sum(s["values"] for s in r["subtables"] if s["format"] == 2)
            row = {
                "dataset_id": args.dataset_id,
                "series_id": series,
                "sample_path": os.path.relpath(out, data_root),
                "numeric_kind": "int",
                "bit_width": 16,
                "endianness": "little",
                "element_size_bytes": 2,
                "sample_size_bytes": len(raw),
                "value_count": n,
                "sample_sha256": hashlib.sha256(raw).hexdigest(),
                "source_resource": res["id"],
                "source_member": name,
                "source_member_sha256": fh,
                "format1_values": f1,
                "format2_values": f2,
                "pairpos_subtables": len(r["subtables"]),
                "min": min(vals),
                "max": max(vals),
                "distinct_values": len(counts),
                "zero_fraction": round(zeros / n, 6),
                "top_value": top_v,
                "top_value_fraction": round(top_c / n, 6),
                "multiple_of_5_fraction": round(sum(1 for v in vals if v % 5 == 0) / n, 6),
            }
            rows.append(row)
            stats["fonts"].append({"member": f"{res['file']}:{name}", "values": n,
                                   "subtables": r["subtables"],
                                   "lookup_types": r["lookup_types"]})
            print(f"font {stem}: values={n} f1={f1} f2={f2} subtables={len(r['subtables'])} "
                  f"range={row['min']}..{row['max']} zero={row['zero_fraction']:.3f} "
                  f"top={top_v}@{row['top_value_fraction']:.3f} mult5={row['multiple_of_5_fraction']:.3f}")
    rows.sort(key=lambda r: r["sample_path"])
    with index_path.open("w") as f:
        for r in rows:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    tot_v = sum(r["value_count"] for r in rows)
    tot_b = sum(r["sample_size_bytes"] for r in rows)
    vc = sorted(r["value_count"] for r in rows)
    stats.update({"sample_count": len(rows), "total_values": tot_v, "total_size_bytes": tot_b,
                  "median_values": vc[len(vc) // 2] if len(vc) % 2 else (vc[len(vc) // 2 - 1] + vc[len(vc) // 2]) / 2})
    stats_path.write_text(json.dumps(stats, indent=1, sort_keys=True) + "\n")
    print(f"build summary: samples={len(rows)} values={tot_v} bytes={tot_b} median_values={stats['median_values']} "
          f"duplicates_skipped={len(stats['duplicates_skipped'])}")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    b = sub.add_parser("build")
    for k in ("recipe-dir", "data-root", "downloads", "samples-dir", "index", "stats", "dataset-id", "series-id"):
        b.add_argument("--" + k, required=True)
    a = ap.parse_args()
    if a.cmd == "selftest":
        selftest()
    else:
        selftest()
        build(a)


if __name__ == "__main__":
    main()
