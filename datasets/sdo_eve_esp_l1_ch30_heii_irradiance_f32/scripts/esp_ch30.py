#!/usr/bin/env python3
"""SDO/EVE ESP Level 1 v008 CH_30 extractor (pure standard library).

Subcommands
  plan             promote complete .part files, list pending downloads
  check-downloads  fully decode every downloaded file (semantic validation)
                   and record observed SHA-256 values
  build            emit one little-endian float32 CH_30 sample per kept day,
                   samples.jsonl and ingest_stats.json

FITS decoding: gunzip the whole file, read the primary header (must be an
empty dummy HDU: SIMPLE T, BITPIX 8, NAXIS 0), read the BINTABLE extension
header in 2880-byte blocks, derive every column's byte offset from the TFORM
list (no hardcoded offsets), assert the CH_30 column identity and unit, then
gather the 4-byte big-endian CH_30 cell of every row and byte-swap it to
little-endian.  Stored float32 bit patterns are preserved exactly.
"""
from __future__ import annotations

import argparse
import array
import collections
import datetime
import gzip
import hashlib
import json
import math
import os
import re
import struct
import sys

DATASET_ID = "sdo_eve_esp_l1_ch30_heii_irradiance_f32"
SERIES_ID = "eve_esp_ch30_heii_irradiance_f32"
BASE_URL = "https://lasp.colorado.edu/eve/data_access/eve_data/products/level1/esp"
BLOCK = 2880
FILL_BITS = 0xBF800000  # -1.0f, the product fill value

# Day policy (build and verify): a day is dropped when more than this fraction
# of its rows are fill (-1.0) or non-finite, when it has fewer than
# MIN_ROWS rows, or when it has fewer than MIN_DISTINCT_VALID distinct valid
# float32 bit patterns.
MAX_MISSING_FRACTION = 0.20
MIN_ROWS = 1000
MIN_DISTINCT_VALID = 100

TFORM_SIZES = {"L": 1, "B": 1, "I": 2, "J": 4, "K": 8, "A": 1, "E": 4, "D": 8, "C": 8, "M": 16}

EXPECTED_EXT = {
    "XTENSION": "BINTABLE",
    "BITPIX": "8",
    "NAXIS": "2",
    "NAXIS1": "126",
    "PCOUNT": "0",
    "GCOUNT": "1",
    "TFIELDS": "32",
    "EXTNAME": "ESP_L1",
    "INSTRUME": "EVE_ESP",
    "TELESCOP": "SDO/EVE",
    "MISSION": "SDO",
    "LEVEL": "1",
    "VERSION": "008",
    "CADENCE": "0.25",
    "TTYPE8": "CH_30",
    "TFORM8": "E",
    "TUNIT8": "W m^-2",
    "TTYPE21": "FILTER",
    "TTYPE23": "YEAR",
    "TFORM23": "I",
    "TTYPE24": "DOY",
    "TFORM24": "J",
    "TTYPE32": "TAI_SECONDS",
    "TFORM32": "D",
}


class FitsError(Exception):
    pass


def _card_value(card: str) -> str:
    """Return the value field of a FITS keyword card as a stripped string."""
    if card[8:10] != "= ":
        return ""
    rest = card[10:]
    s = rest.lstrip()
    if s.startswith("'"):
        out = []
        i = 1
        while i < len(s):
            ch = s[i]
            if ch == "'":
                if i + 1 < len(s) and s[i + 1] == "'":
                    out.append("'")
                    i += 2
                    continue
                break
            out.append(ch)
            i += 1
        else:
            raise FitsError(f"unterminated string in card {card!r}")
        return "".join(out).strip()
    return s.split("/", 1)[0].strip()


def read_header(raw: bytes, offset: int) -> tuple[dict[str, str], int]:
    """Parse one FITS header starting at offset; return (cards, data offset)."""
    cards: dict[str, str] = {}
    pos = offset
    while True:
        if pos + BLOCK > len(raw):
            raise FitsError("header runs past end of file")
        block = raw[pos:pos + BLOCK]
        pos += BLOCK
        for i in range(36):
            card_bytes = block[i * 80:(i + 1) * 80]
            try:
                card = card_bytes.decode("ascii")
            except UnicodeDecodeError as exc:
                raise FitsError(f"non-ASCII header card at {pos - BLOCK + i * 80}") from exc
            key = card[:8].rstrip()
            if key == "END":
                return cards, pos
            if key in ("", "COMMENT", "HISTORY"):
                continue
            if key in cards:
                raise FitsError(f"duplicate header keyword {key}")
            cards[key] = _card_value(card)


def column_layout(cards: dict[str, str]) -> list[dict]:
    """Derive column name/form/offset/size from the TFORM list."""
    nfields = int(cards["TFIELDS"])
    cols = []
    offset = 0
    for k in range(1, nfields + 1):
        form = cards.get(f"TFORM{k}", "")
        m = re.fullmatch(r"(\d*)([LXBIJKAEDCMPQ])(.*)", form)
        if not m:
            raise FitsError(f"unparseable TFORM{k}={form!r}")
        repeat = int(m.group(1)) if m.group(1) else 1
        code = m.group(2)
        if code not in TFORM_SIZES:
            raise FitsError(f"unsupported TFORM{k}={form!r}")
        size = repeat * TFORM_SIZES[code]
        cols.append({"index": k, "name": cards.get(f"TTYPE{k}", ""), "form": form,
                     "unit": cards.get(f"TUNIT{k}", ""), "offset": offset, "size": size})
        offset += size
    if offset != int(cards["NAXIS1"]):
        raise FitsError(f"TFORM widths sum to {offset}, NAXIS1={cards['NAXIS1']}")
    return cols


def parse_esp_file(raw: bytes, filename: str, date: datetime.date) -> dict:
    """Validate one decompressed ESP L1 FITS file and extract CH_30."""
    prim, off = read_header(raw, 0)
    if prim.get("SIMPLE") != "T" or prim.get("BITPIX") != "8" or prim.get("NAXIS") != "0":
        raise FitsError(f"{filename}: unexpected primary HDU {prim}")
    ext, data_off = read_header(raw, off)
    for key, want in EXPECTED_EXT.items():
        got = ext.get(key)
        if got != want:
            raise FitsError(f"{filename}: header {key}={got!r}, expected {want!r}")
    base = filename[:-3] if filename.endswith(".gz") else filename
    if ext.get("FILENAME") != base:
        raise FitsError(f"{filename}: FILENAME card {ext.get('FILENAME')!r}")
    if not ext.get("DATE_OBS", "").startswith(date.isoformat()):
        raise FitsError(f"{filename}: DATE_OBS {ext.get('DATE_OBS')!r} not on {date}")
    cols = column_layout(ext)
    by_name = {c["name"]: c for c in cols}
    if len(by_name) != len(cols):
        raise FitsError(f"{filename}: duplicate column names")
    row_len = int(ext["NAXIS1"])
    nrows = int(ext["NAXIS2"])
    if nrows <= 0:
        raise FitsError(f"{filename}: NAXIS2={nrows}")
    data_len = row_len * nrows
    padded = -(-data_len // BLOCK) * BLOCK
    if len(raw) != data_off + padded:
        raise FitsError(f"{filename}: file length {len(raw)} != {data_off}+{padded}")
    if raw[data_off + data_len:].strip(b"\x00"):
        raise FitsError(f"{filename}: non-zero data padding")

    def gather(col: dict) -> bytes:
        start = data_off + col["offset"]
        size = col["size"]
        return b"".join(raw[p:p + size] for p in range(start, start + data_len, row_len))

    ch = by_name["CH_30"]
    assert ch["size"] == 4 and ch["index"] == 8
    vals = array.array("f")
    assert vals.itemsize == 4
    vals.frombytes(gather(ch))
    if sys.byteorder == "little":
        vals.byteswap()

    years = struct.unpack(f">{nrows}h", gather(by_name["YEAR"]))
    doys = struct.unpack(f">{nrows}i", gather(by_name["DOY"]))
    doy = date.timetuple().tm_yday
    if set(years) != {date.year} or set(doys) != {doy}:
        raise FitsError(f"{filename}: YEAR/DOY columns {set(years)}/{set(doys)} != {date.year}/{doy}")
    tai = struct.unpack(f">{nrows}d", gather(by_name["TAI_SECONDS"]))
    for i in range(nrows - 1):
        if not tai[i + 1] > tai[i]:
            raise FitsError(f"{filename}: TAI_SECONDS not strictly increasing at row {i}")
    span = tai[-1] - tai[0]
    if not 0 <= span < 86402:
        raise FitsError(f"{filename}: TAI span {span}")

    le = vals.tobytes() if sys.byteorder == "little" else _swapped(vals)
    return {"nrows": nrows, "values_le": le, "ext": ext, "ch30_offset": ch["offset"]}


def _swapped(vals: array.array) -> bytes:
    tmp = array.array("f", vals)
    tmp.byteswap()
    return tmp.tobytes()


def sample_stats(le: bytes) -> dict:
    """Missing-value and degeneracy statistics on stored little-endian float32."""
    n = len(le) // 4
    words = struct.unpack(f"<{n}I", le)
    counts = collections.Counter(words)
    fill = counts.get(FILL_BITS, 0)
    nan = inf = 0
    for w, c in counts.items():
        if (w & 0x7F800000) == 0x7F800000:
            if w & 0x007FFFFF:
                nan += c
            else:
                inf += c
    valid_words = [w for w in counts if w != FILL_BITS and (w & 0x7F800000) != 0x7F800000]
    valid_vals = [struct.unpack("<f", struct.pack("<I", w))[0] for w in valid_words]
    valid_count = n - fill - nan - inf
    neg = sum(counts[w] for w, v in zip(valid_words, valid_vals) if v < 0)
    zero = sum(counts[w] for w, v in zip(valid_words, valid_vals) if v == 0)
    top_word, top_count = counts.most_common(1)[0]
    return {
        "value_count": n,
        "fill_count": fill,
        "nan_count": nan,
        "inf_count": inf,
        "valid_count": valid_count,
        "valid_distinct": len(valid_words),
        "negative_valid_count": neg,
        "zero_valid_count": zero,
        "missing_fraction": (fill + nan + inf) / n,
        "top_value_fraction": top_count / n,
        "top_value_bits": f"{top_word:08x}",
        "min": min(valid_vals) if valid_vals else None,
        "max": max(valid_vals) if valid_vals else None,
    }


def day_policy(stats: dict) -> str | None:
    """Return a drop reason, or None when the day is kept."""
    if stats["value_count"] < MIN_ROWS:
        return f"rows {stats['value_count']} < {MIN_ROWS}"
    if stats["missing_fraction"] > MAX_MISSING_FRACTION:
        return f"missing fraction {stats['missing_fraction']:.4f} > {MAX_MISSING_FRACTION}"
    if stats["valid_distinct"] < MIN_DISTINCT_VALID:
        return f"valid distinct {stats['valid_distinct']} < {MIN_DISTINCT_VALID}"
    return None


def read_inventory(path: str) -> list[dict]:
    rows = []
    with open(path, encoding="utf-8") as fh:
        header = fh.readline().rstrip("\n").split("\t")
        if header[:4] != ["date", "year", "filename", "size_bytes"]:
            raise SystemExit(f"bad inventory header {header}")
        for line in fh:
            if not line.strip():
                continue
            f = dict(zip(header, line.rstrip("\n").split("\t")))
            d = datetime.date.fromisoformat(f["date"])
            fn = f["filename"]
            want = f"esp_L1_{d.year:04d}{d.timetuple().tm_yday:03d}_008.fit.gz"
            if fn != want or f["year"] != str(d.year):
                raise SystemExit(f"inventory row inconsistent: {f}")
            sha = f.get("sha256", "").strip()
            if sha == "-":  # explicit "not pinned" marker (avoids trailing tabs)
                sha = ""
            if sha and not re.fullmatch(r"[0-9a-f]{64}", sha):
                raise SystemExit(f"bad sha256 in inventory row {f}")
            rows.append({"date": d, "filename": fn, "size": int(f["size_bytes"]), "sha256": sha,
                         "url": f"{BASE_URL}/{d.year}/{fn}"})
    if len({r["filename"] for r in rows}) != len(rows):
        raise SystemExit("duplicate inventory filenames")
    return rows


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_gz(path: str) -> bytes:
    with open(path, "rb") as fh:
        comp = fh.read()
    if comp[:2] != b"\x1f\x8b":
        raise FitsError(f"{path}: not a gzip file")
    return gzip.decompress(comp)


def cmd_plan(args) -> None:
    inv = read_inventory(args.inventory)
    daily = os.path.join(args.downloads, "daily")
    os.makedirs(daily, exist_ok=True)
    # Remove files of earlier selections that are no longer declared (e.g. the
    # old-generation esp_L1_2022258_008 replaced by 2022257); only our own
    # esp_L1_*.fit.gz[.part] names in our own download directory are touched.
    declared = {r["filename"] for r in inv} | {r["filename"] + ".part" for r in inv}
    for name in sorted(os.listdir(daily)):
        if name not in declared and re.fullmatch(r"esp_L1_\d{7}_\d{3}\.fit\.gz(\.part)?", name):
            print(f"removing undeclared file {name}")
            os.remove(os.path.join(daily, name))
    pending = []
    for r in inv:
        final = os.path.join(daily, r["filename"])
        part = final + ".part"
        if os.path.exists(final):
            size = os.path.getsize(final)
            if size != r["size"]:
                raise SystemExit(f"FATAL: {final} has {size} bytes, pinned {r['size']}")
            continue
        if os.path.exists(part):
            size = os.path.getsize(part)
            if size == r["size"]:
                if r["sha256"] and sha256_file(part) != r["sha256"]:
                    print(f"discarding {part}: SHA-256 differs from pinned value")
                    os.remove(part)
                    pending.append(f"{r['url']}\t{part}")
                    continue
                os.replace(part, final)
                continue
            if size > r["size"]:
                print(f"discarding oversize partial {part} ({size} > {r['size']})")
                os.remove(part)
        pending.append(f"{r['url']}\t{part}")
    with open(args.pending, "w", encoding="utf-8") as fh:
        for line in pending:
            fh.write(line + "\n")
    print(f"plan: {len(inv)} inventory files, {len(pending)} pending")


def cmd_check_downloads(args) -> None:
    inv = read_inventory(args.inventory)
    daily = os.path.join(args.downloads, "daily")
    out_rows = []
    for r in inv:
        path = os.path.join(daily, r["filename"])
        if os.path.getsize(path) != r["size"]:
            raise SystemExit(f"FATAL: size mismatch {path}")
        digest = sha256_file(path)
        if r["sha256"] and digest != r["sha256"]:
            raise SystemExit(f"FATAL: SHA-256 mismatch {path}")
        raw = load_gz(path)
        res = parse_esp_file(raw, r["filename"], r["date"])
        st = sample_stats(res["values_le"])
        out_rows.append(f"{r['filename']}\t{r['size']}\t{digest}")
        print(f"ok {r['filename']} rows={res['nrows']} fill={st['fill_count']} "
              f"missing={st['missing_fraction']:.4f} distinct={st['valid_distinct']}")
    with open(os.path.join(args.downloads, "observed_sha256.tsv"), "w", encoding="utf-8") as fh:
        fh.write("filename\tsize_bytes\tsha256\n")
        fh.write("\n".join(out_rows) + "\n")
    print(f"check-downloads: {len(inv)} files decoded")


def cmd_build(args) -> None:
    inv = read_inventory(args.inventory)
    root = args.data_root
    daily = os.path.join(root, "downloads", DATASET_ID, "daily")
    out_dir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    idx_dir = os.path.join(root, "index", DATASET_ID)
    filt_dir = os.path.join(root, "filtered", DATASET_ID)
    for d in (out_dir, idx_dir, filt_dir):
        os.makedirs(d, exist_ok=True)
    for name in os.listdir(out_dir):
        if name.endswith(".f32"):
            os.remove(os.path.join(out_dir, name))
    index_rows, kept, dropped = [], [], []
    for r in inv:
        path = os.path.join(daily, r["filename"])
        if not os.path.exists(path) or os.path.getsize(path) != r["size"]:
            raise SystemExit(f"FATAL: missing or wrong-size download {path}")
        if r["sha256"] and sha256_file(path) != r["sha256"]:
            raise SystemExit(f"FATAL: SHA-256 mismatch {path}")
        res = parse_esp_file(load_gz(path), r["filename"], r["date"])
        le = res["values_le"]
        st = sample_stats(le)
        reason = day_policy(st)
        if reason:
            dropped.append({"date": r["date"].isoformat(), "filename": r["filename"], "reason": reason,
                            "rows": st["value_count"], "fill_count": st["fill_count"]})
            print(f"drop {r['date']} {reason}")
            continue
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{r['date'].strftime('%Y%m%d')}.f32"
        with open(os.path.join(root, rel), "wb") as fh:
            fh.write(le)
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "float",
            "bit_width": 32,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(le),
            "value_count": st["value_count"],
            "date": r["date"].isoformat(),
            "source_file": r["filename"],
            "source_column": "CH_30",
            "fill_count": st["fill_count"],
            "nan_count": st["nan_count"],
            "inf_count": st["inf_count"],
            "missing_fraction": round(st["missing_fraction"], 6),
            "valid_distinct": st["valid_distinct"],
            "top_value_fraction": round(st["top_value_fraction"], 6),
            "min": st["min"],
            "max": st["max"],
            "sha256": hashlib.sha256(le).hexdigest(),
        }
        index_rows.append(row)
        kept.append(r["date"].isoformat())
        print(f"kept {r['date']} rows={st['value_count']} fill={st['fill_count']} "
              f"distinct={st['valid_distinct']} min={st['min']:.6g} max={st['max']:.6g}")
    if len(index_rows) < args.min_kept:
        raise SystemExit(f"FATAL: only {len(index_rows)} days kept (< {args.min_kept})")
    with open(os.path.join(idx_dir, "samples.jsonl"), "w", encoding="utf-8") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    sizes = sorted(r["value_count"] for r in index_rows)
    stats = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "inventory_days": len(inv),
        "kept_days": len(kept),
        "dropped_days": dropped,
        "total_values": sum(sizes),
        "total_bytes": 4 * sum(sizes),
        "median_values": sizes[len(sizes) // 2],
        "min_values": sizes[0],
        "max_values": sizes[-1],
        "total_fill": sum(r["fill_count"] for r in index_rows),
        "max_missing_fraction": max(r["missing_fraction"] for r in index_rows),
        "max_top_value_fraction": max(r["top_value_fraction"] for r in index_rows),
        "policy": {"max_missing_fraction": MAX_MISSING_FRACTION, "min_rows": MIN_ROWS,
                   "min_distinct_valid": MIN_DISTINCT_VALID},
    }
    with open(os.path.join(filt_dir, "ingest_stats.json"), "w", encoding="utf-8") as fh:
        json.dump(stats, fh, indent=1, sort_keys=True)
        fh.write("\n")
    print(json.dumps({k: v for k, v in stats.items() if k != "dropped_days"}, sort_keys=True))
    print(f"dropped={len(dropped)}")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plan")
    p.add_argument("--inventory", required=True)
    p.add_argument("--downloads", required=True)
    p.add_argument("--pending", required=True)
    p = sub.add_parser("check-downloads")
    p.add_argument("--inventory", required=True)
    p.add_argument("--downloads", required=True)
    p = sub.add_parser("build")
    p.add_argument("--inventory", required=True)
    p.add_argument("--data-root", required=True)
    p.add_argument("--min-kept", type=int, default=150,
                   help="fail when fewer days survive the day policy (tests lower it)")
    args = ap.parse_args()
    try:
        {"plan": cmd_plan, "check-downloads": cmd_check_downloads, "build": cmd_build}[args.cmd](args)
    except FitsError as exc:
        raise SystemExit(f"FATAL: {exc}")


if __name__ == "__main__":
    main()
