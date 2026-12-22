#!/usr/bin/env python3
"""Independent verification: fully decode every pinned FLAC with flacfull
(Rice residuals + prediction + PCM MD5 against STREAMINFO), and require the
built samples, index rows and manifest totals to match exactly.

usage: verify_samples.py <recipe_dir> <data_root> <jobs>
"""
from __future__ import annotations

import hashlib
import json
import sys
import tomllib
from array import array
from collections import Counter
from multiprocessing import Pool
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import flacfull as G  # noqa: E402

DATASET_ID = "ia_hamilton_soundscape_flac_lpc_qlp_coeffs_i16"
PRIMARY = "flac_lpc_qlp_coeffs_i16"
AUX = "flac_lpc_order_u8"
VENDOR = "reference libFLAC 1.3.1 20141125"
FRAMES = 28128
CC_BY = {"http://creativecommons.org/licenses/by/4.0/", "https://creativecommons.org/licenses/by/4.0/"}


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def check_one(args):
    row, data_root = args
    root = Path(data_root)
    p = root / "downloads" / DATASET_ID / "files" / row["identifier"] / row["file"]
    d = p.read_bytes()
    if len(d) != int(row["size_bytes"]) or hashlib.sha1(d).hexdigest() != row["sha1"]:
        fail(f"{p}: size/sha1 mismatch")
    info, coefs, orders, st = G.decode(d)
    if info["vendor"] != VENDOR:
        fail(f"{p}: vendor {info['vendor']!r}")
    if (info["sample_rate"], info["channels"], info["bits_per_sample"], info["min_blocksize"],
            info["max_blocksize"]) != (48000, 1, 16, 4096, 4096):
        fail(f"{p}: STREAMINFO profile {info}")
    if st["frames"] != FRAMES:
        fail(f"{p}: {st['frames']} frames")
    if set(st["precisions"]) != {12}:
        fail(f"{p}: QLP precisions {st['precisions']}")
    stem = row["file"][:-5]
    exp_c = array("h", coefs)
    if sys.byteorder != "little":
        exp_c.byteswap()
    got_c = (root / "samples" / DATASET_ID / PRIMARY / f"{stem}.bin").read_bytes()
    got_o = (root / "samples" / DATASET_ID / AUX / f"{stem}.bin").read_bytes()
    if got_c != exp_c.tobytes():
        fail(f"{stem}: primary sample differs from independent decode")
    if got_o != orders.tobytes():
        fail(f"{stem}: order sample differs from independent decode")
    vals = list(coefs)
    if min(vals) < -2048 or max(vals) > 2047:
        fail(f"{stem}: coefficient outside 12-bit range")
    cnt = Counter(vals)
    top = cnt.most_common(1)[0][1] / len(vals)
    if len(cnt) < 200 or top >= 0.8:
        fail(f"{stem}: degenerate coefficients (distinct={len(cnt)}, top fill={top:.3f})")
    if sum(orders) != len(vals) or len(orders) != st["LPC"]:
        fail(f"{stem}: order/coefficient count mismatch")
    return {
        "stem": stem, "frames": st["frames"], "LPC": st["LPC"], "FIXED": st["FIXED"], "CONSTANT": st["CONSTANT"],
        "VERBATIM": st["VERBATIM"], "wasted": st["wasted_bits_frames"], "orders": st["orders"],
        "shifts": st["shifts"], "values": len(vals), "min": min(vals), "max": max(vals),
        "distinct": len(cnt), "top_fill": round(top, 4), "order_range": (min(orders), max(orders)),
    }


def main() -> None:
    recipe, data_root, jobs = Path(sys.argv[1]), Path(sys.argv[2]), int(sys.argv[3])
    lines = (recipe / "sources.tsv").read_text().splitlines()
    head = lines[0].split("\t")
    rows = [dict(zip(head, l.split("\t"))) for l in lines[1:] if l.strip()]
    if len({r["identifier"] for r in rows}) != len(rows):
        fail("duplicate item in sources.tsv")
    for r in rows:
        if r["licenseurl"] not in CC_BY:
            fail(f"{r['identifier']}: licenseurl {r['licenseurl']}")
    with Pool(min(jobs, len(rows))) as pool:
        res = pool.map(check_one, [(r, str(data_root)) for r in rows])

    manifest = tomllib.loads((recipe / "manifest.toml").read_text())
    index_rows = [json.loads(l) for l in (data_root / "index" / DATASET_ID / "samples.jsonl").read_text().splitlines()]
    by_series: dict = {}
    for ir in index_rows:
        by_series.setdefault(ir["series_id"], []).append(ir)
        f = data_root / ir["sample_path"]
        size = f.stat().st_size
        if ir["dataset_id"] != DATASET_ID or ir["endianness"] != "little":
            fail(f"bad index row {ir}")
        if size != ir["sample_size_bytes"] or size != ir["value_count"] * ir["element_size_bytes"]:
            fail(f"{f}: size mismatch with index")
        if ir["element_size_bytes"] * 8 != ir["bit_width"]:
            fail(f"{f}: element size / bit width mismatch")
        raw = f.read_bytes()
        a = array("h" if ir["series_id"] == PRIMARY else "B", raw)
        if ir["series_id"] == PRIMARY and sys.byteorder != "little":
            a.byteswap()
        if (min(a), max(a)) != (ir["min"], ir["max"]):
            fail(f"{f}: index min/max mismatch")
    for s in manifest["series"]:
        got = by_series.get(s["id"], [])
        n, b = len(got), sum(r["sample_size_bytes"] for r in got)
        files = sorted((data_root / s["output_path"]).glob("*.bin"))
        if len(files) != n:
            fail(f"{s['id']}: {len(files)} files on disk vs {n} index rows")
        if n != s["sample_count"] or b != s["total_size_bytes"] or n != len(rows):
            fail(f"{s['id']}: realized {n} samples / {b} bytes, manifest {s['sample_count']} / {s['total_size_bytes']}")
        if any(r["numeric_kind"] != s["numeric_kind"] or r["bit_width"] != s["bit_width"] for r in got):
            fail(f"{s['id']}: index kind/width differ from manifest")
    if set(by_series) != {s["id"] for s in manifest["series"]}:
        fail(f"index series {set(by_series)} differ from manifest")
    tot = Counter()
    for r in res:
        for k in ("frames", "LPC", "FIXED", "CONSTANT", "VERBATIM", "wasted", "values"):
            tot[k] += r[k]
        print(json.dumps(r))
    print(f"verify ok: {len(res)} files fully decoded with STREAMINFO MD5 match; totals {dict(tot)}")


if __name__ == "__main__":
    main()
