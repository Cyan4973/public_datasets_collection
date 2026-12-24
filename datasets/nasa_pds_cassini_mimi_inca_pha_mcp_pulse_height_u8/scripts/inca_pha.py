#!/usr/bin/env python3
"""Parser/validator for Cassini MIMI INCA PHA daily products (PDS4 DSV CSV).

parse_product(csv_path, label_path, expect) validates the product against its
PDS4 label and the pinned days.tsv row, and returns the two pulse-height
columns as bytearrays (stored row order, 'sci' rows only) plus statistics.

Validation (all fatal):
  label: file_name, file_size, md5 and records equal the pinned values; the
         Header object starts at 0 and the Table_Delimited at its end; 22
         fields; field 17 = Pulse_Height_Front, field 18 = Pulse_Height_Rear,
         both with valid_minimum 0 / valid_maximum 255
  csv:   size equals label file_size; CRLF records; row 1 holds 22 quoted
         column names with "Purpose" first and "Pulse_Height_Front" /
         "Pulse_Height_Rear" at 0-based positions 16/17; rows 2-7 are the
         valid_min, valid_max, min, max, mean, stdev summary rows and their
         byte length equals the label Header object_length; every following
         row has 22 fields, Purpose "sci", and decimal-integer pulse heights in
         0..255; the number of sci rows equals the label records; the observed
         per-column min/max equal the file's own "min"/"max" summary rows.

CLI:  inca_pha.py validate <csv> <label> <day> <csv_size> <csv_md5> <records>
      inca_pha.py selftest
"""
import collections
import re
import sys

FRONT_COL = 16  # 0-based; PDS4 field_number 17
REAR_COL = 17   # 0-based; PDS4 field_number 18
N_FIELDS = 22
SUMMARY = ["valid_min", "valid_max", "min", "max", "mean", "stdev"]
BITRATE_COL = 12
COINC_COL = 14


class ProductError(Exception):
    pass


def _need(cond, msg):
    if not cond:
        raise ProductError(msg)


def parse_label(label_path):
    text = open(label_path, encoding="utf-8").read()

    def one(pattern, src=text):
        m = re.search(pattern, src, re.S)
        _need(m is not None, f"label {label_path}: missing {pattern}")
        return m.group(1).strip()

    lab = {
        "file_name": one(r"<file_name>([^<]+)</file_name>"),
        "file_size": int(one(r'<file_size unit="byte">(\d+)</file_size>')),
        "md5": one(r"<md5_checksum>([0-9a-fA-F]{32})</md5_checksum>").lower(),
    }
    header = one(r"<Header>(.*?)</Header>")
    lab["header_offset"] = int(one(r'<offset unit="byte">(\d+)</offset>', header))
    lab["header_length"] = int(one(r'<object_length unit="byte">(\d+)</object_length>', header))
    table = one(r"<Table_Delimited>(.*?)</Table_Delimited>")
    lab["table_offset"] = int(one(r'<offset unit="byte">(\d+)</offset>', table))
    lab["records"] = int(one(r"<records>(\d+)</records>", table))
    lab["fields"] = int(one(r"<fields>(\d+)</fields>", table))
    fields = {}
    for block in re.findall(r"<Field_Delimited>(.*?)</Field_Delimited>", table, re.S):
        num = re.search(r"<field_number>(\d+)</field_number>", block)
        name = re.search(r"<name>([^<]+)</name>", block)
        if num and name:
            vmin = re.search(r"<valid_minimum>([^<]+)</valid_minimum>", block)
            vmax = re.search(r"<valid_maximum>([^<]+)</valid_maximum>", block)
            fields[int(num.group(1))] = (name.group(1).strip(),
                                         vmin.group(1).strip() if vmin else None,
                                         vmax.group(1).strip() if vmax else None)
    lab["field_defs"] = fields
    return lab


def check_label(lab, fname, size, md5, records):
    _need(lab["file_name"] == fname, f"label file_name {lab['file_name']} != {fname}")
    _need(lab["file_size"] == size, f"label file_size {lab['file_size']} != pinned {size}")
    _need(lab["md5"] == md5, f"label md5 {lab['md5']} != pinned {md5}")
    _need(lab["records"] == records, f"label records {lab['records']} != pinned {records}")
    _need(lab["header_offset"] == 0, "label header offset != 0")
    _need(lab["table_offset"] == lab["header_length"], "label table offset != header length")
    _need(lab["fields"] == N_FIELDS, f"label fields {lab['fields']} != {N_FIELDS}")
    fd = lab["field_defs"]
    _need(fd.get(1, ("",))[0] == "Purpose", "label field 1 is not Purpose")
    _need(fd.get(FRONT_COL + 1) == ("Pulse_Height_Front", "0", "255"),
          f"label field 17 unexpected: {fd.get(FRONT_COL + 1)}")
    _need(fd.get(REAR_COL + 1) == ("Pulse_Height_Rear", "0", "255"),
          f"label field 18 unexpected: {fd.get(REAR_COL + 1)}")


def _u8(tok, where):
    _need(tok.isdigit() and len(tok) <= 3, f"{where}: non-integer pulse height {tok!r}")
    v = int(tok)
    _need(v <= 255, f"{where}: pulse height {v} > 255")
    return v


def parse_csv(csv_path, lab):
    """Return (front, rear, stats) from one daily CSV, validated against lab."""
    front = bytearray()
    rear = bytearray()
    bitrate = collections.Counter()
    coinc = 0
    header_bytes = 0
    summary = {}
    nrow = 0
    total = 0
    with open(csv_path, "rb") as fh:
        for raw in fh:
            total += len(raw)
            _need(raw.endswith(b"\r\n"), f"{csv_path}: record {nrow + 1} not CRLF-terminated")
            line = raw[:-2].decode("ascii")
            parts = line.split(",")
            nrow += 1
            if nrow == 1:
                names = [p.strip().strip('"') for p in parts]
                _need(len(names) == N_FIELDS, f"header has {len(names)} fields")
                _need(names[0] == "Purpose", f"header[0] {names[0]!r}")
                _need(names[FRONT_COL] == "Pulse_Height_Front", f"header[16] {names[FRONT_COL]!r}")
                _need(names[REAR_COL] == "Pulse_Height_Rear", f"header[17] {names[REAR_COL]!r}")
                header_bytes += len(raw)
                continue
            if nrow <= 1 + len(SUMMARY):
                purpose = parts[0].strip().strip('"')
                _need(purpose == SUMMARY[nrow - 2], f"row {nrow} purpose {purpose!r}")
                _need(len(parts) == N_FIELDS, f"row {nrow} has {len(parts)} fields")
                summary[purpose] = parts
                header_bytes += len(raw)
                if nrow == 1 + len(SUMMARY):
                    _need(header_bytes == lab["header_length"],
                          f"header bytes {header_bytes} != label {lab['header_length']}")
                continue
            _need(len(parts) == N_FIELDS, f"row {nrow} has {len(parts)} fields")
            _need(parts[0] == '"sci"', f"row {nrow} purpose {parts[0]!r} (only sci expected)")
            front.append(_u8(parts[FRONT_COL], f"row {nrow} front"))
            rear.append(_u8(parts[REAR_COL], f"row {nrow} rear"))
            bitrate[parts[BITRATE_COL]] += 1
            coinc += parts[COINC_COL] == "1"
    _need(total == lab["file_size"], f"csv size {total} != label {lab['file_size']}")
    _need(len(summary) == len(SUMMARY), "missing summary rows")
    _need(len(front) == lab["records"], f"sci rows {len(front)} != label records {lab['records']}")
    _need(len(front) > 0, "no sci rows")
    for col, arr, nm in ((FRONT_COL, front, "front"), (REAR_COL, rear, "rear")):
        _need(int(summary["min"][col]) == min(arr), f"{nm} min {min(arr)} != summary {summary['min'][col]}")
        _need(int(summary["max"][col]) == max(arr), f"{nm} max {max(arr)} != summary {summary['max'][col]}")
    stats = {
        "sci_rows": len(front),
        "sensor_bitrate_counts": dict(sorted(bitrate.items())),
        "coincidence_fraction": round(coinc / len(front), 6),
        "front_min": min(front), "front_max": max(front),
        "rear_min": min(rear), "rear_max": max(rear),
    }
    return front, rear, stats


def parse_product(csv_path, label_path, fname, size, md5, records):
    lab = parse_label(label_path)
    check_label(lab, fname, size, md5, records)
    return parse_csv(csv_path, lab)


def _selftest():
    import hashlib
    import os
    import tempfile
    names = ["Purpose", "UTC", "SCLOCK", "Start_Ephemeris_s", "End_Ephemeris_s", "Spin_Counter",
             "Sector", "Start_Sector_Sclock_major", "Subsector", "Microsectors_Covered",
             "Spin_Period_s", "Staring", "Sensor_Bitrate", "Index_In_Four_Subsectors",
             "Coincidence", "Start_Stop", "Pulse_Height_Front", "Pulse_Height_Rear",
             "Time_of_Flight", "Azimuth", "Elevation", "Mass_Range"]
    rows = [(2, 7), (1, 3), (43, 63), (0, 5)]
    hdr = ",".join(f'"{n}"' for n in names) + "\r\n"
    def summ(p, f, r):
        return f'"{p}",,,1.0,1.0,0,0,0,0,2,680.000,0,1,0,0,0,{f},{r},0,0,0,0\r\n'
    hdr += summ("valid_min", 0, 0) + summ("valid_max", 255, 255) + summ("min", 0, 3)
    hdr += summ("max", 43, 63) + summ("mean", 11, 19) + summ("stdev", 20, 28)
    body = "".join(f'"sci","2008-002T00:00:14.482","1/1577925383.000",1.0,2.0,1,6,1,0,64,1439.957,0,3,{i},{int(i == 2)},1,{f},{r},193,47,20,1\r\n'
                   for i, (f, r) in enumerate(rows))
    data = (hdr + body).encode()
    md5 = hashlib.md5(data).hexdigest()
    fields = "".join(
        f"<Field_Delimited><name>{n}</name><field_number>{i + 1}</field_number>"
        + ("<Special_Constants><valid_maximum>255</valid_maximum><valid_minimum>0</valid_minimum></Special_Constants>"
           if n.startswith("Pulse_Height") else "") + "</Field_Delimited>"
        for i, n in enumerate(names))
    label = (f'<File><file_name>X.CSV</file_name><file_size unit="byte">{len(data)}</file_size>'
             f'<md5_checksum>{md5}</md5_checksum></File><Header><offset unit="byte">0</offset>'
             f'<object_length unit="byte">{len(hdr)}</object_length></Header><Table_Delimited>'
             f'<offset unit="byte">{len(hdr)}</offset><records>{len(rows)}</records>'
             f'<Record_Delimited><fields>22</fields>{fields}</Record_Delimited></Table_Delimited>')
    with tempfile.TemporaryDirectory() as td:
        c, l = os.path.join(td, "X.CSV"), os.path.join(td, "X.xml")
        open(c, "wb").write(data)
        open(l, "w").write(label)
        f, r, st = parse_product(c, l, "X.CSV", len(data), md5, len(rows))
        assert list(f) == [x for x, _ in rows] and list(r) == [y for _, y in rows], (f, r)
        assert st["coincidence_fraction"] == 0.25 and st["sensor_bitrate_counts"] == {"3": 4}
        bad = data.replace(b",43,63,193", b",43,256,193")
        open(c, "wb").write(bad)
        try:
            parse_product(c, l, "X.CSV", len(data), md5, len(rows))
            raise AssertionError("out-of-range value accepted")
        except ProductError:
            pass
        bad = data.replace(b'"Pulse_Height_Rear"', b'"Pulse_Height_Reer"')
        open(c, "wb").write(bad)
        try:
            parse_product(c, l, "X.CSV", len(data), md5, len(rows))
            raise AssertionError("bad header accepted")
        except ProductError:
            pass
    print("inca_pha selftest ok")


def main():
    if len(sys.argv) == 2 and sys.argv[1] == "selftest":
        _selftest()
        return
    if len(sys.argv) == 8 and sys.argv[1] == "validate":
        csv_path, label_path, day, size, md5, records = sys.argv[2:8]
        fname = f"IPHA0_{day}_0004.CSV"
        try:
            _, _, st = parse_product(csv_path, label_path, fname, int(size), md5, int(records))
        except ProductError as exc:
            print(f"INVALID {fname}: {exc}")
            sys.exit(1)
        print(f"valid {fname} sci_rows={st['sci_rows']} bitrate={st['sensor_bitrate_counts']} "
              f"front={st['front_min']}..{st['front_max']} rear={st['rear_min']}..{st['rear_max']}")
        return
    raise SystemExit(__doc__)


if __name__ == "__main__":
    main()
