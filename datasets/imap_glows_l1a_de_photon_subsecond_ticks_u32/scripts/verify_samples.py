#!/usr/bin/env python3
"""Independent verification of the IMAP GLOWS photon sub-second tick samples.

Shares no code with glows_de.py / cdf3.py: it carries its own small CDF v3
walker (GDR -> zVDR chain by name -> VXR tree -> VVR / GZIP CVVR via the gzip
module) and re-derives every sample from the cached pointing CDFs with the same
policy, written independently:

* per record: strip the trailing run of padding rows (all four components 0.0,
  or all FILLVAL 4294967295.0, or all NaN);
* drop the record if it is empty, if any of hv_test_in_progress /
  pulse_test_in_progress / memory_error_detected is nonzero or
  glows_time_on_pps_valid is not 1, if any remaining row is padding-like or
  holds NaN / FILLVAL, if any event's seconds is neither P nor P + 1
  (P = glows_sclk_last_pps), or if (seconds, subseconds) decreases;
* in kept records every subseconds must be an integer in [0, 2,000,000);
* keep the pointing iff >= 90% of records are kept and >= 100,000 events remain.

Then checks byte equality with the emitted sample, the index rows (required
fields, sizes, min/max/zero/distinct/decrease counts from the stored uint32),
the drop list in ingest_stats.json, non-degeneracy, the acceptance floors and
the manifest sample_count / total_size_bytes.
"""
from __future__ import annotations

import argparse
import array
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

DATASET_ID = "imap_glows_l1a_de_photon_subsecond_ticks_u32"
SERIES_ID = "photon_subsecond_ticks_u32"
FILL = 4294967295.0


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

    def record_size(self, name: str) -> int:
        dtype, _maxrec, _vxr, nelem, dims = self.vars[name]
        per = nelem * self.TYPES[dtype][1]
        for d in dims:
            per *= d
        return per

    def blocks(self, name: str):
        """Yield (first, last, bytes) per leaf, contiguous from record 0."""
        if name not in self.vars:
            raise Bad(f"missing variable {name}")
        _dtype, maxrec, vxr, _nelem, _dims = self.vars[name]
        per = self.record_size(name)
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
            yield first, last, data
            nextrec = last + 1
        if nextrec != maxrec + 1:
            raise Bad(f"{name}: {nextrec} records, MaxRec+1={maxrec + 1}")

    def values(self, name: str) -> tuple:
        code = self.TYPES[self.vars[name][0]][0]
        data = b"".join(d for _f, _l, d in self.blocks(name))
        return tuple(x[0] for x in struct.iter_unpack(f"<{code}", data))


def padrow(row) -> bool:
    return all(v == 0.0 for v in row) or all(v == FILL for v in row) or all(math.isnan(v) for v in row)


def rederive(path: Path) -> array.array:
    c = MiniCDF(path.read_bytes())
    dtype, _maxrec, _vxr, _nelem, dims = c.vars["direct_events"]
    if dtype != 45 or len(dims) != 2 or dims[1] != 4:
        raise Bad(f"direct_events layout {dtype} {dims}")
    pps = c.values("glows_sclk_last_pps")
    bad_flag = [any(t) for t in zip(c.values("hv_test_in_progress"), c.values("pulse_test_in_progress"),
                                     c.values("memory_error_detected"))]
    pps_ok = [v == 1 for v in c.values("glows_time_on_pps_valid")]
    nrec = len(pps)
    if not (len(bad_flag) == len(pps_ok) == nrec):
        raise Bad("support variable lengths differ")
    out = array.array("I")
    kept = 0
    seen = 0
    for first, last, data in c.blocks("direct_events"):
        rows_all = list(struct.iter_unpack("<4d", data))
        width = dims[0]
        for r in range(first, last + 1):
            seen += 1
            rows = rows_all[(r - first) * width : (r - first + 1) * width]
            while rows and padrow(rows[-1]):
                rows.pop()
            if not rows or bad_flag[r] or not pps_ok[r]:
                continue
            p = pps[r]
            if p != math.floor(p):
                continue
            ok = True
            for j, row in enumerate(rows):
                if padrow(row) or any(math.isnan(v) or v == FILL for v in row):
                    ok = False
                    break
                if row[0] not in (p, p + 1):
                    ok = False
                    break
                if j and (row[0], row[1]) < (rows[j - 1][0], rows[j - 1][1]):
                    ok = False
                    break
            if not ok:
                continue
            for row in rows:
                v = row[1]
                if v != math.floor(v) or not 0 <= v <= 1_999_999:
                    raise Bad(f"record {r}: subseconds {v!r} out of range")
                out.append(int(v))
            kept += 1
    if seen != nrec:
        raise Bad("direct_events record count differs from support variables")
    if kept * 10 < 9 * nrec:
        raise Drop("low_valid_record_fraction")
    if len(out) < 100_000:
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
        index[row["repointing"]] = row
    stats = json.loads((a.data_root / "filtered" / DATASET_ID / "ingest_stats.json").read_text())
    recorded_drops = {d["repointing"]: d["reason"] for d in stats["dropped_pointings"]}
    sample_dir = a.data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = {p.name for p in sample_dir.glob("*")}
    expected_files = set()
    sizes, counts, problems = [], [], []
    for r in sources:
        rp, day = r["repointing"], r["start_date"]
        f = a.downloads / "pointings" / os.path.basename(r["file_path"])
        try:
            vals = rederive(f)
        except Drop as exc:
            if recorded_drops.get(rp) != exc.reason or rp in index:
                problems.append(f"{rp}: verify drops ({exc.reason}) but build recorded {recorded_drops.get(rp)}")
            print(f"{rp}: dropped by policy ({exc.reason}), consistent with build")
            continue
        if rp not in index:
            problems.append(f"{rp}: verify keeps the pointing but it has no index row")
            continue
        row = index[rp]
        le = array.array("I", vals)
        if sys.byteorder != "little":
            le.byteswap()
        payload = le.tobytes()
        del le
        name = f"{day}-repoint{rp}.u32"
        sample = a.data_root / row["sample_path"]
        expected_files.add(sample.name)
        if sample.read_bytes() != payload:
            problems.append(f"{rp}: sample bytes differ from re-derivation")
            continue
        cnt = Counter(vals)
        decreases = sum(1 for i in range(1, len(vals)) if vals[i] < vals[i - 1])
        checks = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 32,
            "endianness": "little", "element_size_bytes": 4, "sample_size_bytes": len(payload),
            "value_count": len(vals), "min": min(vals), "max": max(vals), "zero_count": cnt[0],
            "distinct": len(cnt), "decrease_count": decreases, "source_file": r["file_path"],
            "source_version": r["version"], "start_date": day,
            "sha256": hashlib.sha256(payload).hexdigest(),
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
        }
        for k, v in checks.items():
            if row.get(k) != v:
                problems.append(f"{rp}: index {k}={row.get(k)!r}, expected {v!r}")
        top_share = cnt.most_common(1)[0][1] / len(vals)
        # A sub-second clock stream must spread over the 2 MHz lattice, use the
        # upper bits (max well above 2^20) and reset roughly once per PPS record.
        if len(cnt) < 100_000 or top_share > 0.01 or max(vals) < 1_900_000 or decreases < 100:
            problems.append(f"{rp}: degenerate sample (distinct {len(cnt)}, top share {top_share:.4f}, "
                            f"max {max(vals)}, decreases {decreases})")
        sizes.append(len(payload))
        counts.append(len(vals))
        print(f"{rp} ({day}): ok {len(vals)} values, distinct {len(cnt)}, decreases {decreases}")
    if on_disk != expected_files:
        problems.append(f"sample directory mismatch: extra {sorted(on_disk - expected_files)[:5]}, "
                        f"missing {sorted(expected_files - on_disk)[:5]}")
    if len(index) != len(sizes):
        problems.append(f"index has {len(index)} rows, verified {len(sizes)} samples")
    total_vals, total_bytes = sum(counts), sum(sizes)
    if not counts or not (total_vals >= 10000 or total_bytes >= 100_000) or statistics.median(counts) < 1000:
        problems.append("acceptance floors not met")
    if total_bytes > 1_000_000_000:
        problems.append("primary output exceeds 1 GB")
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
