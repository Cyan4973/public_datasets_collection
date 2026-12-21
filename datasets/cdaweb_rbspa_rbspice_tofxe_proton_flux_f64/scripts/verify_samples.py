#!/usr/bin/env python3
"""Independent verification of cdaweb_rbspa_rbspice_tofxe_proton_flux_f64.

Does not import cdfread.py or rbspice.py: it walks each pinned CDF with its own
minimal parser (CDR -> GDR -> zVDR chain -> VXR tree -> CVVR/VVR leaves,
gzip.decompress), checks the S3 ETag and the MD5 trailer, re-checks the
instrument configuration (Sector set, Duration range, FPDU_Energy hash),
re-applies the record policy with 64-bit pattern tests on the stored
big-endian doubles, byte-compares every sample, recomputes every index field
and the ingest statistics, rejects degenerate output and checks the manifest
totals.
"""

from __future__ import annotations

import argparse
import array
import gzip
import hashlib
import json
import struct
import sys
import tomllib
from pathlib import Path

DATASET_ID = "cdaweb_rbspa_rbspice_tofxe_proton_flux_f64"
SERIES_ID = "rbspice_tofxeh_fpdu_f64"
ENERGY_SHA256 = "a097daba1dd0679f1e55bd7abf258a1a5af19344d4c9ef15729a4877c6657e77"
RV = 6 * 14
REC_BYTES = RV * 8
FILL_BITS = struct.unpack(">Q", struct.pack(">d", -1e31))[0]
NEG_ZERO = 0x8000000000000000
POS_INF = 0x7FF0000000000000
SECTORS = set(range(0, 36, 3))
DUR_MIN, DUR_MAX = 0.430, 0.460
MAX_ZERO_FRACTION = 0.80
MAX_ALLZERO_RECORD_FRACTION = 0.20
MIN_DISTINCT_NONZERO = 1000
LOW29 = (1 << 29) - 1


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


def be(fmt: str, b: bytes, off: int = 0):
    return struct.unpack_from(">" + fmt, b, off)


def check_file(data: bytes) -> None:
    if data[:8] != bytes.fromhex("cdf300010000ffff"):
        fail("not an uncompressed CDF v3")
    gdr = be("q", data, 20)[0]
    enc, flags = be("ii", data, 36)
    if enc != 1 or not flags & 1 or not flags & 2 or not flags & 4:
        fail(f"encoding {enc} / flags {flags}: need NETWORK, row-major, single-file, checksum")
    if be("i", data, gdr + 8)[0] != 2:
        fail("no GDR")
    eof = be("q", data, gdr + 36)[0]
    if eof + 16 != len(data) or hashlib.md5(data[:eof]).digest() != data[eof:]:
        fail("MD5 trailer mismatch")


def decode_var(data: bytes, var: bytes, dtype_want: int, item: int, dims_want: list[int],
               need_gzip: bool = False) -> tuple[bytes, int]:
    """(stored big-endian bytes of all MaxRec+1 records, record count)."""
    rec_bytes = item
    for d in dims_want:
        rec_bytes *= d
    gdr = be("q", data, 20)[0]
    off = be("q", data, gdr + 20)[0]
    seen = set()
    while off:
        if off in seen or be("i", data, off + 8)[0] != 8:
            fail(f"bad zVDR at {off}")
        seen.add(off)
        nxt, dtype, maxrec, vxr = be("qiiq", data, off + 12)
        vflags = be("i", data, off + 12 + 32)[0]
        name = data[off + 12 + 72:off + 12 + 72 + 256].split(b"\0", 1)[0]
        if name == var:
            nd = be("i", data, off + 12 + 328)[0]
            dims = list(be(f"{nd}i", data, off + 12 + 332))
            if dtype != dtype_want or dims != dims_want or (need_gzip and not vflags & 4):
                fail(f"{var!r}: dtype {dtype} dims {dims} flags {vflags}")
            break
        off = nxt
    else:
        fail(f"variable {var!r} not found")
    nrec = maxrec + 1
    leaves = []

    def walk(o: int, depth: int) -> None:
        if depth > 16:
            fail("VXR tree too deep")
        while o:
            if be("i", data, o + 8)[0] != 6:
                fail(f"expected VXR at {o}")
            nxt2, nent, nused = be("qii", data, o + 12)
            base = o + 28
            for k in range(nused):
                f0 = be("i", data, base + 4 * k)[0]
                l0 = be("i", data, base + 4 * nent + 4 * k)[0]
                c = be("q", data, base + 8 * nent + 8 * k)[0]
                t = be("i", data, c + 8)[0]
                if t == 6:
                    walk(c, depth + 1)
                elif t in (7, 13):
                    leaves.append((f0, l0, c, t))
                else:
                    fail(f"VXR child type {t}")
            o = nxt2

    walk(vxr, 0)
    leaves.sort()
    out = bytearray()
    expect = 0
    for f0, l0, c, t in leaves:
        if f0 != expect:
            fail(f"{var!r}: leaf gap at record {expect}")
        expect = l0 + 1
        rs = be("q", data, c)[0]
        need = (l0 - f0 + 1) * rec_bytes
        if t == 7:
            payload = data[c + 12:c + 12 + need]
        else:
            csize = be("q", data, c + 16)[0]
            if 24 + csize > rs:
                fail("CVVR size inconsistent")
            payload = gzip.decompress(data[c + 24:c + 24 + csize])
        if len(payload) != need:
            fail(f"leaf at {c}: {len(payload)} bytes != {need}")
        out += payload
    if expect < nrec:
        fail(f"{var!r}: leaves do not cover all records")
    return bytes(out[:nrec * rec_bytes]), nrec


def unpack_be(raw: bytes, ch: str) -> tuple:
    n = len(raw) // struct.calcsize(ch)
    return struct.unpack(f">{n}{ch}", raw)


def decode_day(data: bytes) -> tuple[bytes, int, tuple, str]:
    """(FPDU big-endian bytes, records, quality flags, energy sha) after the
    configuration checks."""
    check_file(data)
    raw, nrec = decode_var(data, b"FPDU", 45, 8, [6, 14], need_gzip=True)
    qraw, qn = decode_var(data, b"FPDU_Quality", 2, 2, [6, 14])
    draw, dn = decode_var(data, b"Duration", 45, 8, [])
    sraw, sn = decode_var(data, b"Sector", 14, 4, [])
    if not qn == dn == sn == nrec:
        fail(f"record counts FPDU {nrec} quality {qn} duration {dn} sector {sn}")
    if set(unpack_be(sraw, "I")) != SECTORS:
        fail("Sector values are not the 12-sector set")
    dur = unpack_be(draw, "d")
    if not (min(dur) >= DUR_MIN and max(dur) <= DUR_MAX):
        fail(f"Duration {min(dur)}..{max(dur)} outside the pinned range")
    eraw, en = decode_var(data, b"FPDU_Energy", 21, 4, [6, 14])
    if en != 1:
        fail(f"FPDU_Energy has {en} records")
    return raw, nrec, unpack_be(qraw, "h"), hashlib.sha256(eraw).hexdigest()


def f32_exact(bits: int) -> bool:
    exp = (bits >> 52) & 0x7FF
    if 1023 - 126 <= exp <= 1023 + 127:
        return bits & LOW29 == 0
    x = struct.unpack(">d", struct.pack(">Q", bits))[0]
    return struct.unpack(">f", struct.pack(">f", x))[0] == x if abs(x) < 3.0e38 else False


def policy(raw_be: bytes, quality: tuple) -> tuple[bytes, dict]:
    nrec = len(raw_be) // REC_BYTES
    allbits = array.array("Q")
    allbits.frombytes(raw_be)
    if sys.byteorder == "little":
        allbits.byteswap()
    keep = array.array("Q")
    drop = {"fill": 0, "invalid": 0, "quality": 0}
    allzero = 0
    for r in range(nrec):
        bits = allbits[r * RV:(r + 1) * RV]
        if FILL_BITS in bits:
            drop["fill"] += 1
            continue
        # Non-negative finite doubles have patterns below +inf; the only
        # other accepted pattern is -0.0.
        if any(b >= POS_INF and b != NEG_ZERO for b in bits):
            drop["invalid"] += 1
            continue
        if any(quality[r * RV:(r + 1) * RV]):
            drop["quality"] += 1
            continue
        keep.extend(bits)
        if all(b == 0 or b == NEG_ZERO for b in bits):
            allzero += 1
    n = len(keep)
    nz_bits = set(b for b in keep if b != 0 and b != NEG_ZERO)
    zeros = n - sum(1 for b in keep if b != 0 and b != NEG_ZERO)
    vals = array.array("d", keep.tobytes())
    pos = [struct.unpack(">d", struct.pack(">Q", b))[0] for b in nz_bits]
    out = array.array("Q", keep)
    if sys.byteorder == "big":
        out.byteswap()
    kr = n // RV
    return out.tobytes(), {
        "value_count": n,
        "kept_records": kr,
        "dropped_fill_records": drop["fill"],
        "dropped_invalid_records": drop["invalid"],
        "dropped_quality_records": drop["quality"],
        "zero_count": zeros,
        "zero_fraction": zeros / n if n else 1.0,
        "allzero_records": allzero,
        "allzero_record_fraction": allzero / kr if kr else 1.0,
        "distinct_nonzero": len(nz_bits),
        "f32_exact_distinct_nonzero": sum(1 for b in nz_bits if f32_exact(b)),
        "min": min(vals) if n else None,
        "max": max(vals) if n else None,
        "min_positive": min(pos) if pos else None,
    }


def s3_etag(data: bytes, etag: str) -> bool:
    if "-" not in etag:
        return hashlib.md5(data).hexdigest() == etag
    p = 8 * 1024 * 1024
    parts = [hashlib.md5(data[i:i + p]).digest() for i in range(0, len(data), p)]
    return f"{hashlib.md5(b''.join(parts)).hexdigest()}-{len(parts)}" == etag


def degenerate(st: dict, energy_ok: bool) -> bool:
    return (not energy_ok or st["kept_records"] == 0
            or st["allzero_record_fraction"] > MAX_ALLZERO_RECORD_FRACTION
            or st["zero_fraction"] > MAX_ZERO_FRACTION
            or st["distinct_nonzero"] < MIN_DISTINCT_NONZERO)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--downloads", type=Path, required=True)
    ap.add_argument("--recipe-dir", type=Path, required=True)
    ap.add_argument("--data-root", type=Path, required=True)
    a = ap.parse_args()
    lines = (a.recipe_dir / "sources.tsv").read_text().splitlines()
    hdr = lines[0].split("\t")
    rows = [dict(zip(hdr, ln.split("\t"))) for ln in lines[1:]]
    idx_path = a.data_root / "index" / DATASET_ID / "samples.jsonl"
    index = [json.loads(x) for x in idx_path.read_text().splitlines() if x.strip()]
    by_path = {r["sample_path"]: r for r in index}
    if len(by_path) != len(index):
        fail("duplicate sample_path in index")
    stats = json.loads((a.data_root / "filtered" / DATASET_ID / "ingest_stats.json").read_text())
    skipped_expected = {s["date"] for s in stats.get("skipped", [])}
    seen_paths, digests, skipped = set(), set(), set()
    tot = {"records": 0, "dropped_fill_records": 0, "dropped_invalid_records": 0,
           "dropped_quality_records": 0}
    em_vals = em_zero = em_recs = em_f32 = em_nz = 0
    for row in rows:
        local = a.downloads / "cdf" / Path(row["key"]).name
        data = local.read_bytes()
        if len(data) != int(row["size_bytes"]):
            fail(f"{local.name}: size {len(data)} != pinned {row['size_bytes']}")
        if not s3_etag(data, row["etag"]):
            fail(f"{local.name}: ETag mismatch")
        raw, nrec, qual, esha = decode_day(data)
        del data
        if nrec != int(row["fpdu_records"]):
            fail(f"{local.name}: {nrec} records != pinned {row['fpdu_records']}")
        if esha != ENERGY_SHA256:
            fail(f"{local.name}: FPDU_Energy table differs from the pinned table")
        kept, st = policy(raw, qual)
        tot["records"] += nrec
        for k in ("dropped_fill_records", "dropped_invalid_records", "dropped_quality_records"):
            tot[k] += st[k]
        version = row["key"].rsplit("_v", 1)[1][:-4]
        rel = (f"samples/{DATASET_ID}/{SERIES_ID}/"
               f"rbspa_rbspice_tofxeh_fpdu_{row['date']}_v{version}.bin")
        if degenerate(st, True):
            skipped.add(row["date"])
            if rel in by_path:
                fail(f"{rel}: skipped day was emitted")
            continue
        if rel not in by_path:
            fail(f"{rel}: missing from index")
        rec = by_path[rel]
        sample = (a.data_root / rel).read_bytes()
        if sample != kept:
            fail(f"{rel}: bytes differ from independent decode")
        h = hashlib.sha256(sample).digest()
        if h in digests:
            fail(f"{rel}: duplicate sample content")
        digests.add(h)
        want = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "float",
            "bit_width": 64, "float_format": "ieee754", "endianness": "little",
            "element_size_bytes": 8, "sample_size_bytes": len(sample),
            "value_count": st["value_count"], "source_key": row["key"], "date": row["date"],
            "source_records": nrec, "shape": [st["kept_records"], 6, 14],
        }
        for k in ("dropped_fill_records", "dropped_invalid_records", "dropped_quality_records",
                  "zero_count", "allzero_records", "distinct_nonzero",
                  "f32_exact_distinct_nonzero", "min", "max", "min_positive"):
            want[k] = st[k]
        for k, v in want.items():
            if rec.get(k) != v:
                fail(f"{rel}: index {k}={rec.get(k)!r}, recomputed {v!r}")
        if abs(rec["zero_fraction"] - st["zero_fraction"]) > 1e-6:
            fail(f"{rel}: zero_fraction mismatch")
        if st["value_count"] < 1000 or st["min"] == st["max"]:
            fail(f"{rel}: short or constant sample")
        if not (st["min_positive"] and st["max"] / st["min_positive"] > 1e2):
            fail(f"{rel}: dynamic range collapsed")
        seen_paths.add(rel)
        em_vals += st["value_count"]
        em_zero += st["zero_count"]
        em_recs += st["kept_records"]
        em_f32 += st["f32_exact_distinct_nonzero"]
        em_nz += st["distinct_nonzero"]
        print(f"ok {rel} records={st['kept_records']}/{nrec} zero={st['zero_fraction']:.4f} "
              f"allzero_rec={st['allzero_record_fraction']:.4f} "
              f"f32_exact={st['f32_exact_distinct_nonzero']}/{st['distinct_nonzero']}", flush=True)
    if skipped != skipped_expected:
        fail(f"skipped days {sorted(skipped)} != ingest_stats {sorted(skipped_expected)}")
    for k, v in tot.items():
        if stats.get(k) != v:
            fail(f"ingest_stats {k}={stats.get(k)} != recomputed {v}")
    if stats.get("emitted_records") != em_recs or stats.get("emitted_values") != em_vals:
        fail("ingest_stats emitted totals mismatch")
    if seen_paths != set(by_path):
        fail(f"index has unexpected rows: {sorted(set(by_path) - seen_paths)}")
    on_disk = {str(p.relative_to(a.data_root)) for p in
               (a.data_root / "samples" / DATASET_ID).rglob("*") if p.is_file()}
    if on_disk != seen_paths:
        fail(f"stray files under samples/: {sorted(on_disk - seen_paths)[:5]}")
    if len(seen_paths) < 5:
        fail(f"only {len(seen_paths)} samples")
    m = tomllib.loads((a.recipe_dir / "manifest.toml").read_text())
    s = [x for x in m["series"] if x["id"] == SERIES_ID][0]
    total = sum(r["sample_size_bytes"] for r in index)
    if s["sample_count"] != len(index) or s["total_size_bytes"] != total:
        fail(f"manifest totals {s['sample_count']}/{s['total_size_bytes']} != realized "
             f"{len(index)}/{total}")
    if total > 1_000_000_000:
        fail(f"primary output {total} bytes exceeds the 1 GB cap")
    print(f"verify ok: {len(index)} samples, {total} bytes, {em_recs} records, {em_vals} values, "
          f"zero fraction {em_zero / em_vals:.4f}, float32-exact distinct nonzero "
          f"{em_f32}/{em_nz}, skipped {len(skipped)} of {len(rows)} days")


if __name__ == "__main__":
    main()
