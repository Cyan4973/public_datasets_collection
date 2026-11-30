#!/usr/bin/env python3
"""Build and independently verify TESS SPOC 2-min TPF RAW_CNTS int32 samples.

Build path: header-derived column offset, whole-row slices, array('i') + byteswap.
Verify path: per-row struct.unpack('>121i') / struct.pack('<121i') re-derivation,
compared byte-for-byte with the emitted samples and the index.
"""
from __future__ import annotations

import argparse
import array
import csv
import hashlib
import html
import json
import math
import re
import shutil
import struct
import sys
from pathlib import Path

DATASET_ID = "mast_tess_spoc_tpf_raw_cnts_i32"
SERIES_ID = "tess_tpf_raw_cnts_i32"
EXPECTED_SAMPLES = 24
STAMP = 121
STAMP_TDIM = "(11,11)"
MAX_FILL_FRACTION = 0.20
MIN_DISTINCT = 200
LICENSE_PHRASE = "licensed as creative commons zero"
SELECTION_FIELDS = ["tic_id", "filename", "size_bytes", "md5", "camera", "ccd", "tessmag", "naxis1", "naxis2", "data_start"]
TFORM_WIDTH = {"L": 1, "B": 1, "I": 2, "J": 4, "K": 8, "A": 1, "E": 4, "D": 8, "C": 8, "M": 16}

if sys.byteorder != "little":
    raise SystemExit("build path assumes a little-endian host")


def load_selection(path: Path) -> list[dict[str, object]]:
    with path.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle, delimiter="\t"))
    if len(rows) != EXPECTED_SAMPLES or list(rows[0].keys()) != SELECTION_FIELDS:
        raise SystemExit("selection count or schema changed")
    out = []
    for row in rows:
        item: dict[str, object] = dict(row)
        for key in ("tic_id", "size_bytes", "camera", "ccd", "naxis1", "naxis2", "data_start"):
            item[key] = int(row[key])
        if not re.fullmatch(r"tess\d{13}-s0040-%016d-0211-s_tp\.fits" % item["tic_id"], str(item["filename"])):
            raise SystemExit(f"unexpected selected filename {item['filename']}")
        out.append(item)
    if len({r["tic_id"] for r in out}) != EXPECTED_SAMPLES:
        raise SystemExit("duplicate TIC in selection")
    return out


def validate_license(path: Path) -> None:
    if not path.is_file():
        raise SystemExit(f"missing license evidence {path}")
    text = re.sub(r"<[^>]+>", " ", html.unescape(path.read_text(errors="replace")))
    text = re.sub(r"\s+", " ", text).lower()
    if LICENSE_PHRASE not in text or "no restrictions on the usage of these data" not in text:
        raise SystemExit("NASA science data license page lacks the expected CC0 statement")


def card_value(card: str) -> str:
    field = card[10:80].lstrip()
    if field.startswith("'"):
        chars: list[str] = []
        i = 1
        while i < len(field):
            if field[i] == "'":
                if i + 1 < len(field) and field[i + 1] == "'":
                    chars.append("'")
                    i += 2
                    continue
                break
            chars.append(field[i])
            i += 1
        return "".join(chars).rstrip()
    return field.split("/", 1)[0].strip()


def read_header(data: bytes, offset: int, source: str) -> tuple[dict[str, str], int]:
    start = offset
    cards: dict[str, str] = {}
    while offset + 80 <= len(data):
        try:
            card = data[offset:offset + 80].decode("ascii")
        except UnicodeDecodeError as exc:
            raise SystemExit(f"non-ASCII FITS header in {source}") from exc
        offset += 80
        key = card[:8].strip()
        if key == "END":
            return cards, start + math.ceil((offset - start) / 2880) * 2880
        if card[8:10] == "= ":
            cards[key] = card_value(card)
    raise SystemExit(f"missing FITS END card: {source}")


def table_layout(data: bytes, sel: dict[str, object]) -> dict[str, object]:
    """Validate the TPF headers and derive column byte offsets from TFORMn."""
    name = str(sel["filename"])
    primary, table_start = read_header(data, 0, name)
    checks = {"SIMPLE": "T", "NAXIS": "0", "TELESCOP": "TESS", "SECTOR": "40",
              "TICID": str(sel["tic_id"]), "CAMERA": str(sel["camera"]), "CCD": str(sel["ccd"])}
    for key, value in checks.items():
        if primary.get(key) != value:
            raise SystemExit(f"{name}: primary {key}={primary.get(key)!r}, expected {value!r}")
    table, data_start = read_header(data, table_start, name)
    for key, value in {"XTENSION": "BINTABLE", "EXTNAME": "PIXELS", "BITPIX": "8", "NAXIS": "2", "PCOUNT": "0", "GCOUNT": "1"}.items():
        if table.get(key) != value:
            raise SystemExit(f"{name}: table {key}={table.get(key)!r}, expected {value!r}")
    row_width, rows = int(table["NAXIS1"]), int(table["NAXIS2"])
    if (row_width, rows, data_start) != (sel["naxis1"], sel["naxis2"], sel["data_start"]):
        raise SystemExit(f"{name}: table geometry changed")
    cols: dict[str, dict[str, object]] = {}
    cursor = 0
    for i in range(1, int(table["TFIELDS"]) + 1):
        tform = table[f"TFORM{i}"].strip()
        m = re.fullmatch(r"(\d*)([A-Z])", tform)
        if not m or m.group(2) not in TFORM_WIDTH:
            raise SystemExit(f"{name}: unsupported TFORM {tform!r}")
        repeat = int(m.group(1) or "1")
        cols[table[f"TTYPE{i}"].strip()] = {"offset": cursor, "code": m.group(2), "repeat": repeat,
                                            "tdim": table.get(f"TDIM{i}", "").replace(" ", ""),
                                            "tnull": table.get(f"TNULL{i}")}
        cursor += repeat * TFORM_WIDTH[m.group(2)]
    if cursor != row_width:
        raise SystemExit(f"{name}: columns sum to {cursor}, NAXIS1={row_width}")
    raw = cols.get("RAW_CNTS")
    if not raw or (raw["code"], raw["repeat"], raw["tdim"], raw["tnull"]) != ("J", STAMP, STAMP_TDIM, "-1"):
        raise SystemExit(f"{name}: RAW_CNTS is not 121J (11,11) TNULL=-1: {raw}")
    quality, time = cols.get("QUALITY"), cols.get("TIME")
    if not quality or (quality["code"], quality["repeat"]) != ("J", 1):
        raise SystemExit(f"{name}: QUALITY is not scalar int32")
    if not time or (time["code"], time["repeat"]) != ("D", 1):
        raise SystemExit(f"{name}: TIME is not scalar float64")
    if data_start + row_width * rows > len(data):
        raise SystemExit(f"{name}: truncated binary table")
    return {"row_width": row_width, "rows": rows, "data_start": data_start, "raw_offset": raw["offset"],
            "quality_offset": quality["offset"], "time_offset": time["offset"], "tnull": int(raw["tnull"]),
            "date_obs": primary.get("DATE-OBS", ""), "date_end": primary.get("DATE-END", ""),
            "procver": primary.get("PROCVER", ""), "data_rel": primary.get("DATA_REL", "")}


def extract_build(data: bytes, layout: dict[str, object]) -> tuple[bytes, dict[str, object]]:
    """Build path: slice rows, swap with array.byteswap."""
    width, start, off = int(layout["row_width"]), int(layout["data_start"]), int(layout["raw_offset"])
    qoff = int(layout["quality_offset"])
    nbytes = STAMP * 4
    null_row = struct.pack(">i", int(layout["tnull"])) * STAMP
    out = array.array("i")
    fill_rows = partial_rows = flagged_kept = 0
    dropped_quality_bits = 0
    for r in range(int(layout["rows"])):
        base = start + r * width
        chunk = data[base + off:base + off + nbytes]
        quality = int.from_bytes(data[base + qoff:base + qoff + 4], "big", signed=True)
        if chunk == null_row:
            fill_rows += 1
            dropped_quality_bits |= quality
            continue
        words = array.array("i", chunk)
        words.byteswap()
        if min(words) < 0:
            partial_rows += 1
            dropped_quality_bits |= quality
            continue
        if quality != 0:
            flagged_kept += 1
        out.extend(words)
    payload = out.tobytes()
    return payload, {"source_rows": int(layout["rows"]), "kept_rows": len(out) // STAMP, "fill_rows": fill_rows,
                     "partial_null_rows": partial_rows, "flagged_kept_rows": flagged_kept,
                     "dropped_quality_bits": dropped_quality_bits,
                     "value_count": len(out), "sample_size_bytes": len(payload),
                     "minimum": min(out) if out else None, "maximum": max(out) if out else None,
                     "distinct_values": len(set(out))}


def extract_verify(data: bytes, layout: dict[str, object]) -> tuple[bytes, dict[str, object]]:
    """Verify path: independent per-row struct decode and re-encode."""
    width, start, off = int(layout["row_width"]), int(layout["data_start"]), int(layout["raw_offset"])
    qoff, toff, tnull = int(layout["quality_offset"]), int(layout["time_offset"]), int(layout["tnull"])
    be, le, qfmt, tfmt = struct.Struct(f">{STAMP}i"), struct.Struct(f"<{STAMP}i"), struct.Struct(">i"), struct.Struct(">d")
    parts: list[bytes] = []
    fill_rows = partial_rows = flagged_kept = fill_time_nan = 0
    dropped_quality_bits = 0
    lo, hi = None, None
    distinct: set[int] = set()
    for r in range(int(layout["rows"])):
        base = start + r * width
        values = be.unpack_from(data, base + off)
        quality = qfmt.unpack_from(data, base + qoff)[0]
        nulls = sum(1 for v in values if v == tnull)
        if nulls == STAMP:
            fill_rows += 1
            dropped_quality_bits |= quality
            if math.isnan(tfmt.unpack_from(data, base + toff)[0]):
                fill_time_nan += 1
            continue
        if nulls or any(v < 0 for v in values):
            partial_rows += 1
            dropped_quality_bits |= quality
            continue
        if quality:
            flagged_kept += 1
        parts.append(le.pack(*values))
        rmin, rmax = min(values), max(values)
        lo = rmin if lo is None else min(lo, rmin)
        hi = rmax if hi is None else max(hi, rmax)
        distinct.update(values)
    payload = b"".join(parts)
    return payload, {"source_rows": int(layout["rows"]), "kept_rows": len(parts), "fill_rows": fill_rows,
                     "partial_null_rows": partial_rows, "flagged_kept_rows": flagged_kept,
                     "dropped_quality_bits": dropped_quality_bits, "fill_rows_time_nan": fill_time_nan,
                     "value_count": len(parts) * STAMP, "sample_size_bytes": len(payload),
                     "minimum": lo, "maximum": hi, "distinct_values": len(distinct)}


def sanity(name: str, payload: bytes, m: dict[str, object]) -> None:
    if m["value_count"] < 1000 or m["kept_rows"] < 1000:
        raise SystemExit(f"{name}: too few retained cadences ({m['kept_rows']})")
    # RAW_CNTS is requantized onboard (square-root-like table; level spacing ~8-10 counts at the
    # ~2.1e5 bias pedestal, ~380 at 1.2e6), so a file typically holds only a few hundred to a few
    # thousand distinct levels. Faint-star stamps realize ~350; fewer than MIN_DISTINCT is degenerate.
    if m["distinct_values"] < MIN_DISTINCT or m["minimum"] == m["maximum"]:
        raise SystemExit(f"{name}: degenerate RAW_CNTS ({m['distinct_values']} distinct)")
    if m["maximum"] < 65536:
        raise SystemExit(f"{name}: RAW_CNTS never leaves 16-bit range; hollow int32")
    dropped = int(m["fill_rows"]) + int(m["partial_null_rows"])
    if dropped / int(m["source_rows"]) > MAX_FILL_FRACTION:
        raise SystemExit(f"{name}: dropped fraction {dropped}/{m['source_rows']} exceeds {MAX_FILL_FRACTION}")
    first_row = payload[:STAMP * 4]
    if payload == first_row * (len(payload) // len(first_row)):
        raise SystemExit(f"{name}: every cadence stamp is identical")


def md5_file(path: Path) -> str:
    digest = hashlib.md5()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def sample_name(sel: dict[str, object]) -> str:
    return f"tic_{int(sel['tic_id']):016d}_s0040_raw_cnts.bin"


def process(args: argparse.Namespace, mode: str):
    validate_license(args.license_page)
    selection = load_selection(args.selection)
    for sel in selection:
        path = args.fits_dir / str(sel["filename"])
        if not path.is_file() or path.stat().st_size != sel["size_bytes"]:
            raise SystemExit(f"missing or resized source {path}")
        if md5_file(path) != sel["md5"]:
            raise SystemExit(f"MD5 mismatch {path.name}")
        data = path.read_bytes()
        layout = table_layout(data, sel)
        extractor = extract_build if mode == "build" else extract_verify
        payload, metrics = extractor(data, layout)
        sanity(path.name, payload, metrics)
        yield sel, layout, payload, metrics


def index_row(args: argparse.Namespace, sel, layout, payload, metrics, out: Path) -> dict[str, object]:
    return {
        "dataset_id": DATASET_ID, "series_id": SERIES_ID, "role": "primary",
        "sample_path": out.relative_to(args.data_root).as_posix(),
        "source_file": sel["filename"], "source_md5": sel["md5"], "source_size_bytes": sel["size_bytes"],
        "tic_id": sel["tic_id"], "sector": 40, "camera": sel["camera"], "ccd": sel["ccd"], "tessmag": sel["tessmag"],
        "date_obs": layout["date_obs"], "date_end": layout["date_end"], "procver": layout["procver"],
        "numeric_kind": "int", "bit_width": 32, "endianness": "little", "element_size_bytes": 4,
        "value_count": metrics["value_count"], "sample_size_bytes": metrics["sample_size_bytes"],
        "sample_format": "raw homogeneous little-endian int32 pixel-stamp cube",
        "sample_rank": 3, "sample_shape": [metrics["kept_rows"], 11, 11],
        "sample_axes": ["valid_cadence", "stamp_row", "stamp_column"],
        "natural_record_kind": "complete_tess_target_sector_2min_raw_pixel_stamp_cube",
        "source_rows": metrics["source_rows"], "kept_rows": metrics["kept_rows"],
        "fill_rows": metrics["fill_rows"], "partial_null_rows": metrics["partial_null_rows"],
        "flagged_kept_rows": metrics["flagged_kept_rows"],
        "minimum": metrics["minimum"], "maximum": metrics["maximum"], "distinct_values": metrics["distinct_values"],
        "sha256": hashlib.sha256(payload).hexdigest(),
    }


COMPARED = ["source_rows", "kept_rows", "fill_rows", "partial_null_rows", "flagged_kept_rows",
            "value_count", "sample_size_bytes", "minimum", "maximum", "distinct_values"]


def build(args: argparse.Namespace) -> None:
    if args.samples_dir.exists():
        shutil.rmtree(args.samples_dir)
    series_dir = args.samples_dir / SERIES_ID
    series_dir.mkdir(parents=True)
    rows, per_file = [], []
    for sel, layout, payload, metrics in process(args, "build"):
        out = series_dir / sample_name(sel)
        out.write_bytes(payload)
        rows.append(index_row(args, sel, layout, payload, metrics, out))
        per_file.append({"filename": sel["filename"], **metrics})
        print(f"{sel['filename']} kept={metrics['kept_rows']} fill={metrics['fill_rows']} "
              f"partial={metrics['partial_null_rows']} flagged_kept={metrics['flagged_kept_rows']} "
              f"range={metrics['minimum']}..{metrics['maximum']} distinct={metrics['distinct_values']}", flush=True)
    if len({r["sha256"] for r in rows}) != len(rows):
        raise SystemExit("duplicate sample payloads")
    args.index.parent.mkdir(parents=True, exist_ok=True)
    args.index.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows), encoding="utf-8")
    summary = summarize(per_file)
    args.stats.parent.mkdir(parents=True, exist_ok=True)
    args.stats.write_text(json.dumps({**summary, "files": per_file}, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2, sort_keys=True))


def summarize(per_file: list[dict[str, object]]) -> dict[str, object]:
    keys = ["source_rows", "kept_rows", "fill_rows", "partial_null_rows", "flagged_kept_rows", "value_count", "sample_size_bytes"]
    total = {k: sum(int(f[k]) for f in per_file) for k in keys}
    total["sample_count"] = len(per_file)
    total["dropped_row_fraction"] = round((total["fill_rows"] + total["partial_null_rows"]) / total["source_rows"], 6)
    total["minimum"] = min(int(f["minimum"]) for f in per_file)
    total["maximum"] = max(int(f["maximum"]) for f in per_file)
    return total


def verify(args: argparse.Namespace) -> None:
    if not args.index.is_file() or not args.stats.is_file():
        raise SystemExit("missing index or stats; run build first")
    indexed = [json.loads(line) for line in args.index.read_text().splitlines() if line.strip()]
    if len(indexed) != EXPECTED_SAMPLES:
        raise SystemExit(f"index has {len(indexed)} rows, expected {EXPECTED_SAMPLES}")
    by_file = {r["source_file"]: r for r in indexed}
    expected_outputs, per_file = set(), []
    for sel, layout, payload, metrics in process(args, "verify"):
        entry = by_file.get(sel["filename"])
        if entry is None:
            raise SystemExit(f"index lacks {sel['filename']}")
        for key in COMPARED:
            if entry.get(key) != metrics[key]:
                raise SystemExit(f"{sel['filename']}: index {key}={entry.get(key)} fresh={metrics[key]}")
        if metrics["fill_rows_time_nan"] != metrics["fill_rows"]:
            raise SystemExit(f"{sel['filename']}: fill cadences with finite TIME ({metrics['fill_rows_time_nan']}/{metrics['fill_rows']})")
        static = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "int", "bit_width": 32,
                  "endianness": "little", "element_size_bytes": 4, "tic_id": sel["tic_id"],
                  "sha256": hashlib.sha256(payload).hexdigest()}
        for key, value in static.items():
            if entry.get(key) != value:
                raise SystemExit(f"{sel['filename']}: index {key} mismatch")
        out = args.data_root / entry["sample_path"]
        if out.name != sample_name(sel) or not out.is_file() or out.read_bytes() != payload:
            raise SystemExit(f"{out}: differs from independent struct re-derivation")
        expected_outputs.add(out.resolve())
        per_file.append({"filename": sel["filename"], **{k: v for k, v in metrics.items() if k != "fill_rows_time_nan"}})
    actual = {p.resolve() for p in args.samples_dir.rglob("*") if p.is_file()}
    if actual != expected_outputs:
        raise SystemExit("sample directory has missing or stale files")
    recorded = json.loads(args.stats.read_text())
    fresh = {**summarize(per_file), "files": per_file}
    if recorded != fresh:
        raise SystemExit("ingest stats differ from fresh verification scan")
    print(json.dumps(summarize(per_file), indent=2, sort_keys=True))
    print(f"verified_samples={len(per_file)}")


def check_source(selection: Path, fits_path: Path) -> None:
    """Download-time semantic check of one fetched TPF against its selection row."""
    rows = {str(r["filename"]): r for r in load_selection(selection)}
    sel = rows.get(fits_path.name)
    if sel is None:
        raise SystemExit(f"{fits_path.name} is not in the pinned selection")
    layout = table_layout(fits_path.read_bytes(), sel)
    print(f"source_ok {fits_path.name} rows={layout['rows']} raw_offset={layout['raw_offset']} procver={layout['procver']}")


def main() -> None:
    if len(sys.argv) == 4 and sys.argv[1] == "check":
        check_source(Path(sys.argv[2]), Path(sys.argv[3]))
        return
    p = argparse.ArgumentParser()
    p.add_argument("command", choices=("build", "verify"))
    p.add_argument("--selection", type=Path, required=True)
    p.add_argument("--fits-dir", type=Path, required=True)
    p.add_argument("--license-page", type=Path, required=True)
    p.add_argument("--samples-dir", type=Path, required=True)
    p.add_argument("--index", type=Path, required=True)
    p.add_argument("--stats", type=Path, required=True)
    p.add_argument("--data-root", type=Path, required=True)
    args = p.parse_args()
    build(args) if args.command == "build" else verify(args)


if __name__ == "__main__":
    main()
