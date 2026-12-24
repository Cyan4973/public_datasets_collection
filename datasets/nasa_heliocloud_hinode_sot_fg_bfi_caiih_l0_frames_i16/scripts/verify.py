#!/usr/bin/env python3
"""Independent verification of the Hinode SOT/FG Ca II H int16 samples.

Does not import hinode_fg.py: re-implements the FITS card walk, the header regime, the
array-based big-endian decode, the data regime and the selection, then requires the
re-derived kept set to equal the index, byte-compares every sample, and checks index fields,
SHA-256s, uniqueness, manifest totals and scope.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import sys
import tomllib
from array import array
from collections import Counter
from pathlib import Path

DATASET_ID = "nasa_heliocloud_hinode_sot_fg_bfi_caiih_l0_frames_i16"
SERIES_ID = "hinode_sot_bfi_caiih_l0_frame_dn_i16"
W, H = 2048, 1024
N = W * H
SIZE = 4216320
HDR = 5 * 2880
EXT = 4210560
MIN_SAMPLES = 100
MIN_YEARS = 7

WANT = {
    "SIMPLE": "T", "EXTEND": "T", "TELESCOP": "HINODE", "INSTRUME": "SOT/WB", "DATATYPE": "SCI",
    "OBS_TYPE": "FG (simple)", "WAVE": "Ca II H line", "FGMODE": "shuttered",
    "BITPIX": "16", "NAXIS": "2", "NAXIS1": "2048", "NAXIS2": "1024", "DATA_LEV": "0", "DARKFLAG": "0",
    "WAVEID": "2", "CAMSSUM": "2", "CAMPSUM": "2", "FGBINX": "1", "FGBINY": "1", "FGCCDIX0": "0",
    "FGCCDIX1": "4095", "FGCCDIY0": "0", "FGCCDIY1": "2047", "CAMGAIN": "2", "CAMAMP": "0", "FGNINT": "1",
    "BITCOMP1": "6", "IMGCOMP1": "7", "QTABLE1": "3", "PIXCNTI": "2097152",
}
WANT_FLOAT = {"EXPTIME": 0.2048, "PERCENTD": 100.0}
CARD = re.compile(r"^([A-Z0-9_\-]{1,8})\s*=\s*(?:'([^']*)'|([^/]*))")


def cards(blob: bytes, start: int) -> tuple[dict, int]:
    out: dict = {}
    for pos in range(start, len(blob), 80):
        text = blob[pos:pos + 80].decode("latin-1")
        if text.rstrip() == "END":
            return out, start + ((pos - start) // 2880 + 1) * 2880
        m = CARD.match(text)
        if m and m.group(1) not in out:
            out[m.group(1)] = (m.group(2) if m.group(2) is not None else m.group(3)).strip()
    raise ValueError("no END card")


def header_ok(blob: bytes, key: str) -> dict:
    if len(blob) != SIZE:
        raise ValueError("size")
    h, off = cards(blob, 0)
    if off != HDR:
        raise ValueError(f"data offset {off}")
    if any(b != 0 for b in blob[HDR + 2 * N:EXT]):
        raise ValueError("padding")
    x, xoff = cards(blob, EXT)
    if x.get("XTENSION") != "DUMP" or x.get("BITPIX") != "8" or xoff + 2880 * -(-int(x["NAXIS1"]) // 2880) != SIZE:
        raise ValueError("extension")
    bad = [k for k, v in WANT.items() if h.get(k) != v]
    bad += [k for k, v in WANT_FLOAT.items() if k not in h or abs(float(h[k]) - v) > 1e-6 * max(1, v)]
    bad += [k for k in ("BZERO", "BSCALE", "BLANK") if k in h]
    bad += [k for k in ("SAA", "HLZ") if h.get(k) == "IN"]
    stamp = re.search(r"/FG(\d{4})(\d{2})(\d{2})_(\d{2})(\d{2})(\d{2})\.\d\.fits$", key)
    if not stamp or not h.get("DATE_OBS", "").startswith("{}-{}-{}T{}:{}:{}".format(*stamp.groups())):
        bad.append("DATE_OBS/key")
    if f"/{stamp.group(1)}/{stamp.group(2)}/{stamp.group(3)}/FG/H{stamp.group(4)}00/" not in key:
        bad.append("key path")
    if bad:
        raise ValueError(f"regime {bad}")
    return h


def decode(blob: bytes) -> array:
    a = array("h")
    a.frombytes(blob[HDR:HDR + 2 * N])
    if sys.byteorder == "little":
        a.byteswap()
    return a


def data_reasons(a: array) -> tuple[list[str], dict]:
    c = Counter(a)
    top_v, top_n = sorted(c.items(), key=lambda kv: (-kv[1], kv[0]))[0]
    acc, med = 0, None
    for v in sorted(c):
        acc += c[v]
        if acc > N // 2:
            med = v
            break
    flat_rows = 0
    for r in range(H):
        row = a[r * W:(r + 1) * W]
        if min(row) == max(row):
            flat_rows += 1
    m = {"min": min(c), "max": max(c), "distinct": len(c), "median": med}
    reasons = []
    if len(c) < 256:
        reasons.append("too_few_distinct")
    if top_n / N > 0.05:
        reasons.append("dominant_value")
    if c.get(0, 0) / N > 0.001:
        reasons.append("zero_fill")
    if any(v < 0 for v in c):
        reasons.append("negative_values")
    if med is None or med < 200:
        reasons.append("dark_or_occulted")
    if flat_rows:
        reasons.append("constant_rows")
    return reasons, m


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", type=Path, required=True)
    ap.add_argument("--recipe-dir", type=Path, required=True)
    a = ap.parse_args()
    root = a.data_dir
    pins = list(csv.DictReader(open(a.recipe_dir / "sources.tsv", newline=""), delimiter="\t"))
    plan = {r["filename"]: r for r in csv.DictReader(
        open(root / "downloads" / DATASET_ID / "download_plan.tsv", newline=""), delimiter="\t")}
    index = [json.loads(line) for line in open(root / "index" / DATASET_ID / "samples.jsonl")]
    by_path = {r["sample_path"]: r for r in index}
    if len(by_path) != len(index):
        raise SystemExit("duplicate sample_path in index")

    expected = {}
    for pin in pins:
        name = pin["filename"]
        blob = (root / "downloads" / DATASET_ID / "fits" / name).read_bytes()
        if hashlib.md5(blob).hexdigest() != pin["md5_etag"]:
            raise SystemExit(f"{name}: MD5 mismatch")
        sha = hashlib.sha256(blob).hexdigest()
        if sha != plan[name]["sha256"]:
            raise SystemExit(f"{name}: SHA-256 mismatch")
        h = header_ok(blob, pin["key"])
        if h["DATE_OBS"] != pin["date_obs"]:
            raise SystemExit(f"{name}: DATE_OBS != pin")
        px = decode(blob)
        reasons, m = data_reasons(px)
        if reasons:
            continue
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{name[:-5]}.i16"
        expected[rel] = (px.tobytes() if sys.byteorder == "little" else None, m, sha, pin)

    if set(expected) != set(by_path):
        raise SystemExit(f"kept set mismatch: missing={sorted(set(expected) - set(by_path))[:5]} "
                         f"extra={sorted(set(by_path) - set(expected))[:5]}")
    sample_dir = root / "samples" / DATASET_ID / SERIES_ID
    on_disk = {f"samples/{DATASET_ID}/{SERIES_ID}/{p.name}" for p in sample_dir.iterdir()}
    if on_disk != set(expected):
        raise SystemExit("sample directory holds files not in the index")

    shas, years, total = set(), set(), 0
    for rel, (le, m, src_sha, pin) in sorted(expected.items()):
        r = by_path[rel]
        data = (root / rel).read_bytes()
        if le is None:
            raise SystemExit("verify requires a little-endian host")
        if data != le:
            raise SystemExit(f"{rel}: bytes differ from re-decoded frame")
        want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "int", "bit_width": 16,
                "endianness": "little", "element_size_bytes": 2, "sample_size_bytes": 2 * N,
                "value_count": N, "shape": [H, W], "min": m["min"], "max": m["max"],
                "distinct": m["distinct"], "median": m["median"], "source_sha256": src_sha,
                "source_key": pin["key"], "date_obs": pin["date_obs"],
                "sha256": hashlib.sha256(data).hexdigest()}
        for k, v in want.items():
            if r.get(k) != v:
                raise SystemExit(f"{rel}: index {k}={r.get(k)!r} != {v!r}")
        if m["max"] - m["min"] < 100:
            raise SystemExit(f"{rel}: near-constant frame")
        shas.add(r["sha256"])
        years.add(pin["date_obs"][:4])
        total += len(data)
    if len(shas) != len(expected):
        raise SystemExit("duplicate sample content")
    if len(expected) < MIN_SAMPLES or len(years) < MIN_YEARS:
        raise SystemExit(f"scope too small: {len(expected)} samples, {len(years)} years")

    man = tomllib.loads((a.recipe_dir / "manifest.toml").read_text())
    series = [s for s in man["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or series[0]["sample_count"] != len(expected) or series[0]["total_size_bytes"] != total:
        raise SystemExit(f"manifest totals mismatch: realized {len(expected)} samples / {total} bytes")
    print(json.dumps({"verified_samples": len(expected), "total_size_bytes": total,
                      "years": sorted(years), "pinned": len(pins)}))


if __name__ == "__main__":
    main()
