#!/usr/bin/env python3
"""Build int32 centimetre ice-thickness frames from Bedmap3 MCoRDS standardised CSVs.

Streams each pinned CSV line by line (never holds a whole file in memory),
validates the ACDD header block and the column header, groups rows by
contiguous ``trajectory_id`` (one CReSIS radar frame), drops the -9999
no-pick sentinel, converts every remaining ``land_ice_thickness (m)`` token
exactly to integer centimetres with Decimal (fatal if a token is not on the
0.01 m lattice), and writes one little-endian int32 sample per retained frame.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import struct
import sys
from decimal import Decimal
from pathlib import Path

DATASET_ID = "bas_pdc_bedmap3_mcords_radar_ice_thickness_cm_i32"
SERIES_ID = "land_ice_thickness_cm_i32"
EXPECTED_HEADER = (
    "trajectory_id,trace_number,longitude (degree_east),latitude (degree_north),date,"
    "time_UTC,surface_altitude (m),land_ice_thickness (m),bedrock_altitude (m),"
    "two_way_travel_time (m),aircraft_altitude (m),along_track_distance (m)"
)
N_COLS = 12
THICK_COL = 7
LICENSE_LINE = "#license: https://creativecommons.org/licenses/by/4.0/"
METADATA_LINE = "#metadata_link: https://doi.org/10.5285/91523ff9-d621-46b3-87f7-ffb6efcd1847"
SENTINELS = frozenset({"-9999", "-9999.0", "-9999.00"})
NEGATIVE_ZERO = frozenset({"-0", "-0.0", "-0.00"})  # IEEE signed-zero print artefact == 0 cm
LATTICE_RE = re.compile(r"^(0|[1-9][0-9]*)(?:\.([0-9]{1,2}))?$")
MIN_FRAME_VALUES = 1000
MAX_MODE_SHARE = 0.8
MAX_THICKNESS_CM = 500_000  # 5 km; Antarctic maximum is ~4.9 km
SAFE_RE = re.compile(r"[^A-Za-z0-9_.-]")


def read_sources(path: Path) -> list[dict]:
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        name, size, sha, instrument = line.split("\t")
        out.append({"name": name, "size": int(size), "sha256": sha, "instrument": instrument})
    return out


def campaign_of(name: str) -> str:
    assert name.endswith("_AIR_BM3.csv"), name
    return name[: -len("_AIR_BM3.csv")]


def to_cm(token: str) -> int:
    """Exact Decimal conversion; raises ValueError for off-lattice tokens."""
    if not LATTICE_RE.match(token):
        raise ValueError(f"thickness token not on non-negative 0.01 m lattice: {token!r}")
    scaled = Decimal(token) * 100
    cm = int(scaled)
    if Decimal(cm) != scaled:
        raise ValueError(f"thickness token has more than 2 decimals: {token!r}")
    return cm


def self_test() -> None:
    assert to_cm("0.0") == 0
    assert to_cm("642.62") == 64262
    assert to_cm("880.8") == 88080
    assert to_cm("1933") == 193300
    assert to_cm("4771.05") == 477105
    for bad in ("642.625", "-3.2", "1e3", "", "nan", "01.2", "12.", " 12.3"):
        try:
            to_cm(bad)
        except ValueError:
            continue
        raise AssertionError(f"accepted bad token {bad!r}")
    packed = struct.pack("<3i", 0, 64262, 477105)
    assert packed == bytes.fromhex("00000000" "06fb0000" "b1470700"), packed.hex()


def mode_share(values: list[int]) -> float:
    counts: dict[int, int] = {}
    for v in values:
        counts[v] = counts.get(v, 0) + 1
    return max(counts.values()) / len(values)


def iter_frames(path: Path, stats: dict):
    """Yield (trajectory_id, rows_in_frame, values_cm) for each contiguous frame."""
    header_seen = False
    comments: list[str] = []
    seen: set[str] = set()
    cur_tid = None
    cur_rows = 0
    cur_vals: list[int] = []
    decimals = {0: 0, 1: 0, 2: 0}
    with path.open("r", encoding="utf-8", newline="") as fh:
        for lineno, line in enumerate(fh, 1):
            if not line.endswith("\n"):
                raise SystemExit(f"{path.name}:{lineno}: truncated final line")
            line = line.rstrip("\r\n")
            if not header_seen:
                if line.startswith("#"):
                    comments.append(line)
                    continue
                if line != EXPECTED_HEADER:
                    raise SystemExit(f"{path.name}: unexpected column header {line!r}")
                if LICENSE_LINE not in comments or METADATA_LINE not in comments:
                    raise SystemExit(f"{path.name}: missing CC BY 4.0 license or Bedmap3 metadata_link line")
                stats["instrument"] = next((c.split(":", 1)[1].strip() for c in comments if c.startswith("#instrument:")), "")
                header_seen = True
                continue
            fields = line.split(",")
            if len(fields) != N_COLS:
                raise SystemExit(f"{path.name}:{lineno}: expected {N_COLS} fields, got {len(fields)}")
            tid = fields[0]
            if tid != cur_tid:
                if cur_tid is not None:
                    yield cur_tid, cur_rows, cur_vals
                if tid in seen:
                    raise SystemExit(f"{path.name}:{lineno}: trajectory_id {tid!r} is not contiguous")
                seen.add(tid)
                cur_tid, cur_rows, cur_vals = tid, 0, []
            cur_rows += 1
            stats["rows"] += 1
            token = fields[THICK_COL]
            if token in SENTINELS:
                stats["sentinel_rows"] += 1
                continue
            if token in NEGATIVE_ZERO:
                stats["negative_zero_tokens"] += 1
                token = token[1:]
            try:
                cm = to_cm(token)
            except ValueError as exc:
                raise SystemExit(f"{path.name}:{lineno}: {exc}")
            if cm > MAX_THICKNESS_CM:
                raise SystemExit(f"{path.name}:{lineno}: implausible thickness {token!r}")
            frac = token.partition(".")[2]
            decimals[len(frac)] += 1
            if cm == 0:
                stats["zero_values"] += 1
            stats["valid_values"] += 1
            cur_vals.append(cm)
    if not header_seen:
        raise SystemExit(f"{path.name}: no column header found")
    if cur_tid is not None:
        yield cur_tid, cur_rows, cur_vals
    stats["decimal_census"] = {str(k): v for k, v in decimals.items()}


def build(args) -> None:
    self_test()
    sources = read_sources(Path(args.sources))
    data_root = Path(args.data_root).resolve()
    downloads = Path(args.downloads)
    series_dir = Path(args.samples_dir) / SERIES_ID
    index_path = Path(args.index)
    stats_path = Path(args.stats)
    if series_dir.exists():
        for old in series_dir.iterdir():
            old.unlink()
    series_dir.mkdir(parents=True, exist_ok=True)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)

    rows_out = []
    file_stats = []
    agg = hashlib.sha256()
    for fidx, src in enumerate(sources):
        path = downloads / src["name"]
        if not path.is_file() or path.stat().st_size != src["size"]:
            raise SystemExit(f"missing or wrong-size download {path}")
        campaign = campaign_of(src["name"])
        st = {"file": src["name"], "rows": 0, "sentinel_rows": 0, "valid_values": 0, "zero_values": 0,
              "negative_zero_tokens": 0, "frames": 0, "frames_kept": 0, "frames_short": 0, "frames_mode_dominated": 0,
              "kept_values": 0}
        for ordinal, (tid, nrows, vals) in enumerate(iter_frames(path, st)):
            st["frames"] += 1
            if len(vals) < MIN_FRAME_VALUES:
                st["frames_short"] += 1
                continue
            if mode_share(vals) >= MAX_MODE_SHARE:
                st["frames_mode_dominated"] += 1
                continue
            payload = struct.pack(f"<{len(vals)}i", *vals)
            name = f"{fidx:02d}_{campaign}__{ordinal:05d}_{SAFE_RE.sub('_', tid)}.bin"
            out = series_dir / name
            out.write_bytes(payload)
            digest = hashlib.sha256(payload).hexdigest()
            agg.update(payload)
            rows_out.append({
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": str(out.resolve().relative_to(data_root)),
                "numeric_kind": "int",
                "bit_width": 32,
                "endianness": "little",
                "element_size_bytes": 4,
                "sample_size_bytes": len(payload),
                "value_count": len(vals),
                "source_file": src["name"],
                "trajectory_id": tid,
                "frame_ordinal_in_file": ordinal,
                "source_rows": nrows,
                "min": min(vals),
                "max": max(vals),
                "sha256": digest,
            })
            st["frames_kept"] += 1
            st["kept_values"] += len(vals)
        if st["instrument"] != src["instrument"]:
            raise SystemExit(f"{src['name']}: instrument header {st['instrument']!r} != pinned {src['instrument']!r}")
        print(json.dumps(st, sort_keys=True), flush=True)
        file_stats.append(st)

    with index_path.open("w", encoding="utf-8") as fh:
        for row in rows_out:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    counts = sorted(r["value_count"] for r in rows_out)
    summary = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_count": len(rows_out),
        "total_values": sum(counts),
        "total_size_bytes": 4 * sum(counts),
        "median_values": counts[len(counts) // 2] if counts else 0,
        "min_values": counts[0] if counts else 0,
        "max_values": counts[-1] if counts else 0,
        "aggregate_sha256": agg.hexdigest(),
        "files": file_stats,
    }
    stats_path.write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "files"}, sort_keys=True))


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--self-test", action="store_true")
    p.add_argument("--sources")
    p.add_argument("--downloads")
    p.add_argument("--samples-dir")
    p.add_argument("--index")
    p.add_argument("--stats")
    p.add_argument("--data-root")
    args = p.parse_args()
    if args.self_test:
        self_test()
        print("self_test=ok")
        return 0
    build(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
