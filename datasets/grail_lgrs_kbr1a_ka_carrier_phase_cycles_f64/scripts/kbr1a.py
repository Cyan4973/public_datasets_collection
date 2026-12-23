#!/usr/bin/env python3
"""GRAIL LGRS KBR1A (Level-1A Ka-band ranging) ASCII product parser.

Format: DPSIS Table 18 (GRAIL_0101/DOCUMENT/DPSIS). CRLF lines; a text header
of NUMBER OF HEADER RECORDS (21) 'KEY : value' lines, then the line
'END OF HEADER', then one whitespace-separated record per 0.1 s:

  0 LGRS time + bias, integer seconds past 2000-01-01 12:00:00
  1 microseconds part
  2 satellite ID (A or B)
  3 transmission channel (50 = Ka)
  4 antenna ID (11 = KBR)
  5 16-char data product flags; digit 0 is the RIGHTMOST char, digit 15 the
    leftmost. Set digits say which quantities follow column 7, in ascending
    digit order: 12 = correction of Ka phase, 13 = received-minus-transmitted
    Ka carrier phase (cycles), 15 = Ka SNR (0.1 dB-Hz). Others undefined.
  6 8-char data quality flags (digit 1 phase break, 3 cycle slip,
    4 corrupted phase reconstruction polynomial, 7 Ka SNR < 450)
  7.. the flagged quantities.

Kept: the Ka phase of every record whose flags are exactly digit 13
('0010000000000000') or digits 13+15 ('1010000000000000'); the phase is then
field 7. Other records are excluded and counted by reason (never silently).

Commands: self-test | check-md5 | check-label | check-asc
"""
import argparse
import array
import hashlib
import math
import os
import sys
import tempfile

PHASE_ONLY = b"0010000000000000"
PHASE_SNR = b"1010000000000000"
STEP_US = 100000
PHASE_ABS_MAX = 2.0e8
WRAP_JUMP = 5.0e7
MAX_EXCLUDED_FRACTION = 0.01


class FormatError(Exception):
    pass


def read_sources(path):
    rows = []
    with open(path, encoding="ascii") as fh:
        header = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            if line.strip():
                rows.append(dict(zip(header, line.rstrip("\n").split("\t"))))
    return rows


def source_row(sources, date, spacecraft=None):
    hits = [r for r in read_sources(sources) if r["date"] == date and (spacecraft is None or r["spacecraft"] == spacecraft)]
    if len(hits) != 1:
        raise SystemExit(f"FATAL: {date} {spacecraft}: {len(hits)} rows in sources.tsv")
    return hits[0]


def md5_file(path):
    h = hashlib.md5()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def parse_time(text):
    sec, _, frac = text.partition(".")
    return int(sec) * 1000000 + int((frac + "000000")[:6])


def parse_header(lines):
    header = {}
    for i, raw in enumerate(lines):
        line = raw.decode("ascii")
        if line == "END OF HEADER":
            return header, i
        key, sep, value = line.partition(":")
        if not sep:
            raise FormatError(f"header line {i} without ':' : {line!r}")
        header.setdefault(key.strip(), value.strip())
    raise FormatError("no 'END OF HEADER' line")


def parse_product(data, spacecraft):
    """Parse one KBR1A product (bytes). Returns (array('d') phases, stats)."""
    if not data.endswith(b"\r\n"):
        raise FormatError("file does not end with CRLF")
    lines = data[:-2].split(b"\r\n")
    header, nhead = parse_header(lines)
    if int(header["NUMBER OF HEADER RECORDS"]) != nhead:
        raise FormatError(f"header record count {nhead} != {header['NUMBER OF HEADER RECORDS']}")
    if header.get("SATELLITE NAME") != "GRAIL " + spacecraft.upper():
        raise FormatError(f"SATELLITE NAME {header.get('SATELLITE NAME')!r}")
    if header.get("PROCESS LEVEL (1A OR 1B)") != "1A":
        raise FormatError("not a level-1A product")
    records = lines[nhead + 1:]
    n_declared = int(header["NUMBER OF DATA RECORDS"])
    if len(records) != n_declared:
        raise FormatError(f"{len(records)} data records, header says {n_declared}")
    sat = spacecraft.upper().encode()
    values = array.array("d")
    excluded = {}
    quality = {}
    other_channel = snr_rows = gaps = nonpositive_steps = wraps = 0
    max_gap_us = 0
    gap_list = []
    first_us = last_us = prev_us = None
    prev_val = None
    for lineno, rec in enumerate(records, nhead + 2):
        f = rec.split()
        if len(f) < 7:
            raise FormatError(f"line {lineno}: {len(f)} fields")
        flags, qual = f[5], f[6]
        if len(flags) != 16 or flags.strip(b"01") or len(qual) != 8 or qual.strip(b"01"):
            raise FormatError(f"line {lineno}: malformed flags {flags!r} {qual!r}")
        if len(f) != 7 + flags.count(b"1"):
            raise FormatError(f"line {lineno}: {len(f)} fields for flags {flags.decode()}")
        if f[2] != sat:
            raise FormatError(f"line {lineno}: satellite {f[2]!r}")
        t_us = int(f[0]) * 1000000 + int(f[1])
        if not 0 <= int(f[1]) < 1000000:
            raise FormatError(f"line {lineno}: microseconds {f[1]!r}")
        if first_us is None:
            first_us = t_us
        last_us = t_us
        if prev_us is not None:
            step = t_us - prev_us
            if step <= 0:
                nonpositive_steps += 1
            elif step != STEP_US:
                gaps += 1
                max_gap_us = max(max_gap_us, step)
                if len(gap_list) < 50:
                    gap_list.append([prev_us / 1e6, step / 1e6])
        prev_us = t_us
        if f[3] != b"50" or f[4] != b"11":
            other_channel += 1
        if flags == PHASE_ONLY or flags == PHASE_SNR:
            v = float(f[7])
            if not math.isfinite(v) or abs(v) >= PHASE_ABS_MAX:
                raise FormatError(f"line {lineno}: phase {f[7]!r}")
            if flags == PHASE_SNR:
                snr_rows += 1
            if prev_val is not None and abs(v - prev_val) > WRAP_JUMP:
                wraps += 1
            prev_val = v
            values.append(v)
            for digit in range(8):
                if qual[7 - digit] == 0x31:
                    quality[f"digit{digit}"] = quality.get(f"digit{digit}", 0) + 1
        else:
            reason = "flags_" + flags.decode()
            excluded[reason] = excluded.get(reason, 0) + 1
    first_hdr = parse_time(header["TIME FIRST OBS(SEC PAST EPOCH)"].split()[0])
    last_hdr = parse_time(header["TIME LAST OBS(SEC PAST EPOCH)"].split()[0])
    if records and (first_us != first_hdr or last_us != last_hdr):
        raise FormatError(f"first/last time {first_us}/{last_us} != header {first_hdr}/{last_hdr}")
    stats = {
        "record_count": len(records),
        "header_data_records": n_declared,
        "value_count": len(values),
        "excluded_records": sum(excluded.values()),
        "excluded_by_flags": excluded,
        "snr_records": snr_rows,
        "quality_flag_records": quality,
        "other_channel_records": other_channel,
        "first_time_s": first_us / 1e6 if first_us is not None else None,
        "last_time_s": last_us / 1e6 if last_us is not None else None,
        "gap_count": gaps,
        "max_gap_s": max_gap_us / 1e6,
        "gaps": gap_list,
        "nonpositive_time_steps": nonpositive_steps,
        "wrap_count": wraps,
        "header_filename": header.get("FILENAME", ""),
    }
    return values, stats


def to_le_bytes(values):
    out = array.array("d", values)
    if sys.byteorder != "little":
        out.byteswap()
    return out.tobytes()


def check_md5_manifest(sources, manifest):
    listed = {}
    with open(manifest, "rb") as fh:
        for raw in fh:
            parts = raw.decode("ascii", "replace").split()
            if len(parts) == 2:
                listed[parts[1].replace("\\", "/").lower()] = parts[0].lower()
    rows = read_sources(sources)
    for r in rows:
        base = f"grail_0101/level_1a/{r['date']}/{r['file']}"
        if listed.get(base) != r["asc_md5"]:
            raise SystemExit(f"FATAL: {base} MD5 {r['asc_md5']} not in volume manifest ({listed.get(base)})")
        lbl = base[:-4] + ".lbl"
        if listed.get(lbl) != r["label_md5"]:
            raise SystemExit(f"FATAL: {lbl} MD5 not in volume manifest")
    print(f"check-md5 ok: {len(rows)} products pinned in the volume manifest")


def check_label(row, path):
    if md5_file(path) != row["label_md5"]:
        raise SystemExit(f"FATAL: label MD5 mismatch {path}")
    text = open(path, encoding="ascii").read()
    want = f'PRODUCT_ID            = "{row["file"].upper()}"'
    if want not in text or 'DATA_SET_ID           = "GRAIL-L-LGRS-3-CDR-V1.0"' not in text or "Table 18" not in text:
        raise SystemExit(f"FATAL: label {path} does not describe {row['file']} (DPSIS Table 18)")


def check_asc(row, path):
    size = os.path.getsize(path)
    if size != int(row["http_bytes"]):
        raise SystemExit(f"FATAL: {path} is {size} bytes, expected {row['http_bytes']}")
    if md5_file(path) != row["asc_md5"]:
        raise SystemExit(f"FATAL: {path} MD5 mismatch")
    with open(path, "rb") as fh:
        data = fh.read()
    try:
        values, stats = parse_product(data, row["spacecraft"])
    except FormatError as exc:
        raise SystemExit(f"FATAL: {path}: {exc}")
    if stats["record_count"] != int(row["data_records"]):
        raise SystemExit(f"FATAL: {path} has {stats['record_count']} records, sources.tsv says {row['data_records']}")
    if stats["first_time_s"] != float(row["first_time"]) or stats["last_time_s"] != float(row["last_time"]):
        raise SystemExit(f"FATAL: {path} first/last time differ from sources.tsv")
    print(f"check-asc ok {row['file']} records={stats['record_count']} kept={stats['value_count']} "
          f"excluded={stats['excluded_records']} snr={stats['snr_records']} gaps={stats['gap_count']} "
          f"wraps={stats['wrap_count']} quality={stats['quality_flag_records']}")


def _synthetic(records, n_declared=None, sat="A"):
    hdr = [
        ("PRODUCER AGENCY", "NASA"), ("NUMBER OF HEADER RECORDS", "4"),
        ("SATELLITE NAME", f"GRAIL {sat}"), ("PROCESS LEVEL (1A OR 1B)", "1A"),
    ]
    times = [r.split()[0] + "." + r.split()[1].rjust(6, "0") for r in records]
    hdr = hdr[:2] + [("TIME FIRST OBS(SEC PAST EPOCH)", times[0] + " (x)"),
                     ("TIME LAST OBS(SEC PAST EPOCH) ", times[-1] + " (x)"),
                     ("NUMBER OF DATA RECORDS", str(n_declared if n_declared is not None else len(records)))] + hdr[2:]
    hdr[1] = ("NUMBER OF HEADER RECORDS", str(len(hdr)))
    text = "".join(f"{k:<30}: {v}\r\n" for k, v in hdr) + "END OF HEADER\r\n" + "".join(r + "\r\n" for r in records)
    return text.encode("ascii")


def self_test():
    recs = [
        "387719870  550000  A  50  11  0010000000000000   00000000   -93613106.75788458",
        "387719870  650000  A  50  11  1010000000000000   00000010   -93680071.06457755 4512",
        "387719870  750000  A  50  11  0000000000000000   00000000",
        "387719870  850000  A  50  11  0011000000000000   00000000   1.5 -93813999.67566229",
        "387719871  150000  A  50  11  0010000000000000   10001000   -6152.5",
        "387719871  250000  A  50  11  0010000000000000   00000000   -73116.25",
    ]
    vals, st = parse_product(_synthetic(recs), "a")
    assert list(vals) == [-93613106.75788458, -93680071.06457755, -6152.5, -73116.25], list(vals)
    assert st["excluded_records"] == 2 and st["excluded_by_flags"] == {"flags_0000000000000000": 1, "flags_0011000000000000": 1}, st
    assert st["snr_records"] == 1 and st["gap_count"] == 1 and abs(st["max_gap_s"] - 0.3) < 1e-9, st
    assert st["quality_flag_records"] == {"digit1": 1, "digit3": 1, "digit7": 1}, st
    assert st["wrap_count"] == 1, st
    import struct
    assert to_le_bytes(vals) == struct.pack("<4d", *vals)
    for bad, why in [
        (_synthetic(recs, n_declared=5), "count"),
        (_synthetic(recs, sat="B"), "satellite"),
        (_synthetic([recs[0], recs[1].rsplit(" ", 1)[0]]), "fields"),
        (_synthetic([recs[0], recs[0].replace("-93613106.75788458", "nan")]), "nan"),
        (_synthetic(recs)[:-2], "crlf"),
    ]:
        try:
            parse_product(bad, "a")
        except FormatError:
            continue
        raise AssertionError(f"self-test: {why} not rejected")
    try:
        parse_product(_synthetic(recs), "b")
        raise AssertionError("spacecraft mismatch not rejected")
    except FormatError:
        pass
    with tempfile.TemporaryDirectory() as tmp:
        p = os.path.join(tmp, "x.asc")
        open(p, "wb").write(_synthetic(recs))
        assert md5_file(p) == hashlib.md5(_synthetic(recs)).hexdigest()
    print("kbr1a.py self-test ok")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=["self-test", "check-md5", "check-label", "check-asc"])
    ap.add_argument("--sources")
    ap.add_argument("--md5")
    ap.add_argument("--date")
    ap.add_argument("--spacecraft")
    ap.add_argument("--label")
    ap.add_argument("--asc")
    a = ap.parse_args()
    if a.command == "self-test":
        self_test()
    elif a.command == "check-md5":
        check_md5_manifest(a.sources, a.md5)
    elif a.command == "check-label":
        check_label(source_row(a.sources, a.date, a.spacecraft), a.label)
    else:
        check_asc(source_row(a.sources, a.date, a.spacecraft), a.asc)


if __name__ == "__main__":
    main()
