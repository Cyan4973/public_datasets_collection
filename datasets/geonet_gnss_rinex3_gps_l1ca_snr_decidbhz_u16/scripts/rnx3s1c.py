#!/usr/bin/env python3
"""RINEX 3 observation-file reader for the GPS S1C column (build side).

Pure standard library. Used by discover_probe.py (header classification of a
gzip prefix), build_s1c.py (full station-day extraction) and the download
semantic check. verify_s1c.py deliberately does NOT import this module.

RINEX 3.0x layout used here (RINEX 3.05 spec, section 5 / table A2-A3):
  header records: label in columns 61-80;
    'RINEX VERSION / TYPE'  F9.2 version, col 21 'O', col 41 system
    'REC # / TYPE / VERS'   A20 number, A20 type, A20 firmware
    'SYS / # / OBS TYPES'   A1 system, I5 count (cols 4-6), then 13 x (1X,A3)
                            from col 8; continuation lines have col 1 blank
    'SIGNAL STRENGTH UNIT'  A20
    'INTERVAL'              F10.3
  epoch record: '>' yyyy mm dd hh mm ss.sssssss, epoch flag (col 32),
    number of satellites / special records (cols 33-35)
  observation record: A3 satellite id, then per obs type F14.3 + LLI + SSI
    i.e. field j occupies columns [3+16j, 3+16j+14) (0-based); lines may be
    right-trimmed, so a missing or blank field means "no observation".
"""
import datetime
import gzip
import re
import zlib

KEEP_RECEIVERS = ("TRIMBLE NETR9", "TRIMBLE ALLOY")
FIELD_RE = re.compile(rb"^ *-?[0-9]+\.[0-9]{3}$")
MIN_VALUES = 10000
MIN_PRNS = 8
MIN_DBHZ_CODE = 100    # 10.0 dB-Hz
MAX_DBHZ_CODE = 700    # 70.0 dB-Hz


class RinexError(Exception):
    pass


def parse_header_lines(lines):
    """lines: iterable of str header lines (up to and including END OF HEADER).

    Returns a dict; raises RinexError on malformed mandatory records."""
    h = {"obs_types": {}, "end": False, "receiver_type": "", "receiver_fw": "",
         "version": "", "file_type": "", "system": "", "snr_unit": "",
         "interval": None, "first_obs": None, "marker": ""}
    cur_sys = None
    for raw in lines:
        line = raw.rstrip("\r\n")
        label = line[60:80].strip()
        if label == "RINEX VERSION / TYPE":
            h["version"] = line[0:9].strip()
            h["file_type"] = line[20:21]
            h["system"] = line[40:41]
        elif label == "MARKER NAME":
            h["marker"] = line[0:60].strip()
        elif label == "REC # / TYPE / VERS":
            h["receiver_type"] = line[20:40].strip()
            h["receiver_fw"] = line[40:60].strip()
        elif label == "SYS / # / OBS TYPES":
            sysc = line[0:1]
            if sysc != " ":
                try:
                    n = int(line[3:6])
                except ValueError:
                    raise RinexError("bad SYS / # / OBS TYPES count: %r" % line)
                cur_sys = sysc
                h["obs_types"][sysc] = {"n": n, "types": []}
            elif cur_sys is None:
                raise RinexError("OBS TYPES continuation without system line")
            for i in range(13):
                t = line[7 + 4 * i:10 + 4 * i].strip()
                if t:
                    h["obs_types"][cur_sys]["types"].append(t)
        elif label == "SIGNAL STRENGTH UNIT":
            h["snr_unit"] = line[0:20].strip()
        elif label == "INTERVAL":
            try:
                h["interval"] = float(line[0:10])
            except ValueError:
                raise RinexError("bad INTERVAL: %r" % line)
        elif label == "TIME OF FIRST OBS":
            try:
                h["first_obs"] = (int(line[0:6]), int(line[6:12]), int(line[12:18]))
            except ValueError:
                raise RinexError("bad TIME OF FIRST OBS: %r" % line)
        elif label == "END OF HEADER":
            h["end"] = True
            break
    for sysc, rec in h["obs_types"].items():
        if len(rec["types"]) != rec["n"]:
            raise RinexError("system %s declares %d obs types but lists %d"
                             % (sysc, rec["n"], len(rec["types"])))
    g = h["obs_types"].get("G")
    h["g_types"] = g["types"] if g else []
    h["s1c_index"] = g["types"].index("S1C") if g and "S1C" in g["types"] else -1
    return h


def header_reject_reason(h, year, doy):
    """Return '' when the header qualifies, else a short reason code."""
    if not h["end"]:
        return "header_incomplete"
    if not (h["version"].startswith("3.0") and h["file_type"] == "O"):
        return "not_rinex3_obs"
    if h["receiver_type"] not in KEEP_RECEIVERS:
        return "receiver_other"
    if h["snr_unit"] != "DBHZ":
        return "snr_unit_not_dbhz"
    if h["s1c_index"] < 0:
        return "no_gps_s1c"
    if h["interval"] is None or abs(h["interval"] - 30.0) > 1e-6:
        return "interval_not_30s"
    if h["first_obs"] is not None:
        y, m, d = h["first_obs"]
        if datetime.date(y, m, d) != datetime.date(year, 1, 1) + datetime.timedelta(doy - 1):
            return "first_obs_not_file_day"
    return ""


def decode_field(fld):
    """fld: bytes slice of one F14.3 field (possibly short/blank).

    Returns None for blank, the integer deci-dB-Hz code when on the 0.1
    lattice, or raises ValueError('offlattice'/'malformed')."""
    if not fld.strip():
        return None
    if not FIELD_RE.match(fld):
        raise ValueError("malformed")
    milli = int(fld.replace(b".", b""))
    if milli % 100:
        raise ValueError("offlattice")
    return milli // 100


def gunzip_prefix_lines(blob):
    """Decompress as much of a gzip prefix as possible; return complete lines."""
    d = zlib.decompressobj(31)
    try:
        out = d.decompress(blob)
    except zlib.error:
        out = b""
    text = out.decode("ascii", "replace")
    parts = text.split("\n")
    return parts[:-1]  # drop the possibly truncated last line


def extract_s1c(path, year, doy):
    """Stream one .rnx.gz file. Returns (header, per_prn dict prn->list[int], stats).

    Raises RinexError for structural problems; ValueError('offlattice') or
    ValueError('malformed') or ValueError('range') if any GPS S1C value fails."""
    day0 = datetime.datetime(year, 1, 1) + datetime.timedelta(doy - 1)
    per_prn = {}
    stats = {"epochs": 0, "skipped_epochs": 0, "blank": 0, "event_records": 0}
    with gzip.open(path, "rb") as fh:
        hlines = []
        for raw in fh:
            hlines.append(raw.decode("ascii", "replace"))
            if raw[60:73] == b"END OF HEADER":
                break
        h = parse_header_lines(hlines)
        reason = header_reject_reason(h, year, doy)
        if reason:
            raise RinexError("header:" + reason)
        j = h["s1c_index"]
        lo, hi = 3 + 16 * j, 3 + 16 * j + 14
        last_sec = -1
        it = iter(fh)
        for raw in it:
            if raw[:1] != b">":
                raise RinexError("expected epoch record, got %r" % raw[:40])
            try:
                yy = int(raw[2:6]); mo = int(raw[7:9]); dd = int(raw[10:12])
                hh = int(raw[13:15]); mi = int(raw[16:18]); ss = float(raw[18:29])
                flag = int(raw[31:32]); nrec = int(raw[32:35])
            except ValueError:
                raise RinexError("bad epoch record %r" % raw[:40])
            recs = []
            for _ in range(nrec):
                r = next(it, None)
                if r is None:
                    raise RinexError("truncated epoch")
                recs.append(r)
            if flag not in (0, 1):
                stats["event_records"] += nrec
                continue
            t = datetime.datetime(yy, mo, dd, hh, mi) - day0
            sec = t.days * 86400 + t.seconds + ss
            isec = int(round(sec))
            if abs(sec - isec) > 1e-6 or isec % 30 or not (0 <= isec < 86400) or isec <= last_sec:
                stats["skipped_epochs"] += 1
                continue
            last_sec = isec
            stats["epochs"] += 1
            for r in recs:
                if r[:1] != b"G":
                    continue
                try:
                    prn = int(r[1:3])
                except ValueError:
                    raise RinexError("bad satellite id %r" % r[:3])
                v = decode_field(r[lo:hi].rstrip(b"\r\n"))
                if v is None:
                    stats["blank"] += 1
                    continue
                if not (MIN_DBHZ_CODE <= v <= MAX_DBHZ_CODE):
                    raise ValueError("range")
                per_prn.setdefault(prn, []).append(v)
    return h, per_prn, stats
