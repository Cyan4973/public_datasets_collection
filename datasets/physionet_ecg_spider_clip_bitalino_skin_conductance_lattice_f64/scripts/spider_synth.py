#!/usr/bin/env python3
"""Synthetic self-test input for spider_build.py / spider_verify.py.

Writes <data-root>/downloads/<id>/VPxx/BitalinoGSR.txt files in the publisher's
format ('%.15g' value, TAB, hhmmss.fff, TAB, 'Raw', CRLF) plus a matching
download_inventory.json:
  VP01, VP02  lattice random walks (codes 0..1023, held repeats, negatives)
  VP80        dyadic 100/1024 step, float32-exact (must be excluded)
  VP90        a malformed row in the middle (must be excluded)
Usage: spider_synth.py --data-root DIR
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
from pathlib import Path

DATASET_ID = "physionet_ecg_spider_clip_bitalino_skin_conductance_lattice_f64"
STEP = 50.0 / (0.94 * 1024.0)
BASE = -12.5689449347195


def rows(values: list[str], start: float) -> bytes:
    out = []
    t = start
    for v in values:
        t += 0.0156
        hh, rem = divmod(t, 3600)
        mm, ss = divmod(rem, 60)
        out.append(f"{v}\t{int(hh):02d}{int(mm):02d}{ss:06.3f}\tRaw\r\n")
    return "".join(out).encode("ascii")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True, type=Path)
    args = ap.parse_args()
    rng = random.Random(7)
    d = args.data_root / "downloads" / DATASET_ID
    files = {}
    for vp, k0 in (("VP01", 3), ("VP02", 600)):
        k = k0
        vals = []
        for _ in range(5000):
            if rng.random() < 0.2:
                k = min(1023, max(0, k + rng.choice((-1, 1, 2, -2))))
            vals.append("%.15g" % (BASE + k * STEP))
        files[vp] = rows(vals, 40000.0)
    k = 80
    vals = []
    for _ in range(3000):
        if rng.random() < 0.2:
            k += rng.choice((-1, 1))
        vals.append(repr(-12.5 + k * 100 / 1024))
    files["VP80"] = rows(vals, 36000.0)
    good = rows(["%.15g" % (BASE + (400 + i % 3) * STEP) for i in range(2000)], 50000.0).split(b"\r\n")
    good.insert(1000, b"1.0\t120000.000")  # two fields only: malformed
    files["VP90"] = b"\r\n".join(good)
    inventory = {"release": "synthetic", "base_url": "", "files": []}
    for vp, data in files.items():
        path = d / vp / "BitalinoGSR.txt"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        inventory["files"].append({"subject": vp, "path": f"{vp}/BitalinoGSR.txt", "size_bytes": len(data),
                                   "sha256": hashlib.sha256(data).hexdigest()})
    (d / "download_inventory.json").write_text(json.dumps(inventory, indent=1) + "\n", encoding="utf-8")
    print(f"synthetic inputs written under {d}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
