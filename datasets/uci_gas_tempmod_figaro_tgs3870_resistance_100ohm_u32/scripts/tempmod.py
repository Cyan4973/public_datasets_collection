#!/usr/bin/env python3
"""Build Figaro TGS 3870-A04 resistance samples from UCI dataset 487.

Pure standard library. Subcommands:
  selftest                       synthetic nested-zip round trip of the parser
  check-archive --zip PATH       structural validation used by download.sh
  build --zip PATH --data-root DIR
"""
from __future__ import annotations

import argparse
import array
import collections
import hashlib
import io
import json
import re
import shutil
import sys
import zipfile
from pathlib import Path

DATASET_ID = "uci_gas_tempmod_figaro_tgs3870_resistance_100ohm_u32"
SERIES_ID = "tgs3870_resistance_100ohm_u32"
EXPECTED_ZIP_BYTES = 183_298_753
EXPECTED_CSV_COUNT = 13
CSV_RE = re.compile(r"^(?:[^/]*/)?(\d{8}_\d{6})\.csv$")
CELL_RE = re.compile(rb"([0-9]+)\.([0-9]{4})")
SENSOR_COLUMNS = list(range(6, 13))  # R1..R7 (TGS 3870-A04)
N_COLUMNS = 20
HEADER_FIXED = [
    "Time (s)",
    "CO (ppm)",
    "Humidity (%r.h.)",
    None,  # Temperature (degC); degree sign encoding varies, checked by prefix
    "Flow rate (mL/min)",
    "Heater voltage (V)",
] + [f"R{i} (MOhm)" for i in range(1, 15)]
UINT32_LIMIT = 1 << 32


class FormatError(RuntimeError):
    pass


def check_header(line: bytes, name: str) -> None:
    text = line.decode("latin-1").rstrip("\r\n")
    cols = [c.strip() for c in text.split(",")]
    if len(cols) != N_COLUMNS:
        raise FormatError(f"{name}: header has {len(cols)} columns, expected {N_COLUMNS}: {text!r}")
    for idx, (got, want) in enumerate(zip(cols, HEADER_FIXED)):
        if want is None:
            if not got.startswith("Temperature (") or not got.endswith("C)"):
                raise FormatError(f"{name}: header column {idx} {got!r} is not Temperature (degC)")
        elif got != want:
            raise FormatError(f"{name}: header column {idx} {got!r} != {want!r}")


def parse_csv_stream(stream, name: str) -> tuple[list[array.array], int]:
    """Parse one day CSV (binary stream). Returns 7 uint32 arrays (R1..R7) and row count."""
    header = stream.readline()
    if not header:
        raise FormatError(f"{name}: empty file")
    check_header(header, name)
    outs = [array.array("I") for _ in SENSOR_COLUMNS]
    appends = [o.append for o in outs]
    cell_match = CELL_RE.fullmatch
    rows = 0
    saw_blank = False
    line_no = 1
    for raw in stream:
        line_no += 1
        line = raw.rstrip(b"\r\n")
        if not line.strip():
            saw_blank = True
            continue
        if saw_blank:
            raise FormatError(f"{name}: blank line before data line {line_no}")
        cols = line.split(b",")
        if len(cols) != N_COLUMNS:
            raise FormatError(f"{name}: line {line_no} has {len(cols)} columns")
        for k, col in enumerate(SENSOR_COLUMNS):
            cell = cols[col]
            m = cell_match(cell)
            if m is None:
                raise FormatError(
                    f"{name}: line {line_no} R{k + 1} cell {cell!r} is not a non-negative 4-decimal number"
                )
            v = int(m.group(1)) * 10000 + int(m.group(2))
            if not (0 < v < UINT32_LIMIT):
                raise FormatError(f"{name}: line {line_no} R{k + 1} value {v} outside (0, 2^32)")
            appends[k](v)
        rows += 1
    if rows == 0:
        raise FormatError(f"{name}: no data rows")
    return outs, rows


def open_outer(zip_path: Path) -> tuple[zipfile.ZipFile, zipfile.ZipInfo]:
    outer = zipfile.ZipFile(zip_path)
    inner_infos = []
    for info in outer.infolist():
        if info.is_dir() or info.filename.startswith("__MACOSX/"):
            continue
        if info.filename.lower().endswith(".zip"):
            inner_infos.append(info)
        elif not info.filename.lower().endswith(".txt"):
            raise FormatError(f"outer zip: unexpected member {info.filename!r}")
    if len(inner_infos) != 1:
        raise FormatError(f"outer zip: expected exactly one inner zip, found {[i.filename for i in inner_infos]}")
    return outer, inner_infos[0]


def list_csvs(inner: zipfile.ZipFile) -> list[tuple[str, zipfile.ZipInfo]]:
    found: dict[str, zipfile.ZipInfo] = {}
    for info in inner.infolist():
        if info.is_dir() or info.filename.startswith("__MACOSX/"):
            continue
        m = CSV_RE.match(info.filename)
        if m:
            stamp = m.group(1)
            if stamp in found:
                raise FormatError(f"inner zip: duplicate day {stamp}")
            found[stamp] = info
        elif not info.filename.lower().endswith(".txt"):
            raise FormatError(f"inner zip: unexpected member {info.filename!r}")
    if len(found) != EXPECTED_CSV_COUNT:
        raise FormatError(f"inner zip: expected {EXPECTED_CSV_COUNT} day CSVs, found {len(found)}")
    return sorted(found.items())


def write_bytes_le(arr: array.array) -> bytes:
    if arr.itemsize != 4:
        raise FormatError("array('I') itemsize is not 4 on this platform")
    if sys.byteorder == "big":
        arr = array.array("I", arr)
        arr.byteswap()
    return arr.tobytes()


def ensure_inner_extracted(zip_path: Path, extracted_dir: Path) -> Path:
    outer, inner_info = open_outer(zip_path)
    if inner_info.compress_type != zipfile.ZIP_STORED:
        print(f"note: inner zip compress_type={inner_info.compress_type} (expected STORED)")
    target = extracted_dir / "inner.zip"
    if target.is_file() and target.stat().st_size == inner_info.file_size:
        crc = 0
        import zlib

        with target.open("rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                crc = zlib.crc32(chunk, crc)
        if crc == inner_info.CRC:
            print(f"inner_zip cache_hit path={target}")
            return target
    extracted_dir.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".zip.part")
    with outer.open(inner_info) as src, tmp.open("wb") as dst:  # zipfile checks CRC at EOF
        shutil.copyfileobj(src, dst, 1 << 20)
    tmp.replace(target)
    print(f"inner_zip extracted bytes={target.stat().st_size} member={inner_info.filename!r}")
    return target


def cmd_check_archive(args) -> None:
    zip_path = Path(args.zip)
    size = zip_path.stat().st_size
    if size != EXPECTED_ZIP_BYTES:
        raise FormatError(f"zip size {size} != {EXPECTED_ZIP_BYTES}")
    outer, inner_info = open_outer(zip_path)
    bad = outer.testzip()
    if bad is not None:
        raise FormatError(f"outer zip CRC failure in {bad!r}")
    with outer.open(inner_info) as fh:
        data = fh.read()
    inner = zipfile.ZipFile(io.BytesIO(data))
    bad = inner.testzip()
    if bad is not None:
        raise FormatError(f"inner zip CRC failure in {bad!r}")
    csvs = list_csvs(inner)
    for stamp, info in csvs:
        with inner.open(info) as fh:
            check_header(fh.readline(), info.filename)
            first = fh.readline().rstrip(b"\r\n").split(b",")
        if len(first) != N_COLUMNS:
            raise FormatError(f"{info.filename}: first data row has {len(first)} columns")
        print(f"csv_ok day={stamp} bytes={info.file_size} member={info.filename!r}")
    print(f"archive_structure=ok inner={inner_info.filename!r} csv_count={len(csvs)}")


def cmd_build(args) -> None:
    data_root = Path(args.data_root)
    zip_path = Path(args.zip)
    if zip_path.stat().st_size != EXPECTED_ZIP_BYTES:
        raise FormatError("download size mismatch; rerun download.sh")
    inner_path = ensure_inner_extracted(zip_path, data_root / "extracted" / DATASET_ID)
    samples_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = data_root / "filtered" / DATASET_ID / "ingest_stats.json"
    if samples_dir.exists():
        shutil.rmtree(samples_dir)
    samples_dir.mkdir(parents=True)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)

    rows_out = []
    stats = {"dataset_id": DATASET_ID, "files": []}
    total_bytes = 0
    total_values = 0
    with zipfile.ZipFile(inner_path) as inner:
        for stamp, info in list_csvs(inner):
            with inner.open(info) as fh:
                arrays, nrows = parse_csv_stream(fh, info.filename)
            file_stats = {"day": stamp, "member": info.filename, "rows": nrows, "sensors": []}
            for k, arr in enumerate(arrays):
                sensor = f"R{k + 1}"
                payload = write_bytes_le(arr)
                rel = f"samples/{DATASET_ID}/{SERIES_ID}/{stamp}_{sensor}.bin"
                (data_root / rel).write_bytes(payload)
                distinct = len(set(arr))
                modal = collections.Counter(arr).most_common(1)[0][1] / len(arr)
                vmin, vmax = min(arr), max(arr)
                if vmin == vmax:
                    raise FormatError(f"{stamp} {sensor}: constant series")
                row = {
                    "dataset_id": DATASET_ID,
                    "series_id": SERIES_ID,
                    "sample_path": rel,
                    "numeric_kind": "uint",
                    "bit_width": 32,
                    "endianness": "little",
                    "element_size_bytes": 4,
                    "sample_size_bytes": len(payload),
                    "value_count": len(arr),
                    "source_member": info.filename,
                    "measurement_day": stamp,
                    "sensor_column": f"{sensor} (MOhm)",
                    "sensor_model": "Figaro TGS 3870-A04",
                    "unit": "100 ohm (published MOhm x 10000)",
                    "min": vmin,
                    "max": vmax,
                    "distinct_values": distinct,
                    "modal_fraction": round(modal, 6),
                    "fraction_above_u16": round(sum(1 for v in arr if v > 65535) / len(arr), 6),
                    "sha256": hashlib.sha256(payload).hexdigest(),
                }
                rows_out.append(row)
                file_stats["sensors"].append({k2: row[k2] for k2 in ("sensor_column", "min", "max", "distinct_values", "modal_fraction", "fraction_above_u16")})
                total_bytes += len(payload)
                total_values += len(arr)
            stats["files"].append(file_stats)
            print(f"day={stamp} rows={nrows} sensors=7 values={7 * nrows}")
    with index_path.open("w", encoding="utf-8") as fh:
        for row in rows_out:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    stats.update({"sample_count": len(rows_out), "total_values": total_values, "total_size_bytes": total_bytes})
    stats_path.write_text(json.dumps(stats, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"build_summary samples={len(rows_out)} values={total_values} bytes={total_bytes}")


def _synthetic_csv(rows: list[list[str]]) -> bytes:
    header = ",".join(
        ["Time (s)", "CO (ppm)", "Humidity (%r.h.)", "Temperature (\u00baC)", "Flow rate (mL/min)", "Heater voltage (V)"]
        + [f"R{i} (MOhm)" for i in range(1, 15)]
    )
    lines = [header] + [",".join(r) for r in rows]
    return ("\r\n".join(lines) + "\r\n").encode("latin-1")


def cmd_selftest(_args) -> None:
    rows = []
    expected = [[] for _ in range(7)]
    for t in range(5):
        r = ["%.4f" % (t / 3.5), "0.0000", "63.0844", "25.3805", "242.4995", "0.2004"]
        for k in range(14):
            s = f"{k + t}.{(1234 + 37 * k + t) % 10000:04d}" if k < 7 else "99.9999"
            r.append(s)
            if k < 7:
                a, b = s.split(".")
                expected[k].append(int(a) * 10000 + int(b))
        rows.append(r)
    rows[0][6] = "0.0326"
    expected[0][0] = 326
    rows[1][12] = "429496.7295"  # 2^32 - 1
    expected[6][1] = 4294967295
    csv_bytes = _synthetic_csv(rows)
    inner_buf = io.BytesIO()
    with zipfile.ZipFile(inner_buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("20161001_120000.csv", csv_bytes)
        z.writestr("README.txt", "x")
    outer_buf = io.BytesIO()
    with zipfile.ZipFile(outer_buf, "w", zipfile.ZIP_STORED) as z:
        z.writestr("inner.zip", inner_buf.getvalue())
    outer = zipfile.ZipFile(io.BytesIO(outer_buf.getvalue()))
    inner = zipfile.ZipFile(io.BytesIO(outer.read("inner.zip")))
    with inner.open("20161001_120000.csv") as fh:
        arrays, nrows = parse_csv_stream(fh, "synthetic")
    assert nrows == 5, nrows
    for k in range(7):
        assert list(arrays[k]) == expected[k], (k, list(arrays[k]), expected[k])
    payload = write_bytes_le(arrays[6])
    assert payload[4:8] == b"\xff\xff\xff\xff"
    assert int.from_bytes(payload[0:4], "little") == expected[6][0]
    # rejection cases
    for bad in ["61.41", "61.41000", "-1.0000", "", "nan", "1e-04", "0.0000", "429496.7296", " 61.4100"]:
        r2 = [list(r) for r in rows]
        r2[2][9] = bad
        try:
            parse_csv_stream(io.BytesIO(_synthetic_csv(r2)), "bad")
        except FormatError:
            continue
        raise AssertionError(f"accepted bad cell {bad!r}")
    for bad_header in [b"Time (s),CO (ppm)\r\n", _synthetic_csv([]).replace(b"R7 (MOhm)", b"R7 (kOhm)")]:
        try:
            parse_csv_stream(io.BytesIO(bad_header + b"1,2\r\n"), "badhdr")
        except FormatError:
            continue
        raise AssertionError("accepted bad header")
    print("selftest=ok")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    p = sub.add_parser("check-archive")
    p.add_argument("--zip", required=True)
    p = sub.add_parser("build")
    p.add_argument("--zip", required=True)
    p.add_argument("--data-root", required=True)
    args = ap.parse_args()
    try:
        {"selftest": cmd_selftest, "check-archive": cmd_check_archive, "build": cmd_build}[args.cmd](args)
    except FormatError as exc:
        print(f"FATAL: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
