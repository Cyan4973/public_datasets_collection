#!/usr/bin/env python3
"""Fermi GBM daily CSPEC (NaI n0) FITS decoder and sample builder.

Pure standard library. A daily CSPEC file (glg_cspec_n0_YYMMDD_vNN.pha) is a
FITS file with HDUs PRIMARY (NAXIS 0), EBOUNDS (128-row channel edge table),
SPECTRUM (OGIP PHA type II table: one row per CSPEC accumulation), and one or
more trailing binary tables (GTI). The SPECTRUM row layout is computed from the
TFORMn cards; the COUNTS column must be TTYPE 'COUNTS', TFORM '128I',
TZERO 32768, TSCAL 1, so the stored big-endian int16 word w maps to the
physical uint16 count w + 32768, i.e. (w XOR 0x8000) on the raw bits.

Build mode writes, for every pinned file, the complete COUNTS column in row
order (time-major, 128 channels per row) as one little-endian uint16 sample.
"""
from __future__ import annotations

import argparse
import array
import csv
import hashlib
import json
import re
import sys
from pathlib import Path

BLOCK = 2880
CHANNELS = 128
ROW_BYTES = 278
ROW_FLOOR = 15_000
DATASET_ID = "fermi_gbm_daily_cspec_nai_channel_counts_u16"
SERIES_ID = "gbm_cspec_n0_channel_counts_u16"
TFORM_BYTES = {"L": 1, "B": 1, "I": 2, "J": 4, "K": 8, "A": 1, "E": 4, "D": 8, "C": 8, "M": 16}
SPECTRUM_COLUMNS = [
    ("COUNTS", "128I"),
    ("EXPOSURE", "1E"),
    ("QUALITY", "1I"),
    ("TIME", "1D"),
    ("ENDTIME", "1D"),
]
KEY_RE = re.compile(
    r"fermi/data/gbm/daily/(\d{4})/(\d{2})/(\d{2})/current/glg_cspec_n0_(\d{6})_v(\d{2})\.pha"
)


class Truncated(Exception):
    """The buffer ends before the structure being parsed."""


def _value(raw: str):
    raw = raw.strip()
    if raw.startswith("'"):
        end = raw.find("'", 1)
        while end != -1 and raw[end + 1:end + 2] == "'":
            end = raw.find("'", end + 2)
        return raw[1:end].replace("''", "'").rstrip()
    raw = raw.split("/", 1)[0].strip()
    if raw == "T":
        return True
    if raw == "F":
        return False
    try:
        return int(raw)
    except ValueError:
        return float(raw.replace("D", "E"))


def parse_header(buf: bytes, pos: int) -> tuple[dict[str, object], int]:
    """Parse one FITS header starting at pos; return (cards, data_start)."""
    cards: dict[str, object] = {}
    while True:
        if pos + BLOCK > len(buf):
            raise Truncated(f"header block at {pos} beyond buffer of {len(buf)}")
        block = buf[pos:pos + BLOCK]
        pos += BLOCK
        for i in range(0, BLOCK, 80):
            card = block[i:i + 80].decode("ascii")
            key = card[:8].rstrip()
            if key == "END":
                return cards, pos
            if card[8:10] == "= " and key:
                cards[key] = _value(card[10:])


def data_bytes(cards: dict[str, object]) -> int:
    naxis = int(cards["NAXIS"])
    if naxis == 0:
        return 0
    size = abs(int(cards["BITPIX"])) // 8
    for i in range(1, naxis + 1):
        size *= int(cards[f"NAXIS{i}"])
    return int(cards.get("GCOUNT", 1)) * (size + int(cards.get("PCOUNT", 0)))


def padded(n: int) -> int:
    return (n + BLOCK - 1) // BLOCK * BLOCK


def column_layout(cards: dict[str, object]) -> list[tuple[str, str, int, int]]:
    """Return [(TTYPE, TFORM, byte_offset, byte_width)] from TFORMn cards."""
    out = []
    offset = 0
    for i in range(1, int(cards["TFIELDS"]) + 1):
        tform = str(cards[f"TFORM{i}"]).strip()
        match = re.fullmatch(r"(\d*)([LXBIJKAEDCM])", tform)
        if not match:
            raise SystemExit(f"unsupported TFORM{i}={tform!r}")
        repeat = int(match.group(1) or 1)
        if match.group(2) == "X":
            width = (repeat + 7) // 8
        else:
            width = repeat * TFORM_BYTES[match.group(2)]
        out.append((str(cards[f"TTYPE{i}"]).strip(), tform, offset, width))
        offset += width
    if offset != int(cards["NAXIS1"]):
        raise SystemExit(f"TFORM widths sum to {offset}, NAXIS1={cards['NAXIS1']}")
    return out


def check_primary(cards: dict[str, object], filename: str | None) -> None:
    want = {"SIMPLE": True, "NAXIS": 0, "TELESCOP": "GLAST", "INSTRUME": "GBM",
            "DETNAM": "NAI_00", "DATATYPE": "CSPEC"}
    for key, value in want.items():
        if cards.get(key) != value:
            raise SystemExit(f"primary {key}={cards.get(key)!r}, expected {value!r}")
    if filename is not None and cards.get("FILENAME") != filename:
        raise SystemExit(f"primary FILENAME={cards.get('FILENAME')!r}, expected {filename!r}")


def check_ebounds(cards: dict[str, object]) -> None:
    want = {"XTENSION": "BINTABLE", "EXTNAME": "EBOUNDS", "NAXIS2": CHANNELS, "DETCHANS": CHANNELS}
    for key, value in want.items():
        if cards.get(key) != value:
            raise SystemExit(f"EBOUNDS {key}={cards.get(key)!r}, expected {value!r}")


def check_spectrum(cards: dict[str, object]) -> dict[str, int]:
    want = {"XTENSION": "BINTABLE", "EXTNAME": "SPECTRUM", "BITPIX": 8, "NAXIS": 2,
            "NAXIS1": ROW_BYTES, "PCOUNT": 0, "GCOUNT": 1, "TFIELDS": len(SPECTRUM_COLUMNS),
            "DETCHANS": CHANNELS, "TZERO1": 32768, "TUNIT1": "count", "HDUCLAS3": "COUNT",
            "HDUCLAS4": "TYPEII"}
    for key, value in want.items():
        if cards.get(key) != value:
            raise SystemExit(f"SPECTRUM {key}={cards.get(key)!r}, expected {value!r}")
    if cards.get("TSCAL1", 1) != 1:
        raise SystemExit(f"SPECTRUM TSCAL1={cards.get('TSCAL1')!r}")
    if "TNULL1" in cards:
        raise SystemExit("SPECTRUM COUNTS declares TNULL1")
    layout = column_layout(cards)
    if [(name, tform) for name, tform, _, _ in layout] != SPECTRUM_COLUMNS:
        raise SystemExit(f"SPECTRUM columns {[(n, t) for n, t, _, _ in layout]}")
    offsets = {name: off for name, _, off, _ in layout}
    return {
        "counts_offset": offsets["COUNTS"],
        "exposure_offset": offsets["EXPOSURE"],
        "quality_offset": offsets["QUALITY"],
        "time_offset": offsets["TIME"],
        "endtime_offset": offsets["ENDTIME"],
    }


def spectrum_header_from_prefix(buf: bytes, filename: str | None) -> dict[str, object]:
    """Validate PRIMARY/EBOUNDS/SPECTRUM headers from a file prefix (discovery)."""
    primary, pos = parse_header(buf, 0)
    check_primary(primary, filename)
    pos += padded(data_bytes(primary))
    ebounds, pos = parse_header(buf, pos)
    check_ebounds(ebounds)
    pos += padded(data_bytes(ebounds))
    spectrum, pos = parse_header(buf, pos)
    layout = check_spectrum(spectrum)
    return {"rows": int(spectrum["NAXIS2"]), "data_start": pos, **layout,
            "date_obs": primary.get("DATE-OBS"), "date_end": primary.get("DATE-END"),
            "creator": primary.get("CREATOR"), "file_date": primary.get("DATE")}


def locate(buf: bytes, filename: str | None) -> dict[str, object]:
    """Walk a complete file: validate all HDUs, padding and exact file end."""
    info = spectrum_header_from_prefix(buf, filename)
    start = int(info["data_start"])
    nbytes = int(info["rows"]) * ROW_BYTES
    end = start + nbytes
    if padded(end) > len(buf):
        raise SystemExit("SPECTRUM data truncated")
    if any(buf[end:padded(end)]):
        raise SystemExit("non-zero SPECTRUM table padding")
    pos = padded(end)
    trailing = []
    while pos < len(buf):
        try:
            cards, data_start = parse_header(buf, pos)
        except Truncated as exc:
            raise SystemExit(f"trailing HDU truncated: {exc}") from None
        if cards.get("XTENSION") != "BINTABLE" or not cards.get("EXTNAME"):
            raise SystemExit(f"unexpected trailing HDU at {pos}: {cards.get('XTENSION')!r}")
        trailing.append(f"{cards['EXTNAME']}:{cards.get('NAXIS2')}")
        pos = data_start + padded(data_bytes(cards))
    if pos != len(buf):
        raise SystemExit(f"file length {len(buf)} != HDU walk end {pos}")
    info["trailing_hdus"] = trailing
    return info


def counts_le_u16(buf: bytes, info: dict[str, object]) -> bytes:
    """COUNTS column of every row, time-major, as little-endian uint16 bytes."""
    start = int(info["data_start"])
    rows = int(info["rows"])
    off = int(info["counts_offset"])
    width = CHANNELS * 2
    raw = b"".join(
        buf[start + r * ROW_BYTES + off:start + r * ROW_BYTES + off + width] for r in range(rows)
    )
    # TZERO 32768 on signed int16: physical uint16 = raw bits XOR 0x8000.
    mask = b"\x80\x00" * (len(raw) // 2)
    flipped = (int.from_bytes(raw, "big") ^ int.from_bytes(mask, "big")).to_bytes(len(raw), "big")
    values = array.array("H")
    values.frombytes(flipped)
    if sys.byteorder == "little":
        values.byteswap()
    return values.tobytes() if sys.byteorder == "little" else _swap(values)


def _swap(values: array.array) -> bytes:
    copy = array.array("H", values)
    copy.byteswap()
    return copy.tobytes()


def row_aux(buf: bytes, info: dict[str, object]) -> dict[str, object]:
    """Auxiliary per-day statistics (not emitted as series)."""
    import struct

    start = int(info["data_start"])
    rows = int(info["rows"])
    e_off = int(info["exposure_offset"])
    q_off = int(info["quality_offset"])
    t_off = int(info["time_offset"])
    te_off = int(info["endtime_offset"])
    c_off = int(info["counts_offset"])
    exposures = []
    quality_nonzero = 0
    zero_rows = 0
    gaps = 0
    gap_seconds = 0.0
    short_rows = 0
    prev_end = None
    widths = []
    for r in range(rows):
        base = start + r * ROW_BYTES
        exposure = struct.unpack_from(">f", buf, base + e_off)[0]
        quality = struct.unpack_from(">h", buf, base + q_off)[0]
        t0 = struct.unpack_from(">d", buf, base + t_off)[0]
        t1 = struct.unpack_from(">d", buf, base + te_off)[0]
        exposures.append(exposure)
        widths.append(t1 - t0)
        if quality:
            quality_nonzero += 1
        if buf[base + c_off:base + c_off + 256] == b"\x80\x00" * CHANNELS:
            zero_rows += 1
        if t1 - t0 < 2.0:
            short_rows += 1
        if prev_end is not None and t0 - prev_end > 10.0:
            gaps += 1
            gap_seconds += t0 - prev_end
        prev_end = t1
    widths.sort()
    return {
        "exposure_min": round(min(exposures), 4),
        "exposure_max": round(max(exposures), 4),
        "accumulation_median_s": round(widths[len(widths) // 2], 4),
        "short_accumulation_rows": short_rows,
        "quality_nonzero_rows": quality_nonzero,
        "all_zero_rows": zero_rows,
        "time_gaps_gt10s": gaps,
        "time_gap_seconds": round(gap_seconds, 1),
    }


def load_sources(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle, delimiter="\t"))
    for row in rows:
        match = KEY_RE.fullmatch(row["key"])
        if not match:
            raise SystemExit(f"unexpected key {row['key']}")
        y, m, d, yymmdd, _ = match.groups()
        if row["date"] != f"{y}-{m}-{d}" or yymmdd != f"{y[2:]}{m}{d}":
            raise SystemExit(f"date/key mismatch {row['date']} {row['key']}")
    dates = [row["date"] for row in rows]
    if dates != sorted(set(dates)):
        raise SystemExit("sources.tsv dates must be unique and ascending")
    return rows


def build(args: argparse.Namespace) -> None:
    rows = load_sources(args.sources)
    args.samples_dir.mkdir(parents=True, exist_ok=True)
    args.index.parent.mkdir(parents=True, exist_ok=True)
    args.stats.parent.mkdir(parents=True, exist_ok=True)
    for stale in args.samples_dir.glob("*.bin"):
        stale.unlink()
    records = []
    hist127 = 0
    total_values = 0
    for row in rows:
        name = Path(row["key"]).name
        path = args.download_dir / name
        buf = path.read_bytes()
        if len(buf) != int(row["bytes"]):
            raise SystemExit(f"{name}: size {len(buf)} != pinned {row['bytes']}")
        if row.get("s3_etag") and "-" not in row["s3_etag"]:
            if hashlib.md5(buf).hexdigest() != row["s3_etag"]:
                raise SystemExit(f"{name}: MD5 != pinned ETag")
        source_sha = hashlib.sha256(buf).hexdigest()
        if row.get("sha256") and row["sha256"] != source_sha:
            raise SystemExit(f"{name}: SHA-256 != pinned")
        info = locate(buf, name)
        if int(info["rows"]) != int(row["rows"]):
            raise SystemExit(f"{name}: NAXIS2 {info['rows']} != pinned {row['rows']}")
        if int(info["rows"]) < ROW_FLOOR:
            raise SystemExit(f"{name}: below row floor")
        payload = counts_le_u16(buf, info)
        values = array.array("H")
        values.frombytes(payload)
        if sys.byteorder != "little":
            values.byteswap()
        n = len(values)
        if n != int(info["rows"]) * CHANNELS:
            raise SystemExit(f"{name}: value count mismatch")
        vmin, vmax = min(values), max(values)
        distinct = len(set(values))
        zeros = values.count(0)
        if vmin == vmax or distinct < 64:
            raise SystemExit(f"{name}: degenerate counts (min={vmin} max={vmax} distinct={distinct})")
        if zeros / n >= 0.8:
            raise SystemExit(f"{name}: >= 80% zeros")
        ch127 = sum(values[CHANNELS - 1::CHANNELS])
        hist127 += ch127
        total_values += n
        aux = row_aux(buf, info)
        out_name = name.replace(".pha", "_counts.bin")
        out_path = args.samples_dir / out_name
        out_path.write_bytes(payload)
        record = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(out_path.relative_to(args.data_root)),
            "numeric_kind": "uint",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": len(payload),
            "value_count": n,
            "role": "primary",
            "natural_record_kind": "gbm_cspec_daily_detector_file_counts_table",
            "sample_rank": 2,
            "sample_axes": ["cspec_accumulation", "energy_channel"],
            "sample_shape": [int(info["rows"]), CHANNELS],
            "date": row["date"],
            "source_file": name,
            "source_key": row["key"],
            "source_sha256": source_sha,
            "source_variable": "SPECTRUM.COUNTS",
            "sha256": hashlib.sha256(payload).hexdigest(),
            "minimum": vmin,
            "maximum": vmax,
            "distinct_values": distinct,
            "zero_count": zeros,
            "channel127_mean": round(ch127 / int(info["rows"]), 3),
            "date_obs": info["date_obs"],
            "date_end": info["date_end"],
            "trailing_hdus": info["trailing_hdus"],
            **aux,
        }
        records.append(record)
        print(f"{name} rows={info['rows']} min={vmin} max={vmax} distinct={distinct} zeros={zeros} "
              f"zero_rows={aux['all_zero_rows']} short_rows={aux['short_accumulation_rows']} "
              f"gaps={aux['time_gaps_gt10s']} trailing={info['trailing_hdus']}")
    with args.index.open("w", encoding="utf-8") as handle:
        for record in records:
            handle.write(json.dumps(record, sort_keys=True) + "\n")
    stats = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "samples": len(records),
        "rows": sum(r["sample_shape"][0] for r in records),
        "values": total_values,
        "bytes": sum(r["sample_size_bytes"] for r in records),
        "zero_values": sum(r["zero_count"] for r in records),
        "all_zero_rows": sum(r["all_zero_rows"] for r in records),
        "short_accumulation_rows": sum(r["short_accumulation_rows"] for r in records),
        "quality_nonzero_rows": sum(r["quality_nonzero_rows"] for r in records),
        "time_gaps_gt10s": sum(r["time_gaps_gt10s"] for r in records),
        "global_min": min(r["minimum"] for r in records),
        "global_max": max(r["maximum"] for r in records),
        "channel127_mean": round(hist127 / max(1, total_values // CHANNELS), 3),
        "rows_min": min(r["sample_shape"][0] for r in records),
        "rows_max": max(r["sample_shape"][0] for r in records),
    }
    args.stats.write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(stats, sort_keys=True))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sources", type=Path, required=True)
    parser.add_argument("--download-dir", type=Path, required=True)
    parser.add_argument("--samples-dir", type=Path, required=True)
    parser.add_argument("--index", type=Path, required=True)
    parser.add_argument("--stats", type=Path, required=True)
    parser.add_argument("--data-root", type=Path, required=True)
    build(parser.parse_args())


if __name__ == "__main__":
    main()
