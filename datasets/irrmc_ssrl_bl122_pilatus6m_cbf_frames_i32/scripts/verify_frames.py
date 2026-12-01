#!/usr/bin/env python3
"""Independent verification of the IRRMC SSRL BL12-2 PILATUS 6M CBF frames.

Deliberately does not import irrmc_cbf: each frame is re-derived with
gzip.GzipFile and the tarfile module in streaming mode, the CBF header is
re-parsed with its own code, the byte-offset stream is decoded by a separate
byte-by-byte implementation, statistics are recomputed with their own code,
and samples, index, ingest stats and manifest are cross-checked against what
is on disk.
"""
from __future__ import annotations

import argparse
import base64
import collections
import csv
import gzip
import hashlib
import json
import sys
import tarfile
import tomllib
from pathlib import Path

DATASET_ID = "irrmc_ssrl_bl122_pilatus6m_cbf_frames_i32"
SERIES_ID = "pilatus6m_sn60_0101_diffraction_frame_i32"
PINS = Path(__file__).resolve().parent / "projects.tsv"
NX, NY = 2463, 2527
NPIX = NX * NY
FRAME = NPIX * 4

REGIME = {
    "###CBF: VERSION 1.5, CBFlib v0.7.8 - SLS/DECTRIS PILATUS detectors",
    '_array_data.header_convention "SLS_1.0"',
    "# Detector: PILATUS 6M, S/N 60-0101 SSRL",
    "# Pixel_size 172e-6 m x 172e-6 m",
    "# Silicon sensor, thickness 0.000320 m",
    "# Tau = 110.0e-09 s",
    "# Threshold_setting 6000 eV",
    "# Excluded_pixels: badpix_mask.tif",
    "# Flat_field: (nil)",
    "# Trim_directory: p6m0101_T8p0_vrf_m0p3_090729",
    "# Energy_range (0, 0) eV",
    "# Detector_Voffset 0.00000 m",
    "# Detector_2theta 0.0000 deg.",
    "# Polarization 0.990",
    "# Oscillation_axis X, CW",
    "# N_oscillations 1",
    "--CIF-BINARY-FORMAT-SECTION--",
    "Content-Type: application/octet-stream;",
    'conversions="x-CBF_BYTE_OFFSET"',
    "Content-Transfer-Encoding: BINARY",
    "X-Binary-ID: 1",
    'X-Binary-Element-Type: "signed 32-bit integer"',
    "X-Binary-Element-Byte-Order: LITTLE_ENDIAN",
    "X-Binary-Number-of-Elements: 6224001",
    "X-Binary-Size-Fastest-Dimension: 2463",
    "X-Binary-Size-Second-Dimension: 2527",
    "X-Binary-Size-Padding: 4095",
}

# (pin column, line prefix, suffix) for per-frame values pinned in projects.tsv
PINNED = [
    ("exposure_s", "# Exposure_time ", " s"),
    ("exposure_period_s", "# Exposure_period ", " s"),
    ("count_cutoff", "# Count_cutoff ", " counts"),
    ("n_excluded_pixels", "# N_excluded_pixels = ", ""),
    ("wavelength_a", "# Wavelength ", " A"),
    ("distance_m", "# Detector_distance ", " m"),
    ("beam_xy_px", "# Beam_xy (", ") pixels"),
    ("start_angle_deg", "# Start_angle ", " deg."),
    ("angle_increment_deg", "# Angle_increment ", " deg."),
    ("binary_size", "X-Binary-Size: ", ""),
    ("content_md5", "Content-MD5: ", ""),
]


def fail(msg: str) -> None:
    print(f"VERIFY FAILED: {msg}", file=sys.stderr)
    sys.exit(1)


def read_member(prefix: Path, want_name: str, want_size: int) -> bytes:
    with gzip.GzipFile(prefix, "rb") as raw:
        try:
            with tarfile.open(fileobj=raw, mode="r|") as tar:
                for member in tar:
                    if member.isfile() and member.name.endswith(".cbf"):
                        if member.name != want_name or member.size != want_size:
                            fail(f"{prefix.name}: first .cbf is {member.name} ({member.size} B)")
                        data = tar.extractfile(member).read(want_size)
                        if len(data) != want_size:
                            fail(f"{prefix.name}: member truncated ({len(data)} B)")
                        return data
        except EOFError:
            fail(f"{prefix.name}: compressed prefix ends inside the CBF member")
    fail(f"{prefix.name}: no .cbf member")
    raise AssertionError


def parse_header(member: bytes, pin: dict[str, str]) -> tuple[int, int, str]:
    """Return (binary offset, binary size, md5) after checking regime and pins."""
    cut = member.index(b"\x0c\x1a\x04\xd5")
    lines = member[:cut].decode("ascii").split("\r\n")
    stripped = [ln.strip() for ln in lines]
    for want in REGIME:
        if stripped.count(want) != 1:
            fail(f"{pin['project']}: regime line {want!r} count {stripped.count(want)}")
    for col, pre, suf in PINNED:
        hits = [ln[len(pre):len(ln) - len(suf)] for ln in lines if ln.startswith(pre) and ln.endswith(suf)]
        if hits != [pin[col]]:
            fail(f"{pin['project']}: header {col}={hits} differs from pin {pin[col]!r}")
    stamps = [ln[2:] for ln in lines if ln.startswith("# 20") and ln[6] == "/"]
    if stamps != [pin["cbf_timestamp"]]:
        fail(f"{pin['project']}: timestamp {stamps} differs from pin")
    return cut + 4, int(pin["binary_size"]), pin["content_md5"]


def byte_offset_decode(data: bytes, n: int) -> list[int]:
    """Plain byte-by-byte CBF byte-offset decoder (independent of the build's)."""
    out = [0] * n
    acc = 0
    i = 0
    size = len(data)
    for k in range(n):
        if i >= size:
            fail("byte-offset stream ended early")
        b = data[i]
        if b != 0x80:
            delta = b - 256 if b > 127 else b
            i += 1
        else:
            delta = int.from_bytes(data[i + 1:i + 3], "little", signed=True)
            i += 3
            if delta == -0x8000:
                delta = int.from_bytes(data[i:i + 4], "little", signed=True)
                i += 4
                if delta == -0x80000000:
                    delta = int.from_bytes(data[i:i + 8], "little", signed=True)
                    i += 8
        acc += delta
        if not -0x80000000 <= acc <= 0x7FFFFFFF:
            fail("decoded value outside int32")
        out[k] = acc
    if i != size:
        fail(f"byte-offset stream has {size - i} unused bytes")
    return out


def stats_of(values: list[int]) -> dict[str, object]:
    counts = collections.Counter(values)
    keys = sorted(counts)
    nonneg = [v for v in keys if v >= 0]
    n_act = sum(counts[v] for v in nonneg)
    acc = 0
    med = None
    for v in nonneg:
        acc += counts[v]
        if acc * 2 > n_act:
            med = v
            break
    gap_x = {x for k in range(1, 5) for x in range(k * 494 - 7, k * 494)}
    gap_y = {y for k in range(1, 12) for y in range(k * 212 - 17, k * 212)}
    bad_gap = 0
    extra_const = 0
    for y in range(NY):
        row = values[y * NX:(y + 1) * NX]
        if y in gap_y:
            bad_gap += sum(1 for v in row if v != -1)
        else:
            bad_gap += sum(1 for x in gap_x if row[x] != -1)
            if len(set(row)) == 1:
                extra_const += 1
    return {
        "min": keys[0], "max": keys[-1], "distinct": len(keys),
        "modal_fraction": max(counts.values()) / NPIX, "active_fraction": n_act / NPIX,
        "median_active": med, "m1": counts.get(-1, 0), "m2": counts.get(-2, 0),
        "gt65535": sum(c for v, c in counts.items() if v > 65535),
        "ge100": sum(c for v, c in counts.items() if v >= 100),
        "bad_gap": bad_gap, "extra_const": extra_const,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--download-dir", type=Path, required=True)
    ap.add_argument("--data-root", type=Path, required=True)
    ap.add_argument("--manifest", type=Path, required=True)
    args = ap.parse_args()
    with PINS.open(newline="", encoding="utf-8") as handle:
        pins = [{k: ("" if x == "-" else x) for k, x in row.items()} for row in csv.DictReader(handle, delimiter="\t")]
    index_path = args.data_root / "index" / DATASET_ID / "samples.jsonl"
    if not index_path.is_file():
        fail("missing samples.jsonl; run build.sh")
    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(rows) != len(pins):
        fail(f"index has {len(rows)} rows, pins {len(pins)}")
    sample_dir = args.data_root / "samples" / DATASET_ID / SERIES_ID
    seen = set()
    for pin, row in zip(pins, rows):
        project = pin["project"]
        prefix = args.download_dir / f"{project}.tgz.prefix"
        member = read_member(prefix, pin["member"], int(pin["member_size"]))
        off, nbytes, md5 = parse_header(member, pin)
        binary = member[off:off + nbytes]
        if len(binary) != nbytes or len(member) < off + nbytes + 4095:
            fail(f"{project}: binary section truncated")
        if base64.b64encode(hashlib.md5(binary).digest()).decode() != md5:
            fail(f"{project}: Content-MD5 mismatch")
        values = byte_offset_decode(binary, NPIX)
        pixels = b"".join(v.to_bytes(4, "little", signed=True) for v in values)
        sha = hashlib.sha256(pixels).hexdigest()
        if sha in seen:
            fail(f"{project}: duplicate frame")
        seen.add(sha)
        stem = pin["member"].rsplit("/", 1)[1][:-4]
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{project}__{stem}.i32le"
        sample = args.data_root / rel
        if not sample.is_file() or sample.read_bytes() != pixels:
            fail(f"{project}: sample bytes differ from re-derived frame")
        st = stats_of(values)
        problems = []
        if st["min"] == st["max"] or st["distinct"] < 128:
            problems.append("degenerate")
        if st["min"] < -2:
            problems.append(f"unknown negative value {st['min']}")
        if st["modal_fraction"] > 0.5:
            problems.append("dominated by one value")
        if st["active_fraction"] < 0.85:
            problems.append("too few active pixels")
        if st["bad_gap"]:
            problems.append(f"{st['bad_gap']} gap pixels not -1")
        if st["max"] < 256 or st["ge100"] < 20:
            problems.append("no diffraction signal")
        if st["extra_const"] > 16:
            problems.append("constant rows outside gaps")
        if problems:
            fail(f"{project}: {problems}")
        expect = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel, "numeric_kind": "int",
            "bit_width": 32, "endianness": "little", "element_size_bytes": 4, "sample_size_bytes": FRAME,
            "value_count": NPIX, "sha256": sha, "min": st["min"], "max": st["max"],
            "median_active": st["median_active"], "count_minus1": st["m1"], "count_minus2": st["m2"],
            "pixels_gt_65535": st["gt65535"], "project": project, "doi": pin["doi"], "source_url": pin["url"],
            "source_member": pin["member"], "shape": [NY, NX], "content_md5": md5,
        }
        for key, value in expect.items():
            if row.get(key) != value:
                fail(f"{project}: index {key}={row.get(key)!r}, expected {value!r}")
        if abs(row.get("fraction_minus1", -1) - st["m1"] / NPIX) > 1e-6:
            fail(f"{project}: index fraction_minus1 mismatch")
        print(f"verified {project} min={st['min']} max={st['max']} median_active={st['median_active']} "
              f"frac_-1={st['m1'] / NPIX:.4f} n_-2={st['m2']} (header excluded {pin['n_excluded_pixels']}) "
              f"n_gt_65535={st['gt65535']}", flush=True)
    on_disk = sorted(p.name for p in sample_dir.iterdir())
    if on_disk != sorted(Path(r["sample_path"]).name for r in rows):
        fail("sample directory does not match the index")
    manifest = tomllib.loads(args.manifest.read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest series missing")
    if series[0]["sample_count"] != len(rows) or series[0]["total_size_bytes"] != FRAME * len(rows):
        fail(f"manifest sample_count/total_size_bytes {series[0]['sample_count']}/{series[0]['total_size_bytes']} "
             f"!= realized {len(rows)}/{FRAME * len(rows)}")
    if FRAME * len(rows) > 1_000_000_000:
        fail("primary output exceeds 1,000,000,000 bytes")
    stats = json.loads((args.data_root / "filtered" / DATASET_ID / "ingest_stats.json").read_text(encoding="utf-8"))
    if stats.get("sample_count") != len(rows) or [f["frame_sha256"] for f in stats["frames"]] != [r["sha256"] for r in rows]:
        fail("ingest_stats.json disagrees with the index")
    print(json.dumps({"verified_samples": len(rows), "total_size_bytes": FRAME * len(rows),
                      "frames_with_values_gt_65535": sum(1 for r in rows if r["pixels_gt_65535"] > 0)}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
