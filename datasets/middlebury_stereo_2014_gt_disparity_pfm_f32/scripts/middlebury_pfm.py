#!/usr/bin/env python3
"""Build-side tool for middlebury_stereo_2014_gt_disparity_pfm_f32.

Subcommands:
  selftest                      synthetic PFM round-trip and rejection cases
  validate-file <path> <W> <H>  full semantic validation of one downloaded disp0.pfm
  build ...                     write one raw little-endian float32 sample per scene

Pure standard library. The PFM payload is copied byte-for-byte (little-endian
float32, rows bottom-to-top as stored, +inf kept in place); statistics are
computed from the stored float32 values.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sys
import tempfile
from array import array
from pathlib import Path

DATASET_ID = "middlebury_stereo_2014_gt_disparity_pfm_f32"
SERIES_ID = "middlebury2014_gt_disparity_f32"
INF = math.inf

# Plausibility bands (build and verify use the same numbers).
FINITE_LO = 0.0          # exclusive
FINITE_HI = 1500.0       # exclusive; Shopvac calib.txt has ndisp=1110, vmax=1100 (observed max 1074.47)
MAX_INF_FRACTION = 0.30  # per map
MIN_DISTINCT = 10_000    # distinct finite values in the strided subsample
MIN_DISTINCT_FRACTION = 0.10
MAX_INTEGRAL_FRACTION = 0.50
SUBSAMPLE_STRIDE = 7


class PfmError(ValueError):
    pass


def parse_header(buf: bytes) -> tuple[int, int, float, int]:
    """Parse 'Pf\\n<W> <H>\\n<scale>\\n' as three newline-terminated lines.

    Returns (width, height, scale, header_len). Rejects 3-channel 'PF',
    non-negative scale (big-endian) and malformed tokens.
    """
    pos = 0
    lines = []
    for _ in range(3):
        nl = buf.find(b"\n", pos, pos + 64)
        if nl < 0:
            raise PfmError("PFM header line not newline-terminated within 64 bytes")
        lines.append(buf[pos:nl])
        pos = nl + 1
    magic, dims, scale_tok = lines
    if magic == b"PF":
        raise PfmError("3-channel 'PF' PFM, expected single-channel 'Pf'")
    if magic != b"Pf":
        raise PfmError(f"bad PFM magic {magic!r}")
    parts = dims.split()
    if len(parts) != 2 or not all(p.isdigit() for p in parts):
        raise PfmError(f"bad PFM dimension line {dims!r}")
    width, height = int(parts[0]), int(parts[1])
    if width <= 0 or height <= 0:
        raise PfmError("non-positive PFM dimensions")
    try:
        scale = float(scale_tok.decode("ascii").strip())
    except (UnicodeDecodeError, ValueError) as exc:
        raise PfmError(f"bad PFM scale {scale_tok!r}") from exc
    if not scale < 0:
        raise PfmError(f"PFM scale {scale} is not negative (big-endian or invalid)")
    return width, height, scale, pos


def decode_pfm(buf: bytes, expect_w: int | None = None, expect_h: int | None = None):
    width, height, scale, hlen = parse_header(buf)
    if expect_w is not None and (width, height) != (expect_w, expect_h):
        raise PfmError(f"dimensions {width}x{height} != pinned {expect_w}x{expect_h}")
    if hlen + width * height * 4 != len(buf):
        raise PfmError(f"size mismatch: header {hlen} + {width}*{height}*4 != {len(buf)}")
    payload = buf[hlen:]
    return width, height, scale, hlen, payload


def payload_stats(payload: bytes) -> dict:
    vals = array("f")
    if vals.itemsize != 4:
        raise PfmError("platform array('f') is not 4 bytes")
    vals.frombytes(payload)
    if sys.byteorder != "little":
        vals.byteswap()
    n = len(vals)
    inf_count = vals.count(INF)
    finite = [x for x in vals if -INF < x < INF]  # excludes NaN, +inf, -inf
    other = n - len(finite) - inf_count            # NaN or -inf
    if other:
        raise PfmError(f"{other} NaN/-inf values (only +inf is the documented unknown code)")
    if not finite:
        raise PfmError("no finite disparity values")
    fmin = min(finite)
    fmax = max(finite)
    sub = finite[::SUBSAMPLE_STRIDE]
    distinct = len(set(sub))
    integral = sum(1 for x in sub if x == int(x))
    return {
        "value_count": n,
        "inf_count": inf_count,
        "inf_fraction": inf_count / n,
        "finite_count": len(finite),
        "finite_min": fmin,
        "finite_max": fmax,
        "subsample_size": len(sub),
        "subsample_distinct": distinct,
        "subsample_distinct_fraction": distinct / len(sub),
        "subsample_integral_fraction": integral / len(sub),
    }


def check_stats(st: dict, label: str) -> None:
    if not (st["finite_min"] > FINITE_LO and st["finite_max"] < FINITE_HI):
        raise PfmError(f"{label}: finite range {st['finite_min']}..{st['finite_max']} outside (0, 1500)")
    if st["finite_min"] >= st["finite_max"]:
        raise PfmError(f"{label}: constant finite values")
    if st["inf_fraction"] > MAX_INF_FRACTION:
        raise PfmError(f"{label}: +inf fraction {st['inf_fraction']:.4f} > {MAX_INF_FRACTION}")
    if st["subsample_distinct"] < MIN_DISTINCT or st["subsample_distinct_fraction"] < MIN_DISTINCT_FRACTION:
        raise PfmError(f"{label}: too few distinct values ({st['subsample_distinct']}, "
                       f"{st['subsample_distinct_fraction']:.3f}); not subpixel float32")
    if st["subsample_integral_fraction"] > MAX_INTEGRAL_FRACTION:
        raise PfmError(f"{label}: integral fraction {st['subsample_integral_fraction']:.3f}; integer lattice?")


def read_resources(path: Path) -> list[dict]:
    rows = []
    with path.open(encoding="utf-8") as fh:
        header = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            if line.strip():
                rows.append(dict(zip(header, line.rstrip("\n").split("\t"))))
    return rows


# ---------------------------------------------------------------- selftest
def make_pfm(width: int, height: int, values: list[float], magic=b"Pf", scale="-0.003922") -> bytes:
    hdr = magic + b"\n" + f"{width} {height}\n{scale}\n".encode()
    arr = array("f", values)
    if sys.byteorder != "little":
        arr.byteswap()
    return hdr + arr.tobytes()


def selftest() -> None:
    import struct
    import random

    rng = random.Random(2014)
    # Wide header (W has 4 digits) and narrow header (1 digit) both parse.
    for (w, h) in [(1234, 9), (7, 3)]:
        vals = [rng.uniform(30.0, 400.0) for _ in range(w * h)]
        vals[0] = INF
        vals[-1] = INF
        buf = make_pfm(w, h, vals)
        ww, hh, scale, hlen, payload = decode_pfm(buf, w, h)
        assert (ww, hh) == (w, h) and scale < 0
        assert hlen == len(f"Pf\n{w} {h}\n-0.003922\n")
        assert payload == buf[hlen:]
        back = struct.unpack(f"<{w * h}f", payload)
        assert back[0] == INF and back[-1] == INF
        assert all(abs(a - b) < 1e-4 for a, b in zip(back[1:-1], vals[1:-1]))
        st = payload_stats(payload)
        assert st["inf_count"] == 2 and st["finite_count"] == w * h - 2
        f32 = [struct.unpack("<f", struct.pack("<f", v))[0] for v in vals[1:-1]]
        assert st["finite_min"] == min(f32) and st["finite_max"] == max(f32)
    # Large enough synthetic map passes the full plausibility check.
    w, h = 300, 300
    vals = [rng.uniform(30.0, 400.0) for _ in range(w * h)]
    for i in range(0, w * h, 97):
        vals[i] = INF
    check_stats(payload_stats(decode_pfm(make_pfm(w, h, vals))[4]), "synthetic")
    # Rejection cases.
    good = make_pfm(4, 2, [50.0 + i * 0.37 for i in range(8)])
    bad_cases = {
        "PF magic": make_pfm(4, 2, [1.0] * 8, magic=b"PF"),
        "positive scale": make_pfm(4, 2, [1.0] * 8, scale="0.003922"),
        "truncated": good[:-4],
        "trailing": good + b"\0\0\0\0",
        "bad dims": b"Pf\n4 x\n-1\n" + b"\0" * 32,
    }
    for name, buf in bad_cases.items():
        try:
            decode_pfm(buf)
        except PfmError:
            continue
        raise AssertionError(f"selftest: {name} not rejected")
    for name, v in {"nan": math.nan, "-inf": -INF}.items():
        try:
            payload_stats(decode_pfm(make_pfm(4, 2, [50.0] * 7 + [v]))[4])
        except PfmError:
            continue
        raise AssertionError(f"selftest: {name} not rejected")
    lattice = [float(30 + (i % 200)) for i in range(w * h)]
    try:
        check_stats(payload_stats(decode_pfm(make_pfm(w, h, lattice))[4]), "lattice")
    except PfmError:
        pass
    else:
        raise AssertionError("selftest: integer lattice not rejected")
    print("selftest_ok")


# ---------------------------------------------------------------- commands
def cmd_validate(path: Path, width: int, height: int) -> None:
    buf = path.read_bytes()
    w, h, scale, hlen, payload = decode_pfm(buf, width, height)
    st = payload_stats(payload)
    check_stats(st, path.name)
    print(f"validate_ok {path.parent.name}/{path.name} {w}x{h} scale={scale} header={hlen} "
          f"inf={st['inf_fraction']:.4%} finite={st['finite_min']:.3f}..{st['finite_max']:.3f} "
          f"distinct_sub={st['subsample_distinct_fraction']:.3f}")


def atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
    with os.fdopen(fd, "wb") as fh:
        fh.write(data)
    os.replace(tmp, path)


def cmd_build(args) -> None:
    data_root = Path(args.data_root)
    downloads = Path(args.downloads)
    series_dir = Path(args.samples_dir) / SERIES_ID
    resources = read_resources(Path(args.resources))
    if len(resources) != 23:
        raise SystemExit(f"expected 23 pinned scenes, got {len(resources)}")
    if series_dir.exists():
        for old in series_dir.iterdir():
            old.unlink()
    rows = []
    stats_out = []
    total_inf = 0
    total_vals = 0
    for res in resources:
        scene = res["scene"]
        src = downloads / f"{scene}-perfect" / "disp0.pfm"
        buf = src.read_bytes()
        if len(buf) != int(res["size_bytes"]):
            raise SystemExit(f"{src}: size {len(buf)} != pinned {res['size_bytes']}")
        sha = hashlib.sha256(buf).hexdigest()
        if sha != res["sha256"]:
            raise SystemExit(f"{src}: sha256 {sha} != pinned {res['sha256']}")
        w, h, scale, hlen, payload = decode_pfm(buf, int(res["width"]), int(res["height"]))
        st = payload_stats(payload)
        check_stats(st, scene)
        out = series_dir / f"{scene}_disp0.f32"
        atomic_write(out, payload)  # byte-for-byte: LE float32, bottom-to-top rows, +inf kept
        total_inf += st["inf_count"]
        total_vals += st["value_count"]
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(out.relative_to(data_root)),
            "numeric_kind": "float",
            "bit_width": 32,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(payload),
            "value_count": st["value_count"],
            "scene": scene,
            "source_file": f"scenes2014/datasets/{scene}-perfect/disp0.pfm",
            "source_url": res["url"],
            "source_sha256": sha,
            "pfm_header_bytes": hlen,
            "pfm_scale": scale,
            "width": w,
            "height": h,
            "shape": [h, w],
            "row_order": "bottom_to_top",
            "missing_value_code": "+inf",
            "inf_count": st["inf_count"],
            "inf_fraction": round(st["inf_fraction"], 6),
            "min": st["finite_min"],
            "max": st["finite_max"],
            "min_max_scope": "finite values only (+inf excluded), from stored float32",
        }
        rows.append(row)
        stats_out.append({"scene": scene, **{k: v for k, v in st.items()}})
        print(f"built {scene}: {w}x{h} inf={st['inf_fraction']:.4%} "
              f"finite={st['finite_min']:.4f}..{st['finite_max']:.4f} "
              f"distinct_sub={st['subsample_distinct_fraction']:.3f} "
              f"integral_sub={st['subsample_integral_fraction']:.4f}", flush=True)
    index = Path(args.index)
    index.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(index, "".join(json.dumps(r, sort_keys=True) + "\n" for r in rows).encode())
    summary = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_count": len(rows),
        "total_values": total_vals,
        "total_size_bytes": sum(r["sample_size_bytes"] for r in rows),
        "overall_inf_fraction": total_inf / total_vals,
        "per_scene": stats_out,
    }
    atomic_write(Path(args.stats), (json.dumps(summary, indent=1) + "\n").encode())
    print(f"build_ok samples={len(rows)} values={total_vals} bytes={summary['total_size_bytes']} "
          f"overall_inf_fraction={summary['overall_inf_fraction']:.5f}")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    v = sub.add_parser("validate-file")
    v.add_argument("path")
    v.add_argument("width", type=int)
    v.add_argument("height", type=int)
    b = sub.add_parser("build")
    for name in ("--data-root", "--downloads", "--samples-dir", "--index", "--stats", "--resources"):
        b.add_argument(name, required=True)
    args = ap.parse_args()
    try:
        if args.cmd == "selftest":
            selftest()
        elif args.cmd == "validate-file":
            cmd_validate(Path(args.path), args.width, args.height)
        else:
            cmd_build(args)
    except PfmError as exc:
        raise SystemExit(f"FATAL: {exc}")


if __name__ == "__main__":
    main()
