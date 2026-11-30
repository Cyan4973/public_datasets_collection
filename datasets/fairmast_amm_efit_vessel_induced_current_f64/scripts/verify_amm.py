#!/usr/bin/env python3
"""Independent verifier for fairmast_amm_efit_vessel_induced_current_f64.

Re-derives every sample from the downloaded Zarr chunks with the pure-Python
LZ4 path of blosc_lz4.py and its own trim and channel-placement code (it does
not import amm_common.py), then checks:

  * byte equality with the built sample and its sha256
  * the cut-off index recomputed from amm/time/0 and amm/tcutoff/0
  * every value past the cut-off in the full 30000-sample arrays is +0.0 (the
    trimmed tail held no data), no NaN/inf anywhere, the kept span ends on a
    computed (non-zero) column, per-channel exact-zero share <= 1%, >= 1000
    distinct values per channel, no constant channel
  * the pinned layout (layout.json) and channel descriptions per shot
  * index rows (fields, sizes, min/max from the stored doubles) and the
    manifest sample_count / total_size_bytes
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import struct
import sys
import tomllib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import blosc_lz4  # noqa: E402

DATASET_ID = "fairmast_amm_efit_vessel_induced_current_f64"
SERIES_ID = "amm_efit_vessel_induced_current_f64"
ORDER = ["botcol", "endcrown_l", "endcrown_u", "incon", "lhorw", "mid", "p2larm1",
         "p2larm2", "p2larm3", "p2ldivpl1", "p2ldivpl2", "p2uarm1", "p2uarm2",
         "p2uarm3", "p2udivpl1", "p2udivpl2", "ring", "rodgr", "topcol", "uhorw", "vertw"]
FULL = 30000


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def blob(path: str) -> bytes:
    with open(path, "rb") as fh:
        return fh.read()


def jload(path: str):
    with open(path) as fh:
        return json.load(fh)


def cutoff_count(amm: str) -> tuple[int, float, float]:
    raw, h = blosc_lz4.decode(blob(f"{amm}/time/0"), pure_python=True)
    if h["typesize"] != 4 or len(raw) != 4 * FULL:
        fail(f"{amm}: time chunk header {h}")
    t_first, t_second = struct.unpack_from("<2f", raw, 0)
    origin = round(t_first * 10000.0) / 10000.0
    if abs(t_first - origin) > 2e-6 or abs(t_second - t_first - 0.0002) > 1e-6 or not -2.00015 < origin < -1.99985:
        fail(f"{amm}: time grid t0={t_first} step={t_second - t_first}")
    tc_bytes = blob(f"{amm}/tcutoff/0")
    if len(tc_bytes) != 8:
        fail(f"{amm}: tcutoff size")
    tc = struct.unpack("<d", tc_bytes)[0]
    steps = (tc - origin) * 5000.0
    last = int(math.floor(steps + 0.5))
    if abs(steps - last) > 0.01 or not 0 < last < FULL:
        fail(f"{amm}: tcutoff {tc} not on grid ({steps})")
    if tc < 0.2:
        fail(f"{amm}: tcutoff {tc} below 0.2 s")
    return last + 1, origin, tc


def channel_bytes(amm: str, name: str, z: dict, n_rows: int) -> list[bytes]:
    """Each channel's full 30000-value LE float64 row, assembled column-chunk-wise."""
    if len(z["shape"]) == 1:
        width = z["chunks"][0]
        pieces = []
        for c in range((FULL + width - 1) // width):
            raw, h = blosc_lz4.decode(blob(f"{amm}/{name}/{c}"), pure_python=True)
            if h["typesize"] != 8 or len(raw) != 8 * width:
                fail(f"{amm}/{name}/{c}: header {h}")
            pieces.append(raw)
        return [b"".join(pieces)[:8 * FULL]]
    rows_per, width = z["chunks"]
    ncol = (FULL + width - 1) // width
    out = []
    cache: dict[tuple[int, int], bytes] = {}
    for ch in range(n_rows):
        rc, within = divmod(ch, rows_per)
        parts = []
        for c in range(ncol):
            key = (rc, c)
            if key not in cache:
                raw, h = blosc_lz4.decode(blob(f"{amm}/{name}/{rc}.{c}"), pure_python=True)
                if h["typesize"] != 8 or len(raw) != 8 * rows_per * width:
                    fail(f"{amm}/{name}/{rc}.{c}: header {h}")
                cache[key] = raw
            start = within * width * 8
            parts.append(cache[key][start:start + width * 8])
        out.append(b"".join(parts)[:8 * FULL])
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--recipe-dir", required=True)
    a = ap.parse_args()
    layout = jload(f"{a.recipe_dir}/layout.json")
    with open(f"{a.recipe_dir}/manifest.toml", "rb") as fh:
        manifest = tomllib.load(fh)
    with open(f"{a.recipe_dir}/selected_shots.tsv") as fh:
        hdr = next(fh).rstrip("\n").split("\t")
        shots = [int(l.rstrip("\n").split("\t")[hdr.index("shot")]) for l in fh if l.strip()]
    if len(set(shots)) != len(shots) or shots != sorted(shots):
        fail("selected shots not unique/ascending")
    if sorted(layout["elements"]) != sorted(ORDER):
        fail("layout element set differs")
    nch_total = 0
    for name in ORDER:
        z = layout["elements"][name]["zarray"]
        if z["dtype"] != "<f8" or z["order"] != "C" or z["filters"] is not None or z["compressor"]["cname"] != "lz4":
            fail(f"layout {name} dtype/compressor {z}")
        nch_total += z["shape"][0] if len(z["shape"]) == 2 else 1
    if nch_total != 78:
        fail(f"channel total {nch_total}")
    with open(f"{a.data_dir}/index/{DATASET_ID}/samples.jsonl") as fh:
        index = [json.loads(l) for l in fh if l.strip()]
    if [r["shot"] for r in index] != shots:
        fail("index rows do not follow selected_shots.tsv")
    sample_dir = f"{a.data_dir}/samples/{DATASET_ID}/{SERIES_ID}"
    on_disk = sorted(os.listdir(sample_dir))
    if on_disk != sorted(f"shot_{s:05d}.bin" for s in shots):
        fail(f"sample directory holds unexpected files: {set(on_disk) ^ {f'shot_{s:05d}.bin' for s in shots}}")
    total_bytes = 0
    digests = set()
    t0_seen = {}
    for shot, row in zip(shots, index):
        amm = f"{a.data_dir}/downloads/{DATASET_ID}/shots/{shot}/amm"
        group = jload(f"{amm}/.zattrs")
        if group.get("signal_type") != "Analysed" or group.get("format") != "IDA3" or group.get("name") != "amm":
            fail(f"shot {shot}: group attrs {group}")
        n_keep, origin, tc = cutoff_count(amm)
        t0_seen[round(origin, 4)] = t0_seen.get(round(origin, 4), 0) + 1
        rebuilt = []
        for name in ORDER:
            ref = layout["elements"][name]
            if jload(f"{amm}/{name}/.zarray") != ref["zarray"]:
                fail(f"shot {shot} {name}: .zarray differs")
            at = jload(f"{amm}/{name}/.zattrs")
            n_rows = ref["zarray"]["shape"][0] if len(ref["zarray"]["shape"]) == 2 else 1
            descs = at["channel_descriptions"] if n_rows > 1 else [at["description"]]
            if descs != ref["channel_descriptions"] or at.get("units") != "kA":
                fail(f"shot {shot} {name}: channel descriptions/units differ")
            for k, full in enumerate(channel_bytes(amm, name, ref["zarray"], n_rows)):
                tail = full[8 * n_keep:]
                if tail.count(0) != len(tail):
                    fail(f"shot {shot} {name}[{k}]: non-(+0.0) bytes past the cut-off")
                kept = full[:8 * n_keep]
                vals = struct.unpack(f"<{n_keep}d", kept)
                if any(v != v or v in (math.inf, -math.inf) for v in vals):
                    fail(f"shot {shot} {name}[{k}]: NaN/inf")
                zeros = sum(1 for v in vals if v == 0.0)
                if zeros > 0.01 * n_keep:
                    fail(f"shot {shot} {name}[{k}]: zero share {zeros / n_keep:.4f}")
                if len(set(vals)) < 1000 or min(vals) == max(vals):
                    fail(f"shot {shot} {name}[{k}]: degenerate channel")
                rebuilt.append((kept, vals[-1] != 0.0))
        if len(rebuilt) != 78:
            fail(f"shot {shot}: {len(rebuilt)} channels")
        if sum(1 for _, nz in rebuilt if nz) < 0.9 * 78:
            fail(f"shot {shot}: kept span does not end on computed values")
        expect = b"".join(k for k, _ in rebuilt)
        path = f"{a.data_dir}/{row['sample_path']}"
        got = blob(path)
        if got != expect:
            fail(f"shot {shot}: sample bytes differ from the independent re-derivation")
        digest = hashlib.sha256(got).hexdigest()
        if digest in digests:
            fail(f"shot {shot}: duplicate sample")
        digests.add(digest)
        stored = struct.unpack(f"<{len(got) // 8}d", got)
        checks = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/shot_{shot:05d}.bin",
            "numeric_kind": "float", "bit_width": 64, "endianness": "little",
            "element_size_bytes": 8, "sample_size_bytes": len(got), "value_count": 78 * n_keep,
            "n_channels": 78, "n_time": n_keep, "tcutoff_s": tc, "sha256": digest,
            "min": min(stored), "max": max(stored),
            "zero_count": sum(1 for v in stored if v == 0.0),
        }
        for k, v in checks.items():
            if row.get(k) != v:
                fail(f"shot {shot}: index field {k}={row.get(k)!r} expected {v!r}")
        if os.path.getsize(path) != 8 * 78 * n_keep:
            fail(f"shot {shot}: file size")
        total_bytes += len(got)
        print(f"verify shot={shot} n_time={n_keep} t0={origin:.4f} tcutoff={tc:.6f} ok", flush=True)
    series = [s for s in manifest["series"] if s["role"] == "primary"]
    if len(series) != 1 or series[0]["id"] != SERIES_ID:
        fail("manifest primary series")
    s = series[0]
    if s["sample_count"] != len(shots) or s["total_size_bytes"] != total_bytes:
        fail(f"manifest totals {s['sample_count']}/{s['total_size_bytes']} != {len(shots)}/{total_bytes}")
    if s["numeric_kind"] != "float" or s["bit_width"] != 64 or s["endianness"] != "little":
        fail("manifest numeric type")
    print(f"verify ok samples={len(shots)} bytes={total_bytes} time_origins={t0_seen}")


if __name__ == "__main__":
    main()
