#!/usr/bin/env python3
"""Build samples for cxc_chandra_acis_aspect_solution_pointing_f64 from local files only.

Per pinned pcadf*_asol1.fits.gz (one natural record = one aspect-solution
file), emit:
  chandra_asol_mnc_ra_dec_roll_f64 (primary):  N rows x (ra, dec, roll), LE f64
  chandra_asol_time_f64            (auxiliary): N row times, LE f64
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import struct
import sys
from array import array
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import asol_fits as A  # noqa: E402

DATASET_ID = "cxc_chandra_acis_aspect_solution_pointing_f64"
PRIMARY = "chandra_asol_mnc_ra_dec_roll_f64"
TIME = "chandra_asol_time_f64"
NOMINAL_DT = 0.25625
GAP_FACTOR = 1.5          # dt > 1.5 * nominal counts as a time gap (rows kept)
MAX_OFFSET_DEG = 0.1      # max angular distance of the MNC x-axis from RA_NOM/DEC_NOM


def angular_sep_deg(ra1, dec1, ra2, dec2) -> float:
    r = math.radians
    s = (math.sin(r(dec1 - dec2) / 2) ** 2
         + math.cos(r(dec1)) * math.cos(r(dec2)) * math.sin(r(ra1 - ra2) / 2) ** 2)
    return math.degrees(2 * math.asin(min(1.0, math.sqrt(s))))


class BuildError(ValueError):
    pass


def extract(raw: bytes):
    """Return (cards, times, radecroll, stats) from a decompressed asol1 FITS."""
    _primary, cards, data_off, nrows = A.open_asol(raw)
    probs = A.check_aspsol_header(cards)
    if probs:
        raise BuildError("; ".join(probs))
    size, padded = A.data_unit_span(cards)
    if data_off + padded > len(raw):
        raise BuildError("truncated data unit")
    data = memoryview(raw)[data_off : data_off + size]
    times = array("d")
    rdr = array("d")
    unpack_t = struct.Struct(">d").unpack_from
    unpack_p = struct.Struct(">3d").unpack_from
    for i in range(nrows):
        base = i * A.ROW_BYTES
        times.append(unpack_t(data, base)[0])
        rdr.extend(unpack_p(data, base + 56))
    if nrows < 2:
        raise BuildError("fewer than 2 rows")
    if not all(math.isfinite(v) for v in times) or not all(math.isfinite(v) for v in rdr):
        raise BuildError("non-finite time or ra/dec/roll value")
    gaps = 0
    max_dt = 0.0
    min_dt = math.inf
    for a, b in zip(times, times[1:]):
        dt = b - a
        if dt <= 0:
            raise BuildError(f"time not strictly increasing at {a}")
        max_dt = max(max_dt, dt)
        min_dt = min(min_dt, dt)
        if dt > GAP_FACTOR * NOMINAL_DT:
            gaps += 1
    ra = rdr[0::3]
    dec = rdr[1::3]
    roll = rdr[2::3]
    if not (all(0.0 <= v < 360.0 for v in ra) and all(-90.0 <= v <= 90.0 for v in dec)
            and all(0.0 <= v < 360.0 for v in roll)):
        raise BuildError("ra/dec/roll outside their angular domains")
    for name, col in (("ra", ra), ("dec", dec), ("roll", roll)):
        if min(col) == max(col):
            raise BuildError(f"{name} column is constant")
    ra_nom, dec_nom = float(cards["RA_NOM"]), float(cards["DEC_NOM"])
    step = max(1, nrows // 2000)
    max_off = max(angular_sep_deg(ra[i], dec[i], ra_nom, dec_nom) for i in range(0, nrows, step))
    max_off = max(max_off, angular_sep_deg(ra[-1], dec[-1], ra_nom, dec_nom))
    if max_off > MAX_OFFSET_DEG:
        raise BuildError(f"pointing leaves the nominal position by {max_off:.4f} deg")
    stats = {
        "rows": nrows,
        "time_first": times[0],
        "time_last": times[-1],
        "min_dt": min_dt,
        "max_dt": max_dt,
        "time_gaps_gt_1p5x": gaps,
        "max_offset_from_nominal_deg": max_off,
        "ra_span_deg": max(ra) - min(ra),
        "dec_span_deg": max(dec) - min(dec),
        "roll_span_deg": max(roll) - min(roll),
    }
    return cards, times, rdr, stats


def to_le_bytes(values: array) -> bytes:
    out = array("d", values)
    if sys.byteorder != "little":
        out.byteswap()
    return out.tobytes()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sources", required=True)
    ap.add_argument("--data-dir", required=True, type=Path)
    args = ap.parse_args()
    data = args.data_dir.resolve()
    dl = data / "downloads" / DATASET_ID / "asol"
    samples = data / "samples" / DATASET_ID
    index_dir = data / "index" / DATASET_ID
    filtered = data / "filtered" / DATASET_ID
    for d in (samples / PRIMARY, samples / TIME, index_dir, filtered):
        d.mkdir(parents=True, exist_ok=True)
    for stale in samples.rglob("*.bin"):
        stale.unlink()

    with open(args.sources, encoding="utf-8", newline="") as handle:
        sources = list(csv.DictReader(handle, delimiter="\t"))

    index_rows, file_stats = [], []
    primary_values = primary_bytes = 0
    for src in sources:
        path = dl / src["file_name"]
        blob = path.read_bytes()
        if len(blob) != int(src["size_bytes"]):
            raise SystemExit(f"{path.name}: size differs from pin; re-run download.sh")
        sha = hashlib.sha256(blob).hexdigest()
        if src.get("sha256", "-").strip("-") and src["sha256"] != sha:
            raise SystemExit(f"{path.name}: sha256 differs from pin")
        raw = A.read_fits_gz(path)
        try:
            cards, times, rdr, stats = extract(raw)
        except (BuildError, A.FitsError) as exc:
            raise SystemExit(f"{path.name}: {exc}")
        probs = A.regime_problems(cards, int(src["obsid"]))
        if probs:
            raise SystemExit(f"{path.name}: {'; '.join(probs)}")
        if stats["rows"] != int(src["naxis2"]):
            raise SystemExit(f"{path.name}: row count differs from pin")
        stem = src["file_name"].removesuffix(".fits.gz")
        n = stats["rows"]
        for series, values, shape, role in (
            (PRIMARY, rdr, [n, 3], "primary"),
            (TIME, times, [n], "auxiliary"),
        ):
            payload = to_le_bytes(values)
            rel = f"samples/{DATASET_ID}/{series}/{stem}.bin"
            (data / rel).write_bytes(payload)
            index_rows.append(
                {
                    "dataset_id": DATASET_ID,
                    "series_id": series,
                    "sample_path": rel,
                    "numeric_kind": "float",
                    "bit_width": 64,
                    "endianness": "little",
                    "float_format": "ieee754",
                    "element_size_bytes": 8,
                    "sample_size_bytes": len(payload),
                    "value_count": len(values),
                    "shape": shape,
                    "role": role,
                    "min": min(values),
                    "max": max(values),
                    "obsid": int(src["obsid"]),
                    "source_file": src["file_name"],
                    "source_sha256": sha,
                }
            )
            if role == "primary":
                primary_values += len(values)
                primary_bytes += len(payload)
        file_stats.append({"file_name": src["file_name"], "obsid": int(src["obsid"]), "sha256": sha,
                           "pitchamp_deg": float(cards["PITCHAMP"]), "yawamp_deg": float(cards["YAWAMP"]), **stats})
        print(f"{src['file_name']}: rows={n} gaps={stats['time_gaps_gt_1p5x']} max_dt={stats['max_dt']:.5f} "
              f"max_offset={stats['max_offset_from_nominal_deg']:.5f} deg")

    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as handle:
        for row in index_rows:
            handle.write(json.dumps(row) + "\n")
    summary = {
        "dataset_id": DATASET_ID,
        "files": len(file_stats),
        "obsids": len({s["obsid"] for s in file_stats}),
        "primary_value_count": primary_values,
        "primary_sample_bytes": primary_bytes,
        "total_rows": sum(s["rows"] for s in file_stats),
        "files_with_time_gaps": sum(1 for s in file_stats if s["time_gaps_gt_1p5x"]),
        "total_time_gaps": sum(s["time_gaps_gt_1p5x"] for s in file_stats),
        "per_file": file_stats,
    }
    (filtered / "file_stats.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    print(f"built files={summary['files']} obsids={summary['obsids']} primary_values={primary_values} "
          f"primary_bytes={primary_bytes} files_with_gaps={summary['files_with_time_gaps']} "
          f"total_gaps={summary['total_time_gaps']}")


if __name__ == "__main__":
    main()
