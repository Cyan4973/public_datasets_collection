#!/usr/bin/env python3
"""Landsat-5 TM Collection-1 Level-1 MTL.txt parsing and semantic checks.

Usage:
    mtl.py check <MTL.txt> <product_id>   validate and print the fields used
                                          (JSON); exit 1 on any mismatch
"""
from __future__ import annotations

import json
import re
import sys

LINE = re.compile(r'^\s*([A-Z0-9_]+)\s*=\s*(.*?)\s*$')


class MtlError(ValueError):
    pass


def parse(text: str) -> dict[str, str]:
    """Flat KEY -> value (quotes stripped). GROUP/END_GROUP lines are skipped."""
    out: dict[str, str] = {}
    for raw in text.splitlines():
        m = LINE.match(raw)
        if not m:
            continue
        key, value = m.group(1), m.group(2)
        if key in ("GROUP", "END_GROUP", "END"):
            continue
        if len(value) >= 2 and value[0] == '"' and value[-1] == '"':
            value = value[1:-1]
        out.setdefault(key, value)
    if not out:
        raise MtlError("no KEY = value lines")
    return out


PRODUCT = re.compile(r"LT05_L1TP_(\d{3})(\d{3})_(\d{8})_(\d{8})_01_T1")


def check(fields: dict[str, str], product_id: str) -> dict:
    m = PRODUCT.fullmatch(product_id)
    if not m:
        raise MtlError(f"{product_id} is not a Landsat-5 TM C1 L1TP T1 product id")
    path, row, acq, _ = m.groups()

    def need(key: str) -> str:
        if key not in fields:
            raise MtlError(f"MTL lacks {key}")
        return fields[key]

    expect = {
        "LANDSAT_PRODUCT_ID": product_id,
        "SPACECRAFT_ID": "LANDSAT_5",
        "SENSOR_ID": "TM",
        "DATA_TYPE": "L1TP",
        "COLLECTION_CATEGORY": "T1",
        "COLLECTION_NUMBER": "01",
        "FILE_NAME_BAND_6": f"{product_id}_B6.TIF",
        "QUANTIZE_CAL_MAX_BAND_6": "255",
        "QUANTIZE_CAL_MIN_BAND_6": "1",
        "GRID_CELL_SIZE_THERMAL": "30.00",
    }
    for key, want in expect.items():
        got = need(key)
        if got != want:
            raise MtlError(f"MTL {key} = {got!r}, expected {want!r}")
    if int(need("WRS_PATH")) != int(path) or int(need("WRS_ROW")) != int(row):
        raise MtlError("MTL WRS path/row differs from the product id")
    if need("DATE_ACQUIRED").replace("-", "") != acq:
        raise MtlError("MTL DATE_ACQUIRED differs from the product id")
    lines, samples = int(need("THERMAL_LINES")), int(need("THERMAL_SAMPLES"))
    if not (5000 <= lines <= 9000 and 5000 <= samples <= 9500):
        raise MtlError(f"implausible thermal grid {lines}x{samples}")
    cloud = float(need("CLOUD_COVER"))
    if not 0.0 <= cloud <= 100.0:
        raise MtlError(f"CLOUD_COVER {cloud} out of range")
    return {
        "product_id": product_id,
        "wrs_path": int(path),
        "wrs_row": int(row),
        "date_acquired": need("DATE_ACQUIRED"),
        "scene_center_time": need("SCENE_CENTER_TIME"),
        "cloud_cover": cloud,
        "cloud_cover_land": float(fields.get("CLOUD_COVER_LAND", "nan")),
        "sun_elevation": float(need("SUN_ELEVATION")),
        "sun_azimuth": float(need("SUN_AZIMUTH")),
        "thermal_lines": lines,
        "thermal_samples": samples,
        "quantize_cal_min": 1,
        "quantize_cal_max": 255,
        "radiance_mult_band_6": float(need("RADIANCE_MULT_BAND_6")),
        "radiance_add_band_6": float(need("RADIANCE_ADD_BAND_6")),
        "k1_constant_band_6": float(need("K1_CONSTANT_BAND_6")),
        "k2_constant_band_6": float(need("K2_CONSTANT_BAND_6")),
        "utm_zone": int(fields.get("UTM_ZONE", "0") or 0),
        "processing_software": fields.get("PROCESSING_SOFTWARE_VERSION", ""),
        "file_date": fields.get("FILE_DATE", ""),
    }


def main(argv: list[str]) -> int:
    if len(argv) == 4 and argv[1] == "check":
        try:
            with open(argv[2], encoding="latin-1") as fh:
                report = check(parse(fh.read()), argv[3])
        except (OSError, MtlError, ValueError) as exc:
            print(f"INVALID {argv[2]}: {exc}", file=sys.stderr)
            return 1
        print(json.dumps(report, sort_keys=True))
        return 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
