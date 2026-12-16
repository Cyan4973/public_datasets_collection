#!/usr/bin/env python3
"""Independent verification of the built samples.

Usage: verify_samples.py RECIPE_DIR DATA_ROOT
"""
from __future__ import annotations

import csv
import hashlib
import json
import math
import random
import sys
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bcif_volume as bv  # noqa: E402  (msgpack reader only; navigation re-done here)

DATASET_ID = "rcsb_volserver_xray_2fofc_density_u8"
BLOCK = {"xray_2fofc_density_codes_u8": "2FO-FC", "xray_fofc_difference_density_codes_u8": "FO-FC"}
PIN_KEY = {"xray_2fofc_density_codes_u8": "fofc2", "xray_fofc_difference_density_codes_u8": "fofc"}
REQUIRED = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
            "element_size_bytes", "sample_size_bytes", "value_count")


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def raw_values_and_info(doc: dict, block: str) -> tuple[bytes, dict, list]:
    blk = [b for b in doc["dataBlocks"] if b["header"] == block]
    if len(blk) != 1:
        fail(f"block {block} missing")
    cats = {c["name"]: c for c in blk[0]["categories"]}
    vcol = [c for c in cats["_volume_data_3d"]["columns"] if c["name"] == "values"][0]
    info = {}
    for c in cats["_volume_data_3d_info"]["columns"]:
        v = bv.decode_column_data(c["data"])
        info[c["name"]] = v[0]
    return vcol["data"]["data"], info, vcol["data"]["encoding"]


SYM_OPS = {
    # space group -> (screw operator on crystal grid indices, axes that must have even counts)
    19: (lambda p, N: {0: p[0] + N[0] // 2, 1: N[1] // 2 - p[1], 2: -p[2]}, (0, 1)),  # P2_12_12_1
    4: (lambda p, N: {0: -p[0], 1: p[1] + N[1] // 2, 2: -p[2]}, (1,)),               # P2_1 (unique b)
}


def symmetry_check(codes: bytes, n: list[int], ao: list[int], sg: int, rnd: random.Random) -> float | None:
    """Mean |code(p) - code(op(p))| for a 2_1 screw operator under the documented
    layout index = i0 + n0*(i1 + n1*i2), where sample axis k is crystal axis ao[k].
    Returns None when the space group is not covered or a grid count is odd."""
    if sg not in SYM_OPS:
        return None
    op, even_axes = SYM_OPS[sg]
    N = {ao[k]: n[k] for k in range(3)}
    if any(N[a] % 2 for a in even_axes):
        return None
    tot = 0
    trials = 4000
    for _ in range(trials):
        s = [rnd.randrange(n[k]) for k in range(3)]
        p = {ao[k]: s[k] for k in range(3)}
        q = op(p, N)
        t = [q[ao[k]] % n[k] for k in range(3)]
        tot += abs(codes[s[0] + n[0] * (s[1] + n[1] * s[2])] - codes[t[0] + n[0] * (t[1] + n[1] * t[2])])
    return tot / trials


def main() -> int:
    recipe, data_root = Path(sys.argv[1]), Path(sys.argv[2])
    manifest = tomllib.loads((recipe / "manifest.toml").read_text())
    with open(recipe / "entries.tsv", newline="") as fh:
        pins = {r["pdb_id"]: r for r in csv.DictReader(fh, delimiter="\t")}
    ledger = {}
    for line in (data_root / "downloads" / DATASET_ID / "codes_sha256.tsv").read_text().splitlines():
        pid, a, b = line.split("\t")
        ledger[pid] = {"fofc2": a, "fofc": b}
    rows = [json.loads(l) for l in (data_root / "index" / DATASET_ID / "samples.jsonl").read_text().splitlines()]
    by_series: dict[str, list] = {}
    for r in rows:
        for k in REQUIRED:
            if k not in r:
                fail(f"index row missing {k}")
        if r["dataset_id"] != DATASET_ID or r["numeric_kind"] != "uint" or r["bit_width"] != 8 \
           or r["endianness"] != "little" or r["element_size_bytes"] != 1:
            fail(f"bad typing in index row {r['sample_path']}")
        by_series.setdefault(r["series_id"], []).append(r)
    man_series = {s["id"]: s for s in manifest["series"] if s.get("role") == "primary"}
    if set(by_series) != set(man_series) or set(man_series) != set(BLOCK):
        fail(f"series mismatch index={sorted(by_series)} manifest={sorted(man_series)}")
    docs: dict[str, dict] = {}
    rnd = random.Random(1234)
    sym_checked = 0
    for sid, srows in by_series.items():
        ms = man_series[sid]
        if [r["pdb_id"] for r in srows] != list(pins):
            fail(f"{sid}: index entries differ from entries.tsv order/content")
        total = 0
        for r in srows:
            pid = r["pdb_id"]
            path = data_root / r["sample_path"]
            codes = path.read_bytes()
            if len(codes) != r["sample_size_bytes"] or len(codes) != r["value_count"]:
                fail(f"{path}: size mismatch")
            digest = hashlib.sha256(codes).hexdigest()
            key = PIN_KEY[sid]
            pinned = pins[pid][f"{key}_codes_sha256"].strip()
            pinned = "" if pinned == "-" else pinned
            if digest != r["sha256"] or digest != ledger[pid][key] or (pinned and digest != pinned):
                fail(f"{path}: sha256 mismatch (index/ledger/pin)")
            if pid not in docs:
                docs = {pid: bv.unpackb((data_root / "downloads" / DATASET_ID / "cells" / f"{pid}.bcif").read_bytes())}
            raw, info, enc = raw_values_and_info(docs[pid], BLOCK[sid])
            if raw != codes:
                fail(f"{path}: bytes differ from the response's ByteArray payload")
            if [e["kind"] for e in enc] != ["IntervalQuantization", "ByteArray"] or enc[1]["type"] != 4 \
               or enc[0]["numSteps"] != 255:
                fail(f"{path}: unexpected encoding chain")
            n = [int(info[f"sample_count[{i}]"]) for i in range(3)]
            ao = [int(info[f"axis_order[{i}]"]) for i in range(3)]
            if int(info["sample_rate"]) != 1 or n[0] * n[1] * n[2] != len(codes):
                fail(f"{path}: sample_rate/sample_count inconsistent")
            # non-degenerate and full-interval
            hist = [0] * 256
            for c in codes:
                hist[c] += 1
            distinct = sum(1 for h in hist if h)
            if distinct < 32 or hist[0] == 0 or hist[254] == 0 or hist[255] != 0:
                fail(f"{path}: degenerate or out-of-interval codes (distinct={distinct})")
            if max(hist) >= 0.8 * len(codes):
                fail(f"{path}: one code fills >=80% of voxels")
            # dequantized moments must reproduce the server's float32 map statistics
            lo, hi = float(enc[0]["min"]), float(enc[0]["max"])
            step = (hi - lo) / 254
            nvox = len(codes)
            s1 = sum(h * c for c, h in enumerate(hist))
            s2 = sum(h * c * c for c, h in enumerate(hist))
            qmean = s1 / nvox
            qvar = s2 / nvox - qmean * qmean
            mean = lo + step * qmean
            sigma = step * math.sqrt(max(qvar, 0.0))
            if abs(mean - float(info["mean_source"])) > 0.5 * step + 1e-9:
                fail(f"{path}: dequantized mean {mean} vs server mean {info['mean_source']}")
            if abs(sigma - float(info["sigma_source"])) > 0.5 * step + 1e-9:
                fail(f"{path}: dequantized sigma {sigma} vs server sigma {info['sigma_source']}")
            d = symmetry_check(codes, n, ao, int(info["spacegroup_number"]), rnd)
            if d is not None:
                if d > 1.0:
                    fail(f"{path}: 2_1 screw-symmetry check failed under documented layout (mean |d|={d:.2f})")
                sym_checked += 1
            total += len(codes)
        if len(srows) != ms["sample_count"] or total != ms["total_size_bytes"]:
            fail(f"{sid}: realized {len(srows)} samples / {total} bytes != manifest "
                 f"{ms['sample_count']} / {ms['total_size_bytes']}")
        sizes = sorted(r["value_count"] for r in srows)
        print(f"{sid}: samples={len(srows)} bytes={total} median_values={sizes[len(sizes)//2]} "
              f"min={sizes[0]} max={sizes[-1]}")
    print(f"layout_symmetry_checks_passed={sym_checked} (P2_12_12_1 and P2_1 maps, exact symmetry copies under the documented fastest-axis layout)")
    grand = sum(s["total_size_bytes"] for s in man_series.values())
    if grand > 1_000_000_000:
        fail("primary output exceeds 1 GB")
    print("verify ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
