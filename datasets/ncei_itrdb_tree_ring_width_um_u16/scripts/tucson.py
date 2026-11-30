"""Strict pure-stdlib parser for ITRDB Tucson decadal ring-width files (.rwl).

Tucson decadal layout (ITRDB treeinfo.txt / dplR read.tucson):
  cols 1-8   series id (left part of the line)
  cols 9-12  year of the first value on the line (cols 8-12 for negative years)
  cols 13-   up to ten 6-character right-aligned integer fields
Each series ends with an end-of-series marker as its final value:
  -9999  -> values are in 0.001 mm (micrometres)
    999  -> values are in 0.01 mm

The parser never guesses. Optional header lines are accepted only before the
first data line; any later unparseable line, any break in year continuity
inside a series (duplicated or missing decade lines, shifted columns), any
series without a marker, and any negative value other than the final marker
raise TucsonError so the caller can skip and log the file.
"""

import re

FIELD_RE = re.compile(r"^ *-?\d+$")
YEAR_RE = re.compile(r"^ *-?\d+$")
MAX_HEADER_LINES = 40
MARKER_UM = -9999
MARKER_CMM = 999


class TucsonError(Exception):
    pass


def parse_data_line(line):
    """Return (series_id, year, [values]) or None when the line is not data."""
    if len(line) < 18:
        return None
    body = line[12:]
    if len(body) % 6 != 0:
        return None
    nfields = len(body) // 6
    if nfields < 1 or nfields > 10:
        return None
    if line[7] == "-":
        year_s, sid = line[7:12], line[:7]
    else:
        year_s, sid = line[8:12], line[:8]
    if not YEAR_RE.match(year_s):
        return None
    year = int(year_s)
    if year < -10000 or year > 2100:
        return None
    vals = []
    for k in range(nfields):
        f = body[6 * k: 6 * k + 6]
        if not FIELD_RE.match(f):
            return None
        vals.append(int(f))
    sid = sid.strip()
    if not sid:
        return None
    return sid, year, vals


def parse_tucson(data):
    """Parse bytes of a Tucson .rwl file.

    Returns dict with keys: header (list[str]), series (list of dicts with
    id, start_year, values (markers removed), marker).
    """
    if b"\x00" in data:
        raise TucsonError("binary content (NUL byte)")
    text = data.decode("latin-1")
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    header = []
    series = []
    cur = None  # dict with id, start_year, next_year, raw (values incl. marker)
    seen_data = False
    for lineno, raw in enumerate(lines, 1):
        line = raw.rstrip(" \t\x1a")
        if not line.strip():
            continue
        rec = parse_data_line(line)
        if rec is None:
            if not seen_data and len(header) < MAX_HEADER_LINES:
                header.append(line)
                continue
            raise TucsonError(f"line {lineno}: unparseable non-header line")
        seen_data = True
        sid, year, vals = rec
        if cur is not None and sid == cur["id"]:
            if year != cur["next_year"]:
                raise TucsonError(
                    f"line {lineno}: series {sid} year {year} != expected {cur['next_year']}"
                )
        else:
            if cur is not None:
                series.append(_close(cur))
            cur = {"id": sid, "start_year": year, "next_year": year, "raw": []}
        cur["raw"].extend(vals)
        cur["next_year"] = year + len(vals)
    if cur is not None:
        series.append(_close(cur))
    if not series:
        raise TucsonError("no data series")
    ids = [s["id"] for s in series]
    if len(set(ids)) != len(ids):
        raise TucsonError("duplicate series id (split or repeated series)")
    return {"header": header, "series": series}


def _close(cur):
    raw = cur["raw"]
    marker = raw[-1]
    if marker not in (MARKER_UM, MARKER_CMM):
        raise TucsonError(f"series {cur['id']} has no end marker (last value {marker})")
    vals = raw[:-1]
    if not vals:
        raise TucsonError(f"series {cur['id']} is empty")
    for v in vals:
        if v < 0:
            raise TucsonError(f"series {cur['id']} has negative value {v}")
        if v > 65535:
            raise TucsonError(f"series {cur['id']} value {v} exceeds uint16")
    return {"id": cur["id"], "start_year": cur["start_year"], "values": vals, "marker": marker}


def classify_precision(parsed):
    markers = {s["marker"] for s in parsed["series"]}
    if markers == {MARKER_UM}:
        return "um"
    if markers == {MARKER_CMM}:
        return "cmm"
    return "mixed"
