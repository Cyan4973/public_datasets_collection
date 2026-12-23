#!/usr/bin/env python3
"""Odyssey GRS EDR gamma_spectra parsing, download validation and build.

Pure standard library. Subcommands:
  self-test                              synthetic fmt/label/row round trip
  check-fmt    --fmt F                   GAMMA_SPECTRA_COLS.FMT layout matches the constants
  check-label  --label L --day D --file-records N
  check-window --window W --day D --start-row S --rows N
  build        --data-root R --sources TSV

Row layout (GAMMA_SPECTRA_COLS.FMT, START_BYTE is 1-based, offsets below are
0-based = START_BYTE - 1):
  UTC           CHARACTER 23            START_BYTE 25  -> offset 24
  BAD_CODE      MSB_UNSIGNED_INTEGER 4  START_BYTE 274 -> offset 273
  FIRST_CHAN    MSB_UNSIGNED_INTEGER 2  START_BYTE 282 -> offset 281
  LAST_CHAN     MSB_UNSIGNED_INTEGER 2  START_BYTE 284 -> offset 283
  RAW_SPECTRUM  16384 x MSB_UNSIGNED_INTEGER 2, START_BYTE 308 -> offset 307..33075
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import struct
import sys
from pathlib import Path

DATASET_ID = "nasa_pds_odyssey_grs_edr_hpge_raw_gamma_spectrum_counts_u8"
SERIES_ID = "raw_spectrum_counts_u8"
ROW = 33075
NCHAN = 16384
KEEP = 16383  # channels 0..16382; channel 16383 is the integral overflow bin
EXPECTED = {  # column name -> (START_BYTE 1-based, BYTES, DATA_TYPE, ITEMS)
    "UTC": (25, 23, "CHARACTER", None),
    "BAD_CODE": (274, 4, "MSB_UNSIGNED_INTEGER", None),
    "FIRST_CHAN": (282, 2, "MSB_UNSIGNED_INTEGER", None),
    "LAST_CHAN": (284, 2, "MSB_UNSIGNED_INTEGER", None),
    "RAW_SPECTRUM": (308, 32768, "MSB_UNSIGNED_INTEGER", 16384),
}
OFF_UTC = EXPECTED["UTC"][0] - 1
OFF_BAD = EXPECTED["BAD_CODE"][0] - 1
OFF_FC = EXPECTED["FIRST_CHAN"][0] - 1
OFF_LC = EXPECTED["LAST_CHAN"][0] - 1
OFF_SPEC = EXPECTED["RAW_SPECTRUM"][0] - 1


def parse_fmt(text: str) -> dict[str, dict]:
    cols: dict[str, dict] = {}
    for block in re.findall(r"OBJECT\s*=\s*COLUMN(.*?)END_OBJECT\s*=\s*COLUMN", text, re.S):
        def val(key: str) -> str:
            m = re.search(r"^\s*" + key + r"\s*=\s*(\S+)", block, re.M)
            return m.group(1).strip('"') if m else ""
        name = val("NAME")
        cols[name] = {
            "start": int(val("START_BYTE")), "bytes": int(val("BYTES")), "type": val("DATA_TYPE"),
            "items": int(val("ITEMS")) if val("ITEMS") else None,
        }
    return cols


def check_fmt_text(text: str) -> None:
    cols = parse_fmt(text)
    if len(cols) != 36:
        raise ValueError(f"expected 36 columns, found {len(cols)}")
    for name, (start, nbytes, dtype, items) in EXPECTED.items():
        c = cols.get(name)
        if c is None or (c["start"], c["bytes"], c["type"], c["items"]) != (start, nbytes, dtype, items):
            raise ValueError(f"column {name} differs from expected layout: {c}")
    end = max(c["start"] + c["bytes"] - 1 for c in cols.values())
    if end != ROW:
        raise ValueError(f"last column ends at byte {end}, expected {ROW}")


def label_value(text: str, key: str) -> str:
    m = re.search(r"^\s*" + re.escape(key) + r"\s*=\s*(.+?)\s*$", text, re.M)
    return m.group(1).strip().strip('"') if m else ""


def check_label_text(text: str, day: str, file_records: int) -> None:
    want = {
        "RECORD_TYPE": "FIXED_LENGTH", "RECORD_BYTES": str(ROW), "ROW_BYTES": str(ROW),
        "FILE_RECORDS": str(file_records), "ROWS": str(file_records),
        "DATA_SET_ID": "ODY-M-GRS-2-EDR-V1.0", "PRODUCT_TYPE": "GAMMA_SPECTRA",
        "PRODUCT_ID": f"GAMMA_SPECTRA_{day}", "^TIME_SERIES": f"GAMMA_SPECTRA_{day}.DAT",
        "INTERCHANGE_FORMAT": "BINARY", "COLUMNS": "36", "^STRUCTURE": "GAMMA_SPECTRA_COLS.FMT",
    }
    for k, v in want.items():
        got = label_value(text, k)
        if got != v:
            raise ValueError(f"label {k}={got!r}, expected {v!r}")


def parse_row(b: bytes) -> tuple[str, int, int, int, tuple[int, ...]]:
    if len(b) != ROW:
        raise ValueError(f"row length {len(b)}")
    utc = b[OFF_UTC:OFF_UTC + 23].decode("ascii")
    bad, = struct.unpack_from(">I", b, OFF_BAD)
    fc, = struct.unpack_from(">H", b, OFF_FC)
    lc, = struct.unpack_from(">H", b, OFF_LC)
    spec = struct.unpack_from(">16384H", b, OFF_SPEC)
    return utc, bad, fc, lc, spec


def day_prefix(day: str) -> str:
    return f"{day[0:4]}-{day[4:6]}-{day[6:8]}T"


def check_window_bytes(data: bytes, day: str, rows: int) -> None:
    if len(data) != rows * ROW:
        raise ValueError(f"window is {len(data)} bytes, expected {rows * ROW}")
    prev = ""
    for r in range(rows):
        b = data[r * ROW:(r + 1) * ROW]
        utc = b[OFF_UTC:OFF_UTC + 23].decode("ascii", "replace")
        if not utc.startswith(day_prefix(day)) or not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}", utc):
            raise ValueError(f"row {r}: UTC {utc!r} not on day {day}")
        if utc <= prev:
            raise ValueError(f"row {r}: UTC {utc} not increasing after {prev}")
        prev = utc
    # at least one row must be a usable full-range spectrum
    if not any(parse_row(data[r * ROW:(r + 1) * ROW])[1:4] == (0, 0, NCHAN - 1) for r in range(rows)):
        raise ValueError("no row with BAD_CODE=0 and FIRST_CHAN/LAST_CHAN=0/16383")


def read_sources(path: Path) -> list[dict]:
    lines = path.read_text().splitlines()
    hdr = lines[0].split("\t")
    out = []
    for ln in lines[1:]:
        if not ln.strip():
            continue
        r = dict(zip(hdr, ln.split("\t")))
        for k in ("file_records", "dat_bytes", "start_row", "window_rows", "lbl_bytes"):
            r[k] = int(r[k])
        out.append(r)
    return out


def window_name(day: str, start: int, rows: int) -> str:
    return f"gamma_spectra_{day}.rows_{start:06d}_{rows:04d}.bin"


def build(data_root: Path, sources: Path) -> int:
    dl = data_root / "downloads" / DATASET_ID
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    idx_dir = data_root / "index" / DATASET_ID
    out_dir.mkdir(parents=True, exist_ok=True)
    idx_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.u8"):
        old.unlink()
    fmt = dl / "gamma_spectra_cols.fmt"
    check_fmt_text(fmt.read_text(errors="replace"))
    rows_out = []
    days_out = []
    for s in read_sources(sources):
        day, start, n = s["day"], s["start_row"], s["window_rows"]
        ddir = dl / s["year"] / day
        check_label_text((ddir / f"gamma_spectra_{day}.lbl").read_text(errors="replace"), day, s["file_records"])
        data = (ddir / window_name(day, start, n)).read_bytes()
        check_window_bytes(data, day, n)
        kept = 0
        dropped: dict[str, int] = {}
        for r in range(n):
            utc, bad, fc, lc, spec = parse_row(data[r * ROW:(r + 1) * ROW])
            if bad != 0:
                key = f"bad_code_{bad}"
                dropped[key] = dropped.get(key, 0) + 1
                continue
            if fc != 0 or lc != NCHAN - 1:
                key = f"chan_{fc}_{lc}"
                dropped[key] = dropped.get(key, 0) + 1
                continue
            vals = spec[:KEEP]
            mx = max(vals)
            if mx > 255:
                raise SystemExit(f"FATAL: {day} row {start + r} ({utc}) has a channel value {mx} > 255")
            payload = bytes(vals)
            row_no = start + r
            name = f"{day}_row{row_no:05d}.u8"
            (out_dir / name).write_bytes(payload)
            rows_out.append({
                "dataset_id": DATASET_ID, "series_id": SERIES_ID,
                "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
                "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
                "element_size_bytes": 1, "sample_size_bytes": len(payload), "value_count": len(payload),
                "day": day, "row": row_no, "utc": utc, "overflow_ch16383": spec[KEEP],
                "sum": sum(vals), "min": min(vals), "max": mx,
                "zero_fraction": round(vals.count(0) / KEEP, 6),
                "sha256": hashlib.sha256(payload).hexdigest(),
            })
            kept += 1
        days_out.append({"day": day, "start_row": start, "window_rows": n, "kept": kept, "dropped": dropped})
        print(f"day {day} kept={kept}/{n} dropped={dropped}", flush=True)
    if not rows_out:
        raise SystemExit("FATAL: no samples written")
    with open(idx_dir / "samples.jsonl", "w") as f:
        for r in rows_out:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    with open(idx_dir / "days.jsonl", "w") as f:
        for r in days_out:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    total = sum(r["sample_size_bytes"] for r in rows_out)
    print(f"samples={len(rows_out)} days={len(days_out)} total_bytes={total} "
          f"dropped_rows={sum(d['window_rows'] - d['kept'] for d in days_out)}")
    return 0


def synth_row(utc: str, bad: int, fc: int, lc: int, spec: list[int]) -> bytes:
    b = bytearray(ROW)
    b[OFF_UTC:OFF_UTC + 23] = utc.encode("ascii")
    struct.pack_into(">I", b, OFF_BAD, bad)
    struct.pack_into(">H", b, OFF_FC, fc)
    struct.pack_into(">H", b, OFF_LC, lc)
    struct.pack_into(">16384H", b, OFF_SPEC, *spec)
    return bytes(b)


def self_test() -> int:
    # synthetic fmt with 36 columns, same 1-based START_BYTE convention
    cols = [("SC_RECV_TIME", 1, 8, "MSB_UNSIGNED_INTEGER", None), ("UTC", 25, 23, "CHARACTER", None),
            ("BAD_CODE", 274, 4, "MSB_UNSIGNED_INTEGER", None), ("FIRST_CHAN", 282, 2, "MSB_UNSIGNED_INTEGER", None),
            ("LAST_CHAN", 284, 2, "MSB_UNSIGNED_INTEGER", None),
            ("RAW_SPECTRUM", 308, 32768, "MSB_UNSIGNED_INTEGER", 16384)]
    cols += [(f"X{i}", 9 + i, 1, "MSB_UNSIGNED_INTEGER", None) for i in range(30)]
    text = ""
    for name, start, nb, dtype, items in cols:
        text += f"OBJECT = COLUMN\n  NAME = {name}\n  DATA_TYPE = {dtype}\n  BYTES = {nb}\n  START_BYTE = {start}    \n"
        if items:
            text += f"  ITEMS = {items}    \n  ITEM_BYTES = 2\n"
        text += "  DESCRIPTION = \"x\"\nEND_OBJECT = COLUMN\n"
    check_fmt_text(text)
    try:
        check_fmt_text(text.replace("START_BYTE = 308", "START_BYTE = 307"))
        raise AssertionError("fmt check accepted a shifted RAW_SPECTRUM")
    except ValueError:
        pass
    # synthetic row: spectrum ramp, overflow 300 (dropped), values distinguishable by position
    spec = [(i * 7) % 251 for i in range(NCHAN)]
    spec[NCHAN - 1] = 300
    row = synth_row("2005-06-15T11:30:06.705", 0, 0, 16383, spec)
    utc, bad, fc, lc, got = parse_row(row)
    assert (utc, bad, fc, lc) == ("2005-06-15T11:30:06.705", 0, 0, 16383), (utc, bad, fc, lc)
    assert list(got) == spec
    assert row[OFF_SPEC:OFF_SPEC + 4] == bytes([0, 0, 0, 7])  # big-endian channel 0 = 0, channel 1 = 7
    assert row[-2:] == struct.pack(">H", 300)
    assert bytes(got[:KEEP]) == bytes(spec[:KEEP])
    row2 = synth_row("2005-06-15T11:30:26.472", 32, 0, 16383, spec)
    check_window_bytes(row + row2, "20050615", 2)
    for bad_window in (row2 + row, row + row2[:-1]):
        try:
            check_window_bytes(bad_window, "20050615", 2)
            raise AssertionError("window check accepted an invalid window")
        except ValueError:
            pass
    lbl = ("RECORD_TYPE = FIXED_LENGTH\nRECORD_BYTES = 33075\nFILE_RECORDS = 4297\n"
           "^TIME_SERIES = \"GAMMA_SPECTRA_20050615.DAT\"\nDATA_SET_ID = \"ODY-M-GRS-2-EDR-V1.0\"\n"
           "PRODUCT_ID = \"GAMMA_SPECTRA_20050615\"\nPRODUCT_TYPE = \"GAMMA_SPECTRA\"\n"
           "  INTERCHANGE_FORMAT = BINARY\n  ROWS = 4297\n  ROW_BYTES = 33075\n  COLUMNS = 36\n"
           "  ^STRUCTURE = \"GAMMA_SPECTRA_COLS.FMT\"\n")
    check_label_text(lbl, "20050615", 4297)
    try:
        check_label_text(lbl, "20050615", 4298)
        raise AssertionError("label check accepted wrong FILE_RECORDS")
    except ValueError:
        pass
    print("self-test ok")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("self-test")
    p = sub.add_parser("check-fmt"); p.add_argument("--fmt", required=True)
    p = sub.add_parser("check-label")
    p.add_argument("--label", required=True); p.add_argument("--day", required=True)
    p.add_argument("--file-records", type=int, required=True)
    p = sub.add_parser("check-window")
    p.add_argument("--window", required=True); p.add_argument("--day", required=True)
    p.add_argument("--rows", type=int, required=True)
    p = sub.add_parser("build")
    p.add_argument("--data-root", required=True); p.add_argument("--sources", required=True)
    a = ap.parse_args()
    try:
        if a.cmd == "self-test":
            return self_test()
        if a.cmd == "check-fmt":
            check_fmt_text(Path(a.fmt).read_text(errors="replace"))
            print("fmt ok")
            return 0
        if a.cmd == "check-label":
            check_label_text(Path(a.label).read_text(errors="replace"), a.day, a.file_records)
            return 0
        if a.cmd == "check-window":
            check_window_bytes(Path(a.window).read_bytes(), a.day, a.rows)
            return 0
        if a.cmd == "build":
            return build(Path(a.data_root), Path(a.sources))
    except ValueError as e:
        print(f"FATAL: {e}", file=sys.stderr)
        return 1
    return 2


if __name__ == "__main__":
    sys.exit(main())
