#!/usr/bin/env python3
"""Independent verification of the IMAP GLOWS spin-angle histogram u8 samples.

Shares no code with glows_hist.py / cdf3.py: it carries its own small CDF v3
walker (GDR -> zVDR chain by name -> VXR tree -> VVR / GZIP CVVR via the gzip
module) and re-derives every sample from the cached pointing CDFs with the same
policy, written independently:

* a histogram block (record) is kept iff is_generated_on_ground == 0,
  number_of_bins_per_histogram == 3600, number_of_spins_per_block == 8,
  flags_set_onboard has no bit outside {5 DE non-monotonic, 6 night} (bit 4
  is_overexposed drops the block: its counters wrapped modulo 256), the 3600 bins sum to number_of_events, and hv_voltage_average is
  within 8 encoded units of the most frequent value among the blocks passing
  the earlier tests (ties -> smallest);
* a kept bin above 255 is fatal;
* a pointing yields a sample iff that modal HV is >= 1600, >= 200 blocks are
  kept and zeros are <= 0.1% of the kept bins.

Then checks byte equality with the emitted sample, the index rows (required
fields, sizes, min/max/zero/distinct/255 counts from the stored uint8),
the drop list in ingest_stats.json, non-degeneracy, the acceptance floors and
the manifest sample_count / total_size_bytes.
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

DATASET_ID = "imap_glows_l1a_spin_angle_lyman_alpha_histogram_counts_u8"
SERIES_ID = "lyman_alpha_spin_angle_histogram_counts_u8"
BINS = 3600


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

    def values(self, name: str) -> list:
        if name not in self.vars:
            raise Bad(f"missing variable {name}")
        dtype, maxrec, vxr, nelem, dims = self.vars[name]
        if dtype not in self.TYPES:
            raise Bad(f"{name}: unexpected data type {dtype}")
        code, width = self.TYPES[dtype]
        per = nelem * width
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
        data = b"".join(parts)
        return [x[0] for x in struct.iter_unpack(f"<{code}", data)]


def rederive(path: Path) -> bytes:
    c = MiniCDF(path.read_bytes())
    dtype, _m, _v, _n, dims = c.vars.get("histogram", (None, 0, 0, 0, []))
    if dtype != 12 or dims != [BINS]:
        raise Bad(f"histogram layout {dtype} {dims}")
    h = c.values("histogram")
    ground = c.values("is_generated_on_ground")
    nbins = c.values("number_of_bins_per_histogram")
    spins = c.values("number_of_spins_per_block")
    flags = c.values("flags_set_onboard")
    events = c.values("number_of_events")
    hv = c.values("hv_voltage_average")
    nrec = len(h) // BINS
    if len(h) != nrec * BINS or not (len(ground) == len(nbins) == len(spins) == len(flags) == len(events)
                                     == len(hv) == nrec):
        raise Bad("variable record counts differ")
    allowed = 0b11 << 5
    passing = [r for r in range(nrec)
               if ground[r] == 0 and nbins[r] == BINS and spins[r] == 8 and (flags[r] | allowed) == allowed
               and sum(h[r * BINS:(r + 1) * BINS]) == events[r]]
    if not passing:
        raise Drop("too_few_blocks")
    tally = Counter(hv[r] for r in passing)
    best = sorted(tally.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
    kept = [r for r in passing if best - 8 <= hv[r] <= best + 8]
    vals = []
    for r in kept:
        blk = h[r * BINS:(r + 1) * BINS]
        if any(v > 255 for v in blk):
            raise Bad(f"record {r}: bin value above 255")
        vals.extend(blk)
    if best < 1600:
        raise Drop("commissioning_hv")
    if len(kept) < 200:
        raise Drop("too_few_blocks")
    if vals.count(0) * 1000 > len(vals):
        raise Drop("zero_fraction")
    return struct.pack(f"<{len(vals)}B", *vals)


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
        index[row["repointing"]] = row
    stats = json.loads((a.data_root / "filtered" / DATASET_ID / "ingest_stats.json").read_text())
    recorded_drops = {d["repointing"]: d["reason"] for d in stats["dropped_pointings"]}
    sample_dir = a.data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = {p.name for p in sample_dir.glob("*")}
    expected_files = set()
    sizes, problems = [], []
    pooled = Counter()
    for r in sources:
        rp, day = r["repointing"], r["start_date"]
        f = a.downloads / "pointings" / os.path.basename(r["file_path"])
        try:
            payload = rederive(f)
        except Drop as exc:
            if recorded_drops.get(rp) != exc.reason or rp in index:
                problems.append(f"{rp}: verify drops ({exc.reason}) but build recorded {recorded_drops.get(rp)}")
            print(f"{rp}: dropped by policy ({exc.reason}), consistent with build")
            continue
        if rp not in index:
            problems.append(f"{rp}: verify keeps the pointing but it has no index row")
            continue
        row = index[rp]
        name = f"{day}-repoint{rp}.u8"
        sample = a.data_root / row["sample_path"]
        expected_files.add(sample.name)
        stored = sample.read_bytes()
        if stored != payload:
            problems.append(f"{rp}: sample bytes differ from re-derivation")
            continue
        cnt = Counter(stored)          # statistics from the stored uint8 bytes
        pooled.update(cnt)
        checks = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 8,
            "endianness": "little", "element_size_bytes": 1, "sample_size_bytes": len(stored),
            "value_count": len(stored), "kept_blocks": len(stored) // BINS,
            "min": min(cnt), "max": max(cnt), "zero_count": cnt.get(0, 0), "count_255": cnt.get(255, 0),
            "distinct": len(cnt), "source_file": r["file_path"], "source_version": r["version"],
            "start_date": day, "sha256": hashlib.sha256(stored).hexdigest(),
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
        }
        for k, v in checks.items():
            if row.get(k) != v:
                problems.append(f"{rp}: index {k}={row.get(k)!r}, expected {v!r}")
        if len(stored) % BINS:
            problems.append(f"{rp}: sample is not a whole number of 3600-bin blocks")
        top_share = cnt.most_common(1)[0][1] / len(stored)
        mean = sum(k * v for k, v in cnt.items()) / len(stored)
        # A Poisson-scattered helioglow profile spreads over tens of count levels
        # with a mean of tens of counts; reject flat, near-constant or tiny-count streams.
        if len(cnt) < 30 or top_share > 0.10 or max(cnt) < 50 or mean < 10:
            problems.append(f"{rp}: degenerate sample (distinct {len(cnt)}, top share {top_share:.4f}, "
                            f"max {max(cnt)}, mean {mean:.1f})")
        sizes.append(len(stored))
        print(f"{rp} ({day}): ok {len(stored)} values ({len(stored) // BINS} blocks), mean {mean:.1f}, "
              f"distinct {len(cnt)}, max {max(cnt)}")
    if on_disk != expected_files:
        problems.append(f"sample directory mismatch: extra {sorted(on_disk - expected_files)[:5]}, "
                        f"missing {sorted(expected_files - on_disk)[:5]}")
    if len(index) != len(sizes):
        problems.append(f"index has {len(index)} rows, verified {len(sizes)} samples")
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
          f"values/sample")


if __name__ == "__main__":
    main()
