#!/usr/bin/env python3
"""Independent verifier for dataverse_bam_impact_echo_concrete_waveforms_i8.

Does not import the build module. It re-reads both data.npy files with its
own header parser and array('d') + byteswap, and checks that:
  - the downloads match the pinned sizes and MD5s in sources.tsv;
  - there is one primary series per specimen (radarplatte, ie_platte);
  - every kept sample is 8192 int8 codes c with source volts v satisfying
    v == step * (c + offset) to 1e-9 codes on every value, where (step,
    offset) is one lattice per series (taken from the index, identical on
    every row of the series, and refitted here independently from the kept
    (code, volt) pairs of that series);
  - every source record of both specimens appears exactly once in
    records.tsv; 'excluded_off_gain' records are really off the kept lattice
    and on the 8.37 mV/code lattice, and match the pinned point lists;
    'excluded_dead' records really fail the dead rule;
  - kept samples are not degenerate (>= 8 distinct codes, mode share <= 0.95,
    not constant) and no two are byte-identical;
  - index rows are complete and consistent (path, size, min/max, sha256,
    coordinates against X.npy/Y.npy), and manifest counts match.
"""
from __future__ import annotations

import array
import collections
import hashlib
import json
import os
import re
import sys
import tomllib

N_SAMP = 8192
GRID = {"radarplatte": 23, "ie_platte": 29}
SERIES = {"radarplatte": "radarplatte_impact_echo_adc_codes_i8",
          "ie_platte": "ie_platte_impact_echo_adc_codes_i8"}
OFF_GAIN = {"radarplatte": [69, 70], "ie_platte": [0, 1, 2, 3, 4, 5, 6, 12]}
STEP_B, OFFSET_B = 0.0083689875900745392, 0.0772709617998
TOL = 1e-9
INDEX_KEYS = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
              "element_size_bytes", "sample_size_bytes", "value_count"]
HDR_RE = re.compile(r"^\{'descr': '([<>|]\w+)', 'fortran_order': (True|False), 'shape': \(([\d, ]+)\),? ?\}\s*$")


def fail(msg: str) -> None:
    raise SystemExit(f"FATAL: {msg}")


def load_doubles(path: str, descr: str, shape: tuple) -> array.array:
    with open(path, "rb") as fh:
        blob = fh.read()
    if blob[:8] not in (b"\x93NUMPY\x01\x00", b"\x93NUMPY\x02\x00"):
        fail(f"{path}: bad NPY magic")
    if blob[6] == 1:
        hl, st = int.from_bytes(blob[8:10], "little"), 10
    else:
        hl, st = int.from_bytes(blob[8:12], "little"), 12
    m = HDR_RE.match(blob[st:st + hl].decode("latin1"))
    if not m:
        fail(f"{path}: header not recognised")
    shp = tuple(int(x) for x in m.group(3).replace(" ", "").split(",") if x)
    if m.group(1) != descr or m.group(2) != "False" or shp != shape:
        fail(f"{path}: header {m.groups()} != {descr} {shape}")
    a = array.array("d")
    a.frombytes(blob[st + hl:])
    want = 1
    for s in shape:
        want *= s
    if len(a) != want:
        fail(f"{path}: {len(a)} values != {want}")
    if (descr[0] == ">") == (sys.byteorder == "little"):
        a.byteswap()
    return a


def md5_of(path: str) -> str:
    h = hashlib.md5()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def max_res(vals, s, o) -> float:
    w = 0.0
    for v in vals:
        q = v / s - o
        e = abs(q - round(q))
        if e > w:
            w = e
    return w


def main() -> None:
    recipe_dir, data_root = sys.argv[1], sys.argv[2]
    manifest = tomllib.loads(open(os.path.join(recipe_dir, "manifest.toml"), encoding="utf-8").read())
    dsid = manifest["dataset_id"]
    primaries = {s["id"]: s for s in manifest["series"] if s.get("role") == "primary"}
    if set(primaries) != set(SERIES.values()):
        fail(f"primary series {sorted(primaries)} != {sorted(SERIES.values())}")
    dl = os.path.join(data_root, "downloads", dsid)

    # Downloads: pinned size + md5.
    srcs = [ln.rstrip("\n").split("\t") for ln in open(os.path.join(recipe_dir, "sources.tsv"), encoding="utf-8")]
    head, srcs = srcs[0], srcs[1:]
    paths = {}
    for row in srcs:
        r = dict(zip(head, row))
        p = os.path.join(dl, r["specimen"], r["filename"])
        if not os.path.isfile(p) or os.path.getsize(p) != int(r["size"]) or md5_of(p) != r["md5"]:
            fail(f"download {p} missing or not matching pinned size/md5")
        paths[(r["specimen"], r["kind"])] = p
    print(f"downloads ok files={len(paths)}")

    # Index.
    idx_path = os.path.join(data_root, "index", dsid, "samples.jsonl")
    rows = [json.loads(ln) for ln in open(idx_path, encoding="utf-8") if ln.strip()]
    by_key = {}
    for r in rows:
        miss = [k for k in INDEX_KEYS if k not in r]
        if miss:
            fail(f"index row missing {miss}")
        spec = r.get("specimen")
        if spec not in SERIES:
            fail(f"index row with unknown specimen {spec}")
        if (r["dataset_id"], r["series_id"], r["numeric_kind"], r["bit_width"], r["endianness"],
                r["element_size_bytes"], r["sample_size_bytes"], r["value_count"]) != (
                dsid, SERIES[spec], "int", 8, "little", 1, N_SAMP, N_SAMP):
            fail(f"index row fields wrong: {r['sample_path']}")
        key = (spec, r["point_no"])
        if key in by_key:
            fail(f"duplicate index row for {key}")
        by_key[key] = r
    lattice = {}
    for spec, sid in SERIES.items():
        srows = [r for r in rows if r["series_id"] == sid]
        steps = {r["volts_per_code"] for r in srows}
        offs = {r["zero_offset_codes"] for r in srows}
        if len(steps) != 1 or len(offs) != 1:
            fail(f"{sid}: samples do not share one lattice: steps={steps} offsets={offs}")
        lattice[spec] = (steps.pop(), offs.pop())

    # records.tsv (exclusions).
    rec_path = os.path.join(data_root, "filtered", dsid, "records.tsv")
    rec_lines = [ln.rstrip("\n").split("\t") for ln in open(rec_path, encoding="utf-8")]
    rh = rec_lines[0]
    status = {}
    for ln in rec_lines[1:]:
        d = dict(zip(rh, ln))
        status[(d["specimen"], int(d["point_no"]))] = d["status"]
    if len(status) != len(rec_lines) - 1 or len(status) != sum(n * n for n in GRID.values()):
        fail("records.tsv does not list every source record exactly once")

    shas = set()
    counts = collections.Counter()
    results = {}
    for spec, n in GRID.items():
        sid = SERIES[spec]
        step, off = lattice[spec]
        pairs = set()
        worst = 0.0
        off_gain = []
        sample_dir = os.path.join(data_root, "samples", dsid, sid)
        on_disk = {f for f in os.listdir(sample_dir) if f.endswith(".bin")}
        used = set()
        vals = load_doubles(paths[(spec, "data_npy")], ">f8", (n, n, N_SAMP))
        xs = load_doubles(paths[(spec, "x_npy")], "<f8", (n, n))
        ys = load_doubles(paths[(spec, "y_npy")], "<f8", (n, n))
        for k in range(n * n):
            rec = vals[k * N_SAMP:(k + 1) * N_SAMP]
            st = status.get((spec, k))
            if st is None:
                fail(f"{spec} point {k} not accounted for in records.tsv")
            counts[(spec, st)] += 1
            if st == "kept":
                r = by_key.get((spec, k)) or fail(f"{spec} point {k} kept but not indexed")
                p = os.path.join(data_root, r["sample_path"])
                if os.path.dirname(p) != sample_dir:
                    fail(f"{p}: not under {sample_dir}")
                raw = open(p, "rb").read()
                if len(raw) != N_SAMP:
                    fail(f"{p}: size {len(raw)}")
                used.add(os.path.basename(p))
                codes = array.array("b", raw)
                for c, v in zip(codes, rec):
                    e = abs(v / step - off - c)
                    if e > worst:
                        worst = e
                    pairs.add((c, v))
                if worst >= TOL:
                    fail(f"{spec} point {k}: code/volt mismatch {worst:.3e} codes")
                cnt = collections.Counter(codes)
                if len(cnt) < 8 or cnt.most_common(1)[0][1] / N_SAMP > 0.95:
                    fail(f"{spec} point {k}: degenerate kept sample")
                if min(codes) != r["min"] or max(codes) != r["max"]:
                    fail(f"{spec} point {k}: index min/max wrong")
                sha = hashlib.sha256(raw).hexdigest()
                if sha != r["sha256"] or sha in shas:
                    fail(f"{spec} point {k}: sha mismatch or duplicate sample")
                shas.add(sha)
                if (r["x_mm"], r["y_mm"]) != (xs[k], ys[k]):
                    fail(f"{spec} point {k}: coordinates disagree with X/Y.npy")
            elif st == "excluded_off_gain":
                if max_res(rec, step, off) < 1e-6:
                    fail(f"{spec} point {k}: excluded as off-gain but sits on the kept lattice")
                if max_res(rec, STEP_B, OFFSET_B) >= TOL:
                    fail(f"{spec} point {k}: excluded as off-gain but not on the 8.37 mV/code lattice")
                off_gain.append(k)
            elif st == "excluded_dead":
                if max_res(rec, step, off) >= TOL:
                    fail(f"{spec} point {k}: dead record off the kept lattice")
                cs = [round(v / step - off) for v in rec]
                cnt = collections.Counter(cs)
                if len(cnt) >= 8 and cnt.most_common(1)[0][1] / N_SAMP <= 0.95:
                    fail(f"{spec} point {k}: excluded as dead but passes the dead rule")
            else:
                fail(f"{spec} point {k}: unknown status {st}")
        del vals
        if off_gain != OFF_GAIN[spec]:
            fail(f"{spec}: off-gain exclusions {off_gain} != pinned {OFF_GAIN[spec]}")
        srows = [r for r in rows if r["series_id"] == sid]
        if on_disk != used or len(used) != len(srows):
            fail(f"{sid}: sample files on disk ({len(on_disk)}) != kept indexed samples ({len(srows)})")
        # Independent refit of the series lattice.
        nn = len(pairs)
        mx = sum(c for c, _ in pairs) / nn
        my = sum(v for _, v in pairs) / nn
        s_fit = sum((c - mx) * (v - my) for c, v in pairs) / sum((c - mx) ** 2 for c, _ in pairs)
        o_fit = (my - s_fit * mx) / s_fit
        if abs(s_fit / step - 1) > 1e-9 or abs(o_fit - off) > 1e-6 or not -0.5 < off <= 0.5:
            fail(f"{sid}: refit ({s_fit!r},{o_fit!r}) disagrees with index lattice ({step!r},{off!r})")
        ser = primaries[sid]
        if ser["sample_count"] != len(srows) or ser["total_size_bytes"] != len(srows) * N_SAMP:
            fail(f"{sid}: manifest sample_count/total_size_bytes ({ser['sample_count']}/{ser['total_size_bytes']}) "
                 f"!= realized ({len(srows)}/{len(srows) * N_SAMP})")
        print(f"series ok {sid} samples={len(srows)} bytes={len(srows) * N_SAMP} step={step!r} offset={off!r} "
              f"refit_step={s_fit!r} max_residual={worst:.3e} levels={nn} "
              f"code_range={min(r['min'] for r in srows)}..{max(r['max'] for r in srows)} off_gain={off_gain}")
    for (a, b), c in sorted(counts.items()):
        print(f"records specimen={a} status={b} count={c}")
    print(f"verify ok samples={len(rows)} bytes={len(rows) * N_SAMP}")


if __name__ == "__main__":
    main()
