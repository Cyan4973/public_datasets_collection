#!/usr/bin/env python3
"""Independent verification for ncbi_geo_gse36133_ccle_hgu133plus2_cel_intensity_u16.

Does not import cel_v4.py. Re-decodes every pinned CEL.gz with a different
code path (header walk + strided byte de-interleave of the 10-byte cell
records into a float32 array), re-checks the same structural and missing-value
policy (MEAN must be an exact integer in 0..65535 for every cell; nothing is
dropped or imputed), requires byte identity with the emitted samples,
recomputes the degenerate-array statistics, and checks index and manifest
totals.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import math
import struct
import sys
import tomllib
from array import array
from pathlib import Path

DATASET_ID = "ncbi_geo_gse36133_ccle_hgu133plus2_cel_intensity_u16"
SERIES_ID = "hgu133plus2_cel_mean_u16"
COLS = ROWS = 1164
NCELLS = COLS * ROWS
EXPECTED_FILES = 80
EXPECTED_BYTES = 409_290_763
MIN_DISTINCT = 2_000
MIN_MEDIAN = 30
MAX_MEDIAN = 5_000
MIN_P99 = 2_000
MIN_MAX = 10_000
MAX_SATURATED_FRACTION = 0.001
INDEX_KEYS = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
              "element_size_bytes", "sample_size_bytes", "value_count")


def fail(msg: str) -> None:
    raise SystemExit(f"FATAL: {msg}")


def decode(path: Path) -> tuple[bytes, dict]:
    raw = gzip.decompress(path.read_bytes())
    (magic, version, cols, rows, ncells, hlen) = struct.unpack("<6i", raw[:24])
    if (magic, version, cols, rows, ncells) != (64, 4, COLS, ROWS, NCELLS):
        fail(f"{path.name}: header {(magic, version, cols, rows, ncells)}")
    header = raw[24:24 + hlen]
    if b"HG-U133_Plus_2.1sq" not in header:
        fail(f"{path.name}: chip type not HG-U133_Plus_2")
    off = 24 + hlen
    strings = []
    for _ in range(2):
        n = int.from_bytes(raw[off:off + 4], "little", signed=True)
        strings.append(raw[off + 4:off + 4 + n])
        off += 4 + n
    if strings[0] != b"Percentile" or not strings[1].startswith(b"Percentile:75;CellMargin:2;") \
            or b"AlgVersion:6.0" not in strings[1]:
        fail(f"{path.name}: algorithm {strings[0]!r}")
    margin, n_out, n_mask, n_sub = struct.unpack("<iIIi", raw[off:off + 16])
    off += 16
    if margin != 2 or n_sub != 0:
        fail(f"{path.name}: margin={margin} subgrids={n_sub}")
    if len(raw) != off + 10 * NCELLS + 4 * (n_out + n_mask):
        fail(f"{path.name}: length mismatch")
    rec = raw[off:off + 10 * NCELLS]
    mean_bytes = bytearray(4 * NCELLS)
    for k in range(4):
        mean_bytes[k::4] = rec[k::10]
    npix_bytes = bytearray(2 * NCELLS)
    npix_bytes[0::2] = rec[8::10]
    npix_bytes[1::2] = rec[9::10]
    floats = array("f")
    floats.frombytes(bytes(mean_bytes))
    npix = array("h")
    npix.frombytes(bytes(npix_bytes))
    if sys.byteorder != "little":
        floats.byteswap()
        npix.byteswap()
    bad = [v for v in floats if not math.isfinite(v) or v != math.floor(v) or v < 0 or v > 65535]
    if bad:
        fail(f"{path.name}: {len(bad)} MEAN values are not exact uint16 (first {bad[:3]})")
    out = array("H", map(int, floats))
    if sys.byteorder != "little":
        out.byteswap()
    return out.tobytes(), {"n_outliers": n_out, "npixels_not_25": NCELLS - npix.count(25)}


def compute_stats(values: array) -> dict:
    hist = [0] * 65536
    for v in values:
        hist[v] += 1
    n = len(values)
    def q(frac: float) -> int:
        target = int(frac * (n - 1))
        acc = 0
        for k, c in enumerate(hist):
            acc += c
            if acc > target:
                return k
        return 65535
    nz = [k for k, c in enumerate(hist) if c]
    return {"min": nz[0], "max": nz[-1], "median": q(0.5), "p01": q(0.01), "p99": q(0.99),
            "distinct": len(nz), "saturated_65535": hist[65535],
            "share_gt_255": round(sum(hist[256:]) / n, 6), "zero_count": hist[0]}


def main() -> int:
    ap = argparse.ArgumentParser()
    for k in ("--cel-dir", "--pins", "--manifest", "--samples-dir", "--index", "--stats", "--data-root"):
        ap.add_argument(k, required=True)
    a = ap.parse_args()
    data_root = Path(a.data_root).resolve()
    pins = []
    with open(a.pins) as fh:
        next(fh)
        for line in fh:
            gsm, name, size, sha = line.rstrip("\n").split("\t")
            if len(sha) != 64 or any(c not in "0123456789abcdef" for c in sha):
                fail(f"{name}: sha256 pin missing or malformed")
            pins.append((gsm, name, int(size), sha))
    if len(pins) != EXPECTED_FILES or sum(p[2] for p in pins) != EXPECTED_BYTES:
        fail("pin list totals changed")
    index = [json.loads(l) for l in Path(a.index).read_text().splitlines() if l.strip()]
    if len(index) != len(pins):
        fail(f"index rows {len(index)} != pins {len(pins)}")
    sample_dir = Path(a.samples_dir) / SERIES_ID
    on_disk = sorted(p.name for p in sample_dir.glob("*.bin"))
    if on_disk != sorted(f"{p[0]}.bin" for p in pins):
        fail("sample directory contents do not match pins")
    total_bytes = total_values = 0
    first_bytes_seen = set()
    for (gsm, name, size, sha), row in zip(pins, index):
        src = Path(a.cel_dir) / name
        if src.stat().st_size != size:
            fail(f"{name}: size")
        digest = hashlib.sha256(src.read_bytes()).hexdigest()
        if sha and digest != sha:
            fail(f"{name}: sha256 {digest} != pinned {sha}")
        expected, info = decode(src)
        sample = data_root / row["sample_path"]
        got = sample.read_bytes()
        if got != expected:
            fail(f"{gsm}: emitted sample differs from independent decode")
        for k in INDEX_KEYS:
            if k not in row:
                fail(f"{gsm}: index missing {k}")
        want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 16,
                "endianness": "little", "element_size_bytes": 2, "sample_size_bytes": 2 * NCELLS,
                "value_count": NCELLS, "gsm": gsm, "source_sha256": digest,
                "n_outliers": info["n_outliers"], "npixels_not_25": info["npixels_not_25"]}
        for k, v in want.items():
            if row.get(k) != v:
                fail(f"{gsm}: index {k}={row.get(k)!r} expected {v!r}")
        if row["sample_path"] != f"samples/{DATASET_ID}/{SERIES_ID}/{gsm}.bin":
            fail(f"{gsm}: sample_path {row['sample_path']}")
        vals = array("H")
        vals.frombytes(got)
        if sys.byteorder != "little":
            vals.byteswap()
        s = compute_stats(vals)
        for k, v in s.items():
            if row.get(k) != v:
                fail(f"{gsm}: index stat {k}={row.get(k)!r} recomputed {v!r}")
        if s["distinct"] < MIN_DISTINCT or not (MIN_MEDIAN <= s["median"] <= MAX_MEDIAN) \
                or s["p99"] < MIN_P99 or s["max"] < MIN_MAX \
                or s["saturated_65535"] > MAX_SATURATED_FRACTION * NCELLS:
            fail(f"{gsm}: degenerate array {s}")
        if got[:4096] in first_bytes_seen:
            fail(f"{gsm}: duplicate leading content")
        first_bytes_seen.add(got[:4096])
        total_bytes += len(got)
        total_values += len(got) // 2
        print(f"ok {gsm} median={s['median']} p99={s['p99']} max={s['max']} gt255={s['share_gt_255']} sat={s['saturated_65535']}")
    manifest = tomllib.loads(Path(a.manifest).read_text())
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest series missing")
    ms = series[0]
    if ms["sample_count"] != len(index) or ms["total_size_bytes"] != total_bytes:
        fail(f"manifest totals {ms['sample_count']}/{ms['total_size_bytes']} != realized {len(index)}/{total_bytes}")
    stats = json.loads(Path(a.stats).read_text())
    if stats["samples"] != len(index) or stats["bytes"] != total_bytes:
        fail("ingest_stats totals mismatch")
    print(f"verify=ok samples={len(index)} values={total_values} bytes={total_bytes}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
