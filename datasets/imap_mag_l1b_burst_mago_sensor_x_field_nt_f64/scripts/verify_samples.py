#!/usr/bin/env python3
"""Independent verification of the IMAP MAG L1B burst-mago sensor-X samples.

Shares no code with mag_burst.py / cdf3.py: it carries its own small CDF v3
walker (CDR -> GDR -> zVDR chain by name -> VXR tree -> VVR / GZIP CVVR via the
gzip module, values via struct) and re-derives every sample from the cached
daily CDFs with the same file-level policy, written independently:

* epochs strictly increase, lie within [UTC midnight - 1 h, midnight + 25 h],
  number >= 4,976,640 (90% of 24 h at 64/s), and >= 99% of consecutive steps
  lie in [15.50, 15.75] ms (1/64 s);
* every record's vectors[:, 3] (range code) is 2;
* every vectors[:, 0] is finite, |x| < 1e17 (FILLVAL 9.22e18), within 1e-6 of
  an integer multiple of 0.00471199662 nT, and a file has >= 200 distinct x.

Then checks byte equality with the emitted sample, re-reads the STORED sample
(float64 LE) to recompute min/max, lattice integrality, the float32-exact
count and distinct count, the index rows, the drop list in ingest_stats.json,
non-degeneracy, the acceptance floors, the 1 GB cap and the manifest
sample_count / total_size_bytes.
"""
from __future__ import annotations

import argparse
import calendar
import gzip
import hashlib
import json
import math
import os
import statistics
import struct
import sys
import tomllib
from collections import Counter
from pathlib import Path

DATASET_ID = "imap_mag_l1b_burst_mago_sensor_x_field_nt_f64"
SERIES_ID = "sensor_x_field_nt_f64"
STEP = 0.00471199662
MIN_RECORDS = 4_976_640


class Bad(Exception):
    pass


class Drop(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class MiniCDF:
    TYPES = {33: ("q", 8), 45: ("d", 8)}

    def __init__(self, raw: bytes):
        self.b = raw
        if raw[:8] != bytes.fromhex("cdf300010000ffff"):
            raise Bad("not an uncompressed CDF v3 file")
        if struct.unpack_from(">i", raw, 16)[0] != 1:
            raise Bad("no CDR at byte 8")
        gdr = struct.unpack_from(">q", raw, 20)[0]
        if struct.unpack_from(">i", raw, 36)[0] not in (4, 6, 13):
            raise Bad("data encoding is not little-endian")
        if struct.unpack_from(">i", raw, gdr + 8)[0] != 2:
            raise Bad("bad GDR")
        self.vars = {}
        off = struct.unpack_from(">q", raw, gdr + 20)[0]
        hops = 0
        while off:
            hops += 1
            if hops > 1000 or struct.unpack_from(">i", raw, off + 8)[0] != 8:
                raise Bad("bad zVDR chain")
            nxt, dtype, maxrec, vxr = struct.unpack_from(">qiiq", raw, off + 12)
            flags = struct.unpack_from(">i", raw, off + 44)[0]
            nelem = struct.unpack_from(">i", raw, off + 64)[0]
            name = raw[off + 84 : off + 340].split(b"\0")[0].decode()
            nd = struct.unpack_from(">i", raw, off + 340)[0]
            dims = list(struct.unpack_from(f">{nd}i", raw, off + 344))
            self.vars[name] = (dtype, maxrec, vxr, flags, nelem, dims)
            off = nxt

    def leaves(self, vxr: int, depth: int = 0):
        if depth > 10:
            raise Bad("VXR too deep")
        while vxr:
            if struct.unpack_from(">i", self.b, vxr + 8)[0] != 6:
                raise Bad("expected VXR")
            nxt, n, used = struct.unpack_from(">qii", self.b, vxr + 12)
            fs = struct.unpack_from(f">{n}i", self.b, vxr + 28)
            ls = struct.unpack_from(f">{n}i", self.b, vxr + 28 + 4 * n)
            os_ = struct.unpack_from(f">{n}q", self.b, vxr + 28 + 8 * n)
            for i in range(used):
                t = struct.unpack_from(">i", self.b, os_[i] + 8)[0]
                if t == 6:
                    yield from self.leaves(os_[i], depth + 1)
                elif t in (7, 13):
                    yield fs[i], ls[i], os_[i], t
                else:
                    raise Bad(f"unexpected record type {t} under VXR")
            vxr = nxt

    def raw_values(self, name: str) -> tuple[bytes, int, list[int]]:
        if name not in self.vars:
            raise Bad(f"missing variable {name}")
        dtype, maxrec, vxr, _flags, nelem, dims = self.vars[name]
        if dtype not in self.TYPES:
            raise Bad(f"{name}: unexpected data type {dtype}")
        width = self.TYPES[dtype][1]
        per = nelem
        for d in dims:
            per *= d
        parts, nextrec = [], 0
        for first, last, off, t in self.leaves(vxr):
            if first != nextrec:
                raise Bad(f"{name}: record gap at {nextrec}")
            want = (last - first + 1) * per * width
            if t == 13:
                csize = struct.unpack_from(">q", self.b, off + 16)[0]
                data = gzip.decompress(self.b[off + 24 : off + 24 + csize])
            else:
                data = self.b[off + 12 : off + 12 + want]
            if len(data) != want:
                raise Bad(f"{name}: block {first}..{last} has {len(data)} bytes, want {want}")
            parts.append(data)
            nextrec = last + 1
        if nextrec != maxrec + 1:
            raise Bad(f"{name}: {nextrec} records, MaxRec+1={maxrec + 1}")
        return b"".join(parts), dtype, dims


def midnight_tt(day: str) -> int:
    unix = calendar.timegm((int(day[:4]), int(day[4:6]), int(day[6:]), 0, 0, 0))
    if unix < 1483228800:
        raise Bad("only 2017+ days supported (TAI-UTC = 37 s)")
    # TT = UTC + (TAI-UTC = 37 s) + 32.184 s; TT2000 counts TT seconds from
    # 2000-01-01T12:00:00 TT (unix-style count 946728000 on the TT scale).
    return (unix - 946728000) * 10**9 + 69_184_000_000


def on_lattice(v: float) -> bool:
    q = v / STEP
    return abs(q - math.floor(q + 0.5)) <= 1e-6


def rederive(path: Path, day: str) -> bytes:
    """Return the expected little-endian float64 sample bytes, or raise Drop/Bad."""
    c = MiniCDF(path.read_bytes())
    eraw, edt, edims = c.raw_values("epoch")
    if edt != 33 or edims:
        raise Bad("epoch is not scalar TT2000")
    n = len(eraw) // 8
    ep = struct.unpack(f"<{n}q", eraw)
    del eraw
    mid = midnight_tt(day)
    sec = 10**9
    diffs = [b - a for a, b in zip(ep, ep[1:])]
    if min(diffs) <= 0:
        raise Drop("nonmonotonic_epoch")
    if ep[0] < mid - 3600 * sec or ep[-1] > mid + 90000 * sec:
        raise Drop("outside_day_window")
    if n < MIN_RECORDS:
        raise Drop("partial_day_records")
    good_steps = sum(1 for d in diffs if 15_500_000 <= d <= 15_750_000)
    del diffs
    if good_steps < 0.99 * (n - 1):
        raise Drop("cadence_not_64")
    vraw, vdt, vdims = c.raw_values("vectors")
    if vdt != 45 or vdims != [4] or len(vraw) != 32 * n:
        raise Bad("vectors is not CDF_DOUBLE [4] with one row per epoch")
    del c
    rng = struct.unpack(f"<{n}d", b"".join(vraw[i + 24 : i + 32] for i in range(0, len(vraw), 32)))
    if any(r != 2.0 for r in rng):
        raise Drop("range_switch")
    del rng
    xb = b"".join(vraw[i : i + 8] for i in range(0, len(vraw), 32))
    del vraw
    xs = struct.unpack(f"<{n}d", xb)
    if any((not math.isfinite(v)) or abs(v) >= 1e17 for v in xs):
        raise Drop("fill_values")
    if not all(on_lattice(v) for v in xs):
        raise Drop("non_lattice")
    if len(set(xs)) < 200:
        raise Drop("degenerate")
    return xb


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--downloads", required=True, type=Path)
    ap.add_argument("--recipe-dir", required=True, type=Path)
    ap.add_argument("--data-root", required=True, type=Path)
    a = ap.parse_args()
    with open(a.recipe_dir / "sources.tsv", encoding="utf-8") as fh:
        hdr = fh.readline().rstrip("\n").split("\t")
        sources = [dict(zip(hdr, l.rstrip("\n").split("\t"))) for l in fh]
    idx_path = a.data_root / "index" / DATASET_ID / "samples.jsonl"
    index = {}
    for line in open(idx_path, encoding="utf-8"):
        row = json.loads(line)
        index[row["day"]] = row
    stats = json.loads((a.data_root / "filtered" / DATASET_ID / "ingest_stats.json").read_text())
    recorded_drops = {d["day"]: d["reason"] for d in stats["dropped_days"]}
    sample_dir = a.data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = {p.name for p in sample_dir.glob("*")}
    expected_files = set()
    sizes, counts, problems = [], [], []
    f32_total = 0
    for r in sources:
        day = r["day"]
        f = a.downloads / "days" / os.path.basename(r["file_path"])
        try:
            want = rederive(f, day)
        except Drop as exc:
            if recorded_drops.get(day) != exc.reason or day in index:
                problems.append(f"{day}: verify drops ({exc.reason}) but build recorded {recorded_drops.get(day)}")
            print(f"{day}: whole file dropped by policy ({exc.reason}), consistent with build")
            continue
        if day in recorded_drops:
            problems.append(f"{day}: verify keeps the day but build dropped it ({recorded_drops[day]})")
        if day not in index:
            problems.append(f"{day}: verify keeps the day but it has no index row")
            continue
        row = index[day]
        sample = a.data_root / row["sample_path"]
        expected_files.add(sample.name)
        got = sample.read_bytes()
        if got != want:
            problems.append(f"{day}: sample bytes differ from re-derivation")
            continue
        # Statistics from the STORED float64 values.
        n = len(got) // 8
        vals = struct.unpack(f"<{n}d", got)
        ks = [math.floor(v / STEP + 0.5) for v in vals]
        worst = max(abs(v / STEP - k) for v, k in zip(vals, ks))
        f32 = sum(1 for v in vals if struct.unpack("<f", struct.pack("<f", v))[0] == v)
        f32_total += f32
        cnt = Counter(vals)
        checks = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "float", "bit_width": 64,
            "float_format": "ieee754", "endianness": "little", "element_size_bytes": 8,
            "sample_size_bytes": len(got), "value_count": n, "records": n, "min": min(vals), "max": max(vals),
            "distinct": len(cnt), "k_min": min(ks), "k_max": max(ks), "f32_exact_count": f32,
            "zero_count": cnt[0.0], "source_file": r["file_path"], "source_version": r["version"],
            "sha256": hashlib.sha256(got).hexdigest(), "k_integer_share": 1.0,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{day}.f64",
        }
        for k, v in checks.items():
            if row.get(k) != v:
                problems.append(f"{day}: index {k}={row.get(k)!r}, expected {v!r}")
        if worst > 1e-6:
            problems.append(f"{day}: stored values leave the lattice (max deviation {worst:.3g} counts)")
        if abs(row.get("f32_exact_share", -1) - f32 / n) > 1e-12:
            problems.append(f"{day}: index f32_exact_share mismatch")
        top_share = cnt.most_common(1)[0][1] / n
        if len(cnt) < 200 or top_share > 0.5 or n < 1000 or min(vals) == max(vals):
            problems.append(f"{day}: degenerate sample (distinct {len(cnt)}, top share {top_share:.4f})")
        sizes.append(len(got))
        counts.append(n)
        print(f"{day}: ok {n} values, distinct {len(cnt)}, k {min(ks)}..{max(ks)}, "
              f"min {min(vals):.6f} max {max(vals):.6f} nT, f32-exact {f32 / n:.5%}, "
              f"max lattice dev {worst:.2e} counts")
    if on_disk != expected_files:
        problems.append(f"sample directory mismatch: extra {sorted(on_disk - expected_files)[:5]}, "
                        f"missing {sorted(expected_files - on_disk)[:5]}")
    if len(index) != len(sizes):
        problems.append(f"index has {len(index)} rows, verified {len(sizes)} samples")
    total_vals, total_bytes = sum(counts), sum(sizes)
    if not counts or not (total_vals >= 10000 or total_bytes >= 100_000) or statistics.median(counts) < 1000:
        problems.append("acceptance floors not met")
    if total_bytes > 1_000_000_000:
        problems.append(f"primary output {total_bytes} bytes exceeds the 1 GB cap")
    if stats.get("total_bytes") != total_bytes or stats.get("samples") != len(sizes) \
            or stats.get("f32_exact_values") != f32_total:
        problems.append("ingest_stats.json totals disagree with the verified samples")
    man = tomllib.loads((a.recipe_dir / "manifest.toml").read_text())
    ser = [s for s in man["series"] if s["id"] == SERIES_ID][0]
    if ser["sample_count"] != len(sizes) or ser["total_size_bytes"] != total_bytes:
        problems.append(f"manifest says {ser['sample_count']} samples / {ser['total_size_bytes']} bytes; "
                        f"realized {len(sizes)} / {total_bytes}")
    if problems:
        for p in problems:
            print("FAIL:", p, file=sys.stderr)
        raise SystemExit(f"verify failed with {len(problems)} problem(s)")
    print(f"verify ok: {len(sizes)} samples, {total_vals} values, {total_bytes} bytes, "
          f"median {statistics.median(counts):.0f} values/sample, "
          f"f32-exact {f32_total} ({f32_total / total_vals:.5%}), k-integer 100%")


if __name__ == "__main__":
    main()
