#!/usr/bin/env python3
"""Independent verification of spdf_mms1_fpi_des_fast_dist_f32.

Does not import cdfread.py or mms.py: it walks each pinned CDF with its own
minimal parser (CDR -> GDR -> zVDR chain -> VXR tree -> CVVR/VVR leaves,
gzip.decompress), checks the MD5 trailer and S3 ETag, re-applies the
missing-value policy with struct-level float32 bit tests, byte-compares every
sample, recomputes every index field, rejects degenerate output and checks the
manifest totals.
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

DATASET_ID = "spdf_mms1_fpi_des_fast_dist_f32"
SERIES_ID = "des_dist_fast_f32"
VAR = b"mms1_des_dist_fast"
ENERGY_VAR = b"mms1_des_energy_fast"
ALLOWED_ENERGY_TABLES = {"energies_des_0-2.txt", "energies_des_3-5.txt", "energies_des_15-17.txt"}
MIN_ENERGY_MAX_EV = 20000.0
RV = 16384
REC_BYTES = RV * 4
FILL = 0xF2FC6F7C
YEARS = {"2015", "2016", "2017", "2019", "2020", "2021", "2022", "2023", "2024"}


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


def be(fmt: str, b: bytes, off: int = 0):
    return struct.unpack_from(">" + fmt, b, off)


def decode_var(data: bytes, var: bytes, dims_want: list[int],
               need_gzip: bool = False) -> tuple[bytes, int]:
    """Return (stored bytes of all records of a record-varying CDF_FLOAT
    zVariable with the given dims, record count)."""
    rec_values = 1
    for d in dims_want:
        rec_values *= d
    rec_bytes = rec_values * 4
    if data[:8] != bytes.fromhex("cdf300010000ffff"):
        fail("not an uncompressed CDF v3")
    gdr = be("q", data, 20)[0]
    enc, flags = be("ii", data, 36)
    if enc != 6 or not flags & 4 or flags & 1:
        fail(f"encoding {enc} / flags {flags}: need IBMPC, checksum, column-major")
    if be("i", data, gdr + 8)[0] != 2:
        fail("no GDR")
    zhead = be("q", data, gdr + 20)[0]
    eof = be("q", data, gdr + 36)[0]
    if eof + 16 != len(data) or hashlib.md5(data[:eof]).digest() != data[eof:]:
        fail("MD5 trailer mismatch")
    off = zhead
    while off:
        if be("i", data, off + 8)[0] != 8:
            fail(f"bad zVDR at {off}")
        nxt, dtype, maxrec, vxr = be("qiiq", data, off + 12)
        vflags = be("i", data, off + 12 + 32)[0]
        name = data[off + 12 + 72:off + 12 + 72 + 256].split(b"\0", 1)[0]
        if name == var:
            nd = be("i", data, off + 12 + 328)[0]
            dims = list(be(f"{nd}i", data, off + 12 + 332))
            if dtype not in (21, 44) or dims != dims_want or not vflags & 1 \
                    or (need_gzip and not vflags & 4):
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
            fail(f"leaf gap at record {expect}")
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
        fail("leaves do not cover all records")
    return bytes(out[:nrec * rec_bytes]), nrec


def decode_dist(data: bytes) -> tuple[bytes, int]:
    """Return (stored bytes of all records of VAR, record count); VAR must be
    GZIP-flagged (zVDR flag bit 2)."""
    raw, nrec = decode_var(data, VAR, [32, 16, 32], need_gzip=True)
    return raw, nrec


def global_strings(data: bytes, names: set[str]) -> dict[str, list[str]]:
    """Character values of the named global attributes (own ADR/AEDR walk)."""
    gdr = be("q", data, 20)[0]
    adr = be("q", data, gdr + 12 + 16)[0]
    out: dict[str, list[str]] = {}
    seen = set()
    while adr:
        if adr in seen or be("i", data, adr + 8)[0] != 4:
            fail(f"bad ADR at {adr}")
        seen.add(adr)
        nxt, agr, scope = be("qqi", data, adr + 12)
        name = data[adr + 12 + 56:adr + 12 + 56 + 256].split(b"\0", 1)[0].decode("ascii", "replace")
        if scope in (1, 3) and name in names:
            vals, e = [], agr
            while e:
                if be("i", data, e + 8)[0] != 5:
                    fail(f"bad gEntry AEDR at {e}")
                enext, _an, dtype, _num, nelems = be("qiiii", data, e + 12)
                if dtype not in (51, 52):
                    fail(f"global {name}: dtype {dtype}")
                vals.append(data[e + 56:e + 56 + nelems].split(b"\0", 1)[0].decode("ascii", "replace"))
                e = enext
            out[name] = vals
        adr = nxt
    if set(out) != names:
        fail(f"global attributes {sorted(names - set(out))} missing")
    return out


def energies(data: bytes, nrec_dist: int) -> tuple[float, float]:
    """(min, max) eV of the stored float32 mms1_des_energy_fast over the file;
    the 32-step set must be constant over the file."""
    raw, nrec = decode_var(data, ENERGY_VAR, [32])
    if nrec != nrec_dist:
        fail(f"energy variable has {nrec} records, dist {nrec_dist}")
    first = raw[:128]
    if any(raw[i:i + 128] != first for i in range(0, len(raw), 128)):
        fail("energy table varies within the file")
    vals = struct.unpack(f"<{len(raw) // 4}f", raw)
    if not all(math.isfinite(x) and x > 0.0 for x in vals):
        fail("non-finite or non-positive energy")
    return min(vals), max(vals)


def policy(raw: bytes, nrec: int) -> tuple[bytes, dict]:
    keep = bytearray()
    fill_records = 0
    vals: list[float] = []
    for r in range(nrec):
        chunk = raw[r * REC_BYTES:(r + 1) * REC_BYTES]
        bits = struct.unpack(f"<{RV}I", chunk)
        if FILL in bits:
            fill_records += 1
            continue
        for b in bits:
            if (b >> 23) & 0xFF == 0xFF:
                fail(f"record {r}: NaN/inf bit pattern {b:08x}")
            if b >> 31 and b != 0x80000000:
                fail(f"record {r}: negative value bits {b:08x}")
        keep += chunk
        vals.extend(struct.unpack(f"<{RV}f", chunk))
    zeros = sum(1 for v in vals if v == 0.0)
    n = len(vals)
    pos = [v for v in vals if v > 0.0]
    return bytes(keep), {
        "value_count": n,
        "kept_records": n // RV,
        "fill_records": fill_records,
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
    skipped_expected = {s["segment"] for s in stats.get("skipped", [])}
    seen_paths, digests, years = set(), set(), set()
    skipped = set()
    tot_zero = tot_vals = 0
    table_counts: dict[str, int] = {}
    for row in rows:
        local = a.downloads / "cdf" / row["year"] / Path(row["key"]).name
        data = local.read_bytes()
        if len(data) != int(row["size_bytes"]):
            fail(f"{local.name}: size {len(data)} != pinned {row['size_bytes']}")
        if not s3_etag(data, row["etag"]):
            fail(f"{local.name}: ETag mismatch")
        raw, nrec = decode_dist(data)
        if nrec != int(row["dist_records"]):
            fail(f"{local.name}: {nrec} records != pinned {row['dist_records']}")
        ga = global_strings(data, {"Energy_table_name", "Correction_table_name"})
        et, ct = ga["Energy_table_name"], ga["Correction_table_name"]
        if len(et) != 1 or et[0] not in ALLOWED_ENERGY_TABLES:
            fail(f"{local.name}: energy table {et} not allowed")
        if len(ct) != 1 or "mask" in ct[0]:
            fail(f"{local.name}: correction table {ct} is masked")
        emin, emax = energies(data, nrec)
        if emax < MIN_ENERGY_MAX_EV:
            fail(f"{local.name}: energy_max_ev {emax} < {MIN_ENERGY_MAX_EV}")
        kept, st = policy(raw, nrec)
        degenerate = (st["kept_records"] == 0 or st["zero_fraction"] > 0.5
                      or st["distinct_nonzero"] < 1000)
        rel = (f"samples/{DATASET_ID}/{SERIES_ID}/{row['year']}/"
               f"mms1_des_dist_fast_{row['segment']}_v3.4.0.bin")
        if degenerate:
            skipped.add(row["segment"])
            if rel in by_path:
                fail(f"{rel}: degenerate segment was emitted")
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
            "bit_width": 32, "float_format": "ieee754", "endianness": "little",
            "element_size_bytes": 4, "sample_size_bytes": len(sample),
            "value_count": st["value_count"], "source_key": row["key"],
            "segment": row["segment"], "source_records": nrec,
            "fill_records_dropped": st["fill_records"], "zero_count": st["zero_count"],
            "distinct_nonzero": st["distinct_nonzero"], "min": st["min"], "max": st["max"],
            "min_positive": st["min_positive"],
            "shape": [st["kept_records"], 32, 16, 32],
            "energy_table_name": et[0], "correction_table_name": ct[0],
            "energy_min_ev": emin, "energy_max_ev": emax,
        }
        for k, v in want.items():
            if rec.get(k) != v:
                fail(f"{rel}: index {k}={rec.get(k)!r}, recomputed {v!r}")
        if abs(rec["zero_fraction"] - st["zero_fraction"]) > 1e-6:
            fail(f"{rel}: zero_fraction mismatch")
        if st["value_count"] < 1000 or st["min"] == st["max"]:
            fail(f"{rel}: short or constant sample")
        if not (st["min_positive"] and st["max"] / st["min_positive"] > 1e3):
            fail(f"{rel}: dynamic range collapsed")
        if not all(math.isfinite(x) for x in (st["min"], st["max"])):
            fail(f"{rel}: non-finite extremes")
        seen_paths.add(rel)
        years.add(row["year"])
        table_counts[et[0]] = table_counts.get(et[0], 0) + 1
        tot_zero += st["zero_count"]
        tot_vals += st["value_count"]
        print(f"ok {rel} records={st['kept_records']} zero={st['zero_fraction']:.4f}")
    if skipped != skipped_expected:
        fail(f"skipped segments {sorted(skipped)} != ingest_stats {sorted(skipped_expected)}")
    if stats.get("samples_per_energy_table") != dict(sorted(table_counts.items())):
        fail(f"ingest_stats samples_per_energy_table {stats.get('samples_per_energy_table')} "
             f"!= recomputed {table_counts}")
    if seen_paths != set(by_path):
        fail(f"index has unexpected rows: {sorted(set(by_path) - seen_paths)}")
    on_disk = {str(p.relative_to(a.data_root)) for p in
               (a.data_root / "samples" / DATASET_ID).rglob("*") if p.is_file()}
    if on_disk != seen_paths:
        fail(f"stray files under samples/: {sorted(on_disk - seen_paths)[:5]}")
    if years != YEARS:
        fail(f"years present {sorted(years)} != {sorted(YEARS)}")
    m = tomllib.loads((a.recipe_dir / "manifest.toml").read_text())
    s = [x for x in m["series"] if x["id"] == SERIES_ID][0]
    total = sum(r["sample_size_bytes"] for r in index)
    if s["sample_count"] != len(index) or s["total_size_bytes"] != total:
        fail(f"manifest totals {s['sample_count']}/{s['total_size_bytes']} != realized "
              f"{len(index)}/{total}")
    print(f"verify ok: {len(index)} samples, {total} bytes, {tot_vals} values, "
          f"zero fraction {tot_zero / tot_vals:.4f}, skipped {sorted(skipped)}, "
          f"energy tables {dict(sorted(table_counts.items()))}")


if __name__ == "__main__":
    main()
