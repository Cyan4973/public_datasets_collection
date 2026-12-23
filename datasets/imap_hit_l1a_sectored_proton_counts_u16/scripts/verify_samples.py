#!/usr/bin/env python3
"""Independent verification of the IMAP HIT H sectored-count samples.

Shares no code with hit_sectored.py / cdf3.py: it carries its own small CDF v3
walker (GDR -> zVDR chain by name -> VXR tree -> VVR / GZIP CVVR via the gzip
module) and re-derives every sample from the cached daily CDFs with the same
policy, written independently:

* every pinned day must decode (no day-drop policy);
* epochs strictly increase and lie within the UTC day +- 600 s;
  each epoch step is k >= 1 whole minutes (+- 5 s) and hdr_minute_cnt moves
  by k modulo 240 (telemetry gaps stay gaps, nothing is filled in);
* for each record (epoch order) with s = hdr_minute_cnt % 10: if s < 3 the H
  slot s of h_sectored_counts [3, 15, 8] must be fully non-fill, equal the raw
  sectorates row, and lie in 0..8191, and is emitted; every other H slot must
  be entirely -2**63 (CDF_INT8 FILLVAL);
* 1..432 emitted blocks per day (432 when the day has no gap);
* hdr_dynamic_threshold_state of each emitted block (never 255) forms the
  auxiliary uint8 sample.

Then checks byte equality of both series with the emitted samples, the index
rows (required fields, sizes, min/max/zero/distinct from the stored uint16),
non-degeneracy at family level (constant samples, distinct values, both
intensity regimes present), the acceptance floors and the manifest
sample_count / total_size_bytes of both series.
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

DATASET_ID = "imap_hit_l1a_sectored_proton_counts_u16"
SERIES_ID = "h_sectored_counts_u16"
AUX_ID = "dynamic_threshold_state_u8"
I8_FILL = -9223372036854775808


class Bad(Exception):
    pass


class MiniCDF:
    TYPES = {8: ("q", 8), 11: ("B", 1), 33: ("q", 8)}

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

    def values(self, name: str, dtype_want: int, dims_want: list[int]) -> tuple:
        if name not in self.vars:
            raise Bad(f"missing variable {name}")
        dtype, maxrec, vxr, nelem, dims = self.vars[name]
        if dtype != dtype_want or dims != dims_want or nelem != 1:
            raise Bad(f"{name}: type {dtype} dims {dims}, expected {dtype_want} {dims_want}")
        code, width = self.TYPES[dtype]
        per = 1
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
    # TT = UTC + 37 s + 32.184 s; TT2000 counts TT ns from 2000-01-01T12:00:00 TT.
    return (unix - 946728000) * 10**9 + 69_184_000_000


def rederive(raw: bytes, day: str) -> tuple[list[int], bytes]:
    c = MiniCDF(raw)
    ep = c.values("epoch", 33, [])
    mc = c.values("hdr_minute_cnt", 8, [])
    th = c.values("hdr_dynamic_threshold_state", 11, [])
    hs = c.values("h_sectored_counts", 8, [3, 15, 8])
    sr = c.values("sectorates", 8, [15, 8])
    n = len(ep)
    if not (len(mc) == len(th) == n and len(hs) == 360 * n and len(sr) == 120 * n):
        raise Bad("record counts differ")
    mid, sec = midnight_tt(day), 10**9
    if any(b <= a for a, b in zip(ep, ep[1:])):
        raise Bad("epochs not increasing")
    if ep[0] < mid - 600 * sec or ep[-1] > mid + 87000 * sec:
        raise Bad("epochs outside the UTC day")
    if not all(0 <= m < 240 for m in mc):
        raise Bad("minute counter outside 0..239")
    for i in range(1, n):
        q, rem = divmod(ep[i] - ep[i - 1], 60 * sec)
        if rem > 30 * sec:
            q, rem = q + 1, rem - 60 * sec
        if q < 1 or abs(rem) > 5 * sec:
            raise Bad(f"record {i}: epoch step is not a whole number of minutes")
        if (mc[i] - mc[i - 1] - q) % 240:
            raise Bad(f"record {i}: minute counter step disagrees with epoch step of {q} min")
    out: list[int] = []
    aux = bytearray()
    seq: list[int] = []
    for r in range(n):
        slot = mc[r] % 10
        rec = hs[360 * r : 360 * (r + 1)]
        for e in range(3):
            part = rec[120 * e : 120 * (e + 1)]
            if e != slot:
                if any(x != I8_FILL for x in part):
                    raise Bad(f"record {r}: H slot {e} not fill (minute slot {slot})")
                continue
            if any(x < 0 or x > 8191 for x in part):
                raise Bad(f"record {r}: value outside 0..8191 (fill or beyond identity range)")
            if tuple(part) != tuple(sr[120 * r : 120 * (r + 1)]):
                raise Bad(f"record {r}: H block != sectorates")
            if th[r] == 255:
                raise Bad(f"record {r}: dynamic threshold fill")
            out.extend(part)
            aux.append(th[r])
            seq.append(e)
    if not 1 <= len(seq) <= 432:
        raise Bad(f"{len(seq)} H blocks, expected 1..432")
    if n == 1440 and seq != [i % 3 for i in range(432)]:
        raise Bad("gap-free day without the cyclic energy-range sequence")
    return out, bytes(aux)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--downloads", required=True, type=Path)
    ap.add_argument("--recipe-dir", required=True, type=Path)
    ap.add_argument("--data-root", required=True, type=Path)
    a = ap.parse_args()
    with open(a.recipe_dir / "sources.tsv", encoding="utf-8") as fh:
        hdr = fh.readline().rstrip("\n").split("\t")
        sources = [dict(zip(hdr, l.rstrip("\n").split("\t"))) for l in fh]
    index: dict[tuple[str, str], dict] = {}
    for line in open(a.data_root / "index" / DATASET_ID / "samples.jsonl", encoding="utf-8"):
        row = json.loads(line)
        key = (row["series_id"], row["day"])
        if key in index:
            raise SystemExit(f"duplicate index row {key}")
        index[key] = row
    problems: list[str] = []
    prim_dir = a.data_root / "samples" / DATASET_ID / SERIES_ID
    aux_dir = a.data_root / "samples" / DATASET_ID / AUX_ID
    want_prim, want_aux = set(), set()
    sizes, counts, aux_sizes = [], [], []
    family = Counter()
    constant, quiet, active = 0, 0, 0
    for r in sources:
        day = r["day"]
        f = a.downloads / "days" / os.path.basename(r["file_path"])
        try:
            vals, aux = rederive(f.read_bytes(), day)
        except (Bad, struct.error, OSError, ValueError, EOFError) as exc:
            problems.append(f"{day}: re-derivation failed: {exc}")
            continue
        payload = struct.pack(f"<{len(vals)}H", *vals)
        prow, arow = index.get((SERIES_ID, day)), index.get((AUX_ID, day))
        if prow is None or arow is None:
            problems.append(f"{day}: missing index row(s)")
            continue
        want_prim.add(f"{day}.u16")
        want_aux.add(f"{day}.u8")
        if (a.data_root / prow["sample_path"]).read_bytes() != payload:
            problems.append(f"{day}: primary sample bytes differ from re-derivation")
            continue
        if (a.data_root / arow["sample_path"]).read_bytes() != aux:
            problems.append(f"{day}: auxiliary sample bytes differ from re-derivation")
            continue
        cnt = Counter(vals)
        checks = {
            "dataset_id": DATASET_ID, "numeric_kind": "uint", "bit_width": 16, "endianness": "little",
            "element_size_bytes": 2, "sample_size_bytes": len(payload), "value_count": len(vals),
            "min": min(vals), "max": max(vals), "zero_count": cnt[0], "distinct": len(cnt),
            "source_file": r["file_path"], "source_version": r["version"],
            "sha256": hashlib.sha256(payload).hexdigest(), "h_blocks": len(vals) // 120,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{day}.u16",
        }
        for k, v in checks.items():
            if prow.get(k) != v:
                problems.append(f"{day}: index {k}={prow.get(k)!r}, expected {v!r}")
        achecks = {
            "dataset_id": DATASET_ID, "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
            "element_size_bytes": 1, "sample_size_bytes": len(aux), "value_count": len(aux),
            "sha256": hashlib.sha256(aux).hexdigest(),
            "sample_path": f"samples/{DATASET_ID}/{AUX_ID}/{day}.u8",
        }
        for k, v in achecks.items():
            if arow.get(k) != v:
                problems.append(f"{day}: aux index {k}={arow.get(k)!r}, expected {v!r}")
        if len(cnt) == 1:
            constant += 1
        if cnt.most_common(1)[0][1] / len(vals) >= 0.8:
            quiet += 1
        if max(vals) >= 256:
            active += 1
        family.update(cnt)
        sizes.append(len(payload))
        counts.append(len(vals))
        aux_sizes.append(len(aux))
        print(f"{day}: ok max {max(vals)}, distinct {len(cnt)}, zero share {cnt[0] / len(vals):.4f}, "
              f"dts1 blocks {aux.count(1)}")
    if {p.name for p in prim_dir.glob("*")} != want_prim:
        problems.append("primary sample directory holds unexpected or missing files")
    if {p.name for p in aux_dir.glob("*")} != want_aux:
        problems.append("auxiliary sample directory holds unexpected or missing files")
    if len(index) != 2 * len(sizes):
        problems.append(f"index has {len(index)} rows, verified {len(sizes)} days x 2 series")
    n = len(sizes)
    # Family-level non-degeneracy (quiet days are legitimately sparse and stay in).
    if n and (constant > n // 10 or len(family) < 500 or active == 0 or quiet == n):
        problems.append(f"degenerate family: {constant} constant samples, {len(family)} distinct values, "
                        f"{active} days with max >= 256, {quiet} days with a >= 80% mode")
    total_vals, total_bytes = sum(counts), sum(sizes)
    if not counts or not (total_vals >= 10000 or total_bytes >= 100_000) or statistics.median(counts) < 1000:
        problems.append("acceptance floors not met")
    man = tomllib.loads((a.recipe_dir / "manifest.toml").read_text())
    for sid, cnt_, tot in ((SERIES_ID, n, total_bytes), (AUX_ID, len(aux_sizes), sum(aux_sizes))):
        ser = [s for s in man["series"] if s["id"] == sid][0]
        if ser["sample_count"] != cnt_ or ser["total_size_bytes"] != tot:
            problems.append(f"manifest {sid}: {ser['sample_count']} samples / {ser['total_size_bytes']} bytes; "
                            f"realized {cnt_} / {tot}")
    if problems:
        for p in problems:
            print("FAIL:", p, file=sys.stderr)
        raise SystemExit(f"verify failed with {len(problems)} problem(s)")
    print(f"verify ok: {n} samples, {total_vals} values, {total_bytes} bytes, family distinct {len(family)}, "
          f"{active} days max >= 256, {quiet} days with a >= 80% mode, {constant} constant days")


if __name__ == "__main__":
    main()
