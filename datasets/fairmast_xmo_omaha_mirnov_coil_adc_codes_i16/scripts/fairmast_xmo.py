#!/usr/bin/env python3
"""Validate downloads and build samples for fairmast_xmo_omaha_mirnov_coil_adc_codes_i16.

Each selected MAST shot's level-1 xmo/omaha_1lz Zarr array (1-D <f4 volts,
16 Blosc-LZ4 byte-shuffled chunks, 2 MHz) is decoded, mapped value-by-value to
its 14-bit ACQ216 code on the per-shot fitted lattice (xmo_common.convert), and
written as one raw little-endian int16 sample in native time order. A shot that
is inadmissible (no plasma: max amc/plasma_current < 100 kA or signal missing;
channel fault: median code of the first 20,000 samples outside +/-500) or does
not conform (NaN, off-lattice value, wrong gain/phase, non-bijective map,
degenerate trace) is dropped whole and recorded in build_summary.json; values
are never clipped or rounded across lattice points.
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
from array import array
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import blosc_lz4  # noqa: E402
import xmo_common as xc  # noqa: E402

DATASET_ID = "fairmast_xmo_omaha_mirnov_coil_adc_codes_i16"
SERIES_ID = "xmo_omaha_1lz_adc_code_i16"
SD_WINDOW = 2000              # 1 ms windows at 2 MHz
SD_THRESHOLD_CODES = 8.0      # descriptive only: fraction of windows with code s.d. > 8 (NOT a plasma test)


def read_tsv(path: Path) -> list[dict]:
    with open(path, encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh, delimiter="\t"))


def shot_dirs(dl: Path, shot: str) -> tuple[Path, Path]:
    return dl / "shots" / shot / "omaha_1lz", dl / "shots" / shot / "time"


def plasma(dl: Path, shot: str, pure_python: bool = False) -> tuple[bool, str, float | None]:
    idir = dl / "shots" / shot / "ip"
    if not (idir / ".zarray").is_file():
        return False, "no_plasma_current_signal", None
    return xc.plasma_check(json.loads((idir / ".zarray").read_text(encoding="utf-8")),
                           json.loads((idir / ".zattrs").read_text(encoding="utf-8")),
                           (idir / "0").read_bytes(), int(shot), pure_python=pure_python)


def check_time(tdir: Path, npts: int) -> tuple[float, float, float]:
    z = json.loads((tdir / ".zarray").read_text(encoding="utf-8"))
    ch = z["chunks"][0]
    if z.get("dtype") != "<f8" or z.get("shape") != [npts] or npts % ch:
        raise SystemExit(f"{tdir}: time layout mismatch {z}")
    last = npts // ch - 1
    vals = []
    for name in ("0", str(last)):
        raw, _h = blosc_lz4.decode((tdir / name).read_bytes())
        if len(raw) != ch * 8:
            raise SystemExit(f"{tdir}/{name}: time chunk size mismatch")
        vals.append(struct.unpack(f"<{ch}d", raw))
    first, lastc = vals
    for seq in (first, lastc):
        if max(abs(seq[i + 1] - seq[i] - xc.DT_S) for i in range(ch - 1)) > 1e-9:
            raise SystemExit(f"{tdir}: time step is not {xc.DT_S}")
    dt = (lastc[-1] - first[0]) / (npts - 1)
    if abs(dt - xc.DT_S) > 1e-12:
        raise SystemExit(f"{tdir}: time span step {dt} != {xc.DT_S}")
    return first[0], dt, lastc[-1]


def validate_downloads(args: argparse.Namespace) -> None:
    dl = Path(args.download_dir)
    shots = read_tsv(Path(args.shots))
    if len(shots) != args.expected_shots or len({r["shot"] for r in shots}) != len(shots):
        raise SystemExit(f"selected shot count {len(shots)} != {args.expected_shots}")
    rows = read_tsv(Path(args.sources))
    by_shot: dict[str, dict[str, set]] = {}
    for r in rows:
        by_shot.setdefault(r["shot"], {}).setdefault(r["kind"], set()).add(r["name"])
    for s in shots:
        shot, npts = s["shot"], int(s["npts"])
        got = by_shot.get(shot, {})
        if got.get("meta") != {".zarray", ".zattrs"} or got.get("chunk") != {str(i) for i in range(xc.NCHUNKS)}:
            raise SystemExit(f"shot {shot}: pinned coil object set incomplete")
        if got.get("time_meta") != {".zarray"} or len(got.get("time_chunk", ())) != 2:
            raise SystemExit(f"shot {shot}: pinned time object set incomplete")
        if got.get("ip_meta") != {".zarray", ".zattrs"} or got.get("ip_chunk") != {"0"}:
            raise SystemExit(f"shot {shot}: pinned amc/plasma_current object set incomplete")
        idir = dl / "shots" / shot / "ip"
        zi = json.loads((idir / ".zarray").read_text(encoding="utf-8"))
        ai = json.loads((idir / ".zattrs").read_text(encoding="utf-8"))
        if not xc.ip_zarray_ok(zi) or not xc.ip_attrs_ok(ai, int(shot)):
            raise SystemExit(f"shot {shot}: amc/plasma_current layout/attributes mismatch")
        hi = blosc_lz4.parse_header((idir / "0").read_bytes()[:16])
        if (hi["version"] != 2 or hi["compcode"] != blosc_lz4.LZ4_CODE or hi["typesize"] != 4
                or hi["nbytes"] != xc.IP_NPTS * 4 or hi["cbytes"] != (idir / "0").stat().st_size):
            raise SystemExit(f"shot {shot}: amc/plasma_current chunk 0 unexpected Blosc header {hi}")
        cdir, tdir = shot_dirs(dl, shot)
        z = json.loads((cdir / ".zarray").read_text(encoding="utf-8"))
        if not xc.zarray_ok(z) or z["shape"] != [npts]:
            raise SystemExit(f"shot {shot}: omaha_1lz/.zarray layout mismatch {z}")
        a = json.loads((cdir / ".zattrs").read_text(encoding="utf-8"))
        if not xc.attrs_ok(a, int(shot), npts):
            raise SystemExit(f"shot {shot}: omaha_1lz/.zattrs no longer matches the pinned attributes")
        nb = z["chunks"][0] * 4
        for i in range(xc.NCHUNKS):
            p = cdir / str(i)
            h = blosc_lz4.parse_header(p.read_bytes()[:16])
            if (h["version"] != 2 or h["compcode"] != blosc_lz4.LZ4_CODE or h["typesize"] != 4
                    or h["nbytes"] != nb or h["cbytes"] != p.stat().st_size):
                raise SystemExit(f"shot {shot} chunk {i}: unexpected Blosc header {h}")
        t0, dt, _tl = check_time(tdir, npts)
        if f"{t0:.6f}" != s["t_first_s"]:
            raise SystemExit(f"shot {shot}: t_first {t0} != pinned {s['t_first_s']}")
    print(f"validate-downloads ok shots={len(shots)} objects={len(rows)}")


def decode_shot(cdir: Path, npts: int) -> array:
    per = npts // xc.NCHUNKS
    v = array("f")
    for i in range(xc.NCHUNKS):
        v.extend(xc.decode_values((cdir / str(i)).read_bytes(), per))
    if len(v) != npts:
        raise SystemExit(f"{cdir}: decoded {len(v)} values, expected {npts}")
    return v


def code_stats(codes: array) -> dict:
    n = len(codes)
    lo, hi = min(codes), max(codes)
    run = best = 1
    for i in range(1, n):
        run = run + 1 if codes[i] == codes[i - 1] else 1
        if run > best:
            best = run
    nwin = n // SD_WINDOW
    noisy = 0
    for w in range(nwin):
        seg = codes[w * SD_WINDOW:(w + 1) * SD_WINDOW]
        m = sum(seg) / SD_WINDOW
        sd = math.sqrt(sum((c - m) ** 2 for c in seg) / SD_WINDOW)
        if sd > SD_THRESHOLD_CODES:
            noisy += 1
    base = codes[:xc.BASELINE_N]   # first 10 ms (pre-breakdown)
    bm = sum(base) / len(base)
    return {
        "min": lo, "max": hi, "distinct_codes": len(set(codes)),
        "longest_constant_run": best,
        "sd_gt8_1ms_window_fraction": round(noisy / nwin, 4),
        "baseline_median_code": xc.median_low(base),
        "baseline_mean_code": round(bm, 3),
        "baseline_sd_code": round(math.sqrt(sum((c - bm) ** 2 for c in base) / len(base)), 3),
    }


def reconstruction(values: array, codes: array, a: float, b: float, rail_lo: bool, rail_hi: bool) -> dict:
    """Rebuild volts from codes and measure the error. Full-scale codes -8192 /
    +8191 rebuild to the pinned rail volts when the shot holds that rail
    (rail_lo_count / rail_hi_count > 0 in the index), else to the lattice."""
    seen = {}
    for v, c in zip(values, codes):
        seen.setdefault(v, c)
    worst = 0.0
    exact = 0
    for v, c in seen.items():
        if c == xc.CODE_MIN and rail_lo:
            y = xc.RAIL_LO_V
        elif c == xc.CODE_MAX and rail_hi:
            y = xc.RAIL_HI_V
        else:
            y = xc.f32(a * c + b)
        worst = max(worst, abs(y - v) / a)
        exact += (y == v)
    return {"rebuild_max_err_steps": float(f"{worst:.3e}"), "rebuild_bit_exact_values": exact,
            "rebuild_distinct_values": len(seen)}


def build(args: argparse.Namespace) -> None:
    root = Path(args.data_dir)
    dl = root / "downloads" / DATASET_ID
    out_dir = root / "samples" / DATASET_ID / SERIES_ID
    idx_dir = root / "index" / DATASET_ID
    out_dir.mkdir(parents=True, exist_ok=True)
    idx_dir.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("*"):
        stale.unlink()
    records, rejected = [], []
    agg = hashlib.sha256()
    for row in read_tsv(Path(args.shots)):
        shot, npts = row["shot"], int(row["npts"])
        cdir, tdir = shot_dirs(dl, shot)
        z = json.loads((cdir / ".zarray").read_text(encoding="utf-8"))
        a_attrs = json.loads((cdir / ".zattrs").read_text(encoding="utf-8"))
        if not xc.zarray_ok(z) or z["shape"] != [npts] or not xc.attrs_ok(a_attrs, int(shot), npts):
            raise SystemExit(f"shot {shot}: metadata mismatch")
        t0, dt, tl = check_time(tdir, npts)
        ok, reason, ip_max = plasma(dl, shot)
        if not ok:
            rejected.append({"shot": int(shot), "check": "plasma_present", "reason": reason})
            print(f"shot={shot} DROPPED {reason}")
            continue
        values = decode_shot(cdir, npts)
        r = xc.convert(values)
        if not r["ok"]:
            rejected.append({"shot": int(shot), "check": "lattice", "reason": r["reason"]})
            print(f"shot={shot} DROPPED {r['reason']}")
            continue
        codes = r["codes"]
        ok, reason = xc.health_check(xc.median_low(codes[:xc.BASELINE_N]))
        if not ok:
            rejected.append({"shot": int(shot), "check": "channel_health", "reason": reason})
            print(f"shot={shot} DROPPED {reason}")
            continue
        if sys.byteorder != "little":
            codes.byteswap()
        payload = codes.tobytes()
        if sys.byteorder != "little":
            codes.byteswap()
        digest = hashlib.sha256(payload).hexdigest()
        agg.update(payload)
        rel = Path("samples") / DATASET_ID / SERIES_ID / f"shot_{int(shot):05d}.bin"
        tmp = root / (str(rel) + ".tmp")
        tmp.write_bytes(payload)
        tmp.replace(root / rel)
        st = code_stats(codes)
        rec = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel.as_posix(),
            "numeric_kind": "int",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": len(payload),
            "value_count": npts,
            "sample_shape": [npts],
            "sample_axes": ["time"],
            "natural_record_kind": "mast_shot_xmo_omaha_1lz_trace",
            "source_format": "zarr_v2_blosc1_lz4_byteshuffle_float32",
            "source_field": "level1/shots/<shot>.zarr/xmo/omaha_1lz",
            "source_url": f"{xc.BASE}/level1/shots/{shot}.zarr/xmo/omaha_1lz/",
            "units": "ADC code (14-bit -8192..8191; volts = a*code + b, full-scale codes = rail volts in shots with rail counts > 0)",
            "shot": int(shot),
            "uuid": a_attrs.get("uuid"),
            "selection_bin": int(row["bin"]),
            "ip_max_ka": round(ip_max, 3),
            "t_first_s": round(t0, 9),
            "dt_s": round(dt, 15),
            "t_last_s": round(tl, 9),
            "lattice_a_v_per_code": r["a"],
            "lattice_b_v": r["b"],
            "lattice_phase": round(r["phase"], 6),
            "anchor_shift": r["anchor_shift"],
            "rail_lo_v": xc.RAIL_LO_V,
            "rail_hi_v": xc.RAIL_HI_V,
            "rail_lo_count": r["rail_lo_count"],
            "rail_hi_count": r["rail_hi_count"],
            "max_residual_steps": float(f"{r['max_residual_steps']:.3e}"),
            "distinct_values": r["distinct_values"],
            "sha256": digest,
            **reconstruction(values, codes, r["a"], r["b"], r["rail_lo_count"] > 0, r["rail_hi_count"] > 0),
            **st,
        }
        records.append(rec)
        print(f"shot={shot} n={npts} codes={st['min']}..{st['max']} distinct={st['distinct_codes']} "
              f"a={r['a']:.10e} phase={r['phase']:.5f} maxres={r['max_residual_steps']:.2e} "
              f"rails={r['rail_lo_count']}/{r['rail_hi_count']} base_med={st['baseline_median_code']} "
              f"ip_max={ip_max:.0f}kA sd8={st['sd_gt8_1ms_window_fraction']:.3f} "
              f"sha256={digest[:16]}")
        sys.stdout.flush()
    if not records:
        raise SystemExit("no shot conformed")
    (idx_dir / "samples.jsonl").write_text(
        "".join(json.dumps(r, sort_keys=True) + "\n" for r in records), encoding="utf-8")
    act = sorted(r["sd_gt8_1ms_window_fraction"] for r in records)
    ipm = sorted(r["ip_max_ka"] for r in records)
    bmed = sorted(r["baseline_median_code"] for r in records)
    summary = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_count": len(records),
        "value_count": sum(r["value_count"] for r in records),
        "total_size_bytes": sum(r["sample_size_bytes"] for r in records),
        "aggregate_sha256": agg.hexdigest(),
        "rejected_shots": rejected,
        "npts_counts": {str(n): sum(1 for r in records if r["value_count"] == n)
                        for n in sorted({r["value_count"] for r in records})},
        "a_min_max": [min(r["lattice_a_v_per_code"] for r in records), max(r["lattice_a_v_per_code"] for r in records)],
        "phase_min_max": [min(r["lattice_phase"] for r in records), max(r["lattice_phase"] for r in records)],
        "max_residual_steps": max(r["max_residual_steps"] for r in records),
        "rebuild_max_err_steps": max(r["rebuild_max_err_steps"] for r in records),
        "code_min_max": [min(r["min"] for r in records), max(r["max"] for r in records)],
        "distinct_codes_min_max": [min(r["distinct_codes"] for r in records), max(r["distinct_codes"] for r in records)],
        "shots_with_rails": sum(1 for r in records if r["rail_lo_count"] or r["rail_hi_count"]),
        "sd_gt8_1ms_window_fraction_min_median_max": [act[0], act[len(act) // 2], act[-1]],
        "ip_max_ka_min_median_max": [ipm[0], ipm[len(ipm) // 2], ipm[-1]],
        "baseline_median_code_min_max": [bmed[0], bmed[-1]],
        "longest_constant_run": max((r["longest_constant_run"], r["shot"]) for r in records),
        "shots": [r["shot"] for r in records],
    }
    (idx_dir / "build_summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary))


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("validate-downloads")
    v.add_argument("--download-dir", required=True)
    v.add_argument("--sources", required=True)
    v.add_argument("--shots", required=True)
    v.add_argument("--expected-shots", type=int, required=True)
    b = sub.add_parser("build")
    b.add_argument("--data-dir", required=True)
    b.add_argument("--shots", required=True)
    a = ap.parse_args()
    if a.cmd == "validate-downloads":
        validate_downloads(a)
    else:
        build(a)


if __name__ == "__main__":
    main()
