#!/usr/bin/env python3
"""Independent verification of the int16 FSCV current samples.

Does not reuse the build's lattice fit: it locates the current block from the
pinned scan count (payload must end at EOF, preceded by the dims triple
n_scans/1/850), re-reads the big-endian float32 source values, pairs them with
the emitted int16 codes, and checks that the value->code map is a strictly
monotonic function whose least-squares line has the gain-1000 step, that an
unconstrained per-file cubic fit value = P(code) leaves every value within 0.01
code, that this free fit agrees with the pinned DAQ calibration polynomial to
within 0.01 code over the file's code range (absolute codes consistent across
files), and that the pinned polynomial itself leaves every value within 0.01
code. Also checks config, index,
manifest totals, and degeneracy.
"""
from __future__ import annotations

import argparse
import array
import hashlib
import json
import re
import struct
import sys
import tomllib
from pathlib import Path

DATASET_ID = "uva_dataverse_donarski_hdcv_fscv_carbon_fiber_current_i16"
SERIES_ID = "fscv_working_electrode_current_code_i16"
NOMINAL_STEP = 0.32223299
POINTS = 850
# Verifier's own copy of the pinned DAQ calibration polynomial (manifest conversion).
CAL_POLY = (0.07110841831474085, 0.3222329302722376, -4.9235537379052435e-12, 2.713123882687501e-15)
REQUIRED = {
    "SampRate": 100000.0,
    "CVF": 10.0,
    "Wavespecs 0.V1": -0.4,
    "Wavespecs 0.V2": 1.3,
    "Wavespecs 0.Data points per scan": 850.0,
    "Wavespecs 0.Scan rate": 400.0,
    "Analog in.<size(s)>": 1.0,
    "Analog in 0.Gain": 1000.0,
}


def poly_eval(co, x: float) -> float:
    return sum(c * x**j for j, c in enumerate(co))


def cubic_fit(xs: list[int], ys: list[float]) -> list[float]:
    """Least-squares cubic via normal equations on codes scaled by 1e4."""
    sc = 1e4
    rows = [[(x / sc) ** j for j in range(4)] for x in xs]
    m = [[sum(r[i] * r[j] for r in rows) for j in range(4)] + [sum(r[i] * y for r, y in zip(rows, ys))] for i in range(4)]
    for i in range(4):
        piv = max(range(i, 4), key=lambda k: abs(m[k][i]))
        m[i], m[piv] = m[piv], m[i]
        for k in range(4):
            if k != i:
                f = m[k][i] / m[i][i]
                for j in range(i, 5):
                    m[k][j] -= f * m[i][j]
    return [m[i][4] / m[i][i] / sc**i for i in range(4)]


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--files-tsv", required=True)
    ap.add_argument("--downloads", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--manifest", required=True)
    args = ap.parse_args()
    data_root = Path(args.data_root)
    lines = Path(args.files_tsv).read_text(encoding="utf-8").splitlines()
    hdr = lines[0].split("\t")
    pinned = [dict(zip(hdr, ln.split("\t"))) for ln in lines[1:] if ln.strip()]
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(x) for x in index_path.read_text(encoding="utf-8").splitlines() if x.strip()]
    if len(rows) != len(pinned):
        fail(f"index rows {len(rows)} != pinned files {len(pinned)}")
    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in sample_dir.glob("*"))
    expected_names = sorted(f"hdcv_{p['datafile_id']}.bin" for p in pinned)
    if on_disk != expected_names:
        fail("sample directory contents differ from the pinned file list")

    agg = hashlib.sha256()
    total_values = 0
    total_bytes = 0
    sizes = []
    global_min, global_max = 32767, -32768
    for p, row in zip(pinned, rows):
        fid = int(p["datafile_id"])
        n_scans = int(p["n_scans"])
        name = f"hdcv_{fid}.bin"
        want = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
            "numeric_kind": "int",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "value_count": n_scans * POINTS,
            "sample_size_bytes": 2 * n_scans * POINTS,
            "datafile_id": fid,
            "n_scans": n_scans,
        }
        for k, v in want.items():
            if row.get(k) != v:
                fail(f"{fid}: index field {k}={row.get(k)!r}, expected {v!r}")
        src = (Path(args.downloads) / f"{fid}.hdcv").read_bytes()
        if len(src) != int(p["filesize"]):
            fail(f"{fid}: source size changed")
        clen = struct.unpack_from(">I", src, 0x41)[0]
        cfg = dict(re.findall(r'^(.*?) = "(.*)"\r?$', src[0x45 : 0x45 + clen].decode("latin-1"), re.M))
        for k, v in REQUIRED.items():
            if abs(float(cfg.get(k, "nan")) - v) > 1e-6 * max(1.0, abs(v)):
                fail(f"{fid}: config {k}={cfg.get(k)!r}")
        if cfg.get("Wavespecs 0.Waveform Type") != "Triangle":
            fail(f"{fid}: waveform type {cfg.get('Wavespecs 0.Waveform Type')!r}")
        n = n_scans * POINTS
        off = len(src) - 4 * n
        if struct.unpack_from(">III", src, off - 12) != (n_scans, 1, POINTS):
            fail(f"{fid}: dims triple before payload mismatch")
        vals = struct.unpack_from(f">{n}f", src, off)
        raw = (data_root / row["sample_path"]).read_bytes()
        if len(raw) != 2 * n:
            fail(f"{fid}: sample byte size {len(raw)} != {2 * n}")
        codes = array.array("h")
        codes.frombytes(raw)
        if sys.byteorder != "little":
            codes.byteswap()
        pairs: dict[float, int] = {}
        for v, c in zip(vals, codes):
            prev = pairs.setdefault(v, c)
            if prev != c:
                fail(f"{fid}: value {v} maps to codes {prev} and {c}")
        items = sorted(pairs.items())
        for (v0, c0), (v1, c1) in zip(items, items[1:]):
            if not c1 > c0:
                fail(f"{fid}: value->code map not strictly increasing near {v0},{v1}")
        m = len(items)
        if m < 100:
            fail(f"{fid}: only {m} distinct codes (degenerate)")
        mx = sum(c for _, c in items) / m
        my = sum(v for v, _ in items) / m
        sxx = sum((c - mx) ** 2 for _, c in items)
        b = sum((c - mx) * (v - my) for v, c in items) / sxx
        if abs(b / NOMINAL_STEP - 1) > 1e-4:
            fail(f"{fid}: code slope {b} is not the gain-1000 step")
        cs = [c for _, c in items]
        vs = [v for v, _ in items]
        free = cubic_fit(cs, vs)
        worst_free = max(abs(poly_eval(free, c) - v) for c, v in zip(cs, vs)) / NOMINAL_STEP
        if worst_free >= 0.01:
            fail(f"{fid}: free cubic residual {worst_free:.4f} code")
        cmin, cmax = items[0][1], items[-1][1]
        span = range(cmin, cmax + 1, max(1, (cmax - cmin) // 200))
        drift = max(abs(poly_eval(free, c) - poly_eval(CAL_POLY, c)) for c in span) / NOMINAL_STEP
        if drift >= 0.01:
            fail(f"{fid}: free cubic deviates {drift:.4f} code from pinned calibration")
        worst = max(abs(poly_eval(CAL_POLY, c) - v) for c, v in zip(cs, vs)) / NOMINAL_STEP
        if worst >= 0.01:
            fail(f"{fid}: pinned-calibration residual {worst:.4f} code")
        if abs(worst - row["max_residual_code"]) > 1e-4 or abs(b - row["linear_step_na"]) > 1e-6 * b:
            fail(f"{fid}: index residual/linear step disagree with independent check")
        if (cmin, cmax) != (row["min"], row["max"]):
            fail(f"{fid}: index min/max mismatch")
        # Degeneracy: count constant scans
        flat = sum(1 for s in range(n_scans) if min(codes[s * POINTS : (s + 1) * POINTS]) == max(codes[s * POINTS : (s + 1) * POINTS]))
        if flat:
            fail(f"{fid}: {flat} constant scans")
        global_min, global_max = min(global_min, cmin), max(global_max, cmax)
        agg.update(raw)
        total_values += n
        total_bytes += len(raw)
        sizes.append(n)
        print(f"{fid}: ok scans={n_scans} slope={b:.9f} resid={worst:.5f} free_resid={worst_free:.5f} drift={drift:.5f} codes={cmin}..{cmax}")

    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest series missing")
    s = series[0]
    if s["sample_count"] != len(rows) or s["total_size_bytes"] != total_bytes:
        fail(f"manifest totals {s['sample_count']}/{s['total_size_bytes']} != realized {len(rows)}/{total_bytes}")
    stats = json.loads((data_root / "filtered" / DATASET_ID / "ingest_stats.json").read_text())
    if stats["aggregate_sha256"] != agg.hexdigest():
        fail("aggregate sha256 differs from build stats")
    sizes.sort()
    median = sizes[len(sizes) // 2] if len(sizes) % 2 else (sizes[len(sizes) // 2 - 1] + sizes[len(sizes) // 2]) / 2
    if total_values < 10000 or median < 1000:
        fail("acceptance floor not met")
    print(
        f"verify ok samples={len(rows)} values={total_values} bytes={total_bytes} median_values={median} "
        f"codes={global_min}..{global_max} sha256={agg.hexdigest()}"
    )


if __name__ == "__main__":
    main()
