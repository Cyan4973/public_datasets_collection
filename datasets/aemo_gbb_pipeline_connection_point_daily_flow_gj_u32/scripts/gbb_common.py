"""Shared parsing for the AEMO GBB GasBBPipelineConnectionFlow bulk files.

Used by validate_zip.py (download) and build.py. verify.py deliberately does
NOT import this module; it re-implements the decode independently.
"""
from __future__ import annotations

import csv
import io
import re
import zipfile

DATASET_ID = "aemo_gbb_pipeline_connection_point_daily_flow_gj_u32"
GAS_DATE_CUTOFF = "2026/11/30"  # inclusive, YYYY/MM/DD (lexicographically ordered)
HEADER = [
    "GasDate", "FacilityName", "FacilityId", "ConnectionPointName",
    "ConnectionPointId", "ActualQuantity", "FlowDirection", "State",
    "LocationName", "LocationId", "Quality", "LastUpdated",
]
FILES = [
    # (local file name, expected single CSV member)
    ("GasBBPipelineConnectionFlow_2018_2023.zip", "GasBBPipelineConnectionFlow_2018_2023.CSV"),
    ("GasBBPipelineConnectionFlow_2023_2028.zip", "GasBBPipelineConnectionFlow_2023_2028.CSV"),
]
DIRECTIONS = ("DELIVERY", "RECEIPT")
QUALITIES = ("OK", "NIL")

RE_DATE = re.compile(r"^[0-9]{4}/[0-9]{2}/[0-9]{2}$")
RE_TS = re.compile(r"^[0-9]{4}/[0-9]{2}/[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2}$")
RE_ID = re.compile(r"^[0-9]+$")
RE_QTY = re.compile(r"^([0-9]+)\.([0-9]{3})$")  # exactly 3 decimals, non-negative
U32_MAX = 0xFFFFFFFF


class GBBError(ValueError):
    pass


def tj_to_gj(text: str) -> int:
    """Exact TJ decimal string (3 decimals) -> integer GJ. No float()."""
    m = RE_QTY.fullmatch(text)
    if not m:
        raise GBBError(f"ActualQuantity {text!r} is not a non-negative decimal with exactly 3 decimals")
    v = int(m.group(1)) * 1000 + int(m.group(2))
    if v > U32_MAX:
        raise GBBError(f"ActualQuantity {text!r} exceeds uint32 GJ")
    return v


def open_member(zip_path: str, member: str):
    zf = zipfile.ZipFile(zip_path)
    names = zf.namelist()
    if names != [member]:
        raise GBBError(f"{zip_path}: expected single member {member!r}, found {names!r}")
    return zf, zf.open(member)


def iter_rows(zip_path: str, member: str):
    """Yield validated row tuples:
    (gas_date, cp_id, direction, quality, gj_or_None, last_updated, facility_id, cp_name, state)
    Raises GBBError on any structural problem. NIL rows yield gj=None
    (their ActualQuantity, empty or 0.000, is not a measurement)."""
    zf, fh = open_member(zip_path, member)
    with zf, fh:
        text = io.TextIOWrapper(fh, encoding="utf-8", newline="")
        reader = csv.reader(text)
        header = next(reader)
        if header and header[0].startswith("\ufeff"):
            header[0] = header[0][1:]
        if header != HEADER:
            raise GBBError(f"{member}: unexpected header {header!r}")
        for lineno, row in enumerate(reader, start=2):
            if not row:
                continue
            if len(row) != len(HEADER):
                raise GBBError(f"{member}:{lineno}: {len(row)} fields")
            gd, _fname, fid, cpname, cpid, qty, direction, state, _ln, _lid, quality, lu = row
            if not RE_DATE.fullmatch(gd):
                raise GBBError(f"{member}:{lineno}: bad GasDate {gd!r}")
            if not RE_TS.fullmatch(lu):
                raise GBBError(f"{member}:{lineno}: bad LastUpdated {lu!r}")
            if not RE_ID.fullmatch(cpid) or not RE_ID.fullmatch(fid):
                raise GBBError(f"{member}:{lineno}: bad ids {cpid!r} {fid!r}")
            if direction not in DIRECTIONS:
                raise GBBError(f"{member}:{lineno}: bad FlowDirection {direction!r}")
            if quality not in QUALITIES:
                raise GBBError(f"{member}:{lineno}: unknown Quality {quality!r}")
            if quality == "OK":
                try:
                    gj = tj_to_gj(qty)
                except GBBError as exc:
                    raise GBBError(f"{member}:{lineno}: {exc}") from None
            else:
                if qty not in ("", "0.000") and not RE_QTY.fullmatch(qty):
                    raise GBBError(f"{member}:{lineno}: NIL row with malformed quantity {qty!r}")
                gj = None
            yield (gd, int(cpid), direction, quality, gj, lu, int(fid), cpname.strip(), state)
