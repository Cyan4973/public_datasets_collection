#!/usr/bin/env python3
"""Independent verification of the Des Moines MODFLOW 6 head/flow samples.

Deliberately separate from mf6_build.py: the source members are re-read
through Info-ZIP ``unzip -p`` (not Python zipfile), the grid and binary
records are parsed by this file's own code, every emitted sample is
re-derived and byte-compared, and physical invariants are checked:

* the selection of saved times follows the documented even-spacing rule;
* inactive cells (IDOMAIN <= 0) are exactly HNOFLO = 1e30 in every saved
  head time, active cells never are; HDRY = -1e30 is the only kept sentinel;
* FLOW-JA-FACE is exactly antisymmetric (q[n->m] == -q[m->n]) over the
  grb IA/JA connectivity;
* no sample is constant, non-finite, or >= 80% one value; index metadata
  (sizes, counts, sha256, min/max on the stored float64) is consistent.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import math
import struct
import subprocess
import sys
import tomllib
from pathlib import Path

DATASET_ID = "sciencebase_usgs_desmoines_mf6_groundwater_head_flow_f64"
HEAD_SERIES = "groundwater_head_f64"
FLOW_SERIES = "flow_ja_face_f64"
HNOFLO = 1.0e30
HDRY = -1.0e30
BLOCK = 4 * 1024 * 1024


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


class Pipe:
    def __init__(self, archive: str, member: str):
        self.p = subprocess.Popen(["unzip", "-p", archive, member], stdout=subprocess.PIPE, bufsize=BLOCK)
        self.n = 0

    def take(self, k: int, allow_eof: bool = False) -> bytes:
        buf = bytearray()
        while len(buf) < k:
            c = self.p.stdout.read(k - len(buf))
            if not c:
                break
            buf += c
        self.n += len(buf)
        if len(buf) != k and not (allow_eof and not buf):
            fail(f"short read ({len(buf)} of {k})")
        return bytes(buf)

    def drop(self, k: int) -> None:
        while k:
            c = self.p.stdout.read(min(k, BLOCK))
            if not c:
                fail("short read while skipping")
            k -= len(c)
            self.n += len(c)

    def done(self) -> None:
        if self.p.stdout.read(1):
            fail("trailing bytes after last record")
        if self.p.wait() != 0:
            fail("unzip -p returned non-zero")


def unzip_member_size(archive: str, member: str) -> int:
    out = subprocess.run(["unzip", "-Zl", archive, member], capture_output=True, text=True, check=True).stdout
    return int(out.split()[3])


def read_grb(archive: str, member: str) -> dict:
    raw = subprocess.run(["unzip", "-p", archive, member], capture_output=True, check=True).stdout
    lines = [raw[i * 50 : (i + 1) * 50].decode().strip() for i in range(4)]
    ntxt = int(lines[2].split()[-1])
    lentxt = int(lines[3].split()[-1])
    off = 200
    specs = []
    for _ in range(ntxt):
        t = raw[off : off + lentxt].decode().split()
        off += lentxt
        nd = int(t[3])
        specs.append((t[0], t[1], [int(x) for x in t[4 : 4 + nd]]))
    g = {}
    for name, typ, dims in specs:
        cnt = 1
        for d in dims:
            cnt *= d
        fmt = "i" if typ == "INTEGER" else "d"
        size = struct.calcsize(fmt)
        vals = struct.unpack_from(f"<{cnt}{fmt}", raw, off)
        off += cnt * size
        g[name] = vals if dims else vals[0]
    if off != len(raw):
        fail("grb size mismatch")
    return g


def even_rule(n: int, k: int) -> list[int]:
    if k >= n:
        return list(range(n))
    if k == 1:
        return [0]
    # round-half-up of i*(n-1)/(k-1), in exact integer arithmetic
    return [(2 * i * (n - 1) + (k - 1)) // (2 * (k - 1)) for i in range(k)]


def check_values(vals, label: str, sentinel) -> tuple[float, float, float, float, int]:
    if any(not math.isfinite(v) for v in vals):
        fail(f"{label}: non-finite value")
    counts = collections.Counter(vals)
    top, top_n = counts.most_common(1)[0]
    if len(counts) < 2:
        fail(f"{label}: constant sample")
    if top_n >= 0.8 * len(vals):
        fail(f"{label}: value {top!r} fills {top_n}/{len(vals)} (>= 80%)")
    n_sent = counts.get(sentinel, 0) if sentinel is not None else 0
    valid = [v for v in vals if v != sentinel] if n_sent else vals
    return min(vals), max(vals), min(valid), max(valid), n_sent


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe-dir", required=True, type=Path)
    ap.add_argument("--data-root", required=True, type=Path)
    ap.add_argument("--model-zip", required=True, type=Path)
    ap.add_argument("--index", required=True, type=Path)
    ap.add_argument("--stats", required=True, type=Path)
    ap.add_argument("--expected-active", type=int, default=207847)
    ap.add_argument("--grb-name", default="dmww_tr6.dis.grb")
    ap.add_argument("--skip-manifest", action="store_true")
    args = ap.parse_args()

    stats = json.loads(args.stats.read_text())
    rows = [json.loads(line) for line in args.index.read_text().splitlines() if line.strip()]
    by_series = collections.defaultdict(list)
    for r in rows:
        if r["dataset_id"] != DATASET_ID or r["numeric_kind"] != "float" or r["bit_width"] != 64 \
                or r["endianness"] != "little" or r["element_size_bytes"] != 8:
            fail(f"bad index row {r['sample_path']}")
        p = args.data_root / r["sample_path"]
        if p.stat().st_size != r["sample_size_bytes"] or r["value_count"] * 8 != r["sample_size_bytes"]:
            fail(f"size mismatch {p}")
        by_series[r["series_id"]].append(r)
    if set(by_series) != {HEAD_SERIES, FLOW_SERIES}:
        fail(f"unexpected series {sorted(by_series)}")

    # Grid from the grb, via unzip.
    listing = subprocess.run(["unzip", "-Z1", str(args.model_zip)], capture_output=True, text=True, check=True).stdout.split("\n")
    grb_hits = [n for n in listing if n.endswith("/" + args.grb_name) or n == args.grb_name]
    if len(grb_hits) == 1:
        g = read_grb(str(args.model_zip), grb_hits[0])
    else:
        # nested-zip case: build materialized the inner archive under extracted/
        inner = [p for p in (args.data_root / "extracted" / DATASET_ID).glob("*.zip")]
        found = None
        for z in inner:
            names = subprocess.run(["unzip", "-Z1", str(z)], capture_output=True, text=True).stdout.split("\n")
            h = [n for n in names if n.endswith("/" + args.grb_name) or n == args.grb_name]
            if len(h) == 1:
                found = (str(z), h[0])
        if not found:
            fail("grb not found")
        g = read_grb(*found)
    nlay, nrow, ncol, nja = g["NLAY"], g["NROW"], g["NCOL"], g["NJA"]
    ncells = nlay * nrow * ncol
    idomain, ia, ja = g["IDOMAIN"], g["IA"], g["JA"]
    act_idx = [i for i in range(ncells) if idomain[i] > 0]
    if len(act_idx) != args.expected_active:
        fail(f"active count {len(act_idx)} != {args.expected_active}")
    act_set = bytearray(ncells)
    for i in act_idx:
        act_set[i] = 1
    head_bytes = len(act_idx) * 8
    print(f"grid {nlay}x{nrow}x{ncol} active={len(act_idx)} nja={nja}")

    # Selection rule re-derivation.
    nh, nf = stats["saved_head_times"], stats["saved_flow_times"]
    kf = min(nf, stats["flow_snapshots_param"])
    kh = min(nh, (stats["primary_budget_param"] - kf * nja * 8) // head_bytes)
    exp_h = even_rule(nh, kh)
    exp_f = even_rule(nf, kf)
    got_h = sorted(r["saved_time_ordinal"] for r in by_series[HEAD_SERIES])
    got_f = sorted(r["saved_time_ordinal"] for r in by_series[FLOW_SERIES])
    if got_h != exp_h or got_f != exp_f:
        fail("selected saved times do not follow the even-spacing rule")
    want_h = {(r["kper"], r["kstp"]): r for r in by_series[HEAD_SERIES]}
    want_f = {(r["kper"], r["kstp"]): r for r in by_series[FLOW_SERIES]}

    def compare(r: dict, payload: bytes, sentinel) -> None:
        p = args.data_root / r["sample_path"]
        if p.read_bytes() != payload:
            fail(f"sample bytes differ from source re-derivation: {p}")
        if hashlib.sha256(payload).hexdigest() != r["sha256"]:
            fail(f"sha256 mismatch {p}")
        vals = struct.unpack(f"<{len(payload) // 8}d", payload)
        mn, mx, vmn, vmx, ns = check_values(vals, r["sample_path"], sentinel)
        if (mn, mx, vmn, vmx, ns) != (r["min"], r["max"], r["valid_min"], r["valid_max"], r["sentinel_count"]):
            fail(f"index stats mismatch {p}")
        return vals

    # Heads: full pass over the head file.
    hp = Pipe(stats["hds_archive"], stats["hds_member"])
    seen = []
    f32_exact = 0
    f32_total = 0
    dry_total = 0
    hstruct = struct.Struct("<iidd16siii")
    while True:
        layers = []
        first = hp.take(52, allow_eof=True)
        if not first:
            break
        key = None
        need = None
        for k in range(nlay):
            h = hstruct.unpack(first if k == 0 else hp.take(52))
            if h[4].strip() != b"HEAD" or h[5] != ncol or h[6] != nrow or h[7] != k + 1:
                fail(f"bad head header {h}")
            if key is None:
                key = (h[1], h[0])
                need = key in want_h
            elif key != (h[1], h[0]):
                fail("layer key mismatch")
            if need:
                layers.append(hp.take(nrow * ncol * 8))
            else:
                hp.drop(nrow * ncol * 8)
        seen.append(key)
        if not need:
            continue
        full = struct.unpack(f"<{ncells}d", b"".join(layers))
        for i in range(ncells):
            v = full[i]
            if act_set[i]:
                if v == HNOFLO:
                    fail(f"active cell {i} is HNOFLO at {key}")
            elif v != HNOFLO:
                fail(f"inactive cell {i} is {v!r} at {key}")
        payload = struct.pack(f"<{len(act_idx)}d", *[full[i] for i in act_idx])
        vals = compare(want_h[key], payload, HDRY)
        dry_total += want_h[key]["sentinel_count"]
        for v in vals[::97]:
            if v != HDRY:
                f32_total += 1
                f32_exact += struct.unpack("<f", struct.pack("<f", v))[0] == v
        print(f"head ok kper={key[0]} kstp={key[1]} dry={want_h[key]['sentinel_count']}", flush=True)
    hp.done()
    if seen != [tuple(k) for k in stats["head_time_keys"]]:
        fail("head time inventory differs from build stats")
    if hp.n != unzip_member_size(stats["hds_archive"], stats["hds_member"]):
        fail("head member length mismatch")

    # Flows: full pass over the budget file, antisymmetry on selected snapshots.
    sym = [0] * nja
    for n in range(ncells):
        for pos in range(ia[n] - 1, ia[n + 1] - 1):
            m = ja[pos] - 1
            if m == n:
                sym[pos] = -1
                continue
            hit = -1
            for q in range(ia[m] - 1, ia[m + 1] - 1):
                if ja[q] - 1 == n:
                    hit = q
                    break
            if hit < 0:
                fail(f"connectivity not symmetric at node {n + 1}")
            sym[pos] = hit
    fp = Pipe(stats["cbb_archive"], stats["cbb_member"])
    fseen = []
    diag_nonzero = 0
    while True:
        raw = fp.take(36, allow_eof=True)
        if not raw:
            break
        kstp, kper, text, d1, d2, d3 = struct.unpack("<ii16siii", raw)
        imeth = 0
        if d3 < 0:
            imeth = struct.unpack("<iddd", fp.take(28))[0]
        text = text.strip().decode()
        if imeth in (0, 1):
            nb = d1 * d2 * abs(d3) * 8
            if text == "FLOW-JA-FACE":
                if imeth != 1 or d1 * d2 * abs(d3) != nja:
                    fail("FLOW-JA-FACE header mismatch")
                fseen.append((kper, kstp))
                if (kper, kstp) in want_f:
                    payload = fp.take(nb)
                    vals = compare(want_f[(kper, kstp)], payload, None)
                    for pos in range(nja):
                        s = sym[pos]
                        if s < 0:
                            diag_nonzero += vals[pos] != 0.0
                        elif vals[pos] != -vals[s]:
                            fail(f"FLOW-JA-FACE not antisymmetric at position {pos} kper={kper}")
                    print(f"flow ok kper={kper} kstp={kstp}", flush=True)
                    continue
            fp.drop(nb)
        elif imeth == 6:
            fp.drop(64)
            ndat = struct.unpack("<i", fp.take(4))[0]
            fp.drop(16 * (ndat - 1))
            nlist = struct.unpack("<i", fp.take(4))[0]
            fp.drop(nlist * (8 + 8 * ndat))
        else:
            fail(f"unsupported imeth {imeth}")
    fp.done()
    if fseen != [tuple(k) for k in stats["flow_time_keys"]]:
        fail("flow time inventory differs from build stats")
    if len(set(want_f)) != len(by_series[FLOW_SERIES]) or len(set(want_h)) != len(by_series[HEAD_SERIES]):
        fail("duplicate sample keys")

    total_values = sum(r["value_count"] for r in by_series[HEAD_SERIES])
    if dry_total >= 0.8 * total_values:
        fail("head series dominated by HDRY")
    if f32_total and f32_exact == f32_total:
        fail("every sampled head value is float32-exact (widened data?)")

    if not args.skip_manifest:
        man = tomllib.loads((args.recipe_dir / "manifest.toml").read_text())
        for s in man["series"]:
            rs = by_series.get(s["id"], [])
            if s.get("role") == "primary":
                if s["sample_count"] != len(rs) or s["total_size_bytes"] != sum(r["sample_size_bytes"] for r in rs):
                    fail(f"manifest counts differ for {s['id']}: index has {len(rs)} samples, "
                         f"{sum(r['sample_size_bytes'] for r in rs)} bytes")
    total = sum(r["sample_size_bytes"] for r in rows)
    if total > 1_000_000_000:
        fail("primary output exceeds 1 GB")
    print(json.dumps({
        "verify": "ok", "head_samples": len(want_h), "flow_samples": len(want_f), "total_bytes": total,
        "head_dry_values": dry_total, "head_values": total_values,
        "head_float32_exact_sampled": f"{f32_exact}/{f32_total}",
        "flow_diag_nonzero_entries": diag_nonzero,
    }, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
