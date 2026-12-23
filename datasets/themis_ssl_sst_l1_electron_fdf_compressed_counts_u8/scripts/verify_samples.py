#!/usr/bin/env python3
"""Independent verification of the THEMIS-A SST L1 tha_sef_064 samples.

Re-derives every sample from the cached block runs with code separate from
the build path: its own CDR -> GDR -> zVDR chain walk (by name), its own
recursive VXR walk (all entries, VXRnext chains, child VXRs) over plain VVR
leaves, its own support-variable decode, and its own record filter. It then
byte-compares each sample, recomputes every index field and rejects samples
that contain 255, are short, not whole 64x16 records, constant, low-diversity
(< 8 distinct codes), zero-dominated (zero fraction >= 0.80) or duplicated.
It also re-derives the skip list, checks year coverage and manifest totals,
and checks that the whole control file decodes identically to its ranges.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import struct
import sys
import tomllib
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

import themis_sst as T  # noqa: E402  (constants and the pinned source list only)
from cdfrange import SparseSource  # noqa: E402  (byte access to cached runs only)

REC_BYTES = 64 * 16
YEARS = {str(y) for y in range(2014, 2026)}
SUPPORT = {"tha_sef_064_nspins": (12, "H", 2), "tha_sef_064_atten": (11, "B", 1),
           "tha_sef_064_config": (12, "H", 2), "tha_sef_064_time": (22, "d", 8)}


class VerifyError(Exception):
    pass


def be(fmt: str, b: bytes, off: int = 0):
    return struct.unpack_from(">" + fmt, b, off)


def independent_decode(src) -> tuple[bytes, dict]:
    """Return (tha_sef_064 bytes, {support name: values}) without cdfrange.CDF."""
    if src.read(0, 8) != bytes.fromhex("cdf300010000ffff"):
        raise VerifyError("not an uncompressed single-file CDF v3")

    def record(off: int, rtype: int, limit: int | None = None) -> bytes:
        size, typ = be("qi", src.read(off, 12))
        if typ != rtype:
            raise VerifyError(f"record at {off} type {typ} != {rtype}")
        return src.read(off, size if limit is None else min(size, limit))

    cdr = record(8, 1, 36)
    gdr_off, _ver, _rel, enc, flags = be("qiiii", cdr, 12)
    order = {1: ">", 2: ">", 6: "<"}.get(enc)
    if order is None or not flags & 1:
        raise VerifyError(f"encoding {enc} flags {flags}")
    gdr = record(gdr_off, 2, 28)
    z_off = be("q", gdr, 20)[0]
    vdrs = {}
    seen = set()
    while z_off:
        if z_off in seen:
            raise VerifyError("zVDR loop")
        seen.add(z_off)
        vdr = record(z_off, 8)
        name = vdr[84:84 + 256].split(b"\0", 1)[0].decode("ascii")
        vdrs[name] = vdr
        z_off = be("q", vdr, 12)[0]

    def leaves_of(name: str) -> tuple[int, int, list]:
        vdr = vdrs.get(name)
        if vdr is None:
            raise VerifyError(f"{name} not found")
        dtype, max_rec, vxr = be("iiq", vdr, 20)
        vflags = be("i", vdr, 44)[0]
        cpr = be("q", vdr, 72)[0]
        if vflags & 4 or cpr != -1:
            raise VerifyError(f"{name}: compressed (flags {vflags}, CPR {cpr})")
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
                    elif typ == 7:
                        pieces.append((firsts[k], lasts[k], offs[k]))
                    else:
                        raise VerifyError(f"{name}: leaf record type {typ}")
                off = nxt

        walk(vxr, 0)
        pieces.sort()
        return dtype, max_rec, pieces

    def read_var(name: str, rec_bytes: int) -> tuple[int, int, bytes]:
        dtype, max_rec, pieces = leaves_of(name)
        out = bytearray()
        expect = 0
        for first, last, off in pieces:
            if first > max_rec:
                break
            if first != expect:
                raise VerifyError(f"{name}: record coverage breaks at {expect}")
            size = be("q", src.read(off, 12))[0]
            n_keep = min(last, max_rec) - first + 1
            if size - 12 < (last - first + 1) * rec_bytes:
                raise VerifyError(f"{name}: VVR at {off} too short")
            out += src.read(off + 12, n_keep * rec_bytes)
            expect = last + 1
        if len(out) != (max_rec + 1) * rec_bytes:
            raise VerifyError(f"{name}: decoded {len(out)} bytes, expected {(max_rec + 1) * rec_bytes}")
        return dtype, max_rec, bytes(out)

    vdr = vdrs.get(T.VAR)
    if vdr is None:
        raise VerifyError(f"{T.VAR} not found")
    ndims = be("i", vdr, 84 + 256)[0]
    dims = list(be(f"{ndims}i", vdr, 84 + 256 + 4))
    dtype, max_rec, data = read_var(T.VAR, REC_BYTES)
    if dtype != 11 or dims != [64, 16]:
        raise VerifyError(f"{T.VAR} dtype {dtype} dims {dims}")
    sup = {}
    for name, (sdt, ch, sz) in SUPPORT.items():
        d2, m2, raw = read_var(name, sz)
        if d2 != sdt or m2 != max_rec:
            raise VerifyError(f"{name}: dtype {d2} MaxRec {m2}")
        sup[name] = struct.unpack(f"{order}{m2 + 1}{ch}", raw)
    return data, sup


def filter_records(raw: bytes, sup: dict) -> tuple[bytes, dict]:
    kept = bytearray()
    st = dict.fromkeys(("dropped_nspins_records", "dropped_atten_records", "dropped_config_records",
                        "dropped_fill255_records", "fill255_values_in_dropped_records"), 0)
    times = []
    for r in range(len(raw) // REC_BYTES):
        rec = raw[r * REC_BYTES:(r + 1) * REC_BYTES]
        if sup["tha_sef_064_nspins"][r] != 1:
            st["dropped_nspins_records"] += 1
        elif sup["tha_sef_064_atten"][r] != 5:
            st["dropped_atten_records"] += 1
        elif sup["tha_sef_064_config"][r] != 21761:
            st["dropped_config_records"] += 1
        elif b"\xff" in rec:
            st["dropped_fill255_records"] += 1
            st["fill255_values_in_dropped_records"] += sum(1 for b in rec if b == 255)
        else:
            kept += rec
            times.append(sup["tha_sef_064_time"][r])
    st["source_records"] = len(raw) // REC_BYTES
    st["kept_records"] = len(kept) // REC_BYTES
    st["time_first_unix"] = round(times[0], 3) if times else None
    st["time_last_unix"] = round(times[-1], 3) if times else None
    return bytes(kept), st


def check_values(data: bytes, label: str) -> dict:
    n = len(data)
    if n < 1000 or n % REC_BYTES:
        raise VerifyError(f"{label}: {n} values (short or not whole 64x16 records)")
    hist = [0] * 256
    for b in range(256):
        hist[b] = data.count(bytes([b]))
    if hist[255]:
        raise VerifyError(f"{label}: contains FILLVAL 255")
    present = [b for b in range(256) if hist[b]]
    if len(present) < 8:
        raise VerifyError(f"{label}: only {len(present)} distinct codes (degenerate)")
    zf = hist[0] / n
    if zf >= 0.80:
        raise VerifyError(f"{label}: zero fraction {zf:.4f} >= 0.80")
    return {"min": present[0], "max": present[-1], "zero_fraction": round(zf, 6),
            "distinct_values": len(present), "mode_share": round(max(hist) / n, 6)}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--downloads", type=Path, required=True)
    ap.add_argument("--recipe-dir", type=Path, required=True)
    ap.add_argument("--data-root", type=Path, required=True)
    a = ap.parse_args()
    rows = T.load_sources(a.recipe_dir)
    index_path = a.data_root / "index" / T.DATASET_ID / "samples.jsonl"
    index = [json.loads(line) for line in index_path.read_text().splitlines() if line.strip()]
    by_date = {r["date"]: r for r in index}
    if len(by_date) != len(index):
        raise VerifyError("duplicate dates in index")
    stats = json.loads((a.data_root / "filtered" / T.DATASET_ID / "ingest_stats.json").read_text())
    skipped = {s["date"] for s in stats["skipped_days"]}
    hashes, years, total_bytes = set(), set(), 0
    for row in rows:
        label = row["date"]
        src = SparseSource(T.day_dir(a.downloads, row), row["size"], T.BLOCK)
        raw, sup = independent_decode(src)
        if row["sef064_sha256"] != "-" and hashlib.sha256(raw).hexdigest() != row["sef064_sha256"]:
            raise VerifyError(f"{label}: tha_sef_064 bytes differ from the pinned SHA-256")
        kept, st = filter_records(raw, sup)
        zf = kept.count(0) / len(kept) if kept else 1.0
        if len(kept) < 1000 or zf >= 0.80:
            if label not in skipped or label in by_date:
                raise VerifyError(f"{label}: skip-worthy day not recorded as skipped")
            continue
        if label in skipped or label not in by_date:
            raise VerifyError(f"{label}: sample missing from index")
        ir = by_date[label]
        data = (a.data_root / ir["sample_path"]).read_bytes()
        if data != kept:
            raise VerifyError(f"{label}: sample bytes differ from independent re-derivation")
        vs = check_values(data, label)
        expect = {
            "dataset_id": T.DATASET_ID, "series_id": T.SERIES_ID, "numeric_kind": "uint",
            "bit_width": 8, "endianness": "little", "element_size_bytes": 1,
            "sample_size_bytes": len(data), "value_count": len(data),
            "sample_shape": [len(data) // REC_BYTES, 64, 16],
            "source_url": f"https://themis.ssl.berkeley.edu/data/themis/tha/l1/sst/{label[:4]}/tha_l1_sst_{label}_v01.cdf",
            "source_variable": "tha_sef_064", "sha256": hashlib.sha256(data).hexdigest(),
            "sample_path": f"samples/{T.DATASET_ID}/{T.SERIES_ID}/{label[:4]}/tha_l1_sst_{label}_sef064_codes.bin",
            **st, **vs,
        }
        for k, v in expect.items():
            if ir.get(k) != v:
                raise VerifyError(f"{label}: index field {k} = {ir.get(k)!r}, expected {v!r}")
        if ir["sha256"] in hashes:
            raise VerifyError(f"{label}: duplicate sample")
        hashes.add(ir["sha256"])
        years.add(label[:4])
        total_bytes += len(data)
        print(f"ok {label} records={st['kept_records']}/{st['source_records']} "
              f"zero_fraction={vs['zero_fraction']} max={vs['max']} fill255_dropped={st['dropped_fill255_records']}")
    if set(by_date) - {r["date"] for r in rows}:
        raise VerifyError("index lists days outside sources.tsv")
    if years != YEARS:
        raise VerifyError(f"years covered {sorted(years)} != 2014..2025")
    manifest = tomllib.loads((a.recipe_dir / "manifest.toml").read_text())
    series = [s for s in manifest["series"] if s["id"] == T.SERIES_ID][0]
    if series["sample_count"] != len(index) or series["total_size_bytes"] != total_bytes:
        raise VerifyError(f"manifest totals {series['sample_count']}/{series['total_size_bytes']} "
                          f"!= realized {len(index)}/{total_bytes}")
    ctrl = T.control_row(rows)
    whole = T.control_path(a.downloads, ctrl).read_bytes()
    if len(whole) != ctrl["size"]:
        raise VerifyError("control file size mismatch")

    class Whole:
        def read(self, off, n):
            if off < 0 or off + n > len(whole):
                raise VerifyError("control read outside file")
            return whole[off:off + n]

    src = SparseSource(T.day_dir(a.downloads, ctrl), ctrl["size"], T.BLOCK)
    if independent_decode(Whole()) != independent_decode(src):
        raise VerifyError("control day: whole-file decode != range decode")
    print(f"verify: {len(index)} samples, {total_bytes} bytes, years {sorted(years)}, "
          f"skipped {sorted(skipped)}; control {ctrl['date']} OK")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except VerifyError as exc:
        raise SystemExit(f"VERIFY FAILED: {exc}")
