#!/usr/bin/env python3
"""Independent verification of the IMAP CoDICE-Hi ssd_energy samples.

Shares no code with codice_hi.py / cdf3.py: it carries its own small CDF v3
walker (GDR -> zVDR chain by name -> VXR tree -> VVR / GZIP CVVR via the gzip
module) and re-derives every sample from the cached daily CDFs with the same
policy, written independently:

* day kept iff epochs strictly increase, lie within the UTC day +- 600 s,
  number >= 342, first <= 00:30 UTC, last >= 23:30 UTC, no record gap > 900 s,
  and >= 1,000 events remain;
* per record (epoch order) and priority 0..5: slots [0, num_events) are events,
  slots [num_events, 10000) must all be 65535; buckets with data_quality != 0
  are dropped; event values must be <= 2047; values otherwise unchanged.

Then checks byte equality with the emitted sample, the index rows (required
fields, sizes, min/max/zero counts from the stored uint16), the drop list in
ingest_stats.json, non-degeneracy, the acceptance floors and the manifest
sample_count / total_size_bytes.
"""
from __future__ import annotations

import argparse
import calendar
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

DATASET_ID = "imap_codice_hi_direct_event_ssd_energy_u16"
SERIES_ID = "ssd_energy_u16"


class Bad(Exception):
    pass


class Drop(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class MiniCDF:
    TYPES = {8: ("q", 8), 12: ("H", 2), 33: ("q", 8)}

    def __init__(self, raw: bytes):
        self.b = raw
        if raw[:8] != bytes.fromhex("cdf300010000ffff"):
            raise Bad("not an uncompressed CDF v3 file")
        size, rtype = struct.unpack_from(">qi", raw, 8)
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

    def values(self, name: str) -> tuple:
        if name not in self.vars:
            raise Bad(f"missing variable {name}")
        dtype, maxrec, vxr, flags, nelem, dims = self.vars[name]
        code, width = self.TYPES[dtype]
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
        data = b"".join(parts)
        return struct.unpack(f"<{len(data) // width}{code}", data)


def midnight_tt(day: str) -> int:
    unix = calendar.timegm((int(day[:4]), int(day[4:6]), int(day[6:]), 0, 0, 0))
    if unix < 1483228800:
        raise Bad("only 2017+ days supported (TAI-UTC = 37 s)")
    # TT = UTC + (TAI-UTC = 37 s) + 32.184 s; TT2000 counts TT seconds from
    # 2000-01-01T12:00:00 TT (unix-style count 946728000 on the TT scale).
    return (unix - 946728000) * 10**9 + 69_184_000_000


def rederive(path: Path, day: str) -> list[int]:
    c = MiniCDF(path.read_bytes())
    ep = c.values("epoch")
    mid = midnight_tt(day)
    sec = 10**9
    if any(b <= a for a, b in zip(ep, ep[1:])):
        raise Drop("nonmonotonic_epoch")
    if ep[0] < mid - 600 * sec or ep[-1] > mid + 87000 * sec:
        raise Drop("outside_utc_day")
    if len(ep) < 342:
        raise Drop("partial_day_records")
    if ep[0] > mid + 1800 * sec or ep[-1] < mid + 84600 * sec:
        raise Drop("partial_day_span")
    if max(b - a for a, b in zip(ep, ep[1:])) > 900 * sec:
        raise Drop("partial_day_gap")
    ne = c.values("num_events")
    dq = c.values("data_quality")
    en = c.values("ssd_energy")
    if c.vars["ssd_energy"][5] != [6, 10000] or len(ne) != 6 * len(ep) or len(dq) != len(ne) \
            or len(en) != 10000 * len(ne):
        raise Bad("shape mismatch")
    out: list[int] = []
    for b, k in enumerate(ne):
        seg = en[b * 10000 : (b + 1) * 10000]
        if k > 10000 or any(x != 65535 for x in seg[k:]):
            raise Bad(f"bucket {b}: bad fill structure")
        if dq[b]:
            continue
        ev = seg[:k]
        if ev and max(ev) > 2047:
            raise Bad(f"bucket {b}: value above 2047")
        out.extend(ev)
    if len(out) < 1000:
        raise Drop("too_few_events")
    return out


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
    for r in sources:
        day = r["day"]
        f = a.downloads / "days" / os.path.basename(r["file_path"])
        try:
            vals = rederive(f, day)
        except Drop as exc:
            if recorded_drops.get(day) != exc.reason or day in index:
                problems.append(f"{day}: verify drops ({exc.reason}) but build recorded {recorded_drops.get(day)}")
            print(f"{day}: dropped by policy ({exc.reason}), consistent with build")
            continue
        if day not in index:
            problems.append(f"{day}: verify keeps the day but it has no index row")
            continue
        row = index[day]
        payload = struct.pack(f"<{len(vals)}H", *vals)
        sample = a.data_root / row["sample_path"]
        expected_files.add(sample.name)
        got = sample.read_bytes()
        if got != payload:
            problems.append(f"{day}: sample bytes differ from re-derivation")
            continue
        cnt = Counter(vals)
        checks = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 16,
            "endianness": "little", "element_size_bytes": 2, "sample_size_bytes": len(payload),
            "value_count": len(vals), "min": min(vals), "max": max(vals), "zero_count": cnt[0],
            "code_2047_count": cnt[2047], "distinct": len(cnt), "source_file": r["file_path"],
            "source_version": r["version"], "sha256": hashlib.sha256(payload).hexdigest(),
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{day}.u16",
        }
        for k, v in checks.items():
            if row.get(k) != v:
                problems.append(f"{day}: index {k}={row.get(k)!r}, expected {v!r}")
        top_share = cnt.most_common(1)[0][1] / len(vals)
        if len(cnt) < 500 or top_share > 0.5 or len(vals) < 1000:
            problems.append(f"{day}: degenerate sample (distinct {len(cnt)}, top share {top_share:.2f})")
        sizes.append(len(payload))
        counts.append(len(vals))
        print(f"{day}: ok {len(vals)} values, distinct {len(cnt)}, zero share {cnt[0] / len(vals):.4f}")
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
        for p in problems:
            print("FAIL:", p, file=sys.stderr)
        raise SystemExit(f"verify failed with {len(problems)} problem(s)")
    print(f"verify ok: {len(sizes)} samples, {total_vals} values, {total_bytes} bytes, "
          f"median {statistics.median(counts):.0f} values/sample")


if __name__ == "__main__":
    main()
