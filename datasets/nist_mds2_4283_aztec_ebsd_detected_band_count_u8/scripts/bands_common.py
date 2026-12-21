#!/usr/bin/env python3
"""Shared constants, map table and per-map decode for the NIST mds2-4283
AZtec EBSD detected-band-count recipe (used by build, selftest)."""
from __future__ import annotations

import csv
import struct
from pathlib import Path

import h5oina as H

DATASET_ID = "nist_mds2_4283_aztec_ebsd_detected_band_count_u8"
SERIES_ID = "ebsd_detected_band_count_u8"
BASE_URL = "https://data.nist.gov/od/ds/ark:/88434/mds2-4283"

P_BANDS = "1/EBSD/Data/Bands"
P_PHASE = "1/EBSD/Data/Phase"
P_X = "1/EBSD/Data/X"
P_Y = "1/EBSD/Data/Y"
P_XCELLS = "1/EBSD/Header/X Cells"
P_YCELLS = "1/EBSD/Header/Y Cells"
P_CAP = "1/EBSD/Header/Number Bands Detected"
P_EXPOSURE = "1/EBSD/Header/Camera Exposure Time"
P_HITRATE = "1/EBSD/Header/Hit Rate"
P_HOUGH = "1/EBSD/Header/Hough Resolution"

# Map dimensions stated in the upstream README (x_cells, y_cells).
README_DIMS = {"IN718": (983, 676), "M789": (983, 676), "Ti64": (976, 671), "SS304": (967, 665)}
EXPECTED_MAPS = {"IN718": 12, "M789": 10, "Ti64": 10, "SS304": 12}
EXPECTED_TOTAL_DOWNLOAD = 755005722

# Degenerate-content policy (shared by build and verify).
MIN_DISTINCT = 2
MIN_NONZERO_FRACTION = 0.005
CAP_RANGE = (4, 20)


class MapError(ValueError):
    pass


def load_maps(recipe_dir: Path) -> list[dict]:
    rows = []
    with open(recipe_dir / "maps.tsv", newline="") as fh:
        for row in csv.DictReader(fh, delimiter="\t"):
            for key in ("trial", "size_bytes", "achieved_fps", "x_cells", "y_cells"):
                row[key] = int(row[key])
            rows.append(row)
    counts: dict[str, int] = {}
    for row in rows:
        counts[row["specimen"]] = counts.get(row["specimen"], 0) + 1
        if (row["x_cells"], row["y_cells"]) != README_DIMS[row["specimen"]]:
            raise MapError(f"maps.tsv dims for {row['map_id']} disagree with README")
        if not row["remote_path"].startswith(row["specimen"] + "/") or not row["remote_path"].endswith(".h5oina"):
            raise MapError(f"unexpected remote path {row['remote_path']}")
    if counts != EXPECTED_MAPS:
        raise MapError(f"maps.tsv specimen counts {counts} != {EXPECTED_MAPS}")
    if sum(r["size_bytes"] for r in rows) != EXPECTED_TOTAL_DOWNLOAD:
        raise MapError("maps.tsv total size differs from the pinned RMM total")
    if len({r["map_id"] for r in rows}) != len(rows):
        raise MapError("duplicate map_id in maps.tsv")
    return rows


def histogram(raw: bytes) -> list[int]:
    return [raw.count(bytes([v])) for v in range(256)]


_NONZERO = bytes([0] + [1] * 255)


def zero_mask(raw: bytes) -> bytes:
    """1 where the byte is non-zero, 0 where it is zero."""
    return raw.translate(_NONZERO)


def stats_of(raw: bytes) -> dict:
    hist = histogram(raw)
    n = len(raw)
    present = [v for v in range(256) if hist[v]]
    mode = max(range(256), key=lambda v: hist[v])
    return {
        "value_count": n,
        "min": present[0],
        "max": present[-1],
        "distinct": len(present),
        "histogram": {str(v): hist[v] for v in present},
        "zero_fraction": hist[0] / n,
        "mode_value": mode,
        "mode_fraction": hist[mode] / n,
        "sum": sum(v * hist[v] for v in present),
    }


def check_content(raw: bytes, cap: int, label: str) -> dict:
    """Degenerate-content and value-domain policy shared by build and verify."""
    st = stats_of(raw)
    if st["max"] > cap:
        raise MapError(f"{label}: band count {st['max']} exceeds the header cap {cap}")
    if st["distinct"] < MIN_DISTINCT:
        raise MapError(f"{label}: constant map (single value {st['min']})")
    if 1.0 - st["zero_fraction"] < MIN_NONZERO_FRACTION:
        raise MapError(f"{label}: only {1.0 - st['zero_fraction']:.4%} non-zero pixels")
    return st


def _f32_at(raw: bytes, i: int) -> float:
    return struct.unpack_from("<f", raw, 4 * i)[0]


def decode_map(buf, row: dict) -> tuple[bytes, dict]:
    """Decode and validate one map's Bands raster; return (uint8 bytes, report)."""
    label = row["map_id"]
    reader = H.Reader(buf)
    xc = H.read_scalar(reader, P_XCELLS)
    yc = H.read_scalar(reader, P_YCELLS)
    if (xc, yc) != (row["x_cells"], row["y_cells"]):
        raise MapError(f"{label}: header X/Y Cells {xc}x{yc} != expected {row['x_cells']}x{row['y_cells']}")
    cap = H.read_scalar(reader, P_CAP)
    if not CAP_RANGE[0] <= cap <= CAP_RANGE[1]:
        raise MapError(f"{label}: implausible Number Bands Detected {cap}")
    exposure = H.read_scalar(reader, P_EXPOSURE)
    hit_rate = H.read_scalar(reader, P_HITRATE)
    hough = H.read_scalar(reader, P_HOUGH)

    ds = reader.dataset(P_BANDS)
    if ds.kind != "uint" or ds.element_size != 1:
        raise MapError(f"{label}: Bands datatype is {ds.kind}{8 * ds.element_size}, expected uint8")
    if ds.shape != (xc * yc,):
        raise MapError(f"{label}: Bands shape {ds.shape} != ({xc * yc},)")
    dec = H.decode_dataset(reader, ds)
    raw = dec.raw
    if len(raw) != xc * yc or dec.kept_sum != sum(raw):
        raise MapError(f"{label}: Bands assembly inconsistent")
    st = check_content(raw, cap, label)

    # Bands == 0 exactly where AZtec found no solution (Phase == 0).
    pds = reader.dataset(P_PHASE)
    if pds.kind != "uint" or pds.element_size != 1 or pds.shape != ds.shape:
        raise MapError(f"{label}: Phase dataset is not uint8 of the same shape")
    phase = H.decode_dataset(reader, pds).raw
    if zero_mask(raw) != zero_mask(phase):
        raise MapError(f"{label}: Bands == 0 does not coincide with Phase == 0 (unindexed)")
    # AZtec's header Hit Rate (percent) is the indexed fraction of the map.
    if abs(hit_rate / 100.0 - (1.0 - st["zero_fraction"])) > 1e-4:
        raise MapError(f"{label}: header Hit Rate {hit_rate} disagrees with non-zero fraction "
                       f"{1.0 - st['zero_fraction']:.6f}")

    # Row-major check from the stored X/Y stage coordinates: X varies fastest.
    xs = H.decode_dataset(reader, reader.dataset(P_X)).raw
    ys = H.decode_dataset(reader, reader.dataset(P_Y)).raw
    if len(xs) != 4 * xc * yc or len(ys) != 4 * xc * yc:
        raise MapError(f"{label}: X/Y coordinate arrays have the wrong length")
    if not (_f32_at(xs, 1) > _f32_at(xs, 0) and _f32_at(xs, xc - 1) > _f32_at(xs, xc - 2)
            and _f32_at(xs, xc) == _f32_at(xs, 0) and _f32_at(ys, xc - 1) == _f32_at(ys, 0)
            and _f32_at(ys, xc) > _f32_at(ys, 0) and _f32_at(ys, xc * yc - 1) > _f32_at(ys, xc * (yc - 1) - 1)):
        raise MapError(f"{label}: X/Y coordinates are not row-major with X fastest")

    report = {
        "map_id": label,
        "specimen": row["specimen"],
        "trial": row["trial"],
        "x_cells": xc,
        "y_cells": yc,
        "band_cap": cap,
        "hough_resolution": hough,
        "camera_exposure_time": round(exposure, 6),
        "header_hit_rate": round(hit_rate, 6),
        "indexed_fraction": 1.0 - st["zero_fraction"],
        "chunks": dec.chunk_count,
        **st,
    }
    return raw, report
