"""Shared helpers for the MAVEN ROSE TNF Data Type 16 recipe (pure stdlib).

The PDS4 label of each TNF product declares five Table_Binary blocks; the
"Carrier Frequency Observable (Data Type 16)" block is located, and every field
offset is computed from the label's Group_Field_Binary nesting
(group_location + field_location, both 1-based) instead of being hard-coded.
The expected layout below is only used to *detect drift*: if a label ever
declares a different offset/type for a field we use, we fail loudly.
"""

import math
import struct
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone

NS = "{http://pds.nasa.gov/pds4/pds/v1}"
DT16_TAG = "(Data Type 16)"
RECORD_LENGTH = 220

# name -> (0-based byte offset in the 220-byte record, PDS4 data_type, length)
EXPECTED_FIELDS = {
    "SFDU Control Authority": (0, "ASCII_String", 4),
    "SFDU Label Version ID": (4, "ASCII_String", 1),
    "SFDU Class ID": (5, "ASCII_String", 1),
    "SFDU Data Description ID": (8, "ASCII_String", 4),
    "SFDU Length": (12, "UnsignedMSB8", 8),
    "Header Aggregation CHDO Type": (20, "UnsignedMSB2", 2),
    "Header Aggregation CHDO Length": (22, "UnsignedMSB2", 2),
    "Primary Header CHDO Type": (24, "UnsignedMSB2", 2),
    "Primary Header CHDO Length": (26, "UnsignedMSB2", 2),
    "Major Data Class": (28, "UnsignedByte", 1),
    "Minor Data Class": (29, "UnsignedByte", 1),
    "Format Code": (31, "UnsignedByte", 1),
    "secondary_chdo_type": (32, "UnsignedMSB2", 2),
    "secondary_chdo_length": (34, "UnsignedMSB2", 2),
    "year": (44, "UnsignedMSB2", 2),
    "doy": (46, "UnsignedMSB2", 2),
    "sec": (48, "IEEE754MSBDouble", 8),
    "ul_band": (63, "UnsignedByte", 1),
    "dl_dss_id": (82, "UnsignedByte", 1),
    "dl_chan_num": (84, "UnsignedByte", 1),
    "prdx_mode": (85, "UnsignedByte", 1),
    "ul_prdx_stn": (86, "UnsignedByte", 1),
    "carr_lock_stat": (97, "UnsignedByte", 1),
    "vld_dop_mode": (113, "UnsignedByte", 1),
    "vld_dl_band": (115, "UnsignedByte", 1),
    "chdo_type": (160, "UnsignedMSB2", 2),
    "chdo_length": (162, "UnsignedMSB2", 2),
    "obs_cnt_time": (190, "IEEE754MSBSingle", 4),
    "rcv_carr_obs": (194, "IEEE754MSBDouble", 8),
}

# Constant header values every DT16 record must carry.
HEADER_CONSTANTS = {
    "SFDU Control Authority": b"NJPL",
    "SFDU Label Version ID": b"2",
    "SFDU Class ID": b"I",
    "SFDU Data Description ID": b"C125",
    "SFDU Length": RECORD_LENGTH - 20,
    "Header Aggregation CHDO Type": 1,
    "Header Aggregation CHDO Length": 136,  # primary (8) + secondary (128)
    "Primary Header CHDO Type": 2,
    "Primary Header CHDO Length": 4,
    "Major Data Class": 6,
    "Minor Data Class": 14,
    "Format Code": 16,
    "secondary_chdo_type": 134,
    "secondary_chdo_length": 124,
    "chdo_type": 10,
    "chdo_length": 56,
}

# Selection policy (shared by build.py; verify.py re-implements it by itself).
KEEP_DL_BAND = 2          # vld_dl_band: X band
KEEP_LOCK = 4             # carr_lock_stat: In Lock
KEEP_PRDX_MODE = 2        # prdx_mode: two-way predicts (uplink = downlink station)
KEEP_COUNT_TIME = 1.0     # obs_cnt_time seconds
VALUE_MIN = -8.50e9       # plausible X-band sky-frequency window (Hz, TNF sign)
VALUE_MAX = -8.40e9
MIN_SAMPLE_RECORDS = 1000

_FMT = {
    "UnsignedByte": ">B",
    "UnsignedMSB2": ">H",
    "UnsignedMSB4": ">I",
    "UnsignedMSB8": ">Q",
    "IEEE754MSBSingle": ">f",
    "IEEE754MSBDouble": ">d",
}


def _txt(elem, name):
    x = elem.find(NS + name)
    return None if x is None or x.text is None else x.text.strip()


class LabelError(Exception):
    pass


def parse_label(path):
    """Return a dict describing the DT16 table of one TNF label."""
    root = ET.parse(path).getroot()
    lid = _txt(root.find(NS + "Identification_Area"), "logical_identifier")
    fobj = root.find(f"{NS}File_Area_Observational/{NS}File")
    if fobj is None:
        raise LabelError("no File_Area_Observational/File")
    out = {
        "lid": lid,
        "file_name": _txt(fobj, "file_name"),
        "file_size": int(_txt(fobj, "file_size")),
        "md5": _txt(fobj, "md5_checksum"),
        "tables": [],
    }
    dt16 = []
    for tb in root.iter(NS + "Table_Binary"):
        name = " ".join(_txt(tb, "name").split())
        rb = tb.find(NS + "Record_Binary")
        tinfo = {
            "name": name,
            "offset": int(_txt(tb, "offset")),
            "records": int(_txt(tb, "records")),
            "record_length": int(_txt(rb, "record_length")),
        }
        out["tables"].append(tinfo)
        if DT16_TAG in name:
            fields = {}
            for g in rb.findall(NS + "Group_Field_Binary"):
                if int(_txt(g, "repetitions")) != 1:
                    raise LabelError("DT16 group with repetitions != 1")
                gloc = int(_txt(g, "group_location"))
                for fb in g.findall(NS + "Field_Binary"):
                    fname = _txt(fb, "name")
                    floc = int(_txt(fb, "field_location"))
                    off = (gloc - 1) + (floc - 1)
                    rec = (off, _txt(fb, "data_type"), int(_txt(fb, "field_length")))
                    if fname in fields and fname in EXPECTED_FIELDS:
                        raise LabelError(f"duplicate DT16 field {fname}")
                    fields.setdefault(fname, rec)
            tinfo["fields"] = fields
            dt16.append(tinfo)
    if len(dt16) != 1:
        raise LabelError(f"expected exactly one DT16 table, found {len(dt16)}")
    t = dt16[0]
    if t["record_length"] != RECORD_LENGTH:
        raise LabelError(f"DT16 record_length {t['record_length']} != {RECORD_LENGTH}")
    for fname, exp in EXPECTED_FIELDS.items():
        got = t["fields"].get(fname)
        if got != exp:
            raise LabelError(f"DT16 layout drift for {fname}: label {got}, expected {exp}")
    end = t["offset"] + t["records"] * RECORD_LENGTH
    if t["records"] <= 0 or end > out["file_size"]:
        raise LabelError("DT16 table outside the declared file size")
    # Tables must tile the file in label order without overlap.
    pos = 0
    for tb in sorted(out["tables"], key=lambda x: x["offset"]):
        if tb["offset"] != pos:
            raise LabelError(f"table {tb['name']} at {tb['offset']} != expected {pos}")
        pos += tb["records"] * tb["record_length"]
    if pos != out["file_size"]:
        raise LabelError(f"tables end at {pos} != file_size {out['file_size']}")
    out["dt16"] = t
    return out


def field_getter(fields, name):
    off, dtype, length = fields[name]
    if dtype == "ASCII_String":
        return lambda rec: rec[off:off + length]
    fmt = _FMT[dtype]
    return lambda rec: struct.unpack_from(fmt, rec, off)[0]


class RecordError(Exception):
    pass


def iter_records(blob, label):
    """Yield one decoded dict per DT16 record, validating every header."""
    t = label["dt16"]
    n = t["records"]
    if len(blob) != n * RECORD_LENGTH:
        raise RecordError(f"table bytes {len(blob)} != {n} x {RECORD_LENGTH}")
    g = {name: field_getter(t["fields"], name) for name in EXPECTED_FIELDS}
    consts = [(name, g[name], val) for name, val in HEADER_CONSTANTS.items()]
    for i in range(n):
        rec = blob[i * RECORD_LENGTH:(i + 1) * RECORD_LENGTH]
        for name, get, val in consts:
            if get(rec) != val:
                raise RecordError(f"record {i}: {name}={get(rec)!r} expected {val!r}")
        yield {
            "i": i,
            "year": g["year"](rec),
            "doy": g["doy"](rec),
            "sec": g["sec"](rec),
            "ul_band": g["ul_band"](rec),
            "dl_dss_id": g["dl_dss_id"](rec),
            "dl_chan_num": g["dl_chan_num"](rec),
            "prdx_mode": g["prdx_mode"](rec),
            "ul_prdx_stn": g["ul_prdx_stn"](rec),
            "carr_lock_stat": g["carr_lock_stat"](rec),
            "vld_dop_mode": g["vld_dop_mode"](rec),
            "vld_dl_band": g["vld_dl_band"](rec),
            "obs_cnt_time": g["obs_cnt_time"](rec),
            "rcv_carr_obs": g["rcv_carr_obs"](rec),
        }


def abs_time(year, doy, sec):
    """Seconds since 2000-01-01T00:00:00 (UTC-like day count, no leap seconds)."""
    if not (2010 <= year <= 2100 and 1 <= doy <= 366 and 0.0 <= sec < 86401.0):
        raise RecordError(f"bad time tag {year} {doy} {sec}")
    days = (date(year, 1, 1) - date(2000, 1, 1)).days + doy - 1
    return days * 86400.0 + sec


def iso(year, doy, sec):
    d = datetime(year, 1, 1, tzinfo=timezone.utc) + timedelta(days=doy - 1, seconds=sec)
    return d.strftime("%Y-%m-%dT%H:%M:%S.%fZ")[:-4] + "Z"


def drop_reason(r):
    """Return None to keep the record, else a short reason string."""
    if r["vld_dl_band"] != KEEP_DL_BAND:
        return "not_x_band"
    if r["prdx_mode"] != KEEP_PRDX_MODE:
        return f"prdx_mode_{r['prdx_mode']}"
    if r["ul_prdx_stn"] != r["dl_dss_id"]:
        return "uplink_station_differs"
    if r["carr_lock_stat"] != KEEP_LOCK:
        return f"lock_{r['carr_lock_stat']}"
    if r["obs_cnt_time"] != KEEP_COUNT_TIME:
        return "count_time_not_1s"
    v = r["rcv_carr_obs"]
    if not math.isfinite(v) or not (VALUE_MIN <= v <= VALUE_MAX):
        return "value_out_of_window"
    return None
