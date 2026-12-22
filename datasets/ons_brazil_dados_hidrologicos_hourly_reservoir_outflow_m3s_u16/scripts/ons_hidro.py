"""Shared helpers for the ONS DADOS_HIDROLOGICOS_HO recipe (build side).

Parquet access goes through minipq.iter_column. The value policy for
val_vazaodefluente (DOUBLE, m3/s) used by ons_build.py lives here;
ons_verify.py re-implements it independently.
"""

from __future__ import annotations

import datetime
import hashlib
import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import minipq  # noqa: E402

DATASET_ID = "ons_brazil_dados_hidrologicos_hourly_reservoir_outflow_m3s_u16"
SERIES_ID = "ons_reservoir_outflow_m3s_u16"
VALUE_COLUMN = "val_vazaodefluente"
EXPECTED_COLUMNS = [
    "id_subsistema", "nom_subsistema", "tip_reservatorio", "nom_bacia", "id_reservatorio",
    "nom_reservatorio", "cod_usina", "din_instante", "val_nivelmontante", "val_niveljusante",
    "val_volumeutil", "val_vazaoafluente", "val_vazaodefluente", "val_vazaoturbinada",
    "val_vazaovertida", "val_vazaooutrasestruturas", "val_vazaotransferida",
    "val_vazaovertidanaoturbinavel",
]
# physical types required for the columns the recipe reads
REQUIRED_TYPES = {"val_vazaodefluente": 5, "din_instante": 3, "id_reservatorio": 6}
MIN_ROWS = 50_000
JULIAN_UNIX_EPOCH = 2440588


def file_digests(path: str) -> tuple[int, str, str]:
    md5 = hashlib.md5()
    sha = hashlib.sha256()
    n = 0
    with open(path, "rb") as fh:
        while True:
            b = fh.read(1 << 20)
            if not b:
                break
            n += len(b)
            md5.update(b)
            sha.update(b)
    return n, md5.hexdigest(), sha.hexdigest()


def open_parquet(path: str):
    """Return (fh, info, columns-by-name) after schema checks."""
    size = os.path.getsize(path)
    fh = open(path, "rb")
    head = fh.read(4)
    if head != minipq.MAGIC:
        raise minipq.ParquetError(f"{path}: missing leading PAR1 magic")
    fh.seek(max(0, size - (4 << 20)))
    tail = fh.read()
    meta, _ = minipq.read_footer(tail, size)
    info = minipq.describe(meta)
    names = [leaf["name"] for leaf in info["leaves"]]
    if names != EXPECTED_COLUMNS:
        raise minipq.ParquetError(f"{path}: unexpected columns {names}")
    if len(info["row_groups"]) != 1:
        raise minipq.ParquetError(f"{path}: expected one row group, got {len(info['row_groups'])}")
    cols = {c["path"]: c for c in info["row_groups"][0]["columns"]}
    for name, ptype in REQUIRED_TYPES.items():
        if cols[name]["type"] != ptype:
            raise minipq.ParquetError(f"{path}: column {name} has physical type {cols[name]['type']}, expected {ptype}")
        if cols[name]["num_values"] != info["num_rows"]:
            raise minipq.ParquetError(f"{path}: column {name} value count != num_rows")
    leaves = {leaf["name"]: leaf for leaf in info["leaves"]}
    for name in REQUIRED_TYPES:
        if leaves[name]["repetition"] not in (0, 1):
            raise minipq.ParquetError(f"{path}: column {name} is repeated")
    if info["num_rows"] < MIN_ROWS:
        raise minipq.ParquetError(f"{path}: only {info['num_rows']} rows (< {MIN_ROWS})")
    return fh, info, cols, leaves


def read_column(fh, cols, leaves, name):
    return list(minipq.iter_column(fh, cols[name], leaves[name]["repetition"]))


def int96_to_datetime(b: bytes) -> datetime.datetime:
    nanos = int.from_bytes(b[:8], "little")
    jday = int.from_bytes(b[8:12], "little")
    return datetime.datetime(1970, 1, 1) + datetime.timedelta(days=jday - JULIAN_UNIX_EPOCH, microseconds=nanos // 1000)


def month_window(month: str) -> tuple[datetime.datetime, datetime.datetime]:
    """Allowed din_instante range of a month file: [first day 00:00, next month 00:00].

    din_instante is the hour END (ONS: 'A Hora Fim (01:00) representa o
    intervalo entre 00:00 até 00:59'); the last hour of a day is written
    23:59:00. A few files also carry a first-day 00:00 instant.
    """
    y, m = map(int, month.split("_"))
    lo = datetime.datetime(y, m, 1)
    hi = datetime.datetime(y + (m == 12), 1 if m == 12 else m + 1, 1)
    return lo, hi


def classify(value):
    """Build-side value policy for one val_vazaodefluente cell.

    Returns ('ok', int) or one of ('missing'|'nonint'|'negative'|'over', None).
    """
    if value is None:
        return "missing", None
    if not math.isfinite(value) or value != math.floor(value):
        return "nonint", None
    if value < 0:
        return "negative", None
    if value > 65535:
        return "over", None
    return "ok", int(value)
