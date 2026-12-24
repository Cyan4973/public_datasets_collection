#!/usr/bin/env python3
"""Independent verifier for middlebury_stereo_2014_gt_disparity_pfm_f32.

Written separately from middlebury_pfm.py: the PFM header is parsed with a
regular expression and values are decoded with explicit '<f' struct unpacking
in chunks (the build uses line splitting and array('f')). Checks:
  - every pinned source re-hashes to its sha256 and parses as 'Pf', scale < 0,
    header + W*H*4 == file size, W/H equal to the pins
  - every stored sample is byte-identical to the source payload
  - index rows: required fields, paths, sizes, value counts, float_format,
    inf_count and finite min/max recomputed from the stored float32
  - missing-value policy: only +inf as unknown, no NaN or -inf; per-map +inf
    fraction <= 0.30, overall in (0, 0.10); finite values in (0, 1500)
  - non-degenerate: finite min < max, many distinct values (subpixel float32),
    no duplicate samples
  - manifest sample_count / total_size_bytes equal the realized output
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import struct
import sys
import tomllib
from pathlib import Path

DATASET_ID = "middlebury_stereo_2014_gt_disparity_pfm_f32"
SERIES_ID = "middlebury2014_gt_disparity_f32"
HEADER_RE = re.compile(rb"\APf\n([1-9][0-9]*) ([1-9][0-9]*)\n(-[0-9]*\.?[0-9]+(?:[eE][-+]?[0-9]+)?)\n")
CHUNK = 1 << 20  # values per struct.unpack call
REQUIRED = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
            "element_size_bytes", "sample_size_bytes", "value_count", "float_format"]


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


def scan_floats(raw: bytes) -> dict:
    n = len(raw) // 4
    pos_inf = other = finite = 0
    lo, hi = math.inf, -math.inf
    distinct: set[float] = set()
    seen = 0
    for start in range(0, n, CHUNK):
        k = min(CHUNK, n - start)
        vals = struct.unpack_from(f"<{k}f", raw, start * 4)
        for v in vals:
            if v == math.inf:
                pos_inf += 1
            elif v != v or v == -math.inf:
                other += 1
            else:
                finite += 1
                if v < lo:
                    lo = v
                if v > hi:
                    hi = v
                if seen % 11 == 0 and len(distinct) < 200_000:
                    distinct.add(v)
                seen += 1
    return {"n": n, "pos_inf": pos_inf, "other": other, "finite": finite, "lo": lo, "hi": hi,
            "distinct_probe": len(distinct), "probe_size": min(200_000, (finite + 10) // 11)}


def main() -> None:
    ap = argparse.ArgumentParser()
    for name in ("--data-root", "--downloads", "--samples-dir", "--index", "--manifest", "--resources"):
        ap.add_argument(name, required=True)
    a = ap.parse_args()
    data_root = Path(a.data_root)
    downloads = Path(a.downloads)

    with open(a.resources, encoding="utf-8") as fh:
        lines = [ln.rstrip("\n").split("\t") for ln in fh if ln.strip()]
    head, pins = lines[0], [dict(zip(lines[0], r)) for r in lines[1:]]
    if head[:4] != ["scene", "width", "height", "size_bytes"] or len(pins) != 23:
        fail("resources.tsv must pin exactly 23 scenes")
    pins_by_scene = {p["scene"]: p for p in pins}

    rows = [json.loads(ln) for ln in Path(a.index).read_text(encoding="utf-8").splitlines() if ln.strip()]
    if len(rows) != 23:
        fail(f"index has {len(rows)} rows, expected 23")
    scenes_seen = set()
    sample_hashes = {}
    total_bytes = total_vals = total_inf = 0
    series_dir = Path(a.samples_dir) / SERIES_ID
    on_disk = sorted(p.name for p in series_dir.iterdir())
    if len(on_disk) != 23:
        fail(f"{series_dir} holds {len(on_disk)} files, expected 23")

    for row in rows:
        for key in REQUIRED:
            if key not in row:
                fail(f"index row missing {key}: {row.get('sample_path')}")
        if (row["dataset_id"], row["series_id"], row["numeric_kind"], row["bit_width"], row["endianness"],
                row["element_size_bytes"], row["float_format"]) != (DATASET_ID, SERIES_ID, "float", 32, "little", 4, "ieee754"):
            fail(f"bad typed fields in index row {row['sample_path']}")
        scene = row.get("scene")
        pin = pins_by_scene.get(scene)
        if pin is None or scene in scenes_seen:
            fail(f"unknown or duplicate scene {scene!r}")
        scenes_seen.add(scene)

        src = downloads / f"{scene}-perfect" / "disp0.pfm"
        sbuf = src.read_bytes()
        if len(sbuf) != int(pin["size_bytes"]) or hashlib.sha256(sbuf).hexdigest() != pin["sha256"]:
            fail(f"{src}: size/sha256 differ from pin")
        m = HEADER_RE.match(sbuf)
        if not m:
            fail(f"{src}: header is not single-channel little-endian 'Pf\\nW H\\n-scale\\n'")
        w, h = int(m.group(1)), int(m.group(2))
        if (w, h) != (int(pin["width"]), int(pin["height"])) or (w, h) != (row["width"], row["height"]):
            fail(f"{scene}: dimensions {w}x{h} disagree with pin/index")
        hlen = m.end()
        if hlen + 4 * w * h != len(sbuf) or row.get("pfm_header_bytes") != hlen:
            fail(f"{scene}: header length / payload size mismatch")

        path = data_root / row["sample_path"]
        if path.parent != series_dir or not path.is_file():
            fail(f"sample path {row['sample_path']} missing or outside {series_dir}")
        raw = path.read_bytes()
        if len(raw) != row["sample_size_bytes"] or len(raw) != 4 * row["value_count"] or row["value_count"] != w * h:
            fail(f"{scene}: size/value_count mismatch")
        if raw != sbuf[hlen:]:
            fail(f"{scene}: stored sample is not byte-identical to the PFM payload")
        digest = hashlib.sha256(raw).hexdigest()
        if digest in sample_hashes:
            fail(f"{scene}: duplicate of {sample_hashes[digest]}")
        sample_hashes[digest] = scene

        st = scan_floats(raw)
        if st["other"]:
            fail(f"{scene}: {st['other']} NaN/-inf values (only +inf is allowed)")
        if st["pos_inf"] != row["inf_count"]:
            fail(f"{scene}: inf_count {st['pos_inf']} != index {row['inf_count']}")
        if st["pos_inf"] / st["n"] > 0.30:
            fail(f"{scene}: +inf fraction {st['pos_inf'] / st['n']:.4f} > 0.30")
        if st["lo"] != row["min"] or st["hi"] != row["max"]:
            fail(f"{scene}: finite min/max {st['lo']}/{st['hi']} != index {row['min']}/{row['max']}")
        if not (0.0 < st["lo"] < st["hi"] < 1500.0):
            fail(f"{scene}: finite range {st['lo']}..{st['hi']} degenerate or outside (0, 1500)")
        if st["distinct_probe"] < 10_000 or st["distinct_probe"] < 0.10 * st["probe_size"]:
            fail(f"{scene}: only {st['distinct_probe']} distinct values in probe of {st['probe_size']}")
        total_bytes += len(raw)
        total_vals += st["n"]
        total_inf += st["pos_inf"]
        print(f"verified {scene}: {w}x{h} inf={st['pos_inf'] / st['n']:.4%} "
              f"finite={st['lo']:.4f}..{st['hi']:.4f} distinct_probe={st['distinct_probe']}", flush=True)

    if scenes_seen != set(pins_by_scene):
        fail("index scenes differ from pinned scenes")
    overall_inf = total_inf / total_vals
    if not (0.0 < overall_inf < 0.10):
        fail(f"overall +inf fraction {overall_inf:.5f} outside (0, 0.10)")

    manifest = tomllib.loads(Path(a.manifest).read_text(encoding="utf-8"))
    if manifest.get("dataset_id") != DATASET_ID:
        fail("manifest dataset_id mismatch")
    series = [s for s in manifest.get("series", []) if s.get("id") == SERIES_ID]
    if len(series) != 1 or len(manifest.get("series", [])) != 1:
        fail("manifest must declare exactly one series")
    s = series[0]
    if s.get("sample_count") != len(rows) or s.get("total_size_bytes") != total_bytes:
        fail(f"manifest counts {s.get('sample_count')}/{s.get('total_size_bytes')} != realized {len(rows)}/{total_bytes}")
    print(f"verify_ok samples={len(rows)} values={total_vals} bytes={total_bytes} overall_inf_fraction={overall_inf:.5f}")


if __name__ == "__main__":
    if sys.byteorder not in ("little", "big"):
        fail("unknown byte order")
    main()
