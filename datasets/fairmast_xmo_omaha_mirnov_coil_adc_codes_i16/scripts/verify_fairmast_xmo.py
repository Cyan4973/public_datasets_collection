#!/usr/bin/env python3
"""Independent verification for fairmast_xmo_omaha_mirnov_coil_adc_codes_i16.

For every pinned shot: re-decode the 16 coil chunks with the pure-Python LZ4
path (not liblz4), re-derive the codes with a separate method (closed-form seed
from the pinned saturation rails, a = (rail_hi - rail_lo)/16383 and
b = rail_lo + 8192.25*a, then an ordinary least-squares refit of v on code over
the non-rail values), and require, per shot:
  * no NaN/inf; codes byte-identical to the built sample
  * fitted step within 0.1% of 5.3/16384 and within 1e-6 of the rail gain;
    phase b/a mod 1 within 0.002 of 0.63482
  * every non-rail value within 1e-3 step of a*code + b, codes in -8192..8191
  * the rails sit 0.25 step below lattice points -8192 / +8191 and map to
    those full-scale codes (a shot holding a rail and the lattice value of the
    same code is not bijective and must have been dropped)
  * distinct values <-> distinct codes is a bijection
  * >= 100 distinct codes, not constant
  * the index a, b agree with the refit (|da|/a < 1e-7, |db| < 1e-3 step)
  * PLASMA PRESENT: amc/plasma_current (.zarray <f4 [30000] blosc-lz4, .zattrs
    units kA) re-decoded with the pure-Python path has max finite Ip >= 100 kA
  * CHANNEL HEALTH: the median (low) code of the first 20,000 re-derived codes
    lies within +/-500 of 0
Shots dropped by build must fail at least one of these checks here. Also re-checks the
time axis (dt = 0.5 us), index fields and statistics, and manifest totals.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import os
import struct
import sys
import tomllib
from array import array
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import blosc_lz4  # noqa: E402

DATASET_ID = "fairmast_xmo_omaha_mirnov_coil_adc_codes_i16"
SERIES_ID = "xmo_omaha_1lz_adc_code_i16"
NCHUNKS = 16
DT = 5.0e-7
A_NOM = 5.3 / 16384
RAIL_LO = struct.unpack("<f", struct.pack("<f", -2.675097942352295))[0]
RAIL_HI = struct.unpack("<f", struct.pack("<f", 2.6245598793029785))[0]
IP_MIN_KA = 100.0
BASELINE_N = 20000
BASELINE_MAX_ABS = 500
REQUIRED = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
            "element_size_bytes", "sample_size_bytes", "value_count")


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def decode_coil(cdir: Path, npts: int) -> array:
    per = npts // NCHUNKS
    out = array("f")
    for i in range(NCHUNKS):
        raw, h = blosc_lz4.decode((cdir / str(i)).read_bytes(), pure_python=True)
        if h["typesize"] != 4 or len(raw) != per * 4:
            fail(f"{cdir}/{i}: bad chunk")
        part = array("f")
        part.frombytes(raw)
        if sys.byteorder != "little":
            part.byteswap()
        out.extend(part)
    return out


def check_time(tdir: Path, npts: int) -> float:
    z = json.loads((tdir / ".zarray").read_text(encoding="utf-8"))
    ch = z["chunks"][0]
    if z["shape"] != [npts] or z["dtype"] != "<f8":
        fail(f"{tdir}: time layout")
    first = struct.unpack(f"<{ch}d", blosc_lz4.decode((tdir / "0").read_bytes(), pure_python=True)[0])
    last = struct.unpack(f"<{ch}d", blosc_lz4.decode((tdir / str(npts // ch - 1)).read_bytes(), pure_python=True)[0])
    if abs((last[-1] - first[0]) / (npts - 1) - DT) > 1e-12 or abs(first[1] - first[0] - DT) > 1e-9:
        fail(f"{tdir}: time step is not 0.5 us")
    return first[0]


def ip_max(idir: Path, shot: int) -> float | None:
    """Independent plasma-current check; returns max finite Ip (kA) or None."""
    if not (idir / ".zarray").is_file():
        return None
    z = json.loads((idir / ".zarray").read_text(encoding="utf-8"))
    at = json.loads((idir / ".zattrs").read_text(encoding="utf-8"))
    comp = z.get("compressor") or {}
    if (z.get("dtype"), z.get("shape"), z.get("chunks"), comp.get("cname"), comp.get("shuffle")) != (
            "<f4", [30000], [30000], "lz4", 1) or at.get("units") != "kA" or at.get("shot_id") != shot \
            or at.get("name") != "amc/plasma_current":
        fail(f"shot {shot}: amc/plasma_current layout/attrs")
    raw, h = blosc_lz4.decode((idir / "0").read_bytes(), pure_python=True)
    if h["typesize"] != 4 or len(raw) != 30000 * 4:
        fail(f"shot {shot}: amc/plasma_current chunk")
    fin = [x for x in struct.unpack("<30000f", raw) if math.isfinite(x)]
    return max(fin) if fin else None


def rederive(values: array) -> tuple[str, dict]:
    """Independent code derivation; returns (status, info)."""
    if any(not math.isfinite(x) for x in values):
        return "nonfinite", {}
    a0 = (RAIL_HI - RAIL_LO) / 16383
    b0 = RAIL_LO + 8192.25 * a0
    distinct = sorted(set(values))
    pairs = []
    for v in distinct:
        if v == RAIL_LO or v == RAIL_HI:
            continue
        pairs.append((round((v - b0) / a0), v))
    if len(pairs) < 2:
        return "degenerate", {}
    n = len(pairs)
    mk = sum(k for k, _ in pairs) / n
    mv = sum(v for _, v in pairs) / n
    sxx = sum((k - mk) ** 2 for k, _ in pairs)
    if sxx == 0:
        return "degenerate", {}
    a = sum((k - mk) * (v - mv) for k, v in pairs) / sxx
    b = mv - a * mk
    info = {"a": a, "b": b, "distinct": len(distinct)}
    if abs(a / A_NOM - 1) > 1e-3 or abs(a / a0 - 1) > 1e-6:
        return f"step a={a:.9e}", info
    if abs((b / a) % 1.0 - 0.63482) > 0.002:
        return f"phase {(b / a) % 1.0:.5f}", info
    for rail, k in ((RAIL_LO, -8192), (RAIL_HI, 8191)):
        if abs((rail - b) / a - k + 0.25) > 0.002:
            return f"rail_position {(rail - b) / a:.4f}", info
    worst = 0.0
    vmap = {}
    for k, v in pairs:
        r = abs((v - b) / a - k)
        worst = max(worst, r)
        if r > 1e-3:
            return f"off_lattice {v!r} {r:.3g}", info
        if not -8192 <= k <= 8191:
            return f"interior_code_range {k}", info
        vmap[v] = k
    if RAIL_LO in distinct:
        vmap[RAIL_LO] = -8192
    if RAIL_HI in distinct:
        vmap[RAIL_HI] = 8191
    if len(set(vmap.values())) != len(distinct):
        return "not_bijective", info
    if len(distinct) < 100:
        return "degenerate", info
    info.update({"worst": worst, "map": vmap})
    return "ok", info


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--recipe-dir", required=True)
    args = ap.parse_args()
    root = Path(args.data_dir)
    recipe = Path(args.recipe_dir)
    manifest = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
    ms = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(ms) != 1:
        fail("manifest series missing")
    ms = ms[0]
    with open(recipe / "selected_shots.tsv", encoding="utf-8", newline="") as fh:
        pinned = [(int(r["shot"]), int(r["npts"])) for r in csv.DictReader(fh, delimiter="\t")]
    idx = root / "index" / DATASET_ID / "samples.jsonl"
    rows = {}
    for line in idx.read_text(encoding="utf-8").splitlines():
        if line.strip():
            r = json.loads(line)
            if r["shot"] in rows:
                fail(f"duplicate index shot {r['shot']}")
            rows[r["shot"]] = r
    summary = json.loads((root / "index" / DATASET_ID / "build_summary.json").read_text(encoding="utf-8"))
    dropped = {d["shot"] for d in summary["rejected_shots"]}
    if set(rows) | dropped != {s for s, _ in pinned} or set(rows) & dropped:
        fail("index shots + dropped shots != selected_shots.tsv")
    sample_dir = root / "samples" / DATASET_ID / SERIES_ID
    if sorted(p.name for p in sample_dir.iterdir()) != sorted(Path(r["sample_path"]).name for r in rows.values()):
        fail("sample directory contents differ from index")
    dl = root / "downloads" / DATASET_ID / "shots"
    digests = set()
    total = 0
    worst_all = 0.0
    built = 0
    for shot, npts in pinned:
        cdir, tdir = dl / str(shot) / "omaha_1lz", dl / str(shot) / "time"
        t0 = check_time(tdir, npts)
        ipm = ip_max(dl / str(shot) / "ip", shot)
        plasma_ok = ipm is not None and ipm >= IP_MIN_KA
        values = decode_coil(cdir, npts)
        status, info = rederive(values)
        base_med = None
        if status == "ok":
            first = sorted(info["map"][v] for v in values[:BASELINE_N])
            base_med = first[(len(first) - 1) // 2]
        health_ok = base_med is not None and abs(base_med) <= BASELINE_MAX_ABS
        if shot in dropped:
            if status == "ok" and plasma_ok and health_ok:
                fail(f"shot {shot} was dropped by build but conforms here")
            why = status if status != "ok" else (f"no_plasma ip_max={ipm}" if not plasma_ok
                                                 else f"channel_fault baseline_median={base_med}")
            print(f"confirmed drop shot={shot} ({why})")
            continue
        if status != "ok":
            fail(f"shot {shot}: {status}")
        if not plasma_ok:
            fail(f"shot {shot}: no plasma (max Ip {ipm} kA < {IP_MIN_KA})")
        if not health_ok:
            fail(f"shot {shot}: channel fault (baseline median code {base_med})")
        r = rows[shot]
        for k in REQUIRED:
            if k not in r:
                fail(f"index row missing {k}")
        if (r["dataset_id"], r["series_id"], r["numeric_kind"], r["bit_width"], r["endianness"],
                r["element_size_bytes"], r["value_count"], r["sample_size_bytes"]) != (
                DATASET_ID, SERIES_ID, "int", 16, "little", 2, npts, 2 * npts):
            fail(f"index row fields wrong for shot {shot}")
        if r["sample_path"] != f"samples/{DATASET_ID}/{SERIES_ID}/shot_{shot:05d}.bin":
            fail(f"unexpected sample_path {r['sample_path']}")
        data = (root / r["sample_path"]).read_bytes()
        dig = hashlib.sha256(data).hexdigest()
        if dig != r["sha256"] or dig in digests:
            fail(f"shot {shot}: sha256 mismatch or duplicate sample")
        digests.add(dig)
        vmap = info["map"]
        ref = array("h", (vmap[v] for v in values))
        if sys.byteorder != "little":
            ref.byteswap()
        if ref.tobytes() != data:
            fail(f"shot {shot}: stored codes differ from the independent re-derivation")
        if sys.byteorder != "little":
            ref.byteswap()
        if abs(r["lattice_a_v_per_code"] / info["a"] - 1) > 1e-7 or abs(r["lattice_b_v"] - info["b"]) > 1e-3 * info["a"]:
            fail(f"shot {shot}: index a/b {r['lattice_a_v_per_code']}/{r['lattice_b_v']} vs refit {info['a']}/{info['b']}")
        lo, hi = min(ref), max(ref)
        if lo == hi:
            fail(f"shot {shot}: constant series")
        if (lo, hi, len(set(ref)), r["distinct_values"]) != (r["min"], r["max"], r["distinct_codes"], info["distinct"]):
            fail(f"shot {shot}: stats differ from index")
        if (r["rail_lo_count"], r["rail_hi_count"]) != (sum(1 for v in values if v == RAIL_LO), sum(1 for v in values if v == RAIL_HI)):
            fail(f"shot {shot}: rail counts differ")
        if r["baseline_median_code"] != base_med or abs(r["ip_max_ka"] - ipm) > 1e-3:
            fail(f"shot {shot}: index baseline_median_code/ip_max_ka differ")
        if abs(r["t_first_s"] - t0) > 1e-9:
            fail(f"shot {shot}: t_first differs")
        worst_all = max(worst_all, info["worst"])
        total += len(data)
        built += 1
        print(f"verified shot={shot} n={npts} codes={lo}..{hi} distinct={len(set(ref))} "
              f"a={info['a']:.10e} maxres={info['worst']:.2e} rails={r['rail_lo_count']}/{r['rail_hi_count']} "
              f"ip_max={ipm:.0f}kA base_med={base_med}")
        sys.stdout.flush()
    if built != ms["sample_count"] or total != ms["total_size_bytes"]:
        fail(f"manifest totals {ms['sample_count']}/{ms['total_size_bytes']} != realized {built}/{total}")
    if built != summary["sample_count"] or total != summary["total_size_bytes"]:
        fail("build_summary totals differ")
    print(f"max interior residual {worst_all:.2e} steps; dropped shots confirmed: {sorted(dropped)}")
    print(f"verify ok samples={built} bytes={total}")


if __name__ == "__main__":
    main()
