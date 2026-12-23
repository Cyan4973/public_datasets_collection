#!/usr/bin/env python3
"""Independent verification of the IMAP SWE CEM-3 quasi-log count-code u8 samples.

Shares no code with swe_cem3.py / cdf3.py: it carries its own small CDF v3
walker (GDR -> zVDR chain by name -> VXR tree -> VVR / GZIP CVVR via the gzip
module) and re-derives every sample from the cached daily CDFs with the same
policy, written independently:

* a quarter-cycle record is kept iff esa_table_num == 0, stim_enabled == 0,
  cem_nominal_only == 1, spin_period_validity == spin_phase_validity == 1,
  spin_period_source == 0, threshold_dac == 3500, settle_duration == 3333 and
  esa_acq_cfg == 0 (the first failing test names the drop reason);
* the sample is raw_science_data[r][s][3] for every kept record r and
  measurement s = 0..179, in stored order;
* a day yields a sample iff >= 500 records are kept and they are >= 50% of
  the file's records.

Then checks byte equality with the emitted sample, the index rows (required
fields, sizes, min/max/zero/distinct/255 counts from the stored uint8),
the per-reason drop counts and the dropped-day list in ingest_stats.json,
non-degeneracy, the acceptance floors and the manifest sample_count /
total_size_bytes.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import statistics
import struct
import sys
import tomllib
from collections import Counter
from pathlib import Path

DATASET_ID = "imap_swe_l1a_cem3_quasilog_electron_count_codes_u8"
SERIES_ID = "swe_cem3_quasilog_count_code_u8"
SECTORS, CEMS, CEM = 180, 7, 3


class Bad(Exception):
    pass


class Drop(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class MiniCDF:
    TYPES = {11: ("B", 1), 12: ("H", 2), 14: ("I", 4), 33: ("q", 8)}

    def __init__(self, raw: bytes):
        self.b = raw
        if raw[:8] != bytes.fromhex("cdf300010000ffff"):
            raise Bad("not an uncompressed CDF v3 file")
        if struct.unpack_from(">i", raw, 16)[0] != 1:
            raise Bad("no CDR at byte 8")
        gdr = struct.unpack_from(">q", raw, 20)[0]
        if struct.unpack_from(">i", raw, 36)[0] not in (4, 6, 13):
            raise Bad("data encoding is not little-endian")
        if not struct.unpack_from(">i", raw, 40)[0] & 1:
            raise Bad("not row-major")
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
            nelem = struct.unpack_from(">i", raw, off + 64)[0]
            name = raw[off + 84 : off + 340].split(b"\0")[0].decode()
            nd = struct.unpack_from(">i", raw, off + 340)[0]
            dims = list(struct.unpack_from(f">{nd}i", raw, off + 344))
            self.vars[name] = (dtype, maxrec, vxr, nelem, dims)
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

    def raw_bytes(self, name: str) -> tuple[bytes, int]:
        if name not in self.vars:
            raise Bad(f"missing variable {name}")
        dtype, maxrec, vxr, nelem, dims = self.vars[name]
        if dtype not in self.TYPES:
            raise Bad(f"{name}: unexpected data type {dtype}")
        per = nelem * self.TYPES[dtype][1]
        for d in dims:
            per *= d
        parts = []
        nextrec = 0
        for first, last, off, t in self.leaves(vxr):
            if first != nextrec:
                raise Bad(f"{name}: record gap at {nextrec}")
            want = (last - first + 1) * per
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
        return b"".join(parts), maxrec + 1

    def values(self, name: str) -> list:
        data, _n = self.raw_bytes(name)
        code = self.TYPES[self.vars[name][0]][0]
        return [x[0] for x in struct.iter_unpack(f"<{code}", data)]


def rederive(path: Path) -> tuple[bytes, dict]:
    c = MiniCDF(path.read_bytes())
    dtype, _m, _v, nelem, dims = c.vars.get("raw_science_data", (None, 0, 0, 0, []))
    if dtype != 11 or dims != [SECTORS, CEMS] or nelem != 1:
        raise Bad(f"raw_science_data layout {dtype} {dims}")
    data, nrec = c.raw_bytes("raw_science_data")
    names = ("esa_table_num", "stim_enabled", "cem_nominal_only", "spin_period_validity", "spin_phase_validity",
             "spin_period_source", "threshold_dac", "settle_duration", "esa_acq_cfg")
    v = {n: c.values(n) for n in names}
    if any(len(x) != nrec for x in v.values()):
        raise Bad("support variable record counts differ from raw_science_data")
    tests = (
        ("esa_table_not_0", lambda r: v["esa_table_num"][r] == 0),
        ("stim_enabled", lambda r: v["stim_enabled"][r] == 0),
        ("cem_not_nominal", lambda r: v["cem_nominal_only"][r] == 1),
        ("spin_invalid", lambda r: (v["spin_period_validity"][r], v["spin_phase_validity"][r],
                                    v["spin_period_source"][r]) == (1, 1, 0)),
        ("config_off_nominal", lambda r: (v["threshold_dac"][r], v["settle_duration"][r],
                                          v["esa_acq_cfg"][r]) == (3500, 3333, 0)),
    )
    drops = Counter()
    vals = bytearray()
    width = SECTORS * CEMS
    kept = 0
    for r in range(nrec):
        failed = next((name for name, ok in tests if not ok(r)), None)
        if failed:
            drops[failed] += 1
            continue
        kept += 1
        rec = data[r * width:(r + 1) * width]
        vals.extend(rec[s * CEMS + CEM] for s in range(SECTORS))
    if kept < 500:
        raise Drop("too_few_records")
    if 2 * kept < nrec:
        raise Drop("low_kept_share")
    hist = Counter(vals)
    mean = sum(k * c for k, c in hist.items()) / len(vals)
    if len(hist) < 50 or max(hist.values()) > 0.5 * len(vals) or max(hist) < 100 or mean < 10:
        raise Drop("cem3_degenerate")   # CEM-3 response collapse (near-silent detector day)
    return bytes(vals), {"records": nrec, "kept_records": kept, "drops": dict(drops)}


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
        index[row["start_date"]] = row
    stats = json.loads((a.data_root / "filtered" / DATASET_ID / "ingest_stats.json").read_text())
    recorded_drops = {d["start_date"]: d["reason"] for d in stats["dropped_days"]}
    sample_dir = a.data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = {p.name for p in sample_dir.glob("*")}
    expected_files = set()
    sizes, problems = [], []
    pooled = Counter()
    agg_drops = Counter()
    for r in sources:
        day = r["start_date"]
        f = a.downloads / "days" / os.path.basename(r["file_path"])
        if f.stat().st_size != int(r["size_bytes"]):
            problems.append(f"{day}: cached file size differs from sources.tsv")
            continue
        try:
            payload, info = rederive(f)
        except Drop as exc:
            if recorded_drops.get(day) != exc.reason or day in index:
                problems.append(f"{day}: verify drops ({exc.reason}) but build recorded {recorded_drops.get(day)}")
            print(f"{day}: dropped by policy ({exc.reason}), consistent with build")
            continue
        if day not in index:
            problems.append(f"{day}: verify keeps the day but it has no index row")
            continue
        row = index[day]
        sample = a.data_root / row["sample_path"]
        expected_files.add(sample.name)
        stored = sample.read_bytes()
        if stored != payload:
            problems.append(f"{day}: sample bytes differ from re-derivation")
            continue
        agg_drops.update(info["drops"])
        want_drops = {k: v for k, v in row.get("dropped_records", {}).items() if v}
        if want_drops != info["drops"]:
            problems.append(f"{day}: index drop counts {want_drops} != re-derived {info['drops']}")
        cnt = Counter(stored)          # statistics from the stored uint8 bytes
        pooled.update(cnt)
        checks = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 8,
            "endianness": "little", "element_size_bytes": 1, "sample_size_bytes": len(stored),
            "value_count": len(stored), "records": info["records"], "kept_records": info["kept_records"],
            "min": min(cnt), "max": max(cnt), "zero_count": cnt.get(0, 0), "count_255": cnt.get(255, 0),
            "distinct": len(cnt), "source_file": r["file_path"], "source_version": r["version"],
            "sha256": hashlib.sha256(stored).hexdigest(),
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{day}.u8",
        }
        for k, v in checks.items():
            if row.get(k) != v:
                problems.append(f"{day}: index {k}={row.get(k)!r}, expected {v!r}")
        if len(stored) != info["kept_records"] * SECTORS:
            problems.append(f"{day}: sample is not a whole number of 180-value records")
        top_value, top_n = cnt.most_common(1)[0]
        top_share = top_n / len(stored)
        mean = sum(k * v for k, v in cnt.items()) / len(stored)
        # A swept-energy electron count stream spans tens to hundreds of codes with
        # zero runs at the high energy steps; reject flat, near-constant or tiny-count streams.
        if len(cnt) < 50 or top_share > 0.5 or max(cnt) < 100 or mean < 10:
            problems.append(f"{day}: degenerate sample (distinct {len(cnt)}, top value {top_value} share "
                            f"{top_share:.4f}, max {max(cnt)}, mean {mean:.1f})")
        sizes.append(len(stored))
        print(f"{day}: ok {len(stored)} values ({info['kept_records']}/{info['records']} records), "
              f"mean {mean:.1f}, distinct {len(cnt)}, max {max(cnt)}, zeros {cnt.get(0, 0) / len(stored):.3f}")
    if on_disk != expected_files:
        problems.append(f"sample directory mismatch: extra {sorted(on_disk - expected_files)[:5]}, "
                        f"missing {sorted(expected_files - on_disk)[:5]}")
    if len(index) != len(sizes):
        problems.append(f"index has {len(index)} rows, verified {len(sizes)} samples")
    want_agg = {k: v for k, v in stats.get("dropped_records_in_kept_days", {}).items() if v}
    if want_agg != dict(agg_drops):
        problems.append(f"ingest_stats drop totals {want_agg} != re-derived {dict(agg_drops)}")
    total = sum(sizes)
    if not sizes or total < 10000 or statistics.median(sizes) < 1000:   # 1 byte per value
        problems.append("acceptance floors not met")
    if total > 1_000_000_000:
        problems.append("primary output exceeds 1 GB")
    if pooled and pooled.most_common(1)[0][1] >= 0.8 * total:
        problems.append("one value fills >= 80% of the series")
    man = tomllib.loads((a.recipe_dir / "manifest.toml").read_text())
    ser = [s for s in man["series"] if s["id"] == SERIES_ID][0]
    if ser["sample_count"] != len(sizes) or ser["total_size_bytes"] != total:
        problems.append(f"manifest says {ser['sample_count']} samples / {ser['total_size_bytes']} bytes; "
                        f"realized {len(sizes)} / {total}")
    if problems:
        for p in problems:
            print("FAIL:", p, file=sys.stderr)
        raise SystemExit(f"verify failed with {len(problems)} problem(s)")
    print(f"verify ok: {len(sizes)} samples, {total} values/bytes, median {statistics.median(sizes):.0f} "
          f"values/sample, record drops {dict(agg_drops)}")


if __name__ == "__main__":
    main()
