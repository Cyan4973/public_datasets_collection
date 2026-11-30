#!/usr/bin/env python3
"""Pure-stdlib FITS/OIFITS helper for the ESO VLTI GRAVITY HIGH-resolution recipe.

Subcommands
  plan      decide the next HTTP byte range download.sh must fetch for one product
  finalize  validate the fetched extensions of one product and write product.json
  build     decode OI_VIS2 VIS2DATA and OI_T3 T3PHI (GRAVITY_SC) into LE float64 samples
  verify    independently re-derive every sample and check index, sizes and hashes
  selftest  exercise the FITS walker and decoders on a synthetic OIFITS file

No network I/O happens here: download.sh performs every request with curl and
this script only parses bytes already on disk.
"""
from __future__ import annotations

import argparse
import array
import hashlib
import json
import math
import os
from pathlib import Path
import re
import statistics
import struct
import sys
import tempfile

DATASET_ID = "eso_vlti_gravity_hires_oifits_vis2_closure_phase_f64"
BLOCK = 2880
CARD = 80
INITIAL_FETCH = 393216  # covers the ~181 KB primary header and the small leading tables
HEADER_FETCH = 8 * BLOCK  # one extension header (2-3 blocks in practice)
MAX_HEADER_BYTES = 4 * 1024 * 1024
EXPECTED_PRO_CATG = "SINGLE_SCI_VIS_CALIBRATED"
EXPECTED_INSNAME = "GRAVITY_SC"
NWAVE_RANGE = (1500, 1800)  # HIGH resolution science spectrometer (1628 channels in this epoch)

# extension key -> (EXTNAME, data column, unit, series id)
TARGETS = {
    "OI_VIS2_SC": ("OI_VIS2", "VIS2DATA", None, "gravity_sc_vis2data_f64"),
    "OI_T3_SC": ("OI_T3", "T3PHI", "deg", "gravity_sc_t3phi_f64"),
}
TFORM_SIZES = {"L": 1, "X": None, "B": 1, "I": 2, "J": 4, "K": 8, "A": 1, "E": 4, "D": 8, "C": 8, "M": 16}


def safe_name(dp_id: str) -> str:
    if not re.fullmatch(r"ADP\.\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}", dp_id):
        raise ValueError(f"unexpected dp_id: {dp_id!r}")
    return dp_id.replace(":", "-")


# --------------------------------------------------------------------------- FITS headers


def parse_value(raw: str):
    raw = raw.strip()
    if raw.startswith("'"):
        out = []
        i = 1
        while i < len(raw):
            ch = raw[i]
            if ch == "'":
                if i + 1 < len(raw) and raw[i + 1] == "'":
                    out.append("'")
                    i += 2
                    continue
                break
            out.append(ch)
            i += 1
        return "".join(out).rstrip()
    value = raw.split("/", 1)[0].strip()
    if value == "T":
        return True
    if value == "F":
        return False
    try:
        return int(value)
    except ValueError:
        pass
    try:
        return float(value.replace("D", "E"))
    except ValueError:
        return value


def parse_header(buf: bytes, start: int = 0):
    """Return (cards dict, header length incl. padding) or None if END not within buf."""
    cards: dict[str, object] = {}
    pos = start
    while pos + CARD <= len(buf):
        card = buf[pos : pos + CARD].decode("ascii", "replace")
        pos += CARD
        key = card[:8].rstrip()
        if key == "END" and not card[8:].strip():
            length = pos - start
            return cards, ((length + BLOCK - 1) // BLOCK) * BLOCK
        if key == "HIERARCH":
            body = card[9:]
            if "=" in body:
                name, value = body.split("=", 1)
                cards["HIERARCH " + " ".join(name.split())] = parse_value(value)
            continue
        if card[8:10] == "= ":
            cards[key] = parse_value(card[10:])
        if pos - start > MAX_HEADER_BYTES:
            raise ValueError("FITS header exceeds sanity limit")
    return None


def data_bytes(cards: dict) -> int:
    naxis = int(cards.get("NAXIS", 0))
    if naxis == 0:
        return 0
    size = abs(int(cards["BITPIX"])) // 8
    for axis in range(1, naxis + 1):
        size *= int(cards[f"NAXIS{axis}"])
    size = int(cards.get("GCOUNT", 1)) * (size + int(cards.get("PCOUNT", 0)))
    return size


def padded(size: int) -> int:
    return ((size + BLOCK - 1) // BLOCK) * BLOCK


def table_layout(cards: dict) -> dict[str, tuple[int, int, str]]:
    layout: dict[str, tuple[int, int, str]] = {}
    offset = 0
    for index in range(1, int(cards["TFIELDS"]) + 1):
        name = str(cards[f"TTYPE{index}"]).strip()
        tform = str(cards[f"TFORM{index}"]).strip()
        match = re.fullmatch(r"(\d*)([LXBIJKAEDCMPQ])(.*)", tform)
        if not match or match.group(2) in "PQX":
            raise ValueError(f"unsupported TFORM {tform!r} for {name}")
        repeat = int(match.group(1) or 1)
        code = match.group(2)
        layout[name] = (offset, repeat, code)
        offset += repeat * TFORM_SIZES[code]
    if offset != int(cards["NAXIS1"]):
        raise ValueError(f"row width {offset} != NAXIS1 {cards['NAXIS1']}")
    return layout


# --------------------------------------------------------------------------- sparse segments


class Segments:
    """Byte ranges of the remote file already fetched by download.sh (seg_<start>.bin)."""

    def __init__(self, pdir: Path):
        self.parts: list[tuple[int, bytes]] = []
        for path in sorted(pdir.glob("seg_*.bin")):
            self.parts.append((int(path.stem[4:]), path.read_bytes()))
        self.parts.sort()

    def available(self, offset: int) -> bytes:
        """Return the contiguous bytes available from offset (possibly empty)."""
        out = b""
        cursor = offset
        progressed = True
        while progressed:
            progressed = False
            for start, data in self.parts:
                if start <= cursor < start + len(data):
                    out += data[cursor - start :]
                    cursor = start + len(data)
                    progressed = True
        return out


def walk(pdir: Path, total: int):
    """Walk HDUs using fetched segments.

    Returns ("need", start) when bytes at `start` must be fetched, or
    ("ok", hdus) with every HDU up to and including the two target extensions.
    """
    segs = Segments(pdir)
    hdus = []
    offset = 0
    found: set[str] = set()
    while offset < total:
        buf = segs.available(offset)
        parsed = parse_header(buf) if buf else None
        if parsed is None:
            return ("need", offset + (len(buf) // BLOCK) * BLOCK)
        cards, hlen = parsed
        dlen = padded(data_bytes(cards))
        extname = str(cards.get("EXTNAME", "")).strip() or None
        insname = str(cards.get("INSNAME", "")).strip() or None
        hdu = {"offset": offset, "header_bytes": hlen, "data_bytes_padded": dlen, "extname": extname,
               "insname": insname, "cards": cards}
        hdus.append(hdu)
        for key, (target_ext, _col, _unit, _sid) in TARGETS.items():
            if extname == target_ext and insname == EXPECTED_INSNAME:
                if key in found:
                    raise ValueError(f"duplicate {key} extension")
                found.add(key)
                hdu["target"] = key
        if len(found) == len(TARGETS):
            return ("ok", hdus)
        offset += hlen + dlen
    raise ValueError(f"reached end of file ({total} bytes) without both target extensions; found={sorted(found)}")


def cmd_plan(args: argparse.Namespace) -> int:
    pdir = Path(args.pdir)
    total_path = pdir / "total_bytes"
    if not total_path.is_file():
        print(f"FETCH 0 {INITIAL_FETCH - 1} seg_0.bin")
        return 0
    total = int(total_path.read_text().strip())
    state, payload = walk(pdir, total)
    if state == "need":
        start = int(payload)
        end = min(total - 1, start + HEADER_FETCH - 1)
        if start >= total:
            raise SystemExit(f"walk needs bytes beyond end of file at {start}")
        print(f"FETCH {start} {end} seg_{start}.bin")
        return 0
    for hdu in payload:
        key = hdu.get("target")
        if not key:
            continue
        path = pdir / f"{key}.fits"
        size = hdu["header_bytes"] + hdu["data_bytes_padded"]
        if not path.is_file() or path.stat().st_size != size:
            if hdu["offset"] + size > total:
                raise SystemExit(f"{key} extends past end of file")
            print(f"FETCH {hdu['offset']} {hdu['offset'] + size - 1} {key}.fits")
            return 0
    print("DONE")
    return 0


# --------------------------------------------------------------------------- extension decode


def read_extension(path: Path, key: str, nwave: int | None = None):
    """Parse one extracted extension file and return (cards, layout, raw data bytes)."""
    raw = path.read_bytes()
    parsed = parse_header(raw)
    if parsed is None:
        raise ValueError(f"{path}: no END card")
    cards, hlen = parsed
    target_ext, column, unit, _sid = TARGETS[key]
    if cards.get("XTENSION") != "BINTABLE" or int(cards.get("BITPIX", 0)) != 8 or int(cards.get("NAXIS", 0)) != 2:
        raise ValueError(f"{path}: not a BINTABLE extension")
    if str(cards.get("EXTNAME")).strip() != target_ext or str(cards.get("INSNAME")).strip() != EXPECTED_INSNAME:
        raise ValueError(f"{path}: EXTNAME/INSNAME mismatch {cards.get('EXTNAME')!r}/{cards.get('INSNAME')!r}")
    size = data_bytes(cards)
    if len(raw) != hlen + padded(size):
        raise ValueError(f"{path}: size {len(raw)} != header {hlen} + padded data {padded(size)}")
    if int(cards.get("PCOUNT", 0)) != 0:
        raise ValueError(f"{path}: unexpected heap (PCOUNT != 0)")
    layout = table_layout(cards)
    if column not in layout or "FLAG" not in layout:
        raise ValueError(f"{path}: missing {column} or FLAG column")
    _off, repeat, code = layout[column]
    _foff, frepeat, fcode = layout["FLAG"]
    if code != "D" or fcode != "L" or frepeat != repeat:
        raise ValueError(f"{path}: unexpected column forms {column}={repeat}{code} FLAG={frepeat}{fcode}")
    if nwave is not None and repeat != nwave:
        raise ValueError(f"{path}: {column} repeat {repeat} != NWAVE {nwave}")
    if unit is not None:
        index = [i for i in range(1, int(cards["TFIELDS"]) + 1) if str(cards[f"TTYPE{i}"]).strip() == column][0]
        if str(cards.get(f"TUNIT{index}", "")).strip() != unit:
            raise ValueError(f"{path}: {column} unit {cards.get(f'TUNIT{index}')!r} != {unit!r}")
    return cards, layout, raw[hlen : hlen + size]


def decode_rows(cards: dict, layout: dict, data: bytes, column: str):
    """Yield (values tuple, flag bytes) per table row, big-endian FITS D -> Python floats."""
    width = int(cards["NAXIS1"])
    off, repeat, _code = layout[column]
    foff, frepeat, _fcode = layout["FLAG"]
    fmt = struct.Struct(f">{repeat}d")
    for row in range(int(cards["NAXIS2"])):
        base = row * width
        values = fmt.unpack_from(data, base + off)
        flags = data[base + foff : base + foff + frepeat]
        if any(b not in (0x54, 0x46, 0x00) for b in flags):
            raise ValueError("FLAG column holds non-logical bytes")
        yield values, flags


def is_rejected_row(flags) -> bool:
    """Rows the pipeline rejected as a whole: FLAG is True on every spectral channel.

    Such rows hold 0.0 or NaN fill (or values the pipeline itself declared unusable);
    partially flagged rows are kept intact, flagged channels included.
    """
    return all(b == 0x54 for b in flags)


# --------------------------------------------------------------------------- finalize


PRIMARY_KEYS = [
    "INSTRUME", "ORIGFILE", "ARCFILE", "PRODCATG", "OBJECT", "MJD-OBS", "PROG_ID", "NCOMBINE",
    "HIERARCH ESO PRO CATG", "HIERARCH ESO INS SPEC RES", "HIERARCH ESO INS POLA MODE",
    "HIERARCH ESO PRO REC1 PIPE ID", "HIERARCH ESO ISS CONF STATION1", "HIERARCH ESO DET2 SEQ1 DIT",
    "HIERARCH ESO DET2 NDIT",
]


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while block := handle.read(1 << 20):
            digest.update(block)
    return digest.hexdigest()


def _walked_header_bytes(pdir: Path, hdu: dict) -> bytes:
    return Segments(pdir).available(hdu["offset"])[: hdu["header_bytes"]]


def cmd_finalize(args: argparse.Namespace) -> int:
    pdir = Path(args.pdir)
    total = int((pdir / "total_bytes").read_text().strip())
    state, hdus = walk(pdir, total)
    if state != "ok":
        raise SystemExit(f"walk incomplete for {args.dp_id}")
    primary = hdus[0]["cards"]
    if primary.get("SIMPLE") is not True or hdus[0]["offset"] != 0:
        raise SystemExit("primary HDU is not a FITS SIMPLE header")
    checks = {
        "INSTRUME": "GRAVITY",
        "ORIGFILE": args.origfile,
        "ARCFILE": f"{args.dp_id}.fits",
        "PRODCATG": "SCIENCE.VISIBILITY",
        "HIERARCH ESO PRO CATG": EXPECTED_PRO_CATG,
        "HIERARCH ESO INS SPEC RES": "HIGH",
        "HIERARCH ESO INS POLA MODE": "COMBINED",
    }
    for key, expected in checks.items():
        if str(primary.get(key, "")).strip() != expected:
            raise SystemExit(f"{args.dp_id}: primary {key}={primary.get(key)!r}, expected {expected!r}")
    waves = [h for h in hdus if h["extname"] == "OI_WAVELENGTH" and h["insname"] == EXPECTED_INSNAME]
    if len(waves) != 1:
        raise SystemExit(f"{args.dp_id}: expected one OI_WAVELENGTH {EXPECTED_INSNAME} before the targets")
    nwave = int(waves[0]["cards"]["NAXIS2"])
    if not NWAVE_RANGE[0] <= nwave <= NWAVE_RANGE[1]:
        raise SystemExit(f"{args.dp_id}: NWAVE {nwave} outside HIGH-resolution range {NWAVE_RANGE}")
    extensions = {}
    for hdu in hdus:
        key = hdu.get("target")
        if not key:
            continue
        path = pdir / f"{key}.fits"
        cards, layout, data = read_extension(path, key, nwave)
        if path.read_bytes()[: hdu["header_bytes"]] != _walked_header_bytes(pdir, hdu):
            raise SystemExit(f"{args.dp_id}: {key} header differs from the walked header")
        column = TARGETS[key][1]
        rows = 0
        nonfinite = 0
        for values, _flags in decode_rows(cards, layout, data, column):
            rows += 1
            nonfinite += sum(1 for v in values if not math.isfinite(v))
        if rows == 0:
            raise SystemExit(f"{args.dp_id}: {key} has no rows")
        extensions[key] = {
            "offset": hdu["offset"],
            "bytes": path.stat().st_size,
            "sha256": sha256_file(path),
            "rows": rows,
            "nwave": nwave,
            "nonfinite_values": nonfinite,
        }
    meta = {
        "dp_id": args.dp_id,
        "origfile": args.origfile,
        "remote_total_bytes": total,
        "nwave": nwave,
        "primary": {k: primary.get(k) for k in PRIMARY_KEYS if k in primary},
        "hdus": [
            {k: h[k] for k in ("offset", "header_bytes", "data_bytes_padded", "extname", "insname")}
            for h in hdus
        ],
        "extensions": extensions,
    }
    tmp = pdir / "product.json.part"
    tmp.write_text(json.dumps(meta, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(tmp, pdir / "product.json")
    for seg in pdir.glob("seg_*.bin"):
        seg.unlink()
    print(f"finalize_ok dp_id={args.dp_id} nwave={nwave} " + " ".join(
        f"{k}:rows={v['rows']},bytes={v['bytes']}" for k, v in extensions.items()))
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    """Cheap re-validation of a finalized product (cache hit path in download.sh)."""
    pdir = Path(args.pdir)
    meta = json.loads((pdir / "product.json").read_text(encoding="utf-8"))
    if meta["dp_id"] != args.dp_id or meta["origfile"] != args.origfile:
        raise SystemExit(f"{pdir}: product.json identity mismatch")
    for key, info in meta["extensions"].items():
        path = pdir / f"{key}.fits"
        if not path.is_file() or path.stat().st_size != info["bytes"] or sha256_file(path) != info["sha256"]:
            raise SystemExit(f"{path}: cached extension does not match product.json")
    return 0


# --------------------------------------------------------------------------- build / verify


def load_products(path: Path) -> list[dict]:
    lines = path.read_text(encoding="utf-8").splitlines()
    header = lines[0].split("\t")
    rows = [dict(zip(header, line.split("\t"))) for line in lines[1:] if line.strip()]
    if len({r["dp_id"] for r in rows}) != len(rows):
        raise ValueError("duplicate dp_id in products.tsv")
    return rows


def stored_minmax(payload: bytes) -> tuple[float | None, float | None]:
    vals = array.array("d")
    vals.frombytes(payload)
    if sys.byteorder != "little":
        vals.byteswap()
    finite = [v for v in vals if math.isfinite(v)]
    if not finite:
        return None, None
    return min(finite), max(finite)


def derive_sample(pdir: Path, key: str, nwave: int):
    cards, layout, data = read_extension(pdir / f"{key}.fits", key, nwave)
    column = TARGETS[key][1]
    kept = array.array("d")
    rows_kept = rows_dropped = flagged = nonfinite = 0
    for values, flags in decode_rows(cards, layout, data, column):
        if is_rejected_row(flags):
            rows_dropped += 1
            continue
        rows_kept += 1
        kept.extend(values)
        flagged += sum(1 for b in flags if b == 0x54)
        nonfinite += sum(1 for v in values if not math.isfinite(v))
    if sys.byteorder != "little":
        kept.byteswap()
    return kept.tobytes(), {
        "rows_kept": rows_kept,
        "rows_dropped_all_flagged": rows_dropped,
        "flagged_values_kept": flagged,
        "nonfinite_values": nonfinite,
    }


def degenerate_reason(payload: bytes) -> str | None:
    if not payload:
        return "no rows left after dropping fully flagged rows"
    first = payload[:8]
    if payload == first * (len(payload) // 8):
        return "constant sample"
    return None


def cmd_build(args: argparse.Namespace) -> int:
    data_root = Path(args.data_root)
    downloads = Path(args.downloads)
    products = load_products(Path(args.products))
    samples_dir = data_root / "samples" / DATASET_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = data_root / "filtered" / DATASET_ID / "ingest_stats.json"
    for key in TARGETS:
        sdir = samples_dir / TARGETS[key][3]
        sdir.mkdir(parents=True, exist_ok=True)
        for old in sdir.glob("*.f64"):
            old.unlink()
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    rows_out = []
    skipped = []
    per_series = {TARGETS[k][3]: {"samples": 0, "values": 0, "bytes": 0, "rows_kept": 0, "rows_dropped_all_flagged": 0,
                                  "flagged_values_kept": 0, "nonfinite_values": 0, "zero_values": 0,
                                  "min": math.inf, "max": -math.inf, "value_counts": []} for k in TARGETS}
    for product in products:
        dp_id = product["dp_id"]
        pdir = downloads / "products" / safe_name(dp_id)
        meta = json.loads((pdir / "product.json").read_text(encoding="utf-8"))
        if meta["dp_id"] != dp_id or meta["origfile"] != product["origfile"]:
            raise SystemExit(f"{dp_id}: product.json identity mismatch")
        for key, (_ext, _col, _unit, sid) in TARGETS.items():
            info = meta["extensions"][key]
            if sha256_file(pdir / f"{key}.fits") != info["sha256"]:
                raise SystemExit(f"{dp_id}: {key} sha256 changed since download")
            payload, detail = derive_sample(pdir, key, int(meta["nwave"]))
            reason = degenerate_reason(payload)
            if reason:
                skipped.append({"dp_id": dp_id, "series_id": sid, "reason": reason, **detail})
                continue
            out = samples_dir / sid / f"{safe_name(dp_id)}.f64"
            out.write_bytes(payload)
            lo, hi = stored_minmax(payload)
            count = len(payload) // 8
            zeros = sum(1 for v in struct.unpack(f"<{count}d", payload) if v == 0.0)
            s = per_series[sid]
            s["samples"] += 1
            s["values"] += count
            s["bytes"] += len(payload)
            s["zero_values"] += zeros
            s["value_counts"].append(count)
            for k2 in ("rows_kept", "rows_dropped_all_flagged", "flagged_values_kept", "nonfinite_values"):
                s[k2] += detail[k2]
            if lo is not None:
                s["min"] = min(s["min"], lo)
                s["max"] = max(s["max"], hi)
            rows_out.append({
                "dataset_id": DATASET_ID,
                "series_id": sid,
                "sample_path": str(out.relative_to(data_root)),
                "numeric_kind": "float",
                "bit_width": 64,
                "float_format": "ieee754",
                "endianness": "little",
                "element_size_bytes": 8,
                "sample_size_bytes": len(payload),
                "value_count": count,
                "sample_axes": ["table_row", "spectral_channel"],
                "sample_shape": [detail["rows_kept"], int(meta["nwave"])],
                "dp_id": dp_id,
                "origfile": product["origfile"],
                "source_extension": f"{TARGETS[key][0]} INSNAME={EXPECTED_INSNAME}",
                "source_column": TARGETS[key][1],
                "facility_name": product["facility_name"],
                "t_min_mjd": float(product["t_min_mjd"]),
                "min": lo,
                "max": hi,
                "sha256": hashlib.sha256(payload).hexdigest(),
                **detail,
            })
    tmp = index_path.with_suffix(".jsonl.part")
    with tmp.open("w", encoding="utf-8") as handle:
        for row in rows_out:
            handle.write(json.dumps(row, sort_keys=True, separators=(",", ":")) + "\n")
    os.replace(tmp, index_path)
    summary = {"dataset_id": DATASET_ID, "products": len(products), "skipped_samples": skipped, "series": {}}
    for sid, s in per_series.items():
        counts = s.pop("value_counts")
        s["median_values"] = statistics.median(counts) if counts else 0
        s["min_values"] = min(counts) if counts else 0
        s["max_values"] = max(counts) if counts else 0
        s["zero_fraction"] = round(s["zero_values"] / s["values"], 6) if s["values"] else 0
        summary["series"][sid] = s
    stats_path.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(summary["series"], indent=2, sort_keys=True))
    print(f"build_ok samples={len(rows_out)} skipped={len(skipped)}")
    return 0


def independent_decode(path: Path, column: str, nwave: int) -> bytes:
    """Second decoder for verify: block-walks the header and byteswaps with array, not struct."""
    raw = path.read_bytes()
    cards: dict[str, str] = {}
    pos = 0
    while True:
        card = raw[pos : pos + 80].decode("ascii")
        pos += 80
        if card.startswith("END") and not card[3:].strip():
            break
        if card[8:10] == "= ":
            cards[card[:8].strip()] = card[10:].split("/")[0].strip().strip("'").strip()
    start = ((pos + 2879) // 2880) * 2880
    naxis1, naxis2 = int(cards["NAXIS1"]), int(cards["NAXIS2"])
    offsets = {}
    off = 0
    for i in range(1, int(cards["TFIELDS"]) + 1):
        tform = cards[f"TFORM{i}"]
        rep = int(tform[:-1] or 1)
        offsets[cards[f"TTYPE{i}"]] = (off, rep)
        off += rep * {"L": 1, "I": 2, "J": 4, "K": 8, "E": 4, "D": 8, "B": 1, "A": 1}[tform[-1]]
    col_off, rep = offsets[column]
    flag_off, frep = offsets["FLAG"]
    if rep != nwave or frep != nwave:
        raise ValueError(f"{path}: repeat mismatch")
    out = array.array("d")
    for r in range(naxis2):
        base = start + r * naxis1
        vals = array.array("d")
        vals.frombytes(raw[base + col_off : base + col_off + 8 * rep])
        if sys.byteorder == "little":
            vals.byteswap()  # FITS is big-endian
        flags = raw[base + flag_off : base + flag_off + frep]
        if flags.count(b"T") == frep:
            continue
        out.extend(vals)
    if sys.byteorder != "little":
        out.byteswap()
    return out.tobytes()


def cmd_verify(args: argparse.Namespace) -> int:
    data_root = Path(args.data_root)
    downloads = Path(args.downloads)
    products = load_products(Path(args.products))
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    by_key = {(r["series_id"], r["dp_id"]): r for r in rows}
    if len(by_key) != len(rows):
        raise SystemExit("duplicate index rows")
    expected_keys = set()
    totals: dict[str, list[int]] = {}
    for product in products:
        dp_id = product["dp_id"]
        pdir = downloads / "products" / safe_name(dp_id)
        meta = json.loads((pdir / "product.json").read_text(encoding="utf-8"))
        nwave = int(meta["nwave"])
        for key, (_ext, column, _unit, sid) in TARGETS.items():
            payload = independent_decode(pdir / f"{key}.fits", column, nwave)
            if not payload or payload == payload[:8] * (len(payload) // 8):
                if (sid, dp_id) in by_key:
                    raise SystemExit(f"{dp_id} {sid}: degenerate sample present in index")
                continue
            expected_keys.add((sid, dp_id))
            row = by_key.get((sid, dp_id))
            if row is None:
                raise SystemExit(f"{dp_id} {sid}: missing from index")
            path = data_root / row["sample_path"]
            stored = path.read_bytes()
            if stored != payload:
                raise SystemExit(f"{path}: bytes differ from independent re-derivation")
            count = len(stored) // 8
            if (row["value_count"] != count or row["sample_size_bytes"] != len(stored)
                    or row["element_size_bytes"] != 8 or row["bit_width"] != 64
                    or row["numeric_kind"] != "float" or row["endianness"] != "little"
                    or row["dataset_id"] != DATASET_ID):
                raise SystemExit(f"{path}: index metadata mismatch")
            if count % nwave or row["sample_shape"] != [count // nwave, nwave]:
                raise SystemExit(f"{path}: sample shape mismatch")
            if hashlib.sha256(stored).hexdigest() != row["sha256"]:
                raise SystemExit(f"{path}: sha256 mismatch")
            lo, hi = stored_minmax(stored)
            if lo != row["min"] or hi != row["max"]:
                raise SystemExit(f"{path}: min/max mismatch")
            if lo is None or lo == hi:
                raise SystemExit(f"{path}: degenerate finite range")
            totals.setdefault(sid, [0, 0])
            totals[sid][0] += 1
            totals[sid][1] += len(stored)
    if expected_keys != set(by_key):
        raise SystemExit(f"index has unexpected rows: {sorted(set(by_key) - expected_keys)[:5]}")
    on_disk = {p.relative_to(data_root).as_posix() for p in (data_root / "samples" / DATASET_ID).rglob("*.f64")}
    if on_disk != {r["sample_path"] for r in rows}:
        raise SystemExit("sample directory contains files not in the index (or vice versa)")
    if args.manifest:
        import tomllib

        manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
        for series in manifest["series"]:
            got = totals.get(series["id"], [0, 0])
            if [series["sample_count"], series["total_size_bytes"]] != got:
                raise SystemExit(f"manifest {series['id']}: declared {series['sample_count']}/{series['total_size_bytes']} "
                                 f"!= realized {got[0]}/{got[1]}")
    for sid, (n, b) in sorted(totals.items()):
        print(f"verify_series {sid} samples={n} bytes={b}")
    print(f"verify_ok samples={len(rows)}")
    return 0


# --------------------------------------------------------------------------- selftest


def _card(text: str) -> bytes:
    return text.ljust(80).encode("ascii")


def _hdr(cards: list[str]) -> bytes:
    raw = b"".join(_card(c) for c in cards) + _card("END")
    return raw + b" " * (padded(len(raw)) - len(raw))


def cmd_selftest(_args: argparse.Namespace) -> int:
    global INITIAL_FETCH
    INITIAL_FETCH = 3 * BLOCK  # force multi-request header walks on the small synthetic file
    nwave = 1600
    primary = _hdr(["SIMPLE  =                    T", "BITPIX  =                    8", "NAXIS   =                    0",
                    "INSTRUME= 'GRAVITY '", "ORIGFILE= 'GR_SVCS_1_2020-01-01T00:00:00.000_A1234_SINGLE_HI_COMB.fits'",
                    "ARCFILE = 'ADP.2026-01-01T00:00:00.000.fits'", "PRODCATG= 'SCIENCE.VISIBILITY'",
                    "HIERARCH ESO PRO CATG = 'SINGLE_SCI_VIS_CALIBRATED' / x",
                    "HIERARCH ESO INS SPEC RES = 'HIGH    '", "HIERARCH ESO INS POLA MODE = 'COMBINED'"]
                   + [f"COMMENT filler {i}" for i in range(300)])

    def table(extname, insname, cols, rows):
        width = 0
        for _n, form, _u in cols:
            width += int(form[:-1] or 1) * TFORM_SIZES[form[-1]]
        def kv(key, value):
            return key.ljust(8) + "= " + value

        cards = [kv("XTENSION", "'BINTABLE'"), kv("BITPIX", "8"), kv("NAXIS", "2"), kv("NAXIS1", str(width)),
                 kv("NAXIS2", str(len(rows))), kv("PCOUNT", "0"), kv("GCOUNT", "1"), kv("TFIELDS", str(len(cols))),
                 kv("EXTNAME", f"'{extname}'"), kv("INSNAME", f"'{insname}'")]
        for i, (n, form, unit) in enumerate(cols, 1):
            cards += [kv(f"TTYPE{i}", f"'{n}'"), kv(f"TFORM{i}", f"'{form}'")]
            if unit:
                cards.append(kv(f"TUNIT{i}", f"'{unit}'"))
        fixed = cards
        body = b"".join(rows)
        assert all(len(r) == width for r in rows)
        return _hdr(fixed) + body + b"\0" * (padded(len(body)) - len(body))

    wave = table("OI_WAVELENGTH", "GRAVITY_SC", [("EFF_WAVE", "1E", "m")],
                 [struct.pack(">f", 2e-6 + i * 1e-10) for i in range(nwave)])
    vis_ft = table("OI_VIS2", "GRAVITY_FT", [("VIS2DATA", "6D", None), ("FLAG", "6L", None)],
                   [struct.pack(">6d", *range(6)) + b"FFFFFF"])
    import random

    rng = random.Random(7)
    vis_rows, vis_expect = [], array.array("d")
    for r in range(6):
        if r == 4:
            vals = [0.0] * nwave
            flags = b"T" * nwave
        elif r == 2:
            vals = [rng.uniform(-0.5, 1.2) for _ in range(nwave)]
            flags = b"T" * nwave
        else:
            vals = [rng.uniform(-0.5, 1.2) for _ in range(nwave)]
            flags = bytes(rng.choice(b"TF") for _ in range(nwave))
            vis_expect.extend(vals)
        vis_rows.append(struct.pack(">h", 1) + struct.pack(f">{nwave}d", *vals) + struct.pack(f">{nwave}d", *[0.01] * nwave) + flags)
    vis_sc = table("OI_VIS2", "GRAVITY_SC", [("TARGET_ID", "1I", None), ("VIS2DATA", f"{nwave}D", None),
                                             ("VIS2ERR", f"{nwave}D", None), ("FLAG", f"{nwave}L", None)], vis_rows)
    t3_rows, t3_expect = [], array.array("d")
    for r in range(4):
        vals = [rng.uniform(-180, 180) for _ in range(nwave)]
        t3_expect.extend(vals)
        t3_rows.append(struct.pack(f">{nwave}d", *vals) + b"F" * nwave)
    t3_sc = table("OI_T3", "GRAVITY_SC", [("T3PHI", f"{nwave}D", "deg"), ("FLAG", f"{nwave}L", None)], t3_rows)
    image = _hdr(["XTENSION= 'IMAGE   '", "BITPIX  =                   16", "NAXIS   =                    2",
                  "NAXIS1  =                  100", "NAXIS2  =                  100", "PCOUNT  =                    0",
                  "GCOUNT  =                    1", "EXTNAME = 'IMAGING_DATA_ACQ'"]) + b"\0" * padded(20000)
    blob = primary + wave + vis_ft + vis_sc + t3_sc + image
    with tempfile.TemporaryDirectory(prefix="gravity_selftest_") as tmp:
        pdir = Path(tmp) / "p"
        pdir.mkdir()
        # emulate download.sh: answer FETCH requests from the in-memory blob
        for _ in range(50):
            ns = argparse.Namespace(pdir=str(pdir))
            import io
            import contextlib

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                cmd_plan(ns)
            action = buf.getvalue().split()
            if action[0] == "DONE":
                break
            start, end, name = int(action[1]), int(action[2]), action[3]
            (pdir / name).write_bytes(blob[start : end + 1])
            if not (pdir / "total_bytes").exists():
                (pdir / "total_bytes").write_text(str(len(blob)))
        else:
            raise SystemExit("selftest: plan loop did not converge")
        if b"IMAGING_DATA_ACQ" in b"".join(p.read_bytes() for p in pdir.glob("*")):
            raise SystemExit("selftest: walker fetched the trailing image")
        ns = argparse.Namespace(pdir=str(pdir), dp_id="ADP.2026-01-01T00:00:00.000",
                                origfile="GR_SVCS_1_2020-01-01T00:00:00.000_A1234_SINGLE_HI_COMB.fits")
        cmd_finalize(ns)
        cmd_check(ns)
        meta = json.loads((pdir / "product.json").read_text())
        for key, expect in (("OI_VIS2_SC", vis_expect), ("OI_T3_SC", t3_expect)):
            if sys.byteorder != "little":
                expect.byteswap()
            payload, detail = derive_sample(pdir, key, meta["nwave"])
            if payload != expect.tobytes():
                raise SystemExit(f"selftest: {key} decode mismatch")
            if payload != independent_decode(pdir / f"{key}.fits", TARGETS[key][1], meta["nwave"]):
                raise SystemExit(f"selftest: {key} independent decode mismatch")
            print(f"selftest {key}: values={len(payload)//8} detail={detail}")
        # negative test: wrong NWAVE must be rejected
        try:
            read_extension(pdir / "OI_VIS2_SC.fits", "OI_VIS2_SC", nwave + 1)
        except ValueError:
            pass
        else:
            raise SystemExit("selftest: NWAVE mismatch not detected")
    print("selftest_ok")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plan")
    p.add_argument("pdir")
    for name in ("finalize", "check"):
        p = sub.add_parser(name)
        p.add_argument("pdir")
        p.add_argument("dp_id")
        p.add_argument("origfile")
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--data-root", required=True)
        p.add_argument("--downloads", required=True)
        p.add_argument("--products", required=True)
        p.add_argument("--manifest")
    sub.add_parser("selftest")
    args = parser.parse_args()
    return {"plan": cmd_plan, "finalize": cmd_finalize, "check": cmd_check, "build": cmd_build,
            "verify": cmd_verify, "selftest": cmd_selftest}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
