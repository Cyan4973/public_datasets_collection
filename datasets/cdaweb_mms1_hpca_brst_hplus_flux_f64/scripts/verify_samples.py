#!/usr/bin/env python3
"""Independent verification of cdaweb_mms1_hpca_brst_hplus_flux_f64.

Does not import cdfread.py or hpca.py: it walks each pinned CDF with its own
minimal parser (CDR -> GDR -> zVDR chain -> VXR tree -> CVVR/VVR leaves,
gzip.decompress), checks the S3 ETag, re-applies the record policy with
struct-level float64 bit tests, byte-compares every sample, recomputes every
index field and the ingest statistics, rejects degenerate output and checks
the manifest totals.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import struct
import tomllib
from pathlib import Path

DATASET_ID = "cdaweb_mms1_hpca_brst_hplus_flux_f64"
SERIES_ID = "hpca_hplus_flux_f64"
VERSION = "4.1.0"
VAR = b"mms1_hpca_hplus_flux"
ENERGY_SHA256 = "3f93609bd19caefada907e5abc18116650a1ca5698a9381479ebe46d8dc5c8b5"
RV = 16 * 63
REC_BYTES = RV * 8
FILL_BITS = struct.unpack("<Q", struct.pack("<d", -1e31))[0]
VALIDMAX_BITS = struct.unpack("<Q", struct.pack("<d", 1.0e9))[0]
MAX_ZERO_FRACTION = 0.80
# (variable, CDF data type, struct char, item size, dims)
AUX = {
    "quality": (b"mms1_hpca_hplus_data_quality", 12, "H", 2, []),
    "mode": (b"mms1_hpca_science_mode", 11, "B", 1, []),
    "sweep": (b"mms1_hpca_sweep_table_number", 11, "B", 1, []),
    "edec": (b"mms1_hpca_energy_decimation_factor", 12, "H", 2, []),
    "pdec": (b"mms1_hpca_polar_decimation_factor", 12, "H", 2, []),
    "adec": (b"mms1_hpca_azimuth_decimation_factor", 12, "H", 2, []),
}


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


def be(fmt: str, b: bytes, off: int = 0):
    return struct.unpack_from(">" + fmt, b, off)


def check_file(data: bytes) -> None:
    if data[:8] != bytes.fromhex("cdf300010000ffff"):
        fail("not an uncompressed CDF v3")
    gdr = be("q", data, 20)[0]
    enc, flags = be("ii", data, 36)
    if enc != 6 or not flags & 1 or not flags & 2:
        fail(f"encoding {enc} / flags {flags}: need IBMPC, row-major, single-file")
    if be("i", data, gdr + 8)[0] != 2:
        fail("no GDR")
    eof = be("q", data, gdr + 36)[0]
    if flags & 4:
        if eof + 16 != len(data) or hashlib.md5(data[:eof]).digest() != data[eof:]:
            fail("MD5 trailer mismatch")
    elif eof != len(data):
        fail(f"GDR eof {eof} != file size {len(data)}")


def decode_var(data: bytes, var: bytes, dtype_want: int, item: int, dims_want: list[int],
               need_gzip: bool = False) -> tuple[bytes, int]:
    """(stored bytes of all MaxRec+1 records, record count) of a zVariable."""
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


def decode_flux(data: bytes) -> tuple[bytes, int]:
    check_file(data)
    return decode_var(data, VAR, 22, 8, [16, 63], need_gzip=True)


def config_mask(data: bytes, nrec: int) -> list[bool]:
    vals = {}
    for k, (name, dt, ch, item, dims) in AUX.items():
        raw, n = decode_var(data, name, dt, item, dims)
        if n != nrec:
            fail(f"{name!r}: {n} records, flux {nrec}")
        vals[k] = struct.unpack(f"<{n}{ch}", raw)
    return [vals["quality"][i] == 2 and vals["mode"][i] == 2 and vals["sweep"][i] == 3
            and vals["edec"][i] == 1 and vals["pdec"][i] == 1 and vals["adec"][i] == 1
            for i in range(nrec)]


def energy_sha(data: bytes) -> str:
    raw, n = decode_var(data, b"mms1_hpca_ion_energy", 21, 4, [63])
    if n != 1:
        fail(f"energy variable has {n} records, expected 1")
    return hashlib.sha256(raw).hexdigest()


def policy(raw: bytes, mask: list[bool]) -> tuple[bytes, dict]:
    keep = bytearray()
    vals: list[float] = []
    drop = {"config": 0, "fill": 0, "invalid": 0}
    nrec = len(raw) // REC_BYTES
    for r in range(nrec):
        chunk = raw[r * REC_BYTES:(r + 1) * REC_BYTES]
        if not mask[r]:
            drop["config"] += 1
            continue
        bits = struct.unpack(f"<{RV}Q", chunk)
        if FILL_BITS in bits:
            drop["fill"] += 1
            continue
        # IEEE-754: non-negative finite doubles are bit patterns below the sign
        # bit; 0x8000000000000000 is -0.0 (== 0.0, inside VALIDMIN). A
        # non-negative double <= 1e9 has bits <= bits(1e9).
        if any(b > VALIDMAX_BITS and b != 0x8000000000000000 for b in bits):
            drop["invalid"] += 1
            continue
        keep += chunk
        vals.extend(struct.unpack(f"<{RV}d", chunk))
    n = len(vals)
    zeros = sum(1 for v in vals if v == 0.0)
    pos = [v for v in vals if v > 0.0]
    return bytes(keep), {
        "value_count": n,
        "kept_records": n // RV,
        "dropped_config_records": drop["config"],
        "dropped_fill_records": drop["fill"],
        "dropped_invalid_records": drop["invalid"],
        "zero_count": zeros,
        "zero_fraction": zeros / n if n else 1.0,
        "distinct_nonzero": len(set(pos)),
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
    skipped_expected = {s["start"] for s in stats.get("skipped", [])}
    seen_paths, digests, skipped = set(), set(), set()
    tot = {"records": 0, "dropped_config_records": 0, "dropped_fill_records": 0,
           "dropped_invalid_records": 0}
    em_vals = em_zero = em_recs = 0
    for row in rows:
        local = a.downloads / "cdf" / Path(row["key"]).name
        data = local.read_bytes()
        if len(data) != int(row["size_bytes"]):
            fail(f"{local.name}: size {len(data)} != pinned {row['size_bytes']}")
        if not s3_etag(data, row["etag"]):
            fail(f"{local.name}: ETag mismatch")
        raw, nrec = decode_flux(data)
        if nrec != int(row["flux_records"]):
            fail(f"{local.name}: {nrec} records != pinned {row['flux_records']}")
        mask = config_mask(data, nrec)
        eok = energy_sha(data) == ENERGY_SHA256
        kept, st = policy(raw, mask)
        tot["records"] += nrec
        for k in ("dropped_config_records", "dropped_fill_records", "dropped_invalid_records"):
            tot[k] += st[k]
        degenerate = (not eok or st["kept_records"] == 0
                      or st["zero_fraction"] > MAX_ZERO_FRACTION or st["distinct_nonzero"] < 1000)
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/mms1_hpca_hplus_flux_{row['start']}_v{VERSION}.bin"
        if degenerate:
            skipped.add(row["start"])
            if rel in by_path:
                fail(f"{rel}: skipped burst was emitted")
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
            "value_count": st["value_count"], "source_key": row["key"], "start": row["start"],
            "source_records": nrec, "shape": [st["kept_records"], 16, 63],
            "dropped_config_records": st["dropped_config_records"],
            "dropped_fill_records": st["dropped_fill_records"],
            "dropped_invalid_records": st["dropped_invalid_records"],
            "zero_count": st["zero_count"], "distinct_nonzero": st["distinct_nonzero"],
            "min": st["min"], "max": st["max"], "min_positive": st["min_positive"],
        }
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
        print(f"ok {rel} records={st['kept_records']}/{nrec} zero={st['zero_fraction']:.4f}")
    if skipped != skipped_expected:
        fail(f"skipped bursts {sorted(skipped)} != ingest_stats {sorted(skipped_expected)}")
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
    m = tomllib.loads((a.recipe_dir / "manifest.toml").read_text())
    s = [x for x in m["series"] if x["id"] == SERIES_ID][0]
    total = sum(r["sample_size_bytes"] for r in index)
    if s["sample_count"] != len(index) or s["total_size_bytes"] != total:
        fail(f"manifest totals {s['sample_count']}/{s['total_size_bytes']} != realized "
             f"{len(index)}/{total}")
    print(f"verify ok: {len(index)} samples, {total} bytes, {em_recs} records, {em_vals} values, "
          f"zero fraction {em_zero / em_vals:.4f}, skipped {len(skipped)} of {len(rows)} bursts")


if __name__ == "__main__":
    main()
