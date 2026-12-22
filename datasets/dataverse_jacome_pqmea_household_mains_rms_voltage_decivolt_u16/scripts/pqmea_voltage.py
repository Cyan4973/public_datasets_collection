#!/usr/bin/env python3
"""PQMEA household voltage (Harvard Dataverse doi:10.7910/DVN/MPT2OJ) helper.

Subcommands:
  selftest
  check-metadata <dataset.json>
  check-file <householdvoltage.csv[.part]>          (size + MD5 + first-line shape)
  build <csv> <data_root> <dataset_id> <series_id>

Pure standard library. The single CSV has NO header line. Every line is
  id,datetime,frequency (hz),voltage (volt),timestamp,MACaddress
for example
  22_B,2017-01-07 01:16:37.015000,50.15,207.7,1483780597015,D4:F5:13:F9:BE:01

The voltage column is printed with four significant digits: values >= 100 V
have one decimal (207.7), values in 10..99.99 V have two (91.28), values
below 10 V have three (0.000). The build parses the string to integer
millivolts with no float math, then stores decivolts:
  dv = (mV + 50) // 100        (round half up; exact when mV % 100 == 0)
Every value >= 100 V and every exact 0 V is stored exactly; the rare
sub-100 V readings with non-zero hundredths/thousandths are re-quantized to
0.1 V (error <= 0.05 V) and counted per sample.

One sample = one sensor deployment = all rows of one (id, MAC) pair, ids
matching ^[0-9]+_[AB]$, stable-sorted by the integer epoch-ms timestamp.
MAC addresses are used only for grouping; they are never written out.
"""
import hashlib
import json
import os
import re
import struct
import sys
from array import array
from collections import Counter, defaultdict

DOI = "doi:10.7910/DVN/MPT2OJ"
FILE_ID = 3436718
FILE_LABEL = "householdvoltage.csv"
FILE_SIZE = 265990142
FILE_MD5 = "62325ed21f015342eca79138ca80de38"
EXPECTED_VERSION = (2, 0)

ID_RE = re.compile(rb"^[0-9]+_[AB]$")              # conforming sensor ids
IDTOK_RE = re.compile(rb"^[0-9A-Za-z_]+$")            # any clean id token
VOLT_RE = re.compile(rb"^([0-9]{1,3})\.([0-9]{1,3})$")
FREQ_RE = re.compile(rb"^[0-9]{1,2}\.[0-9]{1,3}$")
TS_RE = re.compile(rb"^1[0-9]{12}$")
MAC_RE = re.compile(rb"^[0-9A-F]{2}(:[0-9A-F]{2}){5}$")
DT_RE = re.compile(rb"^([0-9]{4})-([0-9]{2})-([0-9]{2}) ([0-9]{2}):([0-9]{2}):([0-9]{2})(?:\.([0-9]{6}))?$")
# datetime column = timestamp shifted to US Pacific local time (PST, PDT after 2017-03-12)
LOCAL_OFFSETS_MS = (28800000, 25200000)
STUDY_MS = (1477958400000, 1491004800000)           # 2016-11-01 .. 2017-04-01 UTC
# Pinned quarantine: every malformed row of the file is a transmission-corrupted
# 26_A row between 2016-12-10 22:57 and 2016-12-12 01:04 UTC. All 26_A rows in
# this window (padded by 10 min) are dropped, since corrupted digits can also
# produce well-formed values (e.g. 994.0 V).
QUARANTINE = (b"26_A", 1481410020000, 1481505240000)  # 2016-12-10 22:47 .. 2016-12-12 01:14 UTC
# Device sentinel: the loggers report exactly 70.35 V together with 0.000 Hz
# when they have no valid reading (installer unit throughout, other units right
# after power returns). Such rows are dropped and counted; genuine outage rows
# (0.000 V, reported with 50.00 Hz) are kept.
SENTINEL = (b"70.35", b"0.000")                       # (voltage, frequency)
MIN_VALUES = 10000       # whole deployment dropped below this many kept values
DOMINANT_SHARE = 0.80    # whole deployment dropped if one value holds >= 80%
U16_MAX = 65535
FIRST_LINE_RE = re.compile(
    rb"^[0-9A-Za-z_]+,\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}(\.\d+)?,[0-9.]+,[0-9.]+,[0-9]{13},"
    rb"([0-9A-Fa-f]{2}(:[0-9A-Fa-f]{2}){5})?$")


def volt_to_mv(s):
    """Exact integer millivolts of a voltage string.

    Raises ValueError for anything that is not ^[0-9]{1,3}\\.[0-9]{1,3}$.
    """
    m = VOLT_RE.match(s)
    if not m:
        raise ValueError(f"voltage field {s!r} does not match ^[0-9]{{1,3}}\\.[0-9]{{1,3}}$")
    frac = (m.group(2) + b"00")[:3]
    return int(m.group(1)) * 1000 + int(frac)


def mv_to_dv(mv):
    return (mv + 50) // 100


# ---------------------------------------------------------------- metadata

def cmd_check_metadata(path):
    with open(path, "rb") as fh:
        doc = json.load(fh)
    if doc.get("status") != "OK":
        raise SystemExit(f"FATAL: dataset JSON status {doc.get('status')!r}")
    d = doc["data"]
    if d.get("protocol") != "doi" or d.get("authority") != "10.7910" or d.get("identifier") != "DVN/MPT2OJ":
        raise SystemExit("FATAL: dataset JSON is not doi:10.7910/DVN/MPT2OJ")
    v = d["latestVersion"]
    ver = (v.get("versionNumber"), v.get("versionMinorNumber"))
    if ver != EXPECTED_VERSION or v.get("versionState") != "RELEASED":
        raise SystemExit(f"FATAL: dataset version {ver} {v.get('versionState')} != 2.0 RELEASED")
    lic = v.get("license") or {}
    if lic.get("name") != "CC0 1.0" or lic.get("rightsIdentifier") != "CC0-1.0":
        raise SystemExit(f"FATAL: license changed: {lic!r}")
    files = v.get("files") or []
    if len(files) != 1:
        raise SystemExit(f"FATAL: expected exactly 1 file, got {len(files)}")
    f = files[0]
    df = f["dataFile"]
    checks = {
        "label": (f.get("label"), FILE_LABEL),
        "restricted": (f.get("restricted"), False),
        "id": (df.get("id"), FILE_ID),
        "filesize": (df.get("filesize"), FILE_SIZE),
        "md5": (df.get("md5"), FILE_MD5),
        "contentType": (df.get("contentType"), "text/csv"),
    }
    for k, (got, want) in checks.items():
        if got != want:
            raise SystemExit(f"FATAL: file {k} {got!r} != pinned {want!r}")
    print(f"metadata ok: {DOI} v{ver[0]}.{ver[1]} RELEASED license={lic['name']} "
          f"file={FILE_ID} {FILE_LABEL} size={FILE_SIZE} md5={FILE_MD5}")


def cmd_check_file(path):
    size = os.path.getsize(path)
    if size != FILE_SIZE:
        print(f"check-file: size {size} != pinned {FILE_SIZE}", file=sys.stderr)
        return 1
    h = hashlib.md5()
    with open(path, "rb") as fh:
        first = fh.readline()
        h.update(first)
        for chunk in iter(lambda: fh.read(1 << 22), b""):
            h.update(chunk)
    if h.hexdigest() != FILE_MD5:
        print(f"check-file: md5 {h.hexdigest()} != pinned {FILE_MD5}", file=sys.stderr)
        return 1
    if not FIRST_LINE_RE.match(first.rstrip(b"\r\n")):
        print(f"check-file: first line has unexpected shape: {first[:200]!r}", file=sys.stderr)
        return 1
    print(f"check-file ok: {path} size={size} md5={FILE_MD5}")
    return 0


# ---------------------------------------------------------------- parsing

class Group:
    __slots__ = ("ts", "mv", "first_line")

    def __init__(self, line_no):
        self.ts = array("q")
        self.mv = array("l")
        self.first_line = line_no


def days_from_civil(y, m, d):
    """Days since 1970-01-01 of a proleptic Gregorian date (H. Hinnant)."""
    y -= m <= 2
    era = y // 400
    yoe = y - era * 400
    doy = (153 * (m + (-3 if m > 2 else 9)) + 2) // 5 + d - 1
    doe = yoe * 365 + yoe // 4 - yoe // 100 + doy
    return era * 146097 + doe - 719468


def datetime_field_ms(dt):
    """Epoch ms of the naive datetime string read as if it were UTC, or None."""
    m = DT_RE.match(dt)
    if not m:
        return None
    y, mo, d, hh, mi, ss = (int(x) for x in m.groups()[:6])
    us = int(m.group(7) or b"0")
    if not (1 <= mo <= 12 and 1 <= d <= 31 and hh < 24 and mi < 60 and ss < 60):
        return None
    return ((days_from_civil(y, mo, d) * 24 + hh) * 60 + mi) * 60000 + ss * 1000 + us // 1000


def row_is_well_formed(sid, dt, freq, volt, ts, mac):
    if not (IDTOK_RE.match(sid) and FREQ_RE.match(freq) and VOLT_RE.match(volt)
            and TS_RE.match(ts) and MAC_RE.match(mac)):
        return False
    dms = datetime_field_ms(dt)
    return dms is not None and int(ts) - dms in LOCAL_OFFSETS_MS


def locate_malformed(fields):
    """Best time estimate (epoch ms) of a malformed row: the first field,
    trying the timestamp field first, that is a 13-digit epoch inside the
    study period (corrupted rows sometimes have shifted fields); else the
    datetime field shifted by +8 h if inside the study period; else None."""
    sid, dt, freq, volt, ts, mac = fields
    for tok in (ts, sid, dt, freq, volt, mac):
        if TS_RE.match(tok) and STUDY_MS[0] <= int(tok) < STUDY_MS[1]:
            return int(tok)
    dms = datetime_field_ms(dt)
    if dms is not None and STUDY_MS[0] <= dms + LOCAL_OFFSETS_MS[0] < STUDY_MS[1]:
        return dms + LOCAL_OFFSETS_MS[0]
    return None


def parse_csv(path):
    """Return (groups, stats, excluded_ids, quarantined_by_key, sentinel_by_key).

    groups: {(id, MAC): Group} for well-formed rows of conforming ids outside
    the quarantine window. Malformed rows are dropped, but each must be
    attributable to the pinned quarantine (fatal otherwise)."""
    groups = {}
    stats = Counter()
    excluded_ids = Counter()
    quarantined = Counter()
    sentinel = Counter()
    q_id, q_lo, q_hi = QUARANTINE
    with open(path, "rb") as fh:
        for line_no, raw in enumerate(fh, 1):
            line = raw.rstrip(b"\r\n")
            if not line:
                stats["blank_lines"] += 1
                continue
            f = line.split(b",")
            if len(f) != 6:
                raise SystemExit(f"FATAL: line {line_no}: {len(f)} fields: {line[:200]!r}")
            sid, dt, freq, volt, ts, mac = f
            stats["rows"] += 1
            if not row_is_well_formed(sid, dt, freq, volt, ts, mac):
                t = locate_malformed(f)
                stripped = re.sub(rb"[^0-9A-Za-z_]", b"", sid)
                if stripped != q_id or t is None or not (q_lo <= t <= q_hi):
                    raise SystemExit(f"FATAL: line {line_no}: malformed row outside the pinned "
                                     f"quarantine window: {line[:200]!r}")
                stats["rows_malformed"] += 1
                continue
            if not ID_RE.match(sid):
                excluded_ids[sid.decode("ascii")] += 1
                stats["rows_excluded_id"] += 1
                continue
            key = (sid.decode("ascii"), mac.decode("ascii"))
            t = int(ts)
            if sid == q_id and q_lo <= t <= q_hi:
                quarantined[key] += 1
                stats["rows_quarantined"] += 1
                continue
            if (volt, freq) == SENTINEL:
                sentinel[key] += 1
                stats["rows_sentinel"] += 1
                continue
            g = groups.get(key)
            if g is None:
                g = groups[key] = Group(line_no)
            g.ts.append(t)
            g.mv.append(volt_to_mv(volt))
    return groups, stats, excluded_ids, quarantined, sentinel


def finalize_group(g):
    """Stable sort by timestamp, drop exact duplicate (ts, mV) rows.

    Returns (values_dv, info)."""
    n = len(g.ts)
    order = sorted(range(n), key=g.ts.__getitem__)
    out = array("H")
    dup = conflict = requant = 0
    cur_ts = None
    seen = set()
    first_ts = last_ts = None
    for i in order:
        t = g.ts[i]
        mv = g.mv[i]
        if t != cur_ts:
            cur_ts = t
            seen = {mv}
        else:
            if mv in seen:
                dup += 1
                continue
            seen.add(mv)
            conflict += 1
        dv = mv_to_dv(mv)
        if dv > U16_MAX:
            raise SystemExit(f"FATAL: value {mv} mV exceeds uint16 decivolts")
        if mv % 100:
            requant += 1
        out.append(dv)
        if first_ts is None:
            first_ts = t
        last_ts = t
    in_order = all(g.ts[i] <= g.ts[i + 1] for i in range(n - 1))
    info = {
        "rows_raw": n,
        "duplicates_dropped": dup,
        "same_ts_conflicts_kept": conflict,
        "requantized": requant,
        "stored_row_order_sorted": in_order,
        "first_ts_ms": first_ts,
        "last_ts_ms": last_ts,
    }
    return out, info


def exclusion_reason(values):
    if len(values) == 0:
        return "empty"
    if len(values) < MIN_VALUES:
        return f"fewer_than_{MIN_VALUES}_values"
    top = Counter(values).most_common(1)[0][1]
    if top >= DOMINANT_SHARE * len(values):
        return "one_value_ge_80pct"
    return ""


def cmd_build(csv_path, data_root, dataset_id, series_id):
    groups, stats, excluded_ids, quarantined, sentinel = parse_csv(csv_path)
    print(f"parsed rows={stats['rows']} malformed_rows_dropped={stats['rows_malformed']} "
          f"quarantined_wellformed_rows={stats['rows_quarantined']} sentinel_rows={stats['rows_sentinel']} "
          f"excluded_id_rows={stats['rows_excluded_id']} "
          f"blank_lines={stats['blank_lines']} groups={len(groups)}")
    for k, c in sorted(excluded_ids.items()):
        print(f"excluded id {k!r}: {c} rows")

    sample_dir = os.path.join(data_root, "samples", dataset_id, series_id)
    index_dir = os.path.join(data_root, "index", dataset_id)
    filt_dir = os.path.join(data_root, "filtered", dataset_id)
    for d in (sample_dir, index_dir, filt_dir):
        os.makedirs(d, exist_ok=True)
    for name in os.listdir(sample_dir):
        if name.endswith(".bin"):
            os.remove(os.path.join(sample_dir, name))

    # deployment ordinal per id, by first timestamp (then first file line)
    by_id = defaultdict(list)
    finals = {}
    for key, g in groups.items():
        vals, info = finalize_group(g)
        finals[key] = (vals, info, g.first_line)
        by_id[key[0]].append(key)
    def id_sort(s):
        a, b = s.split("_")
        return (int(a), b)
    rows_tsv = []
    index_rows = []
    total_bytes = total_values = 0
    kept = 0
    for sid in sorted(by_id, key=id_sort):
        keys = sorted(by_id[sid], key=lambda k: (finals[k][1]["first_ts_ms"], k[1]))
        macs = {k[1] for k in keys}
        for ordinal, key in enumerate(keys, 1):
            vals, info, _ = finals[key]
            name = f"{sid}_d{ordinal}"
            reason = exclusion_reason(vals)
            status = "excluded" if reason else "kept"
            vlist = vals.tolist()
            row = {
                "sample": name, "id": sid, "deployment": ordinal,
                "id_distinct_macs": len(macs),
                "rows_raw": info["rows_raw"],
                "quarantined_rows": quarantined.get(key, 0),
                "sentinel_rows": sentinel.get(key, 0),
                "duplicates_dropped": info["duplicates_dropped"],
                "same_ts_conflicts_kept": info["same_ts_conflicts_kept"],
                "requantized": info["requantized"],
                "values": len(vlist),
                "zeros": vlist.count(0),
                "min_dv": min(vlist) if vlist else "", "max_dv": max(vlist) if vlist else "",
                "first_ts_ms": info["first_ts_ms"], "last_ts_ms": info["last_ts_ms"],
                "stored_order_sorted": "yes" if info["stored_row_order_sorted"] else "no",
                "status": status, "reason": reason,
            }
            rows_tsv.append(row)
            print(f"deployment {name}: status={status}{' (' + reason + ')' if reason else ''} "
                  f"values={len(vlist)} raw={info['rows_raw']} dup={info['duplicates_dropped']} "
                  f"conflict={info['same_ts_conflicts_kept']} requant={info['requantized']} "
                  f"zeros={row['zeros']} range={row['min_dv']}..{row['max_dv']}")
            if reason:
                continue
            if sys.byteorder != "little":
                vals.byteswap()
            data = vals.tobytes()
            rel = f"samples/{dataset_id}/{series_id}/{name}.bin"
            with open(os.path.join(data_root, rel), "wb") as fh:
                fh.write(data)
            kept += 1
            total_bytes += len(data)
            total_values += len(vlist)
            index_rows.append({
                "dataset_id": dataset_id, "series_id": series_id, "sample_path": rel,
                "numeric_kind": "uint", "bit_width": 16, "endianness": "little",
                "element_size_bytes": 2, "sample_size_bytes": len(data),
                "value_count": len(vlist),
                "sensor_id": sid, "deployment": ordinal,
                "first_ts_ms": info["first_ts_ms"], "last_ts_ms": info["last_ts_ms"],
                "min_value": min(vlist), "max_value": max(vlist),
                "zero_values": row["zeros"],
                "duplicates_dropped": info["duplicates_dropped"],
                "same_ts_conflicts_kept": info["same_ts_conflicts_kept"],
                "requantized_values": info["requantized"],
                "quarantined_rows": row["quarantined_rows"],
                "sentinel_rows": row["sentinel_rows"],
                "sha256": hashlib.sha256(data).hexdigest(),
            })
    cols = list(rows_tsv[0].keys()) if rows_tsv else []
    with open(os.path.join(filt_dir, "deployments.tsv"), "w") as fh:
        fh.write("\t".join(cols) + "\n")
        for r in rows_tsv:
            fh.write("\t".join(str(r[c]) for c in cols) + "\n")
    with open(os.path.join(filt_dir, "excluded_ids.tsv"), "w") as fh:
        fh.write("id\trows\n")
        for k, c in sorted(excluded_ids.items()):
            fh.write(f"{k}\t{c}\n")
    with open(os.path.join(index_dir, "samples.jsonl"), "w") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    sgone = sorted((k[0], c) for k, c in sentinel.items() if k not in groups)
    print(f"sentinel (70.35 V, 0.000 Hz): {sum(sentinel.values())} rows dropped; "
          f"{len(sgone)} (id, MAC) groups consisting only of sentinel rows: {sgone}")
    gone = [c for key, c in quarantined.items() if key not in groups]
    print(f"quarantine: {sum(quarantined.values())} well-formed rows dropped; "
          f"{len(gone)} (id, MAC) groups ({sum(gone)} rows, bit-flipped MACs) existed only inside the window")
    multi = sorted(s for s in by_id if len({k[1] for k in by_id[s]}) > 1)
    sizes = sorted(r["value_count"] for r in index_rows)
    med = sizes[len(sizes) // 2] if sizes else 0
    print(f"ids={len(by_id)} ids_with_multiple_macs={len(multi)} {multi}")
    print(f"build_summary samples={kept} values={total_values} bytes={total_bytes} "
          f"median_values={med} min_values={sizes[0] if sizes else 0} max_values={sizes[-1] if sizes else 0} "
          f"duplicates_dropped={sum(r['duplicates_dropped'] for r in rows_tsv)} "
          f"requantized={sum(r['requantized'] for r in rows_tsv)} "
          f"excluded_deployments={sum(1 for r in rows_tsv if r['status'] != 'kept')}")
    if kept < 5:
        raise SystemExit(f"FATAL: only {kept} deployments kept")


# ---------------------------------------------------------------- selftest

def cmd_selftest():
    import tempfile
    assert volt_to_mv(b"207.7") == 207700
    assert volt_to_mv(b"91.28") == 91280
    assert volt_to_mv(b"0.000") == 0
    assert volt_to_mv(b"5.5") == 5500
    for bad in (b"", b"<null>", b"-1.0", b"1e3", b"1000.0", b"207", b"20.77.1", b" 207.7", b"207.7 "):
        try:
            volt_to_mv(bad)
        except ValueError:
            pass
        else:
            raise AssertionError(f"accepted {bad!r}")
    assert mv_to_dv(207700) == 2077 and mv_to_dv(91280) == 913 and mv_to_dv(91250) == 913
    assert mv_to_dv(91249) == 912 and mv_to_dv(0) == 0 and mv_to_dv(70350) == 704
    assert datetime_field_ms(b"2017-01-07 01:16:37.015000") == 1483780597015 - 28800000
    assert datetime_field_ms(b"1970-01-01 00:00:00") == 0
    assert datetime_field_ms(b"2016-02-29 12:00:00.000000") == 1456747200000
    assert datetime_field_ms(b"2017-13-01 00:00:00") is None
    rows = [
        b"22_B,2017-01-07 01:16:40.194000,50.15,207.8,1483780600194,D4:F5:13:F9:BE:01",
        b"22_B,2017-01-07 01:16:37.015000,50.15,207.7,1483780597015,D4:F5:13:F9:BE:01",
        b"65A0_FC39,2017-01-07 01:16:37.015000,50.15,207.7,1483780597015,D4:F5:13:F9:BE:09",
        b"22_B,2017-01-07 01:16:38.599000,33.46,70.35,1483780598599,D4:F5:13:F9:BE:01",
        b"22_B,2017-01-07 01:16:38.599000,33.46,70.35,1483780598599,D4:F5:13:F9:BE:01",
        b"22_B,2017-01-07 01:16:38.599000,0.000,0.000,1483780598599,D4:F5:13:F9:BE:01",
        b"22_B,2017-03-13 01:16:38.599000,50.00,230.0,1489392998599,C4:BE:84:21:51:42",
        b"22_B,2017-01-07 01:16:39.000000,50.00,210.0,1483780599000,D4:F5:13:F9:BE:01",
        b"22_B,2017-01-07 01:16:39.500000,0.000,70.35,1483780599500,D4:F5:13:F9:BE:01",
        b"22_B,2017-01-07 01:16:39.600000,33.46,70.35,1483780599600,D4:F5:13:F9:BE:01",
        # quarantine window (26_A, 2016-12-10 22:47 .. 2016-12-12 01:14 UTC)
        b"26_A,2016-12-10 14:57:15.623000,50.12,192.4,1481410635623,D4:F5:13:F9:BE:78",
        b"26_A,2016-12-10 14:57:16.648000,50.13,994.0,1481410636648,D4:F5:13:F9:BE:78",
        b"\x0426_A,2016-12-10 14:57:17.695000,50.13,192.7,1481410637695,D4:F5:13:F9:BE:78",
        b"26_A,2016-12-10 14:57:18.695000,50.13,192.7,1481410638695,D4:F5:13:F92BE:78",
        b"26_A,1969-12-31 16:00:00.190400,026\",0.359,190.4,1481415003567",
        b"26_A,2016-12-10 16:37:38.619000,50.08,2016-12-10 16:37:39.847000,2016-12-10,0.033",
        b"26_A,2016-12-10 14:40:00.000000,50.13,193.1,1481409600000,D4:F5:13:F9:BE:78",
    ]
    with tempfile.TemporaryDirectory() as td:
        p = os.path.join(td, "t.csv")
        with open(p, "wb") as fh:
            fh.write(b"\n".join(rows) + b"\n")
        groups, stats, excl, quar, sent = parse_csv(p)
        assert excl == {"65A0_FC39": 1}, excl
        assert sent == {("22_B", "D4:F5:13:F9:BE:01"): 1}, sent
        assert stats["rows"] == 17 and stats["rows_malformed"] == 4, stats
        assert stats["rows_quarantined"] == 2, stats
        assert quar == {("26_A", "D4:F5:13:F9:BE:78"): 2}, quar
        assert set(groups) == {("22_B", "D4:F5:13:F9:BE:01"), ("22_B", "C4:BE:84:21:51:42"),
                               ("26_A", "D4:F5:13:F9:BE:78")}, set(groups)
        assert groups[("22_B", "C4:BE:84:21:51:42")].ts.tolist() == [1489392998599]  # PDT row
        assert groups[("26_A", "D4:F5:13:F9:BE:78")].ts.tolist() == [1481409600000]
        vals, info = finalize_group(groups[("22_B", "D4:F5:13:F9:BE:01")])
        assert vals.tolist() == [2077, 704, 0, 2100, 704, 2078], vals.tolist()
        assert info["duplicates_dropped"] == 1 and info["same_ts_conflicts_kept"] == 1
        assert info["requantized"] == 2 and info["stored_row_order_sorted"] is False
        assert info["first_ts_ms"] == 1483780597015
        for badrow in (
                # malformed row outside the window
                b"22_B,2017-01-07 01:16:40.194000,50.15,2077,1483780600194,D4:F5:13:F9:BE:01",
                # datetime inconsistent with timestamp
                b"22_B,2017-01-07 01:16:41.194000,50.15,207.7,1483780600194,D4:F5:13:F9:BE:01",
                # blank MAC / lowercase MAC
                b"22_B,2017-01-07 01:16:40.194000,50.15,207.7,1483780600194,",
                b"22_B,2017-01-07 01:16:40.194000,50.15,207.7,1483780600194,d4:f5:13:f9:be:01",
                # malformed row inside the window but of another id
                b"24_A,2016-12-10 14:57:15.623000,50.12,19x.4,1481410635623,D4:F5:13:F9:BE:01",
                # a row with 7 fields
                b"22_B,2017-01-07 01:16:40.194000,50.15,207.7,1483780600194,D4:F5:13:F9:BE:01,x"):
            bad = os.path.join(td, "b.csv")
            with open(bad, "wb") as fh:
                fh.write(badrow + b"\n")
            try:
                parse_csv(bad)
            except SystemExit:
                pass
            else:
                raise AssertionError(f"accepted {badrow!r}")
    assert exclusion_reason([1] * (MIN_VALUES - 1)) == f"fewer_than_{MIN_VALUES}_values"
    assert exclusion_reason([1] * 8000 + list(range(2000))) == "one_value_ge_80pct"
    assert exclusion_reason(list(range(MIN_VALUES))) == ""
    print("selftest ok")


def main(argv):
    if len(argv) < 2:
        raise SystemExit(__doc__)
    cmd = argv[1]
    if cmd == "selftest":
        cmd_selftest()
    elif cmd == "check-metadata" and len(argv) == 3:
        cmd_check_metadata(argv[2])
    elif cmd == "check-file" and len(argv) == 3:
        return cmd_check_file(argv[2])
    elif cmd == "build" and len(argv) == 6:
        cmd_build(*argv[2:])
    else:
        raise SystemExit(__doc__)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
