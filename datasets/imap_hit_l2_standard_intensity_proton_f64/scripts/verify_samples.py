#!/usr/bin/env python3
"""Independent verification of the IMAP HIT L2 proton standard-intensity samples.

Shares no code with hit_l2.py / cdf3.py: it carries its own small CDF v3
walker (GDR -> zVDR chain by name -> VXR tree with VXRnext links and nested
VXRs -> VVR / GZIP CVVR via the gzip module) and re-derives every sample from
the cached daily CDFs with the same policy, written independently:

* epoch (CDF_TIME_TT2000 scalar) strictly increasing, inside the UTC day
  +- 600 s, same record count as h_standard_intensity (CDF_DOUBLE [12]);
* h_stat_uncert_plus (CDF_DOUBLE [12]) has the same record count;
* a one-minute record is kept iff all 12 doubles are finite, != -1e31
  (FILLVAL), >= 0 and <= 1e10 (VALIDMAX) and no bin whose value is exactly 0
  has h_stat_uncert_plus above 1.5x the nominal zero-count uncertainty of
  that bin (reduced-livetime / non-collection minute); otherwise the whole
  record is dropped; zeros with nominal uncertainty are kept. The modal
  zero-count uncertainty of the kept records must equal the pinned nominal
  values within 0.5% per bin;
* a day with no kept record has no sample; a day whose kept values are all
  exactly zero (secondary guard, not expected to fire) has no sample; every
  other pinned day has one.

Then checks byte equality of the primary (float64) and auxiliary (int64
epoch) samples, the index rows (required fields, sizes, sha256, min/max /
zero_count / distinct computed from the STORED float64), family-level
non-degeneracy (no constant sample, <= 10% of days with a >= 99% mode, >= 500
distinct values family-wide, not every day >= 80% one value), the acceptance
floors and the manifest sample_count / total_size_bytes of both series.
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

DATASET_ID = "imap_hit_l2_standard_intensity_proton_f64"
SERIES_ID = "h_standard_intensity_f64"
AUX_ID = "epoch_tt2000_i64"
FILL = -1e31
VMAX = 1e10
# Nominal (full-livetime) zero-count plus-uncertainty per H energy bin.
ZERO_SIGMA = [0.024411208589715787, 0.01937677187915303, 0.019340691644726793, 0.048326219308826676,
              0.04818737012975114, 0.03858246078917043, 0.038470499824246884, 0.009606485363487365,
              0.004806012110981649, 0.0059136807459591574, 0.015136926444230397, 0.11093965908091237]
SIGMA_LIMIT = [1.5 * z for z in ZERO_SIGMA]


class Bad(Exception):
    pass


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
        if not struct.unpack_from(">i", raw, 40)[0] & 1:
            raise Bad("not row-major")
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
        raise Bad("leap-second offset valid from 2017 only")
    # TT2000 zero = unix 946727935.816 s; TAI-UTC grew by 5 s between 2000 and 2017.
    return (unix - 946727935) * 10**9 - 816_000_000 + 5 * 10**9


def rederive(raw: bytes, day: str, zero_hist: list | None = None) -> tuple[list[float], list[int]]:
    c = MiniCDF(raw)
    ep = c.values("epoch", 33, [])
    h = c.values("h_standard_intensity", 45, [12])
    sig = c.values("h_stat_uncert_plus", 45, [12])
    if len(h) != 12 * len(ep) or len(sig) != len(h) or not ep:
        raise Bad("epoch / h_standard_intensity / h_stat_uncert_plus record counts differ")
    for a, b in zip(ep, ep[1:]):
        if b <= a:
            raise Bad("epoch not strictly increasing")
    m = midnight_tt(day)
    if ep[0] < m - 600 * 10**9 or ep[-1] > m + (86400 + 600) * 10**9:
        raise Bad("epoch outside the UTC day")
    vals: list[float] = []
    eps: list[int] = []
    for r, e in enumerate(ep):
        rec = h[12 * r : 12 * r + 12]
        srec = sig[12 * r : 12 * r + 12]
        if not all(math.isfinite(x) and x != FILL and 0.0 <= x <= VMAX for x in rec):
            continue
        if any(rec[j] == 0.0 and srec[j] > SIGMA_LIMIT[j] for j in range(12)):
            continue
        vals.extend(rec)
        eps.append(e)
        if zero_hist is not None:
            for j in range(12):
                if rec[j] == 0.0:
                    zero_hist[j][srec[j]] += 1
    return vals, eps


def zero_only(vals) -> bool:
    return len(vals) > 0 and not any(vals)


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
    zero_hist = [Counter() for _ in range(12)]
    constant, mode80, mode99, empty, zeroday = 0, 0, 0, 0, 0
    for r in sources:
        day = r["day"]
        f = a.downloads / "days" / os.path.basename(r["file_path"])
        try:
            vals, eps = rederive(f.read_bytes(), day, zero_hist)
        except (Bad, struct.error, OSError, ValueError, EOFError) as exc:
            problems.append(f"{day}: re-derivation failed: {exc}")
            continue
        prow, arow = index.get((SERIES_ID, day)), index.get((AUX_ID, day))
        if not vals:
            empty += 1
            if prow is not None or arow is not None:
                problems.append(f"{day}: no valid record but index rows exist")
            continue
        if zero_only(vals):
            zeroday += 1
            if prow is not None or arow is not None:
                problems.append(f"{day}: all-zero day but index rows exist")
            continue
        if prow is None or arow is None:
            problems.append(f"{day}: missing index row(s)")
            continue
        payload = struct.pack(f"<{len(vals)}d", *vals)
        aux = struct.pack(f"<{len(eps)}q", *eps)
        want_prim.add(f"{day}.f64")
        want_aux.add(f"{day}.i64")
        if (a.data_root / prow["sample_path"]).read_bytes() != payload:
            problems.append(f"{day}: primary sample bytes differ from re-derivation")
            continue
        if (a.data_root / arow["sample_path"]).read_bytes() != aux:
            problems.append(f"{day}: auxiliary sample bytes differ from re-derivation")
            continue
        stored = struct.unpack(f"<{len(vals)}d", payload)
        cnt = Counter(stored)
        top = cnt.most_common(1)[0][1] / len(stored)
        checks = {
            "dataset_id": DATASET_ID, "numeric_kind": "float", "bit_width": 64, "float_format": "ieee754",
            "endianness": "little", "element_size_bytes": 8, "sample_size_bytes": len(payload),
            "value_count": len(stored), "min": min(stored), "max": max(stored), "zero_count": cnt[0.0],
            "distinct": len(cnt), "source_file": r["file_path"], "source_version": r["version"],
            "sha256": hashlib.sha256(payload).hexdigest(), "kept_records": len(eps),
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{day}.f64",
        }
        for k, v in checks.items():
            if prow.get(k) != v:
                problems.append(f"{day}: index {k}={prow.get(k)!r}, expected {v!r}")
        achecks = {
            "dataset_id": DATASET_ID, "numeric_kind": "int", "bit_width": 64, "endianness": "little",
            "element_size_bytes": 8, "sample_size_bytes": len(aux), "value_count": len(eps),
            "sha256": hashlib.sha256(aux).hexdigest(),
            "sample_path": f"samples/{DATASET_ID}/{AUX_ID}/{day}.i64",
        }
        for k, v in achecks.items():
            if arow.get(k) != v:
                problems.append(f"{day}: aux index {k}={arow.get(k)!r}, expected {v!r}")
        if len(cnt) == 1:
            constant += 1
        if top >= 0.8:
            mode80 += 1
        if top >= 0.99:
            mode99 += 1
        family.update(cnt)
        sizes.append(len(payload))
        counts.append(len(stored))
        aux_sizes.append(len(aux))
        print(f"{day}: ok {len(stored)} values, max {max(stored):.6g}, distinct {len(cnt)}, "
              f"zero share {cnt[0.0] / len(stored):.4f}")
    if {p.name for p in prim_dir.glob("*")} != want_prim:
        problems.append("primary sample directory holds unexpected or missing files")
    if {p.name for p in aux_dir.glob("*")} != want_aux:
        problems.append("auxiliary sample directory holds unexpected or missing files")
    if len(index) != 2 * len(sizes):
        problems.append(f"index has {len(index)} rows, verified {len(sizes)} days x 2 series")
    for j in range(12):
        if not zero_hist[j]:
            problems.append(f"no kept zero-count minute in bin {j}")
            continue
        mode = max(zero_hist[j].items(), key=lambda kv: kv[1])[0]
        if abs(mode - ZERO_SIGMA[j]) > 0.005 * ZERO_SIGMA[j]:
            problems.append(f"bin {j}: modal kept zero-count uncertainty {mode!r} != nominal {ZERO_SIGMA[j]!r}")
    n = len(sizes)
    if n == 0 or constant > 0 or mode99 > n // 10 or len(family) < 500 or mode80 == n:
        problems.append(f"degenerate family: {constant} constant samples, {mode99} days with a >= 99% mode, "
                        f"{mode80} days with a >= 80% mode, {len(family)} distinct values")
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
    print(f"verify ok: {n} samples ({empty} days without a valid record, {zeroday} all-zero days excluded by the secondary guard), {total_vals} values, "
          f"{total_bytes} bytes, family distinct {len(family)}, {mode80} days with a >= 80% mode, "
          f"{sum(1 for c in counts if c < 1000)} days below 1000 values")


if __name__ == "__main__":
    main()
