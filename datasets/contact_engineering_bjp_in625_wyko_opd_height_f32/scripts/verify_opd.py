#!/usr/bin/env python3
"""Independent verifier for contact_engineering_bjp_in625_wyko_opd_height_f32.

Re-derives every sample from the downloaded .OPD file with its own directory
walk (no code shared with opd.py), and checks: byte-exact equality of each
sample with the source Raw block, the invalid-sentinel policy (only the exact
0x7f000000 pattern may be non-finite-range; at most 50% invalid per map), the
per-objective Wavelength scaling, unique acquisition timestamps, non-constant
and non-degenerate content, sample hashes, index fields, and the manifest
sample counts and byte totals.
"""

from __future__ import annotations

import argparse
import array
import hashlib
import json
import sys
import tomllib
from pathlib import Path

DATASET_ID = "contact_engineering_bjp_in625_wyko_opd_height_f32"
SHAPE = (1280, 960)
N = SHAPE[0] * SHAPE[1]
SENTINEL = 0x7F000000
SERIES = {
    "2p5x": ("bjp_in625_vsi_2p5x_raw_height_f32", 72.1038),
    "10x": ("bjp_in625_vsi_10x_raw_height_f32", 73.7611),
    "50x": ("bjp_in625_vsi_50x_raw_height_f32", 78.5926),
}
EXPECTED_PER_SERIES = 24


def fail(message: str) -> None:
    print(f"VERIFY FAIL: {message}", file=sys.stderr)
    raise SystemExit(1)


def blocks(buf: bytes) -> dict[str, tuple[int, int, int]]:
    """Walk the OPD directory; return name -> (type, size, offset) of first occurrence."""
    mv = memoryview(buf)
    dir_size = int.from_bytes(mv[2 + 18 : 2 + 22], "little", signed=True)
    if bytes(mv[2:11]) != b"Directory" or dir_size % 24:
        fail("bad OPD directory")
    entries = dir_size // 24
    cursor = 2 + dir_size
    found: dict[str, tuple[int, int, int]] = {}
    for i in range(1, entries):
        base = 2 + 24 * i
        name = bytes(mv[base : base + 16]).split(b"\0")[0].decode("latin-1")
        btype = int.from_bytes(mv[base + 16 : base + 18], "little", signed=True)
        size = int.from_bytes(mv[base + 18 : base + 22], "little", signed=True)
        if size and name not in found:
            found[name] = (btype, size, cursor)
        cursor += size
    if cursor != len(buf):
        fail("OPD block sizes do not tile the file")
    return found


def f32_at(buf: bytes, offset: int) -> float:
    a = array.array("f")
    a.frombytes(buf[offset : offset + 4])
    if sys.byteorder != "little":
        a.byteswap()
    return a[0]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe-dir", required=True)
    ap.add_argument("--downloads", required=True)
    ap.add_argument("--index", required=True)
    ap.add_argument("--data-root", required=True)
    args = ap.parse_args()
    recipe = Path(args.recipe_dir)
    data_root = Path(args.data_root)
    downloads = Path(args.downloads)

    lines = (recipe / "sources.tsv").read_text(encoding="utf-8").splitlines()
    head = lines[0].split("\t")
    sources = {}
    for line in lines[1:]:
        row = dict(zip(head, line.split("\t")))
        sources[int(row["topography_id"])] = row
    if len(sources) != 3 * EXPECTED_PER_SERIES:
        fail(f"sources.tsv has {len(sources)} rows")

    rows = [json.loads(line) for line in Path(args.index).read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(rows) != len(sources):
        fail(f"index has {len(rows)} rows, expected {len(sources)}")
    seen_topo = set()
    seen_hash = set()
    seen_stamp = {}
    wl_bits: dict[str, set] = {}
    per_series: dict[str, list[int]] = {}
    total_invalid = 0
    for row in rows:
        topo = int(row["topography_id"])
        if topo in seen_topo or topo not in sources:
            fail(f"unexpected or duplicate topography {topo}")
        seen_topo.add(topo)
        src = sources[topo]
        series_id, wl_expected = SERIES[src["objective"]]
        for key, want in (
            ("dataset_id", DATASET_ID),
            ("series_id", series_id),
            ("numeric_kind", "float"),
            ("bit_width", 32),
            ("endianness", "little"),
            ("float_format", "ieee754"),
            ("element_size_bytes", 4),
            ("value_count", N),
            ("sample_size_bytes", 4 * N),
        ):
            if row.get(key) != want:
                fail(f"topography {topo}: index {key}={row.get(key)!r}, expected {want!r}")
        sample = (data_root / row["sample_path"]).read_bytes()
        if len(sample) != 4 * N:
            fail(f"{row['sample_path']}: size {len(sample)}")
        if hashlib.sha256(sample).hexdigest() != row["sha256"]:
            fail(f"{row['sample_path']}: sha256 differs from index")
        if row["sha256"] in seen_hash:
            fail(f"{row['sample_path']}: duplicate sample content")
        seen_hash.add(row["sha256"])

        source = (downloads / f"{topo}_{src['filename']}").read_bytes()
        if len(source) != int(src["size_bytes"]) or hashlib.md5(source).hexdigest() != src["md5"]:
            fail(f"topography {topo}: source size/md5 differs from sources.tsv")
        found = blocks(source)
        btype, size, off = found.get("Raw", (None, None, None))
        if btype != 3 or size != 6 + 4 * N:
            fail(f"topography {topo}: Raw block type/size {btype}/{size}")
        dims = tuple(int.from_bytes(source[off + 2 * k : off + 2 * k + 2], "little", signed=True) for k in range(3))
        if dims != (SHAPE[0], SHAPE[1], 4):
            fail(f"topography {topo}: Raw dims {dims}")
        if source[off + 6 : off + 6 + 4 * N] != sample:
            fail(f"topography {topo}: sample is not the verbatim Raw block")
        if "Mult" in found:
            fail(f"topography {topo}: Mult block present")
        wl = f32_at(source, found["Wavelength"][2])
        if abs(wl - wl_expected) > 0.001 or abs(row["wavelength_nm_per_raw_unit"] - wl) > 1e-6:
            fail(f"topography {topo}: Wavelength {wl} vs {wl_expected}")
        wl_bits.setdefault(series_id, set()).add(source[found["Wavelength"][2] : found["Wavelength"][2] + 4])
        ts = found.get("TimeStamp")
        if ts is None:
            fail(f"topography {topo}: no TimeStamp")
        stamp = source[ts[2] : ts[2] + ts[1]]
        if stamp in seen_stamp:
            fail(f"topography {topo}: same acquisition as topography {seen_stamp[stamp]}")
        seen_stamp[stamp] = topo

        words = array.array("I")
        words.frombytes(sample)
        values = array.array("f")
        values.frombytes(sample)
        if sys.byteorder != "little":
            words.byteswap()
            values.byteswap()
        invalid = 0
        lo = float("inf")
        hi = float("-inf")
        distinct = set()
        for w, v in zip(words, values):
            if w == SENTINEL:
                invalid += 1
            elif v != v or abs(v) >= 1e37:
                fail(f"topography {topo}: non-sentinel invalid bits 0x{w:08x}")
            else:
                lo = min(lo, v)
                hi = max(hi, v)
                if len(distinct) < 10_000:
                    distinct.add(w)
        if invalid != row["invalid_count"]:
            fail(f"topography {topo}: invalid count {invalid} != index {row['invalid_count']}")
        if invalid > N // 2:
            fail(f"topography {topo}: {invalid} invalid pixels (> 50%)")
        if not hi > lo or len(distinct) < 10_000:
            fail(f"topography {topo}: degenerate valid content ({len(distinct)} distinct, range {lo}..{hi})")
        if lo != row["valid_min"] or hi != row["valid_max"]:
            fail(f"topography {topo}: valid range differs from index")
        total_invalid += invalid
        per_series.setdefault(series_id, []).append(len(sample))
        print(f"ok topo={topo} series={series_id} invalid={invalid} ({invalid / N:.4%}) range=[{lo:.3f},{hi:.3f}]")

    for sid, bits in wl_bits.items():
        if len(bits) != 1:
            fail(f"{sid}: Wavelength scaling differs within series")
    manifest = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
    declared = {s["id"]: s for s in manifest["series"]}
    for sid, sizes in per_series.items():
        if len(sizes) != EXPECTED_PER_SERIES:
            fail(f"{sid}: {len(sizes)} samples, expected {EXPECTED_PER_SERIES}")
        s = declared.get(sid)
        if s is None or s["sample_count"] != len(sizes) or s["total_size_bytes"] != sum(sizes):
            fail(f"{sid}: manifest sample_count/total_size_bytes disagree with output")
    if set(declared) != set(per_series):
        fail(f"manifest series {sorted(declared)} != realized {sorted(per_series)}")
    print(
        f"verify ok: {len(rows)} maps, {len(rows) * N} values, {len(rows) * 4 * N} bytes, "
        f"invalid fraction {total_invalid / (len(rows) * N):.6f}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
