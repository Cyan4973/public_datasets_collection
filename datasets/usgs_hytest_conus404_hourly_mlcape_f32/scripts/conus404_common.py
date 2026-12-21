"""Shared constants for the CONUS404 hourly MLCAPE recipe (stdlib only)."""

import datetime as _dt

DATASET_ID = "usgs_hytest_conus404_hourly_mlcape_f32"
SERIES_ID = "mlcape_f32"
STORE_URL = "https://usgs.osn.mghpcc.org/hytest/conus404/conus404_hourly.zarr"

# Pinned zarr v2 layout of the MLCAPE array (checked against .zmetadata).
EXPECTED_MLCAPE_ZARRAY = {
    "chunks": [144, 175, 175],
    "compressor": {"id": "zstd", "level": 9},
    "dtype": "<f4",
    "fill_value": "NaN",
    "filters": None,
    "order": "C",
    "shape": [394488, 1015, 1367],
    "zarr_format": 2,
}
EXPECTED_TIME_ZARRAY = {
    "chunks": [46008],
    "compressor": {"id": "zstd", "level": 9},
    "dtype": "<i8",
    "fill_value": None,
    "filters": None,
    "order": "C",
    "shape": [394488],
    "zarr_format": 2,
}
TIME_UNITS = "hours since 1979-10-01 00:00:00"
EPOCH = _dt.datetime(1979, 10, 1, 0, 0, 0)

NT_TOTAL = 394488
NY, NX = 1015, 1367            # south_north, west_east
CT, CY, CX = 144, 175, 175     # chunk shape (time, y, x)
NCY = (NY + CY - 1) // CY      # 6 chunk rows
NCX = (NX + CX - 1) // CX      # 8 chunk columns
TIME_CHUNK = 46008
CHUNK_VALUES = CT * CY * CX
CHUNK_BYTES = CHUNK_VALUES * 4  # 17,640,000: zarr v2 edge chunks are stored padded
FIELD_VALUES = NY * NX           # 1,387,505
FIELD_BYTES = FIELD_VALUES * 4   # 5,550,020

# Three 144-hour time blocks (block b covers hours 144*b .. 144*b+143 since the
# epoch) in different decades: June 1985, May 2004, September 2021.
BLOCKS = [348, 1500, 2552]
HOUR_STRIDE = 6
HOUR_OFFSETS = list(range(0, CT, HOUR_STRIDE))  # 0, 6, ..., 138 -> 24 fields per block

# Missing/degenerate policy thresholds shared by build and verify.
MAX_FIELD_ZERO_FRACTION = 0.95
MIN_FIELD_DISTINCT = 10000
MAX_SERIES_ZERO_FRACTION = 0.80


def rows_in_chunk_row(cy: int) -> int:
    return min(CY, NY - cy * CY)


def cols_in_chunk_col(cx: int) -> int:
    return min(CX, NX - cx * CX)


def valid_time(hour_index: int) -> _dt.datetime:
    return EPOCH + _dt.timedelta(hours=hour_index)


def sample_name(hour_index: int) -> str:
    return f"conus404_mlcape_h{hour_index:06d}_{valid_time(hour_index):%Y%m%dT%H}Z.f32"


def chunk_key(block: int, cy: int, cx: int) -> str:
    return f"MLCAPE/{block}.{cy}.{cx}"
