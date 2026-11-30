#!/usr/bin/env python3
"""Independent verifier for dataverse_lcls_mec_ti_shock_visar_streak_u16.

Re-derives every sample from the downloaded TIFF with a separate tag reader
(no code shared with visar_tiff.py), then checks the emitted bytes, the index
rows, the manifest totals and degeneracy.
"""
from __future__ import annotations

import argparse
import array
import hashlib
import json
import struct
import sys
import tomllib
from pathlib import Path

DATASET_ID = "dataverse_lcls_mec_ti_shock_visar_streak_u16"
SERIES_ID = "lcls_mec_line_visar_streak_u16"
W, H = 1344, 1024
NBYTES = W * H * 2


def tiff_tags(blob: bytes) -> dict[int, tuple[int, int, int]]:
    """Return tag -> (type, count, inline value or offset) of IFD0."""
    byte_order, magic, ifd0 = struct.unpack_from("<2sHI", blob, 0)
    if byte_order != b"II" or magic != 42:
        raise ValueError("not little-endian classic TIFF")
    (n,) = struct.unpack_from("<H", blob, ifd0)
    out = {}
    for k in range(n):
        tag, typ, cnt, word = struct.unpack_from("<HHI4s", blob, ifd0 + 2 + 12 * k)
        if typ == 3 and cnt == 1:
            value = struct.unpack("<H", word[:2])[0]
        else:
            value = struct.unpack("<I", word)[0]
        out[tag] = (typ, cnt, value)
    (following,) = struct.unpack_from("<I", blob, ifd0 + 2 + 12 * n)
    if following:
        raise ValueError("multi-page TIFF")
    return out


def expected_strip(blob: bytes) -> bytes:
    t = tiff_tags(blob)
    want = {256: W, 257: H, 258: 16, 259: 1, 279: NBYTES}
    for tag, value in want.items():
        if tag not in t or t[tag][1] != 1 or t[tag][2] != value:
            raise ValueError(f"tag {tag}={t.get(tag)} expected {value}")
    for tag, value in ((277, 1), (284, 1), (339, 1), (317, 1)):
        if tag in t and (t[tag][1] != 1 or t[tag][2] != value):
            raise ValueError(f"tag {tag}={t[tag]} expected {value} or absent")
    if 278 in t and t[278][2] < H:
        raise ValueError("more than one strip")
    if t[273][1] != 1:
        raise ValueError("StripOffsets has more than one entry")
    start = t[273][2]
    strip = blob[start : start + NBYTES]
    if len(strip) != NBYTES:
        raise ValueError("truncated strip")
    return strip


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo-root", type=Path, required=True)
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--recipe-dir", type=Path, required=True)
    args = ap.parse_args()
    root = args.repo_root / args.data_dir
    manifest = tomllib.loads((args.recipe_dir / "manifest.toml").read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    assert len(series) == 1, "manifest series missing"
    series = series[0]

    src_lines = (args.recipe_dir / "sources.tsv").read_text(encoding="utf-8").splitlines()
    cols = src_lines[0].split("\t")
    sources = [dict(zip(cols, line.split("\t"))) for line in src_lines[1:] if line]
    by_name = {}
    for s in sources:
        key = f"run{s['run']}_{s['leg']}_{s['record_role']}.u16"
        by_name[key] = s
        # role naming rule: odd runs carry the XRD shot data, even runs are references
        want_role = "shot" if int(s["run"]) % 2 else "reference"
        if s["record_role"] != want_role or s["leg"] not in ("visar1", "visar2"):
            raise SystemExit(f"sources.tsv row inconsistent: {s}")

    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    sample_dir = root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in sample_dir.iterdir())
    listed = sorted(Path(r["sample_path"]).name for r in rows)
    if on_disk != listed:
        raise SystemExit(f"sample directory and index disagree: {set(on_disk) ^ set(listed)}")
    if sorted(by_name) != listed:
        raise SystemExit("index does not cover exactly the pinned sources")

    total = 0
    flagged = []
    legs: dict[str, list[float]] = {"visar1": [], "visar2": []}
    for r in rows:
        name = Path(r["sample_path"]).name
        s = by_name[name]
        fixed = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 16,
            "endianness": "little", "element_size_bytes": 2, "sample_size_bytes": NBYTES, "value_count": W * H,
        }
        for k, v in fixed.items():
            if r.get(k) != v:
                raise SystemExit(f"{name}: index {k}={r.get(k)!r} expected {v!r}")
        src = root / "downloads" / DATASET_ID / s["directory_label"] / s["filename"]
        blob = src.read_bytes()
        if hashlib.md5(blob).hexdigest() != s["md5"]:
            raise SystemExit(f"{src}: MD5 mismatch")
        strip = expected_strip(blob)
        sample = (root / r["sample_path"]).read_bytes()
        if sample != strip:
            raise SystemExit(f"{name}: emitted bytes differ from the TIFF strip")
        if hashlib.sha256(sample).hexdigest() != r.get("sha256"):
            raise SystemExit(f"{name}: index sha256 mismatch")
        vals = array.array("H")
        vals.frombytes(sample)
        if sys.byteorder != "little":
            vals.byteswap()
        lo, hi = min(vals), max(vals)
        if (lo, hi) != (r.get("min"), r.get("max")):
            raise SystemExit(f"{name}: index min/max {r.get('min')},{r.get('max')} != {lo},{hi}")
        if hi == lo:
            raise SystemExit(f"{name}: constant frame")
        srt = sorted(vals[::7])
        p01, p99 = srt[len(srt) // 100], srt[99 * len(srt) // 100]
        if p99 - p01 < 200:
            raise SystemExit(f"{name}: no signal above the dark offset (p01={p01} p99={p99})")
        if vals.count(0) or vals.count(65535) > len(vals) // 100:
            raise SystemExit(f"{name}: unexpected zeros or >1% saturation")
        dark = sum(1 for v in vals[::7] if v < 2500) / len(vals[::7])
        if dark > 0.9:
            flagged.append(name)
        legs[s["leg"]].append(sum(vals[::7]) / len(vals[::7]))
        total += len(sample)
        print(f"ok {name} min={lo} max={hi} p01={p01} p99={p99} near_dark~{dark:.3f}")

    if len(rows) != series["sample_count"] or total != series["total_size_bytes"]:
        raise SystemExit(
            f"manifest totals mismatch: rows={len(rows)} bytes={total} vs "
            f"{series['sample_count']} / {series['total_size_bytes']}"
        )
    shas = [r["sha256"] for r in rows]
    if len(set(shas)) != len(shas):
        raise SystemExit("duplicate frames in output")
    for leg, means in legs.items():
        if not means:
            continue
        print(f"leg={leg} frames={len(means)} mean_of_means={sum(means) / len(means):.1f} "
              f"range={min(means):.1f}..{max(means):.1f}")
    print(f"verify_summary=ok samples={len(rows)} bytes={total} mostly_dark_flags={len(flagged)} {' '.join(flagged)}")


if __name__ == "__main__":
    main()
