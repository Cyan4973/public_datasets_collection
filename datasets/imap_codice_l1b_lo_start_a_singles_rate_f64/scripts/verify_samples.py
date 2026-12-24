#!/usr/bin/env python3
"""Independent verification of the IMAP CoDICE-Lo L1B 'sta' float64 samples.

Shares no code with codice_sta.py / cdf3.py: it carries its own small CDF v3
walker (GDR -> zVDR chain by name -> VXR tree -> VVR / GZIP CVVR via the gzip
module) and re-derives every sample from the cached daily CDFs with the same
policy, written independently:

* a record is kept iff quality_flags == 0 and data_quality == 0;
* inside kept records every sta value equal to -1e31 (FILLVAL) is dropped,
  everything else is kept unchanged in [epoch, esa_step, spin_sector_pair]
  order;
* every kept value must be finite, >= 0, on a step whose acquisition time t is
  valid (> 0, not -1e31), and equal k / (t * 2.0) bit-exactly for the
  non-negative integer k = round(2 * v * t);
* a day with < 1,000 kept values is dropped.

Then checks byte equality with the emitted sample, the index rows (required
fields, sizes, min/max/zero/mode/distinct/fill counts recomputed from the
stored float64 bytes), the drop list in ingest_stats.json, non-degeneracy
(distinct values, mode share, no fill/NaN/negative in the output), the
acceptance floors and the manifest sample_count / total_size_bytes.
"""
from __future__ import annotations

import gzip
import argparse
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

DATASET_ID = "imap_codice_l1b_lo_start_a_singles_rate_f64"
SERIES_ID = "sta_rate_f64"
NSTEP, NPAIR = 128, 6
FILLV = -1e31


class Bad(Exception):
    pass


class Drop(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class MiniCDF:
    TYPES = {11: ("B", 1), 33: ("q", 8), 45: ("d", 8)}

    def __init__(self, raw: bytes):
        self.b = raw
        if raw[:8] != bytes.fromhex("cdf300010000ffff"):
            raise Bad("not an uncompressed CDF v3 file")
        _size, rtype = struct.unpack_from(">qi", raw, 8)
        if rtype != 1:
            raise Bad("no CDR at byte 8")
        gdr = struct.unpack_from(">q", raw, 20)[0]
        enc = struct.unpack_from(">i", raw, 36)[0]
        if enc not in (4, 6, 13):
            raise Bad(f"encoding {enc} is not little-endian")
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

    def raw(self, name: str) -> tuple[bytes, int, list]:
        if name not in self.vars:
            raise Bad(f"missing variable {name}")
        dtype, maxrec, vxr, _flags, nelem, dims = self.vars[name]
        if dtype not in self.TYPES:
            raise Bad(f"{name}: unexpected CDF type {dtype}")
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

    def values(self, name: str) -> tuple:
        data, dtype, _dims = self.raw(name)
        code, width = self.TYPES[dtype]
        return struct.unpack(f"<{len(data) // width}{code}", data)


def rederive(path: Path) -> tuple[bytes, dict]:
    c = MiniCDF(path.read_bytes())
    ep = c.values("epoch")
    n = len(ep)
    if any(b <= a for a, b in zip(ep, ep[1:])):
        raise Bad("epoch not strictly increasing")
    raw_sta, dt_sta, dims = c.raw("sta")
    if dt_sta != 45 or dims != [NSTEP, NPAIR]:
        raise Bad(f"sta layout {dt_sta} {dims}")
    sta = struct.unpack(f"<{len(raw_sta) // 8}d", raw_sta)
    acq = c.values("acquisition_time_per_esa_step")
    qf = c.values("quality_flags")
    dq = c.values("data_quality")
    if len(sta) != n * NSTEP * NPAIR or len(acq) != n * NSTEP or len(qf) != n or len(dq) != n:
        raise Bad("shape mismatch")
    out = []
    fill = seen = flagged = 0
    for r in range(n):
        if qf[r] or dq[r]:
            flagged += 1
            continue
        row = sta[r * NSTEP * NPAIR : (r + 1) * NSTEP * NPAIR]
        times = acq[r * NSTEP : (r + 1) * NSTEP]
        for i, v in enumerate(row):
            seen += 1
            if v == FILLV:
                fill += 1
                continue
            t = times[i // NPAIR]
            if t == FILLV or not t > 0 or not math.isfinite(t):
                raise Bad(f"record {r}: value on step {i // NPAIR} without acquisition time")
            if not math.isfinite(v) or v < 0:
                raise Bad(f"record {r}: invalid rate {v!r}")
            k = round(v * t * 2)
            if k < 0 or k / (t * 2.0) != v:
                raise Bad(f"record {r} slot {i}: {v!r} not on the k/(2t) lattice (t={t!r})")
            out.append(v)
    if len(out) < 1000:
        raise Drop("too_few_values")
    facts = {"records": n, "records_flagged_dropped": flagged, "fill_values_dropped": fill,
             "values_in_kept_records": seen}
    return struct.pack(f"<{len(out)}d", *out), facts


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
    sizes, counts, problems, fills = [], [], [], []
    for r in sources:
        day = r["day"]
        f = a.downloads / "days" / os.path.basename(r["file_path"])
        if f.stat().st_size != int(r["size_bytes"]):
            problems.append(f"{day}: local file size differs from pinned size")
            continue
        try:
            payload, facts = rederive(f)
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
        stored_bytes = sample.read_bytes()
        if stored_bytes != payload:
            problems.append(f"{day}: sample bytes differ from re-derivation")
            continue
        vals = struct.unpack(f"<{len(stored_bytes) // 8}d", stored_bytes)
        cnt = Counter(vals)
        mode_value, mode_count = cnt.most_common(1)[0]
        checks = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "float", "bit_width": 64,
            "float_format": "ieee754", "endianness": "little", "element_size_bytes": 8,
            "sample_size_bytes": len(stored_bytes), "value_count": len(vals), "min": min(vals), "max": max(vals),
            "zero_count": cnt[0.0], "distinct": len(cnt), "mode_value": mode_value, "mode_count": mode_count,
            "source_file": r["file_path"], "source_version": r["version"],
            "sha256": hashlib.sha256(stored_bytes).hexdigest(),
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{day}.f64",
        }
        checks.update(facts)
        for k, v in checks.items():
            if row.get(k) != v:
                problems.append(f"{day}: index {k}={row.get(k)!r}, expected {v!r}")
        top_share = mode_count / len(vals)
        if len(cnt) < 20 or top_share > 0.5 or len(vals) < 1000 or min(vals) < 0 or FILLV in cnt:
            problems.append(f"{day}: degenerate sample (distinct {len(cnt)}, top share {top_share:.2f})")
        sizes.append(len(stored_bytes))
        counts.append(len(vals))
        fills.append(facts["fill_values_dropped"] / facts["values_in_kept_records"])
        print(f"{day}: ok {len(vals)} values, distinct {len(cnt)}, mode share {top_share:.3f}, "
              f"fill dropped {fills[-1]:.4f}, flagged records {facts['records_flagged_dropped']}")
    if on_disk != expected_files:
        problems.append(f"sample directory mismatch: extra {sorted(on_disk - expected_files)[:5]}, "
                        f"missing {sorted(expected_files - on_disk)[:5]}")
    if len(index) != len(sizes):
        problems.append(f"index has {len(index)} rows, verified {len(sizes)} samples")
    total_vals, total_bytes = sum(counts), sum(sizes)
    if not counts or not (total_vals >= 10000 or total_bytes >= 100_000) or statistics.median(counts) < 1000:
        problems.append("acceptance floors not met")
    man = tomllib.loads((a.recipe_dir / "manifest.toml").read_text())
    ser = [s for s in man["series"] if s["id"] == SERIES_ID][0]
    if ser["sample_count"] != len(sizes) or ser["total_size_bytes"] != total_bytes:
        problems.append(f"manifest says {ser['sample_count']} samples / {ser['total_size_bytes']} bytes; "
                        f"realized {len(sizes)} / {total_bytes}")
    if problems:
        for p in problems[:50]:
            print("FAIL:", p, file=sys.stderr)
        raise SystemExit(f"verify failed with {len(problems)} problem(s)")
    print(f"verify ok: {len(sizes)} samples, {total_vals} values, {total_bytes} bytes, "
          f"median {statistics.median(counts):.0f} values/sample, "
          f"fill fraction per sample {min(fills):.4f}..{max(fills):.4f} (median {statistics.median(fills):.4f})")


if __name__ == "__main__":
    main()
