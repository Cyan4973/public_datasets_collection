#!/usr/bin/env python3
"""Independent verification of the IMAP IDEX TOF_High uint16 waveform samples.

Shares no code with idex.py / cdf3.py: it carries its own small CDF v3 walker
(GDR -> zVDR chain by name -> VXR tree -> VVR / GZIP CVVR via the gzip module)
and re-derives every sample from the cached sci-10days CDFs with the same
policy, written independently:

* record kept iff science_event_flag == 1, pulser_flag == 0 and
  noise_capture_flag == 0 (all three flags must be 0/1, else fatal);
* kept records whose epoch lies outside [start_date 00:00 UTC, +10 days) are
  dropped and counted; constant waveforms are dropped and counted;
* kept waveforms (8189 CDF_INT8 values) must lie in 0..1023 (no FILLVAL),
  else fatal; values are written unchanged as little-endian uint16.

Then checks byte equality with every emitted sample, the index rows (required
fields, sizes, min/max/distinct/1023 counts from the stored uint16, flags,
epoch), the per-file counts in ingest_stats.json, epoch uniqueness across
files, non-degeneracy, the acceptance floors and the manifest sample_count /
total_size_bytes.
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

DATASET_ID = "imap_idex_l1a_tof_high_waveform_u16"
SERIES_ID = "tof_high_u16"
WAVE = 8189


class Bad(Exception):
    pass


class MiniCDF:
    TYPES = {8: ("q", 8), 11: ("B", 1), 33: ("q", 8)}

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
            if hops > 5000 or struct.unpack_from(">i", raw, off + 8)[0] != 8:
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

    def values(self, name: str) -> tuple:
        if name not in self.vars:
            raise Bad(f"missing variable {name}")
        dtype, maxrec, vxr, nelem, dims = self.vars[name]
        if dtype not in self.TYPES:
            raise Bad(f"{name}: unexpected data type {dtype}")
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
        raise Bad("only 2017+ dates supported (TAI-UTC = 37 s)")
    # TT = UTC + (TAI-UTC = 37 s) + 32.184 s; TT2000 counts TT seconds from
    # 2000-01-01T12:00:00 TT (unix-style count 946728000 on the TT scale).
    return (unix - 946728000) * 10**9 + 69_184_000_000


def rederive(path: Path, day: str) -> tuple[list[tuple], dict]:
    """Return ([(record, epoch, dust_hit, tof_high_sat, values)], counts)."""
    c = MiniCDF(path.read_bytes())
    if c.vars.get("TOF_High", (None,) * 5)[4] != [WAVE]:
        raise Bad("TOF_High is not [8189]")
    ep = c.values("epoch")
    n = len(ep)
    fl = {}
    for name in ("science_event_flag", "pulser_flag", "noise_capture_flag", "dust_hit_flag",
                 "tof_high_saturation_flag"):
        v = c.values(name)
        if len(v) != n or any(x not in (0, 1) for x in v):
            raise Bad(f"{name}: wrong length or non-0/1 value")
        fl[name] = v
    tof = c.values("TOF_High")
    if len(tof) != n * WAVE:
        raise Bad("TOF_High length mismatch")
    lo_t = midnight_tt(day)
    hi_t = lo_t + 864000 * 10**9
    out, counts = [], Counter()
    counts["records"] = n
    for r in range(n):
        if fl["science_event_flag"][r] != 1 or fl["pulser_flag"][r] or fl["noise_capture_flag"][r]:
            continue
        if ep[r] < lo_t or ep[r] >= hi_t:
            counts["dropped_outside_window"] += 1
            continue
        w = tof[r * WAVE : (r + 1) * WAVE]
        if any(x < 0 or x > 1023 for x in w):
            raise Bad(f"record {r}: TOF_High value outside 0..1023 (or FILLVAL)")
        if len(set(w)) == 1:
            counts["dropped_constant"] += 1
            continue
        out.append((r, ep[r], fl["dust_hit_flag"][r], fl["tof_high_saturation_flag"][r], w))
    counts["kept"] = len(out)
    return out, dict(counts)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--downloads", required=True, type=Path)
    ap.add_argument("--recipe-dir", required=True, type=Path)
    ap.add_argument("--data-root", required=True, type=Path)
    a = ap.parse_args()
    with open(a.recipe_dir / "sources.tsv", encoding="utf-8") as fh:
        hdr = fh.readline().rstrip("\n").split("\t")
        sources = [dict(zip(hdr, l.rstrip("\n").split("\t"))) for l in fh]
    index = {}
    for line in open(a.data_root / "index" / DATASET_ID / "samples.jsonl", encoding="utf-8"):
        row = json.loads(line)
        index[row["sample_path"]] = row
    stats = json.loads((a.data_root / "filtered" / DATASET_ID / "ingest_stats.json").read_text())
    file_stats = {p["start_date"]: p for p in stats["per_file"]}
    sample_dir = a.data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = {p.name for p in sample_dir.glob("*")}
    expected, problems, sizes, epochs = set(), [], [], set()
    for src in sources:
        day = src["start_date"]
        f = a.downloads / "files" / os.path.basename(src["file_path"])
        if f.stat().st_size != int(src["size_bytes"]):
            problems.append(f"{day}: local size differs from sources.tsv")
            continue
        events, counts = rederive(f, day)
        fs = file_stats.get(day, {})
        for k in ("records", "kept", "dropped_outside_window", "dropped_constant"):
            if fs.get(k, 0) != counts.get(k, 0):
                problems.append(f"{day}: ingest_stats {k}={fs.get(k)!r}, verify {counts.get(k, 0)}")
        for rec, epoch, dust, sat, w in events:
            if epoch in epochs:
                problems.append(f"{day} record {rec}: duplicate epoch across files")
            epochs.add(epoch)
            rel = f"samples/{DATASET_ID}/{SERIES_ID}/{day}_r{rec:04d}.u16"
            expected.add(os.path.basename(rel))
            payload = struct.pack(f"<{WAVE}H", *w)
            p = a.data_root / rel
            if not p.is_file() or p.read_bytes() != payload:
                problems.append(f"{rel}: sample missing or bytes differ from re-derivation")
                continue
            stored = struct.unpack(f"<{WAVE}H", p.read_bytes())
            cnt = Counter(stored)
            row = index.get(rel)
            if row is None:
                problems.append(f"{rel}: no index row")
                continue
            want = {
                "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 16,
                "endianness": "little", "element_size_bytes": 2, "sample_size_bytes": 2 * WAVE,
                "value_count": WAVE, "min": min(stored), "max": max(stored), "distinct": len(cnt),
                "count_1023": cnt[1023], "mode_share": round(cnt.most_common(1)[0][1] / WAVE, 6),
                "start_date": day, "source_file": src["file_path"], "source_version": src["version"],
                "record_index": rec, "epoch_tt2000": epoch, "dust_hit_flag": dust,
                "tof_high_saturation_flag": sat, "sha256": hashlib.sha256(payload).hexdigest(),
            }
            for k, v in want.items():
                if row.get(k) != v:
                    problems.append(f"{rel}: index {k}={row.get(k)!r}, expected {v!r}")
            if len(cnt) < 2 or cnt.most_common(1)[0][1] / WAVE > 0.5:
                problems.append(f"{rel}: degenerate waveform (distinct {len(cnt)})")
            sizes.append(len(payload))
        print(f"{day}: {counts['records']} records -> {counts['kept']} kept science events verified")
    if on_disk != expected:
        problems.append(f"sample directory mismatch: extra {sorted(on_disk - expected)[:5]}, "
                        f"missing {sorted(expected - on_disk)[:5]}")
    if len(index) != len(expected):
        problems.append(f"index has {len(index)} rows, re-derived {len(expected)} samples")
    total_bytes = sum(sizes)
    total_vals = total_bytes // 2
    if not sizes or not (total_vals >= 10000 or total_bytes >= 100_000) or statistics.median(sizes) // 2 < 1000:
        problems.append("acceptance floors not met")
    all_distinct = set()
    for rel in list(index)[:: max(1, len(index) // 50)]:
        all_distinct.update(struct.unpack(f"<{WAVE}H", (a.data_root / rel).read_bytes()))
    if len(all_distinct) < 200:
        problems.append(f"series looks degenerate: only {len(all_distinct)} distinct values in a 50-sample spread")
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
          f"{len(all_distinct)} distinct values in a spread of samples")


if __name__ == "__main__":
    main()
