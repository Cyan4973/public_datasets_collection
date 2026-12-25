#!/usr/bin/env python3
"""Independent verifier for cdaweb_mms1_feeps_brst_electron_count_rate_f64.

Re-derives every sample from the cached CDFs with its own minimal CDF v3
walker (no code shared with cdf3.py / feeps.py): CDR -> GDR -> zVDR chain,
VXR tree (VXRnext chain + nested VXRs) to VVR / CVVR leaves (CVVR via
gzip.decompress, CPR must be GZIP).  Re-checks size, S3 ETag and the CDF MD5
trailer, applies the same record policy (epoch fill / count_rate FILLVAL
-1e31 / NaN, inf or negative; first reason in that order) and file policy
(< 100 kept records, >= 80% exact zeros, < 100 distinct values), then checks
byte equality with the sample files, every index field, the skip list,
non-degeneracy, the acceptance floors, the 1 GB cap and the manifest totals.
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
from collections import Counter
from pathlib import Path

sys.dont_write_bytecode = True

DATASET_ID = "cdaweb_mms1_feeps_brst_electron_count_rate_f64"
SERIES_ID = "feeps_electron_count_rate_f64"
SENSORS = [1, 2, 3, 4, 5, 9, 10, 11, 12]
NAMES = [f"mms1_epd_feeps_brst_l2_electron_{s}_count_rate_sensorid_{i}" for s in ("top", "bottom") for i in SENSORS]
NCH = 16
FILL = -1e31
EPOCH_FILL = -(1 << 63)
MIN_RECORDS = 100
MIN_DISTINCT = 100
ZERO_SKIP = 0.80
ORDER = ["epoch_fill", "count_rate_fill", "count_rate_invalid"]


class VerifyError(Exception):
    pass


def be(buf, off, n, signed=True):
    return int.from_bytes(buf[off:off + n], "big", signed=signed)


class Walker:
    def __init__(self, raw: bytes):
        if raw[:8] != bytes.fromhex("cdf300010000ffff"):
            raise VerifyError("not an uncompressed CDF v3 file")
        self.b = memoryview(raw)
        if be(self.b, 16, 4) != 1:
            raise VerifyError("no CDR at byte 8")
        if be(self.b, 36, 4) != 6:
            raise VerifyError("data encoding is not IBMPC (6)")
        self.flags = be(self.b, 40, 4)
        gdr = be(self.b, 20, 8)
        if be(self.b, gdr + 8, 4) != 2:
            raise VerifyError("GDR missing")
        self.eof = be(self.b, gdr + 36, 8)
        self.vars = {}
        off = be(self.b, gdr + 20, 8)
        hops = 0
        while off:
            hops += 1
            if hops > 5000 or be(self.b, off + 8, 4) != 8:
                raise VerifyError("bad zVDR chain")
            name = bytes(self.b[off + 84:off + 340]).split(b"\0")[0].decode("latin-1")
            ndims = be(self.b, off + 340, 4)
            self.vars[name] = {
                "dtype": be(self.b, off + 20, 4),
                "maxrec": be(self.b, off + 24, 4),
                "vxr": be(self.b, off + 28, 8),
                "flags": be(self.b, off + 44, 4),
                "srecords": be(self.b, off + 48, 4),
                "num": be(self.b, off + 68, 4),
                "cpr": be(self.b, off + 72, 8),
                "dims": [be(self.b, off + 344 + 4 * i, 4) for i in range(ndims)],
            }
            off = be(self.b, off + 12, 8)

    def leaves(self, off, depth=0):
        if depth > 10:
            raise VerifyError("VXR tree too deep")
        hops = 0
        while off:
            hops += 1
            if hops > 100000 or be(self.b, off + 8, 4) != 6:
                raise VerifyError(f"expected VXR at {off}")
            nent = be(self.b, off + 20, 4)
            nused = be(self.b, off + 24, 4)
            base = off + 28
            for i in range(nused):
                first = be(self.b, base + 4 * i, 4)
                last = be(self.b, base + 4 * nent + 4 * i, 4)
                child = be(self.b, base + 8 * nent + 8 * i, 8)
                ctype = be(self.b, child + 8, 4)
                if ctype == 6:
                    yield from self.leaves(child, depth + 1)
                elif ctype in (7, 13):
                    yield first, last, child, ctype
                else:
                    raise VerifyError(f"VXR entry -> record type {ctype}")
            off = be(self.b, off + 12, 8)

    def records(self, name, rec_bytes):
        v = self.vars[name]
        if v["srecords"] != 0:
            raise VerifyError(f"{name}: sparse records")
        if v["flags"] & 4:
            cpr = v["cpr"]
            if be(self.b, cpr + 8, 4) != 11 or be(self.b, cpr + 12, 4) != 5:
                raise VerifyError(f"{name}: CPR is not GZIP")
        out = []
        nxt = 0
        for first, last, off, ctype in self.leaves(v["vxr"]):
            if first != nxt:
                raise VerifyError(f"{name}: gap/overlap at record {nxt} (block starts {first})")
            want = (last - first + 1) * rec_bytes
            size = be(self.b, off, 8)
            if ctype == 13:
                csize = be(self.b, off + 16, 8)
                data = gzip.decompress(bytes(self.b[off + 24:off + 24 + csize]))
            else:
                data = bytes(self.b[off + 12:off + size])[:want]
            if len(data) != want:
                raise VerifyError(f"{name}: block {first}-{last} has {len(data)} bytes, want {want}")
            out.append(data)
            nxt = last + 1
        if nxt != v["maxrec"] + 1:
            raise VerifyError(f"{name}: blocks end at {nxt}, MaxRec+1 = {v['maxrec'] + 1}")
        return b"".join(out)


def rederive(raw: bytes):
    w = Walker(raw)
    if w.flags & 12 != 12 or len(raw) != w.eof + 16 or hashlib.md5(raw[:w.eof]).digest() != raw[w.eof:]:
        raise VerifyError("CDF MD5 trailer missing or wrong")
    e = w.vars.get("epoch")
    if e is None or e["dtype"] != 33 or e["dims"]:
        raise VerifyError("epoch is not a TT2000 scalar")
    nrec = e["maxrec"] + 1
    eraw = w.records("epoch", 8)
    epochs = list(struct.unpack(f"<{nrec}q", eraw))
    nums = []
    raws = []
    for name in NAMES:
        v = w.vars.get(name)
        if v is None or v["dtype"] != 45 or v["dims"] != [NCH] or v["maxrec"] + 1 != nrec:
            raise VerifyError(f"{name}: not CDF_DOUBLE [16] with {nrec} records")
        nums.append(v["num"])
        raws.append(w.records(name, NCH * 8))
    if nums != sorted(nums):
        raise VerifyError("sensor variables out of stored order")
    reasons = {}
    for r, t in enumerate(epochs):
        if t == EPOCH_FILL:
            reasons[r] = 0
    for rb in raws:
        for i, x in enumerate(struct.unpack(f"<{nrec * NCH}d", rb)):
            if x == FILL:
                code = 1
            elif math.isnan(x) or math.isinf(x) or x < 0:
                code = 2
            else:
                continue
            r = i // NCH
            reasons[r] = min(reasons.get(r, 9), code)
    drops = {k: 0 for k in ORDER}
    for code in reasons.values():
        drops[ORDER[code]] += 1
    keep = [r for r in range(nrec) if r not in reasons]
    parts = []
    for rb in raws:
        for r in keep:
            parts.append(rb[r * NCH * 8:(r + 1) * NCH * 8])
    return b"".join(parts), drops, epochs, nrec, len(keep)


def etag_ok(raw: bytes, etag: str) -> bool:
    if "-" not in etag:
        return hashlib.md5(raw).hexdigest() == etag
    want, n = etag.split("-")
    step = 8 * 1024 * 1024
    parts = [raw[i:i + step] for i in range(0, len(raw), step)]
    return len(parts) == int(n) and hashlib.md5(b"".join(hashlib.md5(p).digest() for p in parts)).hexdigest() == want


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--downloads", type=Path, required=True)
    ap.add_argument("--recipe-dir", type=Path, required=True)
    ap.add_argument("--data-root", type=Path, required=True)
    a = ap.parse_args()
    lines = (a.recipe_dir / "sources.tsv").read_text().splitlines()
    head = lines[0].split("\t")
    rows = [dict(zip(head, ln.split("\t"))) for ln in lines[1:] if ln.strip()]
    if len(rows) != 234 or len({r["start"][:8] for r in rows}) != len(rows):
        raise VerifyError("sources.tsv is not the 234 one-per-day pins")
    index = [json.loads(ln) for ln in (a.data_root / "index" / DATASET_ID / "samples.jsonl").read_text().splitlines() if ln]
    by_file = {r["source_file"]: r for r in index}
    if len(by_file) != len(index):
        raise VerifyError("duplicate source_file rows in the index")
    stats = json.loads((a.data_root / "filtered" / DATASET_ID / "ingest_stats.json").read_text())
    per_stats = {p["source_file"]: p for p in stats["per_file"]}
    sample_dir = a.data_root / "samples" / DATASET_ID / SERIES_ID
    expected_paths, sizes, digests = set(), [], set()
    total = 0
    pooled_zero = 0
    skipped = {}
    for src in rows:
        fname = src["key"].rsplit("/", 1)[1]
        raw = (a.downloads / "cdf" / fname).read_bytes()
        if len(raw) != int(src["size"]):
            raise VerifyError(f"{fname}: size mismatch")
        if not etag_ok(raw, src["s3_etag"]):
            raise VerifyError(f"{fname}: S3 ETag mismatch")
        kept, drops, epochs, nrec, nkept = rederive(raw)
        md5_src = hashlib.md5(raw).hexdigest()
        del raw
        vals = struct.unpack(f"<{len(kept) // 8}d", kept)
        n = len(vals)
        zeros = sum(1 for x in vals if x == 0.0)
        distinct = len(set(vals))
        skip = None
        if nkept < MIN_RECORDS:
            skip = "too_few_records"
        elif zeros >= ZERO_SKIP * n:
            skip = "zero_fraction_ge_0.80"
        elif distinct < MIN_DISTINCT:
            skip = "too_few_distinct_values"
        per = per_stats.get(fname)
        if per is None or per["records_dropped"] != drops or per["skip_reason"] != skip:
            raise VerifyError(f"{fname}: drop/skip accounting differs from build")
        if skip:
            if fname in by_file:
                raise VerifyError(f"{fname}: should be skipped ({skip}) but is indexed")
            skipped[fname] = skip
            print(f"{fname}: skip confirmed ({skip}, zeros {zeros / max(n, 1):.4f})")
            continue
        row = by_file.get(fname)
        if row is None:
            raise VerifyError(f"{fname}: kept burst missing from the index")
        rel = (f"samples/{DATASET_ID}/{SERIES_ID}/mms1_feeps_brst_l2_electron_{src['start']}_v7.1.1"
               "_count_rate.f64le")
        expected_paths.add(rel)
        sample = (a.data_root / rel).read_bytes()
        if sample != kept:
            raise VerifyError(f"{fname}: sample bytes differ from the independent re-derivation")
        if n != nkept * NCH * len(NAMES):
            raise VerifyError(f"{fname}: sample is not whole 18 x 16-channel record blocks")
        pos = [x for x in vals if x > 0]
        want = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel, "numeric_kind": "float",
            "bit_width": 64, "float_format": "ieee754", "endianness": "little", "element_size_bytes": 8,
            "sample_size_bytes": len(sample), "value_count": n, "records": nkept, "sensors": 18,
            "channels_per_record": NCH, "start": src["start"], "source_file": fname,
            "source_url": "https://cdaweb.gsfc.nasa.gov/pub/data/" + src["key"][len("spdf/cdaweb/data/"):],
            "source_s3_etag": src["s3_etag"], "source_md5": md5_src,
            "sample_sha256": hashlib.sha256(sample).hexdigest(), "records_in_file": nrec,
            "records_dropped": drops, "min": min(vals), "max": max(vals), "min_positive": min(pos),
            "distinct_values": distinct, "zero_fraction": round(zeros / n, 6),
            "float32_exact_nonzero": sum(1 for x in pos if struct.unpack("<f", struct.pack("<f", x))[0] == x),
            "mean": round(sum(vals) / n, 6), "epoch_first_tt2000_ns": epochs[0],
            "epoch_last_tt2000_ns": epochs[-1],
            "epoch_nonincreasing_steps": sum(1 for x, y in zip(epochs, epochs[1:]) if y <= x),
        }
        for k, v in want.items():
            if row.get(k) != v:
                raise VerifyError(f"{fname}: index field {k} = {row.get(k)!r}, expected {v!r}")
        if min(vals) < 0 or any(math.isnan(x) or math.isinf(x) for x in vals):
            raise VerifyError(f"{fname}: fill/negative/non-finite value survived")
        if distinct < MIN_DISTINCT or max(vals) <= 0:
            raise VerifyError(f"{fname}: degenerate sample")
        d = hashlib.sha256(sample).digest()
        if d in digests:
            raise VerifyError(f"{fname}: duplicate sample content")
        digests.add(d)
        total += len(sample)
        sizes.append(n)
        pooled_zero += zeros
        print(f"{fname}: OK {nkept} records, {n} values, zeros {zeros / n:.4f}, distinct {distinct}")
    if skipped != stats["skipped"]:
        raise VerifyError("skip list differs from ingest_stats.json")
    on_disk = {f"samples/{DATASET_ID}/{SERIES_ID}/{p.name}" for p in sample_dir.iterdir()}
    if on_disk != expected_paths or len(index) != len(expected_paths):
        raise VerifyError(f"sample files / index rows do not match the kept bursts: {sorted(on_disk ^ expected_paths)[:5]}")
    if total > 1_000_000_000:
        raise VerifyError("primary output exceeds 1 GB")
    sizes.sort()
    median = sizes[len(sizes) // 2] if len(sizes) % 2 else (sizes[len(sizes) // 2 - 1] + sizes[len(sizes) // 2]) / 2
    if sum(sizes) < 10_000 or median < 1000 or len(sizes) < 20:
        raise VerifyError("acceptance floors not met")
    if pooled_zero >= 0.8 * sum(sizes):
        raise VerifyError("pooled zero fraction >= 0.80")
    man = tomllib.loads((a.recipe_dir / "manifest.toml").read_text())
    series = [s for s in man["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or series[0]["sample_count"] != len(sizes) or series[0]["total_size_bytes"] != total:
        raise VerifyError(f"manifest totals differ from realized output ({len(sizes)} samples, {total} bytes)")
    print(f"verify OK: {len(sizes)} samples ({len(skipped)} skipped: {dict(Counter(skipped.values()))}), "
          f"{total} bytes, median {median} values, pooled zero fraction {pooled_zero / sum(sizes):.4f}")


if __name__ == "__main__":
    try:
        main()
    except (VerifyError, OSError, KeyError, ValueError, StopIteration, EOFError, struct.error) as exc:
        print(f"VERIFY FAILED: {exc}", file=sys.stderr)
        sys.exit(1)
