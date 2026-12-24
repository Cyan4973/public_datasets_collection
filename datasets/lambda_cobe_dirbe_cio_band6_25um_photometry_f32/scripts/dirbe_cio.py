#!/usr/bin/env python3
"""COBE/DIRBE Calibrated Individual Observations (CIO, Pass 3B): Band 6 Phot06.

Pure standard library. Subcommands:

  check     validate one downloaded daily CIO FITS file (used by download.sh)
  build     extract the native big-endian float32 column Phot06 from every
            selected daily file and write one little-endian float32 sample per
            day, in stored row order, plus samples.jsonl and ingest stats
  verify    independently re-derive every sample (row-struct decode built from
            the TFORMn cards instead of byte-plane slicing) and check the
            index, the missing-value policy, degeneracy and manifest totals
  selftest  build a synthetic CIO-shaped FITS file and check both decoders
"""
from __future__ import annotations

import argparse
import array
import hashlib
import json
import math
import struct
import sys
import tomllib
from pathlib import Path

DATASET_ID = "lambda_cobe_dirbe_cio_band6_25um_photometry_f32"
SERIES_ID = "dirbe_band6_25um_phot06_f32"
BLOCK = 2880
CARD = 80
ROW_BYTES = 109
FIELD_COUNT = 33
TARGET_COLUMN = 18
TARGET_TTYPE = "Phot06"
TARGET_UNIT = "MJy/sr"
# Publisher: "Data which have been replaced by flagged (sentinel) values in
# processing have values .LE. -16375."
SENTINEL_THRESHOLD = -16375.0
TFORM_STRUCT = {"L": "?", "B": "B", "I": "h", "J": "i", "K": "q", "E": "f", "D": "d"}
TFORM_SIZE = {"L": 1, "B": 1, "I": 2, "J": 4, "K": 8, "E": 4, "D": 8}


# ---------------------------------------------------------------- FITS header
def parse_value(raw: str):
    raw = raw.strip()
    if raw.startswith("'"):
        end = raw.find("'", 1)
        while end != -1 and raw[end + 1 : end + 2] == "'":
            end = raw.find("'", end + 2)
        return raw[1:end].replace("''", "'").rstrip()
    value = raw.split("/", 1)[0].strip()
    if value in {"T", "F"}:
        return value == "T"
    try:
        return int(value)
    except ValueError:
        try:
            return float(value)
        except ValueError:
            return value


def read_header(handle, offset: int) -> tuple[dict, int]:
    """Read one FITS header starting at `offset`; return (cards, data_offset)."""
    cards: dict = {}
    position = offset
    while True:
        handle.seek(position)
        block = handle.read(BLOCK)
        if len(block) != BLOCK:
            raise ValueError(f"truncated FITS header at byte {position}")
        position += BLOCK
        for start in range(0, BLOCK, CARD):
            card = block[start : start + CARD].decode("ascii")
            key = card[:8].rstrip()
            if key == "END":
                return cards, position
            if card[8:10] == "= " and key not in cards:
                cards[key] = parse_value(card[10:])
        if position - offset > 200 * BLOCK:
            raise ValueError("FITS header without END card")


def layout(path: Path) -> dict:
    """Parse primary + BINTABLE headers and validate the CIO schema."""
    size = path.stat().st_size
    with path.open("rb") as handle:
        primary, ext_offset = read_header(handle, 0)
        if primary.get("SIMPLE") is not True or primary.get("NAXIS") != 0:
            raise ValueError("unexpected primary HDU")
        ext, data_offset = read_header(handle, ext_offset)
    checks = {
        "TELESCOP": "COBE",
        "INSTRUME": "DIRBE",
        "VERSION": "Pass 3B",
    }
    for key, expected in checks.items():
        if primary.get(key) != expected:
            raise ValueError(f"primary {key}={primary.get(key)!r}, expected {expected!r}")
    if not str(primary.get("PRODUCT", "")).startswith("CIO_"):
        raise ValueError(f"primary PRODUCT={primary.get('PRODUCT')!r}")
    if primary.get("ZLREMOV") is not False:
        raise ValueError("ZLREMOV must be F (observed sky brightness)")
    if ext.get("XTENSION") != "BINTABLE" or ext.get("BITPIX") != 8 or ext.get("NAXIS") != 2:
        raise ValueError("extension is not a 2-D BINTABLE")
    if ext.get("NAXIS1") != ROW_BYTES or ext.get("TFIELDS") != FIELD_COUNT:
        raise ValueError(f"NAXIS1={ext.get('NAXIS1')} TFIELDS={ext.get('TFIELDS')}")
    if ext.get("PCOUNT") != 0 or ext.get("GCOUNT") != 1:
        raise ValueError("unexpected PCOUNT/GCOUNT")
    rows = ext.get("NAXIS2")
    if not isinstance(rows, int) or rows <= 0:
        raise ValueError(f"NAXIS2={rows!r}")
    if ext.get(f"TTYPE{TARGET_COLUMN}") != TARGET_TTYPE:
        raise ValueError(f"TTYPE{TARGET_COLUMN}={ext.get(f'TTYPE{TARGET_COLUMN}')!r}")
    if ext.get(f"TFORM{TARGET_COLUMN}") != "1E":
        raise ValueError(f"TFORM{TARGET_COLUMN}={ext.get(f'TFORM{TARGET_COLUMN}')!r}")
    if ext.get(f"TUNIT{TARGET_COLUMN}") != TARGET_UNIT:
        raise ValueError(f"TUNIT{TARGET_COLUMN}={ext.get(f'TUNIT{TARGET_COLUMN}')!r}")
    if f"TSCAL{TARGET_COLUMN}" in ext or f"TZERO{TARGET_COLUMN}" in ext:
        raise ValueError("Phot06 must not carry TSCAL/TZERO")
    offset = 0
    scalars = 0
    target_offset = None
    target_flat_index = None
    fmt = ">"
    for column in range(1, FIELD_COUNT + 1):
        tform = str(ext.get(f"TFORM{column}", ""))
        repeat_text, code = tform[:-1], tform[-1:]
        repeat = int(repeat_text) if repeat_text else 1
        if code not in TFORM_SIZE:
            raise ValueError(f"unsupported TFORM{column}={tform!r}")
        if column == TARGET_COLUMN:
            target_offset = offset
            target_flat_index = scalars
        offset += repeat * TFORM_SIZE[code]
        scalars += repeat
        fmt += f"{repeat}{TFORM_STRUCT[code]}" if repeat > 1 else TFORM_STRUCT[code]
    if offset != ROW_BYTES or target_offset != 66:
        raise ValueError(f"row layout sums to {offset}, Phot06 at {target_offset}")
    data_bytes = rows * ROW_BYTES
    padded = data_offset + (data_bytes + BLOCK - 1) // BLOCK * BLOCK
    if size < data_offset + data_bytes:
        raise ValueError(f"file {size} bytes < data end {data_offset + data_bytes}")
    if size != padded:
        raise ValueError(f"file {size} bytes != padded FITS length {padded}")
    return {
        "rows": rows,
        "data_offset": data_offset,
        "target_offset": target_offset,
        "target_flat_index": target_flat_index,
        "row_struct": fmt,
        "product": primary.get("PRODUCT"),
        "date_beg": primary.get("DATE-BEG"),
        "tstart": ext.get("TSTART"),
        "tstop": ext.get("TSTOP"),
    }


# ------------------------------------------------------------ build decoder
def extract_le_plane(path: Path, info: dict) -> bytes:
    """Byte-plane slicing: big-endian Phot06 words -> little-endian bytes."""
    rows = info["rows"]
    with path.open("rb") as handle:
        handle.seek(info["data_offset"])
        data = handle.read(rows * ROW_BYTES)
    if len(data) != rows * ROW_BYTES:
        raise ValueError("short data read")
    base = info["target_offset"]
    out = bytearray(rows * 4)
    out[0::4] = data[base + 3 :: ROW_BYTES]
    out[1::4] = data[base + 2 :: ROW_BYTES]
    out[2::4] = data[base + 1 :: ROW_BYTES]
    out[3::4] = data[base + 0 :: ROW_BYTES]
    return bytes(out)


def profile(raw_le: bytes) -> dict:
    values = array.array("f")
    values.frombytes(raw_le)
    if sys.byteorder != "little":
        values.byteswap()
    count = len(values)
    nonfinite = 0
    sentinel = 0
    lo = hi = None
    good_lo = good_hi = None
    distinct_good: set = set()
    for value in values:
        if not math.isfinite(value):
            nonfinite += 1
            continue
        lo = value if lo is None or value < lo else lo
        hi = value if hi is None or value > hi else hi
        if value <= SENTINEL_THRESHOLD:
            sentinel += 1
            continue
        good_lo = value if good_lo is None or value < good_lo else good_lo
        good_hi = value if good_hi is None or value > good_hi else good_hi
        if len(distinct_good) < 1_000_000:
            distinct_good.add(value)
    steps: dict = {}
    ordered = sorted(distinct_good)
    for a, b in zip(ordered, ordered[1:]):
        key = round(b - a, 5)
        steps[key] = steps.get(key, 0) + 1
    top_steps = sorted(steps.items(), key=lambda item: -item[1])[:3]
    return {
        "value_count": count,
        "nonfinite_count": nonfinite,
        "sentinel_count": sentinel,
        "sentinel_fraction": round(sentinel / count, 6) if count else 0.0,
        "min": lo,
        "max": hi,
        "valid_min": good_lo,
        "valid_max": good_hi,
        "valid_distinct_values": len(distinct_good),
        "top_adjacent_steps": [[step, n] for step, n in top_steps],
    }


def read_selection(path: Path) -> list[dict]:
    rows = []
    lines = path.read_text(encoding="utf-8").splitlines()
    header = lines[0].split("\t")
    for line in lines[1:]:
        if line.strip():
            rows.append(dict(zip(header, line.split("\t"))))
    return rows


def cmd_check(args) -> int:
    path = Path(args.file)
    if path.stat().st_size != args.expected_size:
        raise SystemExit(f"{path.name}: size {path.stat().st_size} != pinned {args.expected_size}")
    info = layout(path)
    if args.yyddd and info["product"] != f"CIO_{args.yyddd}":
        raise SystemExit(f"{path.name}: PRODUCT {info['product']!r} != CIO_{args.yyddd}")
    if args.naxis2 and info["rows"] != args.naxis2:
        raise SystemExit(f"{path.name}: NAXIS2 {info['rows']} != pinned {args.naxis2}")
    stats = profile(extract_le_plane(path, info))
    if stats["nonfinite_count"]:
        raise SystemExit(f"{path.name}: {stats['nonfinite_count']} non-finite Phot06 values")
    if stats["valid_distinct_values"] < 100:
        raise SystemExit(f"{path.name}: degenerate Phot06 ({stats['valid_distinct_values']} distinct)")
    print(f"ok {path.name} rows={info['rows']} sentinel_fraction={stats['sentinel_fraction']} "
          f"valid=[{stats['valid_min']},{stats['valid_max']}] distinct={stats['valid_distinct_values']}")
    return 0


def cmd_build(args) -> int:
    selection = read_selection(Path(args.selection))
    downloads = Path(args.download_dir)
    samples_dir = Path(args.samples_dir) / SERIES_ID
    data_root = Path(args.data_root)
    samples_dir.mkdir(parents=True, exist_ok=True)
    for stale in samples_dir.glob("*.bin"):
        stale.unlink()
    index_rows = []
    per_day = []
    for entry in selection:
        path = downloads / entry["filename"]
        if path.stat().st_size != int(entry["size_bytes"]):
            raise SystemExit(f"{path.name}: size mismatch")
        info = layout(path)
        if info["product"] != f"CIO_{entry['yyddd']}":
            raise SystemExit(f"{path.name}: PRODUCT mismatch {info['product']!r}")
        if info["rows"] != int(entry["naxis2"]):
            raise SystemExit(f"{path.name}: NAXIS2 {info['rows']} != pinned {entry['naxis2']}")
        raw = extract_le_plane(path, info)
        stats = profile(raw)
        if stats["nonfinite_count"]:
            raise SystemExit(f"{path.name}: non-finite Phot06 values")
        out = samples_dir / f"dirbe_cio_p3b_{entry['yyddd']}_phot06.bin"
        out.write_bytes(raw)
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(out.relative_to(data_root)),
            "numeric_kind": "float",
            "bit_width": 32,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(raw),
            "value_count": stats["value_count"],
            "source_file": entry["filename"],
            "source_size_bytes": int(entry["size_bytes"]),
            "observation_day_yyddd": entry["yyddd"],
            "source_order": "stored row order: ascending DIRBE res-9 pixel, then ascending TAI time",
            "sentinel_threshold": SENTINEL_THRESHOLD,
            "sentinel_count": stats["sentinel_count"],
            "sentinel_fraction": stats["sentinel_fraction"],
            "min": stats["min"],
            "max": stats["max"],
            "valid_min": stats["valid_min"],
            "valid_max": stats["valid_max"],
            "valid_distinct_values": stats["valid_distinct_values"],
            "sha256": hashlib.sha256(raw).hexdigest(),
        }
        index_rows.append(row)
        per_day.append({"yyddd": entry["yyddd"], "rows": info["rows"], **{k: stats[k] for k in (
            "sentinel_fraction", "valid_min", "valid_max", "valid_distinct_values", "top_adjacent_steps")}})
        print(f"built {out.name} values={stats['value_count']} sentinel_fraction={stats['sentinel_fraction']} "
              f"valid=[{stats['valid_min']:.4f},{stats['valid_max']:.4f}] distinct={stats['valid_distinct_values']} "
              f"steps={stats['top_adjacent_steps']}")
    index_path = Path(args.index)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    index_path.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in index_rows), encoding="utf-8")
    totals = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_count": len(index_rows),
        "total_values": sum(r["value_count"] for r in index_rows),
        "total_size_bytes": sum(r["sample_size_bytes"] for r in index_rows),
        "total_sentinel_values": sum(r["sentinel_count"] for r in index_rows),
        "per_day": per_day,
    }
    stats_path = Path(args.stats)
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.write_text(json.dumps(totals, indent=1) + "\n", encoding="utf-8")
    print(f"samples={totals['sample_count']} values={totals['total_values']} bytes={totals['total_size_bytes']} "
          f"sentinels={totals['total_sentinel_values']}")
    return 0


# ----------------------------------------------------------- verify decoder
def rederive_rows(path: Path, info: dict) -> array.array:
    """Independent decode: unpack every complete 109-byte row with a struct
    built from the TFORMn cards and take field TARGET_COLUMN."""
    row_struct = struct.Struct(info["row_struct"])
    if row_struct.size != ROW_BYTES:
        raise ValueError("row struct size mismatch")
    flat_index = info["target_flat_index"]
    values = array.array("f")
    with path.open("rb") as handle:
        handle.seek(info["data_offset"])
        remaining = info["rows"]
        while remaining:
            chunk_rows = min(remaining, 65536)
            chunk = handle.read(chunk_rows * ROW_BYTES)
            if len(chunk) != chunk_rows * ROW_BYTES:
                raise ValueError("short read")
            values.extend(fields[flat_index] for fields in row_struct.iter_unpack(chunk))
            remaining -= chunk_rows
    return values


def cmd_verify(args) -> int:
    selection = read_selection(Path(args.selection))
    downloads = Path(args.download_dir)
    data_root = Path(args.data_root)
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    rows = [json.loads(line) for line in Path(args.index).read_text(encoding="utf-8").splitlines() if line.strip()]
    errors: list[str] = []
    if len(rows) != len(selection):
        errors.append(f"index has {len(rows)} rows, selection has {len(selection)}")
    seen_hashes: dict = {}
    total_bytes = 0
    total_values = 0
    for entry, row in zip(selection, rows):
        name = entry["filename"]
        if row.get("source_file") != name:
            errors.append(f"index order mismatch at {name}")
            continue
        for key, expected in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "float"),
                              ("bit_width", 32), ("endianness", "little"), ("element_size_bytes", 4),
                              ("float_format", "ieee754")):
            if row.get(key) != expected:
                errors.append(f"{name}: index {key}={row.get(key)!r}")
        path = downloads / name
        if path.stat().st_size != int(entry["size_bytes"]):
            errors.append(f"{name}: source size differs from pinned selection")
            continue
        info = layout(path)
        if info["rows"] != int(entry["naxis2"]):
            errors.append(f"{name}: NAXIS2 {info['rows']} != pinned {entry['naxis2']}")
        if info["rows"] < 1000:
            errors.append(f"{name}: only {info['rows']} rows")
        values = rederive_rows(path, info)
        expected_le = values.tobytes() if sys.byteorder == "little" else None
        if expected_le is None:
            values.byteswap()
            expected_le = values.tobytes()
        sample = data_root / row["sample_path"]
        actual = sample.read_bytes()
        if actual != expected_le:
            errors.append(f"{name}: sample bytes differ from independent row decode")
            continue
        if len(actual) != row["sample_size_bytes"] or row["value_count"] != info["rows"]:
            errors.append(f"{name}: size/value_count mismatch")
        digest = hashlib.sha256(actual).hexdigest()
        if digest != row.get("sha256"):
            errors.append(f"{name}: sha256 mismatch")
        if digest in seen_hashes:
            errors.append(f"{name}: duplicate of {seen_hashes[digest]}")
        seen_hashes[digest] = name
        # Missing-value policy: sentinels (<= -16375) kept as stored, counted.
        sentinel = 0
        nonfinite = 0
        lo = math.inf
        hi = -math.inf
        good = set()
        for value in values:
            if value != value or value in (math.inf, -math.inf):
                nonfinite += 1
                continue
            lo = min(lo, value)
            hi = max(hi, value)
            if value <= SENTINEL_THRESHOLD:
                sentinel += 1
            elif len(good) < 5000:
                good.add(value)
        if nonfinite:
            errors.append(f"{name}: {nonfinite} non-finite values")
        if sentinel != row.get("sentinel_count"):
            errors.append(f"{name}: sentinel_count {row.get('sentinel_count')} != {sentinel}")
        if sentinel / len(values) > 0.5:
            errors.append(f"{name}: sentinel share {sentinel / len(values):.3f} > 0.5 (degenerate day)")
        if lo != row.get("min") or hi != row.get("max"):
            errors.append(f"{name}: min/max {row.get('min')}/{row.get('max')} != {lo}/{hi}")
        if len(good) < 100:
            errors.append(f"{name}: only {len(good)} distinct valid values (degenerate)")
        total_bytes += len(actual)
        total_values += len(values)
        print(f"verified {name} values={len(values)} sentinels={sentinel} range=[{lo},{hi}]")
    series = [s for s in manifest.get("series", []) if s.get("id") == SERIES_ID]
    if len(series) != 1:
        errors.append("manifest must declare exactly one Phot06 series")
    else:
        if series[0].get("sample_count") != len(rows):
            errors.append(f"manifest sample_count {series[0].get('sample_count')} != {len(rows)}")
        if series[0].get("total_size_bytes") != total_bytes:
            errors.append(f"manifest total_size_bytes {series[0].get('total_size_bytes')} != {total_bytes}")
    produced = sorted(p.name for p in (data_root / "samples" / DATASET_ID / SERIES_ID).glob("*.bin"))
    if len(produced) != len(rows):
        errors.append(f"{len(produced)} sample files on disk, {len(rows)} indexed")
    if total_bytes > 1_000_000_000:
        errors.append("primary output exceeds 1 GB")
    if errors:
        for error in errors:
            print("ERROR", error, file=sys.stderr)
        return 1
    print(f"verify ok samples={len(rows)} values={total_values} bytes={total_bytes}")
    return 0


# ------------------------------------------------------------------ selftest
def synthetic_fits(path: Path, rows: int) -> list[float]:
    def card(text: str) -> bytes:
        return text.ljust(CARD).encode("ascii")

    def header(cards: list[str]) -> bytes:
        blob = b"".join(card(c) for c in cards) + card("END")
        return blob + b" " * ((-len(blob)) % BLOCK)

    primary = header([
        "SIMPLE  =                    T", "BITPIX  =                   32", "NAXIS   =                    0",
        "EXTEND  =                    T", "TELESCOP= 'COBE    '", "INSTRUME= 'DIRBE   '",
        "PRODUCT = 'CIO_90001'", "VERSION = 'Pass 3B '", "ZLREMOV =                    F",
    ])
    forms = ["1J", "1B", "1B", "1D", "1J", "1J"] + ["1E"] * 16 + ["1I", "1B", "3I", "1I", "1I", "1I", "1I", "1I", "1B", "1I", "1B"]
    names = ["Pixel_no", "PSubPos", "PSbSbPos", "Time", "Next_obs", "Prev_obs"] + [
        "Phot1A", "Phot1B", "Phot1C", "Phot2A", "Phot2B", "Phot2C", "Phot3A", "Phot3B", "Phot3C",
        "Phot04", "Phot05", "Phot06", "Phot07", "Phot08", "Phot09", "Phot10"] + [f"X{i}" for i in range(11)]
    ext_cards = ["XTENSION= 'BINTABLE'", "BITPIX  =                    8", "NAXIS   =                    2",
                 f"NAXIS1  = {ROW_BYTES:20d}", f"NAXIS2  = {rows:20d}", "PCOUNT  =                    0",
                 "GCOUNT  =                    1", f"TFIELDS = {FIELD_COUNT:20d}"]
    for i, (n, f) in enumerate(zip(names, forms), 1):
        ext_cards += [f"TTYPE{i:<3d}= '{n:<8s}'", f"TFORM{i:<3d}= '{f:<8s}'"]
        if 7 <= i <= 22:
            ext_cards.append(f"TUNIT{i:<3d}= 'MJy/sr  '")
    row_struct = struct.Struct(">iBBdii16fhB3hhhhhhBhB")
    assert row_struct.size == ROW_BYTES
    expected = []
    body = bytearray()
    for r in range(rows):
        phot = [float(r * 0.5 + k) for k in range(16)]
        v = 18.0 + 0.013443 * ((r * 7919) % 50000) if r % 37 else -16375.0
        phot[11] = v
        expected.append(struct.unpack(">f", struct.pack(">f", v))[0])
        body += row_struct.pack(r, 1, 2, 1e8 + r / 8, r + 1, r - 1, *phot, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15)
    body += b"\0" * ((-len(body)) % BLOCK)
    path.write_bytes(primary + header(ext_cards) + bytes(body))
    return expected


def cmd_selftest(args) -> int:
    path = Path(args.workdir) / "synthetic_cio.fits"
    expected = synthetic_fits(path, 5003)
    info = layout(path)
    assert info["rows"] == 5003 and info["target_offset"] == 66, info
    plane = extract_le_plane(path, info)
    rows = rederive_rows(path, info)
    want = struct.pack(f"<{len(expected)}f", *expected)
    assert plane == want, "byte-plane decoder mismatch"
    assert rows.tobytes() == want, "row-struct decoder mismatch"
    stats = profile(plane)
    assert stats["sentinel_count"] == sum(1 for v in expected if v <= SENTINEL_THRESHOLD), stats
    # Negative test: truncated file must be rejected.
    bad = Path(args.workdir) / "truncated.fits"
    bad.write_bytes(path.read_bytes()[:-BLOCK])
    try:
        layout(bad)
    except ValueError:
        pass
    else:
        raise AssertionError("truncated file accepted")
    print(f"selftest ok rows={info['rows']} sentinels={stats['sentinel_count']} distinct={stats['valid_distinct_values']}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("check")
    p.add_argument("--file", required=True)
    p.add_argument("--expected-size", type=int, required=True)
    p.add_argument("--yyddd", default="")
    p.add_argument("--naxis2", type=int, default=0)
    p.set_defaults(func=cmd_check)
    for name, func in (("build", cmd_build), ("verify", cmd_verify)):
        p = sub.add_parser(name)
        p.add_argument("--selection", required=True)
        p.add_argument("--download-dir", required=True)
        p.add_argument("--samples-dir", required=True)
        p.add_argument("--index", required=True)
        p.add_argument("--stats", required=True)
        p.add_argument("--data-root", required=True)
        if name == "verify":
            p.add_argument("--manifest", required=True)
        p.set_defaults(func=func)
    p = sub.add_parser("selftest")
    p.add_argument("--workdir", required=True)
    p.set_defaults(func=cmd_selftest)
    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
