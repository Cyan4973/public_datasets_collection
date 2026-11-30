#!/usr/bin/env python3
"""Utah FORGE 16B(78)-32 Sanvean + NOV BlackBox HF at-bit drilling mechanics.

Pure standard library. Subcommands:

  selftest   build a synthetic ZIP of Sanvean-style CSVs and check that the
             build parser (zipfile + csv) and the verify parser (own ZIP
             central-directory walk + raw inflate + str.split) agree, and that
             malformed inputs are rejected
  preflight  validate the downloaded ZIP (size, central-directory SHA-256,
             member names/CRC32/sizes, full CRC check, CSV header per member)
  build      emit one little-endian float64 sample per (bit-run CSV member,
             BBHF channel) plus samples.jsonl and ingest_stats.json
  verify     independently re-derive every sample and index row, compare
             bytes, and check the manifest totals

Native-lattice policy (shared by build and verify): the CSVs interleave the
BlackBox HF tool's native 1 Hz records (one pinned millisecond phase of
DateTime per run, RUNS[11]) with EDR/Sanvean merge rows whose BBHF cells are
linear interpolations between the bracketing native records. Values are
emitted only from native-phase rows. verify additionally proves (a) native
rows step by exactly 1.000 s except the pinned gaps (RUNS[12]) and (b) every
non-missing off-phase cell equals the time interpolation of the bracketing
native records within INTERP_TOL, so dropping them loses no information.

Missing-value policy (shared by build and verify): an empty cell or a cell
whose value is -999.25 is missing and the row is dropped from that channel's
sample only. Any other unparseable or non-finite cell is fatal. A (run,
channel) sample is kept only if it has >= MIN_VALUES values, >= MIN_DISTINCT
distinct values, distinct ratio >= MIN_DISTINCT_RATIO and its most common value
covers <= MAX_TOP_SHARE of it; otherwise it is excluded and reported.
"""
from __future__ import annotations

import argparse
import collections
import csv
import datetime
import hashlib
import io
import json
import math
import os
import struct
import sys
import tempfile
import zipfile
import zlib

DATASET_ID = "gdr_forge_16b_sanvean_blackbox_downhole_drilling_mechanics_f64"
ZIP_NAME = "Sanvean Data with Black Box OUTPUT DATA.zip"
ZIP_SIZE = 179545537
CD_OFFSET = 179544465
CD_SHA256 = "5a96e5fcfcbe914457a1b1de58c39227708fc7332f661fb041c7e706e6716831"
PREFIX = "Sanvean Data with Black Box OUTPUT DATA/"

# seq, run_id, member file name, BHA, tool serial, depth in ft, depth out ft,
# CRC32, compressed size, uncompressed size, local header offset,
# native BBHF timestamp phase (millisecond suffix of DateTime),
# pinned native-lattice gaps ((DateTime of the record before the gap, step ms), ...)
RUNS = [
    (1, "bha11_sn5105", "BHA 11_4_A298329_CNTRLN SN5105_in4980_out5269 - output data.csv", 11, "SN5105", 4980, 5269, 0x614497BF, 19240827, 54435477, 0, ".320", ()),
    (2, "bha12_sn5104", "BHA 12_5_A298329_CNTRLN SN5104_in5269_out5957 - output data.csv", 12, "SN5104", 5269, 5957, 0x069D620C, 26368678, 91261378, 19240960, ".000", ()),
    (3, "bha13_sn5104", "BHA 13_6_A298330_CNTRLN SN5104_in5957_out6545 - output data.csv", 13, "SN5104", 5957, 6545, 0xA1437D45, 24474380, 75842576, 45609771, ".000", ()),
    (4, "bha14_sn2232", "BHA 14_7_A298355_CNTRLN SN2232_in6545_out6610 - output data.csv", 14, "SN2232", 6545, 6610, 0x6D80EC9E, 6922919, 26151703, 70084284, ".000", (("2023/05/17 08:22:50.000", 585000),)),
    (5, "bha15_sn5104", "BHA 15_8_A298329_CNTRLN SN5104_in6610_out6951 - output data.csv", 15, "SN5104", 6610, 6951, 0x1D24BEEF, 34977835, 117831772, 77007336, ".000", (("2023/05/18 02:53:19.000", 35000),)),
    (6, "bha16_sn5104", "BHA 16_9_PART2_A298329_CNTRLN SN5104_in6950_out7584 - output data.csv", 16, "SN5104", 6950, 7584, 0x0A5683DD, 30829327, 91932181, 111985304, ".000", ()),
    (7, "bha17_sn2232", "BHA 17_10_A298358_CNTRLN SN2232_in7584_out8085 - output data.csv", 17, "SN2232", 7584, 8085, 0x525B6429, 36729561, 119997992, 142814770, ".000", ()),
]

# series_id -> CSV column base name (header text before the unit in parentheses)
SERIES = [
    ("bbhf_dwob_mean_uncorr_f64", "BBHF_DWOB_mean_uncorr"),
    ("bbhf_tob_mean_f64", "BBHF_TOB_mean"),
    ("bbhf_gyro_rpm_mean_f64", "BBHF_Gyro_mean"),
    ("bbhf_internal_pressure_mean_f64", "BBHF_IP_mean"),
    ("bbhf_annular_pressure_mean_f64", "BBHF_AP_mean"),
    ("bbhf_temperature_mean_f64", "BBHF_Temp_mean"),
    ("bbhf_lateral_accel_mean_f64", "BBHF_Lateral_Mean"),
    ("bbhf_lateral_accel_sdev_f64", "BBHF_Lateral_Sdev"),
    ("bbhf_axial_accel_mean_f64", "BBHF_Accel_Z_Mean"),
    ("bbhf_axial_accel_sdev_f64", "BBHF_Accel_Z_Sdev"),
]

SENTINEL = -999.25
MIN_VALUES = 1000
MIN_DISTINCT = 200
MIN_DISTINCT_RATIO = 0.01
MAX_TOP_SHARE = 0.5


def log(msg: str) -> None:
    print(msg, flush=True)


def base_name(col: str) -> str:
    return col.split("(", 1)[0].strip()


def parse_cell(s: str, where: str):
    """Return float or None (missing). Fatal on non-finite/unparseable."""
    s = s.strip()
    if s == "":
        return None
    try:
        v = float(s)
    except ValueError:
        raise SystemExit(f"unparseable numeric cell {s!r} at {where}")
    if not math.isfinite(v):
        raise SystemExit(f"non-finite cell {s!r} at {where}")
    if v == SENTINEL:
        return None
    return v


def keep_decision(values) -> tuple[bool, str, dict]:
    n = len(values)
    stats = {"value_count": n}
    if n == 0:
        return False, "no non-missing values", stats
    cnt = collections.Counter(struct.pack("<d", v) for v in values)
    distinct = len(cnt)
    top = cnt.most_common(1)[0][1]
    stats.update(distinct_count=distinct, distinct_ratio=round(distinct / n, 6),
                 top_value_share=round(top / n, 6))
    if n < MIN_VALUES:
        return False, f"value_count {n} < {MIN_VALUES}", stats
    if distinct < MIN_DISTINCT:
        return False, f"distinct {distinct} < {MIN_DISTINCT}", stats
    if distinct / n < MIN_DISTINCT_RATIO:
        return False, f"distinct ratio {distinct / n:.4f} < {MIN_DISTINCT_RATIO}", stats
    if top / n > MAX_TOP_SHARE:
        return False, f"top value share {top / n:.3f} > {MAX_TOP_SHARE}", stats
    return True, "", stats


def sample_relpath(series_id: str, run) -> str:
    seq, run_id = run[0], run[1]
    return f"samples/{DATASET_ID}/{series_id}/{seq:02d}_{run_id}.bin"


# --------------------------------------------------------------------------
# Parser A (build): zipfile + csv module
# --------------------------------------------------------------------------

def parse_member_a(zf: zipfile.ZipFile, member: str, wanted: list[str], phase: str):
    """Every row is field-count and parse checked; values are emitted only
    from rows whose DateTime ends with the run's native BBHF phase."""
    out = {b: [] for b in wanted}
    cnt = {b: {"missing_rows_dropped": 0, "interpolated_rows_dropped": 0,
               "off_phase_missing_rows": 0} for b in wanted}
    cols = None
    header_cols = None
    rows = 0
    native_rows = 0
    pre = 0
    with zf.open(member) as raw:
        text = io.TextIOWrapper(raw, encoding="latin-1", newline="")
        reader = csv.reader(text)
        for row in reader:
            if cols is None:
                if row and row[0] == "DateTime":
                    header_cols = row
                    bases = [base_name(c) for c in row]
                    cols = {}
                    for b in wanted:
                        idx = [i for i, x in enumerate(bases) if x == b]
                        if len(idx) != 1:
                            raise SystemExit(f"{member}: column {b} found {len(idx)} times")
                        cols[b] = idx[0]
                    continue
                if row and not row[0].startswith("#"):
                    raise SystemExit(f"{member}: unexpected pre-header line {row[:3]!r}")
                pre += 1
                continue
            if not row:
                continue
            rows += 1
            if len(row) != len(header_cols):
                raise SystemExit(f"{member}: row {rows} has {len(row)} fields, header {len(header_cols)}")
            native = row[0].endswith(phase)
            native_rows += native
            for b, j in cols.items():
                v = parse_cell(row[j], f"{member} row {rows} col {b}")
                if native:
                    if v is None:
                        cnt[b]["missing_rows_dropped"] += 1
                    else:
                        out[b].append(v)
                elif v is None:
                    cnt[b]["off_phase_missing_rows"] += 1
                else:
                    cnt[b]["interpolated_rows_dropped"] += 1
    if cols is None:
        raise SystemExit(f"{member}: no DateTime header found")
    units = {b: header_cols[cols[b]] for b in wanted}
    return out, cnt, rows, native_rows, units


# --------------------------------------------------------------------------
# Parser B (verify): own central-directory walk + raw inflate + str.split
# --------------------------------------------------------------------------

def read_central_directory(path: str):
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        f.seek(max(0, size - 70000))
        tail = f.read()
    e = tail.rfind(b"PK\x05\x06")
    if e < 0:
        raise SystemExit("EOCD not found")
    _, _, _, _, n, cdsize, cdoff, clen = struct.unpack("<IHHHHIIH", tail[e:e + 22])
    with open(path, "rb") as f:
        f.seek(cdoff)
        cd = f.read(cdsize)
    entries = []
    p = 0
    for _ in range(n):
        if cd[p:p + 4] != b"PK\x01\x02":
            raise SystemExit("bad central directory entry")
        f_ = struct.unpack("<IHHHHHHIIIHHHHHII", cd[p:p + 46])
        nl, el, cl = f_[10], f_[11], f_[12]
        name = cd[p + 46:p + 46 + nl].decode("utf-8")
        entries.append({"name": name, "method": f_[4], "crc": f_[7], "csize": f_[8],
                        "usize": f_[9], "offset": f_[16], "flags": f_[3]})
        p += 46 + nl + el + cl
    return entries, cdoff, size


def iter_member_lines_b(path: str, entry):
    with open(path, "rb") as f:
        f.seek(entry["offset"])
        lh = f.read(30)
        if lh[:4] != b"PK\x03\x04":
            raise SystemExit(f"bad local header for {entry['name']}")
        nl, el = struct.unpack("<HH", lh[26:30])
        f.seek(entry["offset"] + 30 + nl + el)
        if entry["method"] != 8:
            raise SystemExit(f"{entry['name']}: unexpected compression method {entry['method']}")
        d = zlib.decompressobj(-15)
        left = entry["csize"]
        crc = 0
        total = 0
        buf = b""
        while left > 0:
            chunk = f.read(min(1 << 20, left))
            if not chunk:
                raise SystemExit("truncated member data")
            left -= len(chunk)
            data = d.decompress(chunk)
            crc = zlib.crc32(data, crc)
            total += len(data)
            buf += data
            parts = buf.split(b"\n")
            buf = parts.pop()
            for line in parts:
                yield line
        data = d.flush()
        crc = zlib.crc32(data, crc)
        total += len(data)
        buf += data
        parts = buf.split(b"\n")
        buf = parts.pop()
        for line in parts:
            yield line
        if buf:
            yield buf
        if crc != entry["crc"] or total != entry["usize"]:
            raise SystemExit(f"{entry['name']}: CRC/size mismatch after inflate")


INTERP_TOL = 1e-4
NATIVE_STEP_MS = 1000


def parse_datetime_ms_b(ts: str, where: str) -> int:
    """'YYYY/MM/DD HH:MM:SS.mmm' -> integer milliseconds (fixed format)."""
    if (len(ts) != 23 or ts[4] != "/" or ts[7] != "/" or ts[10] != " " or ts[13] != ":"
            or ts[16] != ":" or ts[19] != "."):
        raise SystemExit(f"{where}: unexpected DateTime {ts!r}")
    try:
        y, mo, d = int(ts[0:4]), int(ts[5:7]), int(ts[8:10])
        h, mi, sec, ms = int(ts[11:13]), int(ts[14:16]), int(ts[17:19]), int(ts[20:23])
        days = datetime.date(y, mo, d).toordinal()
    except ValueError:
        raise SystemExit(f"{where}: unexpected DateTime {ts!r}")
    if h > 23 or mi > 59 or sec > 59:
        raise SystemExit(f"{where}: unexpected DateTime {ts!r}")
    return ((days * 24 + h) * 60 + mi) * 60000 + sec * 1000 + ms


def parse_member_b(path: str, entry, wanted: list[str], phase: str, gaps=()):
    """Independent parser that also proves the native-phase filter:
    (a) native-phase rows step by exactly 1.000 s except the pinned gaps;
    (b) every off-phase non-missing cell equals the linear interpolation in
        time of the bracketing native records within INTERP_TOL."""
    if len(phase) != 4 or phase[0] != ".":
        raise SystemExit(f"bad phase {phase!r}")
    phase_ms = int(phase[1:])
    cnt = {b: {"missing_rows_dropped": 0, "interpolated_rows_dropped": 0,
               "off_phase_missing_rows": 0} for b in wanted}
    cols = None
    ncols = None
    units = None
    rows = 0
    native = []   # (t_ms, datetime text, [value or None per wanted])
    off = []      # (t_ms, [value or None per wanted])
    last_t = None
    for raw in iter_member_lines_b(path, entry):
        line = raw.rstrip(b"\r").decode("latin-1")
        if cols is None:
            if line.startswith("DateTime,"):
                hdr = line.split(",")
                ncols = len(hdr)
                cols = {}
                for b in wanted:
                    idx = [i for i, c in enumerate(hdr) if c.split("(")[0].strip() == b]
                    if len(idx) != 1:
                        raise SystemExit(f"{entry['name']}: column {b} found {len(idx)} times")
                    cols[b] = idx[0]
                units = {b: hdr[cols[b]] for b in wanted}
            elif line and not line.startswith("#"):
                raise SystemExit(f"{entry['name']}: unexpected pre-header line")
            continue
        if line == "":
            continue
        if '"' in line:
            raise SystemExit(f"{entry['name']}: quoted data row not expected")
        fields = line.split(",")
        rows += 1
        if len(fields) != ncols:
            raise SystemExit(f"{entry['name']}: row {rows} field count {len(fields)} != {ncols}")
        t = parse_datetime_ms_b(fields[0], f"{entry['name']} row {rows}")
        if last_t is not None and t <= last_t:
            raise SystemExit(f"{entry['name']}: row {rows} DateTime not strictly increasing")
        last_t = t
        vals = []
        for b in wanted:
            s = fields[cols[b]].strip()
            if s == "":
                vals.append(None)
                continue
            v = float(s)
            if not math.isfinite(v):
                raise SystemExit(f"{entry['name']}: non-finite value")
            vals.append(None if v == SENTINEL else v)
        if t % 1000 == phase_ms:
            native.append((t, fields[0], vals))
        else:
            off.append((t, vals))
    if cols is None:
        raise SystemExit(f"{entry['name']}: no DateTime header found")
    # (a) strict native 1 s lattice, pinned gaps only
    pinned = dict(gaps)
    seen_gaps = []
    for (t0, ts0, _), (t1, _, _) in zip(native, native[1:]):
        step = t1 - t0
        if step == NATIVE_STEP_MS:
            continue
        if pinned.get(ts0) != step:
            raise SystemExit(f"{entry['name']}: native-phase step {step} ms after {ts0} is not pinned")
        seen_gaps.append((ts0, step))
    if sorted(seen_gaps) != sorted(pinned.items()):
        raise SystemExit(f"{entry['name']}: pinned native gaps {sorted(pinned.items())} != found {sorted(seen_gaps)}")
    # (b) off-phase rows are linear interpolations of the bracketing native records
    out = {b: [] for b in wanted}
    for _, _, vals in native:
        for b, v in zip(wanted, vals):
            if v is None:
                cnt[b]["missing_rows_dropped"] += 1
            else:
                out[b].append(v)
    max_err = 0.0
    k = 0
    for t, vals in off:
        while k < len(native) and native[k][0] < t:
            k += 1
        for b, v, i in zip(wanted, vals, range(len(wanted))):
            if v is None:
                cnt[b]["off_phase_missing_rows"] += 1
                continue
            cnt[b]["interpolated_rows_dropped"] += 1
            if k == 0 or k == len(native):
                raise SystemExit(f"{entry['name']}: off-phase {b} value at t={t} has no bracketing native records")
            (ta, _, va), (tb, _, vb) = native[k - 1], native[k]
            if va[i] is None or vb[i] is None:
                raise SystemExit(f"{entry['name']}: off-phase {b} value at t={t} brackets a missing native cell")
            interp = va[i] + (vb[i] - va[i]) * (t - ta) / (tb - ta)
            err = abs(v - interp)
            if not err <= INTERP_TOL:
                raise SystemExit(f"{entry['name']}: off-phase {b} value {v} at t={t} is not a linear interpolation "
                                 f"of the native records ({interp}, err {err:.3g})")
            max_err = max(max_err, err)
    log(f"native-lattice check ok member={entry['name']} native_rows={len(native)} off_phase_rows={len(off)} "
        f"gaps={seen_gaps} max_interp_err={max_err:.3g}")
    return out, cnt, rows, len(native), units


# --------------------------------------------------------------------------
# preflight
# --------------------------------------------------------------------------

def check_zip_identity(zip_path: str, runs=RUNS, size=ZIP_SIZE, cd_offset=CD_OFFSET,
                       cd_sha=CD_SHA256, prefix=PREFIX) -> list:
    if os.path.getsize(zip_path) != size:
        raise SystemExit(f"zip size {os.path.getsize(zip_path)} != {size}")
    entries, cdoff, _ = read_central_directory(zip_path)
    if cdoff != cd_offset:
        raise SystemExit(f"central directory offset {cdoff} != {cd_offset}")
    with open(zip_path, "rb") as f:
        f.seek(cdoff)
        h = hashlib.sha256(f.read()).hexdigest()
    if cd_sha and h != cd_sha:
        raise SystemExit(f"central directory sha256 {h} != {cd_sha}")
    if len(entries) != len(runs):
        raise SystemExit(f"member count {len(entries)} != {len(runs)}")
    for e, r in zip(entries, runs):
        exp = (prefix + r[2], r[7], r[8], r[9], r[10])
        got = (e["name"], e["crc"], e["csize"], e["usize"], e["offset"])
        if exp != got:
            raise SystemExit(f"member mismatch: expected {exp} got {got}")
        if e["flags"] & 1:
            raise SystemExit(f"{e['name']}: encrypted member (password-protected zip?)")
    return entries


def cmd_preflight(a) -> None:
    entries = check_zip_identity(a.zip)
    wanted = [b for _, b in SERIES]
    with zipfile.ZipFile(a.zip) as zf:
        bad = zf.testzip()
        if bad is not None:
            raise SystemExit(f"CRC failure in {bad}")
        for e in entries:
            with zf.open(e["name"]) as raw:
                head = raw.read(65536).decode("latin-1").split("\n")
            hdr = [l for l in head if l.startswith("DateTime,")]
            if len(hdr) != 1:
                raise SystemExit(f"{e['name']}: DateTime header not found in first 64 KiB")
            bases = [base_name(c) for c in hdr[0].rstrip("\r").split(",")]
            for b in wanted:
                if bases.count(b) != 1:
                    raise SystemExit(f"{e['name']}: column {b} count {bases.count(b)}")
            log(f"preflight ok member={e['name']} usize={e['usize']} crc={e['crc']:08x} columns={len(bases)}")
    log(f"preflight ok zip={a.zip} members={len(entries)} (all CRC32 verified)")


# --------------------------------------------------------------------------
# build / verify
# --------------------------------------------------------------------------

def pack(values) -> bytes:
    return struct.pack(f"<{len(values)}d", *values)


def stored_minmax(blob: bytes):
    vals = struct.unpack(f"<{len(blob) // 8}d", blob)
    return min(vals), max(vals)


def index_row(series_id, base, run, blob, units, cnt, rows, native_rows, stats) -> dict:
    lo, hi = stored_minmax(blob)
    return {
        "dataset_id": DATASET_ID,
        "series_id": series_id,
        "sample_path": sample_relpath(series_id, run),
        "numeric_kind": "float",
        "bit_width": 64,
        "float_format": "ieee754",
        "endianness": "little",
        "element_size_bytes": 8,
        "sample_size_bytes": len(blob),
        "value_count": len(blob) // 8,
        "source_member": PREFIX + run[2],
        "source_column": units,
        "source_column_base": base,
        "bit_run_seq": run[0],
        "bha": run[3],
        "tool_serial": run[4],
        "depth_in_ft": run[5],
        "depth_out_ft": run[6],
        "member_data_rows": rows,
        "native_phase": run[11],
        "member_native_phase_rows": native_rows,
        "missing_rows_dropped": cnt["missing_rows_dropped"],
        "interpolated_rows_dropped": cnt["interpolated_rows_dropped"],
        "off_phase_missing_rows": cnt["off_phase_missing_rows"],
        "distinct_count": stats["distinct_count"],
        "distinct_ratio": stats["distinct_ratio"],
        "top_value_share": stats["top_value_share"],
        "min": lo,
        "max": hi,
        "sha256": hashlib.sha256(blob).hexdigest(),
    }


def sample_stats(sid, run, values, cnt, rows, native_rows) -> dict:
    return {"series_id": sid, "run": run[1], "native_phase": run[11], "member_data_rows": rows,
            "member_native_phase_rows": native_rows, "value_count": len(values), **cnt}


def run_pipeline(zip_path, parser: str, runs=RUNS):
    """Yield (series_id, base, run, values, units, counts, rows, native_rows)."""
    wanted = [b for _, b in SERIES]
    if parser == "a":
        zf = zipfile.ZipFile(zip_path)
    else:
        entries = {e["name"]: e for e in read_central_directory(zip_path)[0]}
    for run in runs:
        name = PREFIX + run[2]
        if parser == "a":
            out, cnt, rows, native_rows, units = parse_member_a(zf, name, wanted, run[11])
        else:
            out, cnt, rows, native_rows, units = parse_member_b(zip_path, entries[name], wanted, run[11], run[12])
        log(f"parsed run={run[1]} rows={rows} native_phase={run[11]} native_rows={native_rows} parser={parser}")
        for sid, b in SERIES:
            c = cnt[b]
            if len(out[b]) + sum(c.values()) != rows:
                raise SystemExit(f"{run[1]} {b}: row accounting {len(out[b])}+{c} != {rows}")
            yield sid, b, run, out[b], units[b], c, rows, native_rows
    if parser == "a":
        zf.close()


def do_build(zip_path, data_root, runs=RUNS) -> dict:
    samples_root = os.path.join(data_root, "samples", DATASET_ID)
    index_path = os.path.join(data_root, "index", DATASET_ID, "samples.jsonl")
    stats_path = os.path.join(data_root, "filtered", DATASET_ID, "ingest_stats.json")
    for p in (samples_root, os.path.dirname(index_path), os.path.dirname(stats_path)):
        os.makedirs(p, exist_ok=True)
    # clear stale outputs
    for sid, _ in SERIES:
        d = os.path.join(samples_root, sid)
        if os.path.isdir(d):
            for fn in os.listdir(d):
                if fn.endswith(".bin"):
                    os.remove(os.path.join(d, fn))
    rows_out = []
    excluded = []
    per_series = collections.OrderedDict((sid, {"sample_count": 0, "total_size_bytes": 0, "value_count": 0}) for sid, _ in SERIES)
    per_sample = []
    for sid, b, run, values, units, cnt, rows, native_rows in run_pipeline(zip_path, "a", runs):
        per_sample.append(sample_stats(sid, run, values, cnt, rows, native_rows))
        keep, why, st = keep_decision(values)
        if not keep:
            excluded.append({"series_id": sid, "run": run[1], "reason": why, **st, **cnt})
            log(f"exclude series={sid} run={run[1]} reason={why}")
            continue
        blob = pack(values)
        rel = sample_relpath(sid, run)
        dst = os.path.join(data_root, rel)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        with open(dst + ".part", "wb") as f:
            f.write(blob)
        os.replace(dst + ".part", dst)
        rows_out.append(index_row(sid, b, run, blob, units, cnt, rows, native_rows, st))
        ps = per_series[sid]
        ps["sample_count"] += 1
        ps["total_size_bytes"] += len(blob)
        ps["value_count"] += len(values)
    rows_out.sort(key=lambda r: (r["series_id"], r["bit_run_seq"]))
    with open(index_path + ".part", "w") as f:
        for r in rows_out:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(index_path + ".part", index_path)
    summary = {"dataset_id": DATASET_ID, "per_series": per_series, "excluded": excluded,
               "sample_count": len(rows_out),
               "per_sample": per_sample,
               "total_size_bytes": sum(r["sample_size_bytes"] for r in rows_out),
               "policy": {"sentinel": SENTINEL, "native_phase_rule": "emit only rows whose DateTime ends with the run's pinned native BBHF phase",
                          "native_phases": {r[1]: r[11] for r in runs}, "native_gaps": {r[1]: [list(g) for g in r[12]] for r in runs},
                          "interp_tol": INTERP_TOL, "min_values": MIN_VALUES, "min_distinct": MIN_DISTINCT,
                          "min_distinct_ratio": MIN_DISTINCT_RATIO, "max_top_share": MAX_TOP_SHARE}}
    with open(stats_path, "w") as f:
        json.dump(summary, f, indent=1, sort_keys=True)
    return summary


def do_verify(zip_path, data_root, manifest=None, runs=RUNS) -> dict:
    index_path = os.path.join(data_root, "index", DATASET_ID, "samples.jsonl")
    with open(index_path) as f:
        idx = [json.loads(l) for l in f if l.strip()]
    by_path = {r["sample_path"]: r for r in idx}
    if len(by_path) != len(idx):
        raise SystemExit("duplicate sample_path in index")
    expected = []
    excluded = []
    seen_hash = {}
    per_sample = []
    for sid, b, run, values, units, cnt, rows, native_rows in run_pipeline(zip_path, "b", runs):
        per_sample.append(sample_stats(sid, run, values, cnt, rows, native_rows))
        keep, why, st = keep_decision(values)
        rel = sample_relpath(sid, run)
        if not keep:
            excluded.append((sid, run[1]))
            if rel in by_path or os.path.exists(os.path.join(data_root, rel)):
                raise SystemExit(f"{rel}: should have been excluded ({why})")
            continue
        blob = pack(values)
        if rel not in by_path:
            raise SystemExit(f"{rel}: missing from index")
        p = os.path.join(data_root, rel)
        with open(p, "rb") as f:
            got = f.read()
        if got != blob:
            raise SystemExit(f"{rel}: sample bytes differ from independent re-derivation")
        exp_row = index_row(sid, b, run, blob, units, cnt, rows, native_rows, st)
        if exp_row != by_path[rel]:
            diff = {k: (exp_row.get(k), by_path[rel].get(k)) for k in set(exp_row) | set(by_path[rel]) if exp_row.get(k) != by_path[rel].get(k)}
            raise SystemExit(f"{rel}: index row mismatch {diff}")
        vals = values
        if min(vals) == max(vals):
            raise SystemExit(f"{rel}: constant sample")
        h = exp_row["sha256"]
        if h in seen_hash:
            raise SystemExit(f"{rel}: duplicate of {seen_hash[h]}")
        seen_hash[h] = rel
        expected.append(exp_row)
    if len(expected) != len(idx):
        raise SystemExit(f"index has {len(idx)} rows, expected {len(expected)}")
    stats_path = os.path.join(data_root, "filtered", DATASET_ID, "ingest_stats.json")
    with open(stats_path) as f:
        built_stats = json.load(f)
    if built_stats.get("per_sample") != per_sample:
        raise SystemExit("ingest_stats.json per_sample counts differ from independent re-derivation")
    # no stray sample files
    samples_root = os.path.join(data_root, "samples", DATASET_ID)
    for dp, _, fns in os.walk(samples_root):
        for fn in fns:
            rel = os.path.relpath(os.path.join(dp, fn), data_root)
            if rel not in by_path:
                raise SystemExit(f"stray sample file {rel}")
    per = collections.Counter()
    size = collections.Counter()
    for r in expected:
        per[r["series_id"]] += 1
        size[r["series_id"]] += r["sample_size_bytes"]
    for sid, _ in SERIES:
        if per[sid] and per[sid] < 5:
            log(f"WARNING series {sid} has only {per[sid]} samples")
    if manifest:
        import tomllib
        with open(manifest, "rb") as f:
            m = tomllib.load(f)
        mser = {s["id"]: s for s in m.get("series", [])}
        for sid, _ in SERIES:
            if per[sid] == 0:
                if sid in mser:
                    raise SystemExit(f"manifest lists {sid} but it realized no samples")
                continue
            s = mser.get(sid)
            if s is None:
                raise SystemExit(f"manifest missing series {sid}")
            if s.get("sample_count") != per[sid] or s.get("total_size_bytes") != size[sid]:
                raise SystemExit(f"manifest {sid}: sample_count/total_size_bytes {s.get('sample_count')}/{s.get('total_size_bytes')} != realized {per[sid]}/{size[sid]}")
            if s.get("output_path") != f"samples/{DATASET_ID}/{sid}/":
                raise SystemExit(f"manifest {sid}: output_path mismatch")
        extra = set(mser) - {sid for sid, _ in SERIES}
        if extra:
            raise SystemExit(f"manifest has unknown series {sorted(extra)}")
    return {"samples": len(expected), "excluded": excluded,
            "per_series": {sid: (per[sid], size[sid]) for sid, _ in SERIES},
            "total_size_bytes": sum(size.values())}


# --------------------------------------------------------------------------
# selftest
# --------------------------------------------------------------------------

def _fmt_ms(t_ms: int) -> str:
    d = datetime.datetime(2023, 5, 13, 6, 0, 0) + datetime.timedelta(milliseconds=t_ms)
    return d.strftime("%Y/%m/%d %H:%M:%S.") + f"{d.microsecond // 1000:03d}"


def _synthetic_csv(header_units: dict, nrows: int, seed: int, extra_cols: int, dead: str | None,
                   phase: str = ".000", gap_at: int | None = None, bad_interp_at: int | None = None):
    """Sanvean-style CSV: native BBHF records on `phase` at 1 s (optionally one
    41 s gap before native index gap_at), interleaved with off-phase merge rows
    whose BBHF cells are linear interpolations of the bracketing native records
    printed to 5 decimals. Returns (text, native cell texts per column, gaps)."""
    import random
    rng = random.Random(seed)
    phase_ms = int(phase[1:])
    off_ms = 400 if phase_ms == 0 else 1000 - phase_ms  # suffix differs from phase
    lines = ["#", '#,"DISCLAIMER OF WARRANTIES: Sanvean works hard, to furnish"', "#"]
    hdr = ["DateTime", "SN0000_GyroXmax(RPM)", "Gamma(API)", "Gamma(API)"]
    hdr += [f"Extra{i}(au)" for i in range(extra_cols)]
    for _, b in SERIES:
        hdr.append(f"{b}({header_units.get(b, 'au')})")
    lines.append(",".join(hdr))
    times, cells = [], []
    t = 1000 + phase_ms
    gaps = []
    for i in range(nrows):
        if i == gap_at:
            gaps.append((_fmt_ms(t - 1000), 41000))
            t += 40000
        times.append(t)
        row = {}
        for _, b in SERIES:
            if i < 3 or (i % 97 == 5):
                row[b] = ""
            elif i % 89 == 7:
                row[b] = "-999.25"
            elif dead == b:
                row[b] = "1.5"
            else:
                v = rng.uniform(-60000, 60000) if "DWOB" in b else rng.uniform(-3, 3)
                row[b] = f"{v:.{rng.choice([2, 3, 4, 5])}f}".rstrip("0").rstrip(".")
        cells.append(row)
        t += 1000

    def num(x):
        return None if x in ("", "-999.25") else float(x)

    def emit(t_ms, row):
        r = [_fmt_ms(t_ms), "", "", ""] + [str(rng.randint(0, 5)) for _ in range(extra_cols)]
        lines.append(",".join(r + [row[b] for _, b in SERIES]))

    emit(times[0] - 500, {b: "" for _, b in SERIES})  # leading merge row, BBHF empty
    for i in range(nrows):
        emit(times[i], cells[i])
        if i + 1 < nrows and i % 3 != 0:
            to = times[i] + off_ms
            frac = (to - times[i]) / (times[i + 1] - times[i])
            orow = {}
            for _, b in SERIES:
                va, vb = num(cells[i][b]), num(cells[i + 1][b])
                if va is None or vb is None:
                    orow[b] = ""
                else:
                    v = va + (vb - va) * frac
                    if i == bad_interp_at and b == "BBHF_TOB_mean":
                        v += 0.01
                    orow[b] = f"{v:.5f}"
            emit(to, orow)
    native = {b: [c[b] for c in cells] for _, b in SERIES}
    return "\r\n".join(lines) + "\r\n", native, tuple(gaps)


def _expect_fail(fn, needle, what):
    try:
        fn()
    except SystemExit as exc:
        assert needle in str(exc), (needle, str(exc))
    else:
        raise AssertionError(f"{what} accepted ({needle})")


def _make_zip(path, members):
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, txt in members:
            zf.writestr(PREFIX + name, txt.encode("latin-1"))
    entries, cdoff, size = read_central_directory(path)
    return entries, cdoff, size


def _runs_for(entries, phases, gaps):
    return [(k + 1, f"run{k}", e["name"][len(PREFIX):], 10 + k, "SN0000", 0, 1,
             e["crc"], e["csize"], e["usize"], e["offset"], phases[k], gaps[k])
            for k, e in enumerate(entries)]


def cmd_selftest(_a) -> None:
    wanted = [b for _, b in SERIES]
    with tempfile.TemporaryDirectory() as td:
        zp = os.path.join(td, "t.zip")
        members, natives, phases, gaps = [], [], [], []
        for k in range(3):
            phase = ".320" if k == 0 else ".000"
            txt, nat, g = _synthetic_csv({"BBHF_TOB_mean": "kft-lbs" if k == 0 else "au"}, 2500 + 300 * k, k, k,
                                         "BBHF_Lateral_Sdev" if k == 2 else None, phase,
                                         gap_at=1000 if k == 1 else None)
            members.append((f"Run {k} - output data.csv", txt))
            natives.append(nat)
            phases.append(phase)
            gaps.append(g)
        entries, cdoff, size = _make_zip(zp, members)
        runs = _runs_for(entries, phases, gaps)
        check_zip_identity(zp, runs, size, cdoff, "", PREFIX)
        dr = os.path.join(td, "data")
        s = do_build(zp, dr, runs)
        assert s["sample_count"] == 3 * len(SERIES) - 1, s["sample_count"]
        assert len(s["excluded"]) == 1 and s["excluded"][0]["run"] == "run2", s["excluded"]
        v = do_verify(zp, dr, None, runs)
        assert v["samples"] == s["sample_count"]
        # value check: every kept sample equals its native-phase text only, and
        # the off-phase interpolated rows were dropped and counted
        idx = {r["sample_path"]: r for r in map(json.loads, open(os.path.join(dr, "index", DATASET_ID, "samples.jsonl")))}
        for k, run in enumerate(runs):
            for sid, b in SERIES:
                rel = sample_relpath(sid, run)
                if rel not in idx:
                    continue
                exp = [float(x) for x in natives[k][b] if x not in ("", "-999.25")]
                with open(os.path.join(dr, rel), "rb") as f:
                    blob = f.read()
                assert struct.unpack(f"<{len(blob) // 8}d", blob) == tuple(exp), rel
                r = idx[rel]
                assert r["interpolated_rows_dropped"] > 0 and r["off_phase_missing_rows"] >= 1, r
                assert r["value_count"] + r["missing_rows_dropped"] + r["interpolated_rows_dropped"] + \
                    r["off_phase_missing_rows"] == r["member_data_rows"], r
        # tamper: verify must catch a modified sample
        p = os.path.join(dr, sample_relpath("bbhf_gyro_rpm_mean_f64", runs[1]))
        with open(p, "r+b") as f:
            f.seek(8)
            f.write(struct.pack("<d", 12345.678))
        _expect_fail(lambda: do_verify(zp, dr, None, runs), "differ", "tampered sample")
        # one off-phase row that is NOT an interpolation: build passes, verify fails
        txt, _, _ = _synthetic_csv({}, 1500, 7, 0, None, ".000", bad_interp_at=700)
        bz = os.path.join(td, "badinterp.zip")
        be, bcd, bsz = _make_zip(bz, [("Bad interp - output data.csv", txt)])
        bruns = _runs_for(be, [".000"], [()])
        bdr = os.path.join(td, "data_bad")
        do_build(bz, bdr, bruns)
        _expect_fail(lambda: do_verify(bz, bdr, None, bruns), "not a linear interpolation", "non-interpolated off-phase row")
        # unpinned native gap and a pinned gap that does not occur must fail verify
        txt, _, g = _synthetic_csv({}, 1500, 8, 0, None, ".000", gap_at=500)
        gz = os.path.join(td, "gap.zip")
        ge = _make_zip(gz, [("Gap - output data.csv", txt)])[0][0]
        _expect_fail(lambda: parse_member_b(gz, ge, wanted, ".000", ()), "is not pinned", "unpinned gap")
        parse_member_b(gz, ge, wanted, ".000", g)
        txt, _, _ = _synthetic_csv({}, 1500, 9, 0, None, ".000")
        ne = _make_zip(gz, [("Gap - output data.csv", txt)])[0][0]
        _expect_fail(lambda: parse_member_b(gz, ne, wanted, ".000", g), "pinned native gaps", "missing pinned gap")
        # wrong phase: off-phase rows would then fail the interpolation proof
        txt, _, _ = _synthetic_csv({}, 1500, 10, 0, None, ".320")
        we = _make_zip(gz, [("Phase - output data.csv", txt)])[0][0]
        _expect_fail(lambda: parse_member_b(gz, we, wanted, ".000", ()), "native-phase step", "wrong phase")
        # malformed: non-finite value and missing column must fail both parsers
        for bad_txt, needle in [
            ("#\r\nDateTime," + ",".join(f"{b}(au)" for _, b in SERIES) + "\r\n2023/01/01 00:00:00.000," + ",".join(["nan"] * len(SERIES)) + "\r\n", "non-finite"),
            ("#\r\nDateTime,BBHF_TOB_mean(au)\r\n2023/01/01 00:00:00.000,1\r\n", "found 0 times"),
            ("garbage\r\nDateTime," + ",".join(f"{b}(au)" for _, b in SERIES) + "\r\n", "pre-header"),
        ]:
            bz = os.path.join(td, "bad.zip")
            with zipfile.ZipFile(bz, "w", zipfile.ZIP_DEFLATED) as zf:
                zf.writestr(PREFIX + "bad.csv", bad_txt)
            with zipfile.ZipFile(bz) as zf:
                _expect_fail(lambda: parse_member_a(zf, PREFIX + "bad.csv", wanted, ".000"), needle, "parser A")
            e = read_central_directory(bz)[0][0]
            _expect_fail(lambda: parse_member_b(bz, e, wanted, ".000"), needle, "parser B")
    log("selftest ok")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    p = sub.add_parser("preflight")
    p.add_argument("--zip", required=True)
    p = sub.add_parser("build")
    p.add_argument("--zip", required=True)
    p.add_argument("--data-root", required=True)
    p = sub.add_parser("verify")
    p.add_argument("--zip", required=True)
    p.add_argument("--data-root", required=True)
    p.add_argument("--manifest", required=True)
    a = ap.parse_args()
    if a.cmd == "selftest":
        cmd_selftest(a)
    elif a.cmd == "preflight":
        cmd_preflight(a)
    elif a.cmd == "build":
        s = do_build(a.zip, a.data_root)
        for sid, ps in s["per_series"].items():
            log(f"series {sid} samples={ps['sample_count']} values={ps['value_count']} bytes={ps['total_size_bytes']}")
        log(f"excluded={len(s['excluded'])} total_samples={s['sample_count']} total_bytes={s['total_size_bytes']}")
    elif a.cmd == "verify":
        v = do_verify(a.zip, a.data_root, a.manifest)
        for sid, (n, b) in v["per_series"].items():
            log(f"verified series {sid} samples={n} bytes={b}")
        log(f"verify ok samples={v['samples']} excluded={len(v['excluded'])} total_bytes={v['total_size_bytes']}")


if __name__ == "__main__":
    main()
