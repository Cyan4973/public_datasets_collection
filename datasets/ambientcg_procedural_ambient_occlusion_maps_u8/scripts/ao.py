#!/usr/bin/env python3
"""ambientCG procedural ambient-occlusion maps: plan, extract, strictly decode, build, verify.

Pure standard library. Commands:
  selftest  decode synthetic 8-bit grayscale PNGs using all five filter types, reject
            corrupted/unsupported inputs, extract a synthetic STORED zip member
  plan      print the AO members download.sh still has to fetch (slot fallback rule)
  extract   validate one downloaded ZIP local header + STORED member range against the
            pinned table and write the bare PNG
  check     exit 0 iff a downloaded PNG matches its pinned size and CRC32
  build     resolve the slot selection from local files and emit uint8 samples
  verify    independently re-decode, re-resolve the selection, re-derive statistics

Selection rule (see README): the pinned table lists all 773 eligible assets in assetId
order, grouped into slots of 8 consecutive assets (slot = index // 8, rank = index % 8).
Each slot contributes the first asset, in rank order, whose AO member has a pinned
2048x2048 8-bit grayscale non-interlaced IHDR and whose decoded map is not dominated by
one value (mode share < 0.80). A slot whose candidates all fail contributes nothing.
"""
from __future__ import annotations

import argparse
from itertools import accumulate
import hashlib
import io
import json
import os
from pathlib import Path
import random
import shutil
import struct
import sys
import zlib

DATASET_ID = "ambientcg_procedural_ambient_occlusion_maps_u8"
SERIES_ID = "ambient_occlusion_u8"
PNG_SIG = b"\x89PNG\r\n\x1a\n"
TSV_COLUMNS = [
    "asset_id", "slot", "slot_rank", "release_date", "display_category", "zip_size",
    "member_lho", "member_data_offset", "member_size", "member_crc32",
    "width", "height", "bit_depth", "color_type", "ihdr_status",
]
STRIDE = 8
EXPECTED_ROWS = 773
SIZE = 2048
MAX_MODE_SHARE = 0.80      # repository fill rule: one value filling >= 80% is excluded
MIN_DISTINCT = 16          # kept maps must not be near-binary


# --------------------------------------------------------------------------- table

def load_table(path: Path) -> list[dict[str, object]]:
    lines = path.read_text(encoding="utf-8").splitlines()
    if not lines or lines[0].split("\t") != TSV_COLUMNS:
        raise SystemExit(f"unexpected header in {path}")
    rows = []
    for line in lines[1:]:
        parts = line.split("\t")
        if len(parts) != len(TSV_COLUMNS):
            raise SystemExit(f"bad row in {path}: {line!r}")
        row: dict[str, object] = dict(zip(TSV_COLUMNS, parts))
        for key in ("slot", "slot_rank", "zip_size", "member_lho", "member_data_offset",
                    "member_size", "width", "height", "bit_depth", "color_type"):
            row[key] = int(row[key])  # type: ignore[arg-type]
        rows.append(row)
    if len(rows) != EXPECTED_ROWS:
        raise SystemExit(f"expected {EXPECTED_ROWS} table rows, got {len(rows)}")
    ids = [str(r["asset_id"]) for r in rows]
    if ids != sorted(ids) or len(set(ids)) != len(ids):
        raise SystemExit("asset table must be unique and sorted by asset_id")
    for index, row in enumerate(rows):
        if (row["slot"], row["slot_rank"]) != (index // STRIDE, index % STRIDE):
            raise SystemExit("slot/slot_rank must be index // 8, index % 8 in sorted order")
        ok = (row["width"], row["height"], row["bit_depth"], row["color_type"]) == (SIZE, SIZE, 8, 0)
        if (row["ihdr_status"] == "ok") != ok:
            raise SystemExit(f"{row['asset_id']}: ihdr_status inconsistent with IHDR columns")
    return rows


def slots(rows: list[dict[str, object]]) -> list[list[dict[str, object]]]:
    out: list[list[dict[str, object]]] = []
    for row in rows:
        if int(row["slot_rank"]) == 0:
            out.append([])
        out[-1].append(row)
    return out


def member_name(asset: str) -> str:
    return f"{asset}_2K-PNG_AmbientOcclusion.png"


def png_path(download_dir: Path, asset: str) -> Path:
    return download_dir / member_name(asset)


# --------------------------------------------------------------------------- extract

def extract_member(row: dict[str, object], range_path: Path, out_path: Path) -> None:
    asset = str(row["asset_id"])
    data = range_path.read_bytes()
    name = member_name(asset).encode()
    header_len = int(row["member_data_offset"]) - int(row["member_lho"])
    size = int(row["member_size"])
    if len(data) != header_len + size:
        raise SystemExit(f"{asset}: range length {len(data)} != {header_len + size}")
    if len(data) < 30:
        raise SystemExit(f"{asset}: truncated local header")
    (sig, _ver, flags, method, _mt, _md, crc, csize, usize, name_len,
     extra_len) = struct.unpack_from("<IHHHHHIIIHH", data, 0)
    if sig != 0x04034B50:
        raise SystemExit(f"{asset}: bad local file header signature")
    if method != 0:
        raise SystemExit(f"{asset}: member is not STORED (method {method})")
    if flags & 0x0009:
        raise SystemExit(f"{asset}: encrypted or data-descriptor member (flags {flags:#x})")
    if 30 + name_len + extra_len != header_len:
        raise SystemExit(f"{asset}: local header length changed")
    if data[30:30 + name_len] != name:
        raise SystemExit(f"{asset}: member name mismatch {data[30:30 + name_len]!r}")
    expected_crc = int(str(row["member_crc32"]), 16)
    if (crc, csize, usize) != (expected_crc, size, size):
        raise SystemExit(f"{asset}: local header crc/size mismatch {(crc, csize, usize)}")
    payload = data[header_len:]
    actual_crc = zlib.crc32(payload) & 0xFFFFFFFF
    if actual_crc != expected_crc:
        raise SystemExit(f"{asset}: payload CRC32 {actual_crc:08x} != {expected_crc:08x}")
    if payload[:8] != PNG_SIG or payload[12:16] != b"IHDR":
        raise SystemExit(f"{asset}: payload is not a PNG")
    ihdr = struct.unpack(">IIBBBBB", payload[16:29])
    if ihdr != (row["width"], row["height"], 8, 0, 0, 0, 0):
        raise SystemExit(f"{asset}: IHDR {ihdr} is not the pinned 8-bit gray non-interlaced layout")
    tmp = out_path.with_suffix(".png.tmp")
    tmp.write_bytes(payload)
    os.replace(tmp, out_path)


# --------------------------------------------------------------------------- PNG

def decode_png_gray8(data: bytes, label: str, max_side: int = SIZE) -> tuple[int, int, bytes]:
    """Strictly decode an 8-bit grayscale non-interlaced PNG to row-major bytes."""
    if data[:8] != PNG_SIG:
        raise ValueError(f"{label}: invalid PNG signature")
    offset = 8
    chunks: list[tuple[bytes, bytes]] = []
    saw_iend = False
    while offset < len(data):
        if offset + 12 > len(data):
            raise ValueError(f"{label}: truncated chunk")
        length = struct.unpack_from(">I", data, offset)[0]
        kind = data[offset + 4:offset + 8]
        end = offset + 12 + length
        if end > len(data):
            raise ValueError(f"{label}: chunk exceeds file")
        payload = data[offset + 8:offset + 8 + length]
        if zlib.crc32(kind + payload) & 0xFFFFFFFF != struct.unpack_from(">I", data, offset + 8 + length)[0]:
            raise ValueError(f"{label}: CRC mismatch in {kind!r}")
        chunks.append((kind, payload))
        offset = end
        if kind == b"IEND":
            saw_iend = True
            break
    if not saw_iend or offset != len(data):
        raise ValueError(f"{label}: missing IEND or trailing data")
    if chunks[0][0] != b"IHDR" or sum(k == b"IHDR" for k, _ in chunks) != 1:
        raise ValueError(f"{label}: bad IHDR placement")
    if any(k in (b"PLTE", b"tRNS", b"sBIT") for k, _ in chunks):
        raise ValueError(f"{label}: unexpected PLTE/tRNS/sBIT chunk")
    ihdr = chunks[0][1]
    if len(ihdr) != 13:
        raise ValueError(f"{label}: bad IHDR length")
    width, height, depth, color, comp, filt, interlace = struct.unpack(">IIBBBBB", ihdr)
    if (depth, color, comp, filt, interlace) != (8, 0, 0, 0, 0):
        raise ValueError(f"{label}: unsupported IHDR {(depth, color, comp, filt, interlace)}")
    if not (0 < width <= max_side and 0 < height <= max_side):
        raise ValueError(f"{label}: unexpected geometry {width}x{height}")
    idat = [i for i, (k, _) in enumerate(chunks) if k == b"IDAT"]
    if not idat or idat != list(range(idat[0], idat[-1] + 1)):
        raise ValueError(f"{label}: missing or non-consecutive IDAT")
    inflater = zlib.decompressobj()
    filtered = inflater.decompress(b"".join(chunks[i][1] for i in idat)) + inflater.flush()
    if not inflater.eof or inflater.unused_data or inflater.unconsumed_tail:
        raise ValueError(f"{label}: malformed or trailing zlib stream")
    if len(filtered) != height * (width + 1):
        raise ValueError(f"{label}: scanline bytes {len(filtered)} != {height * (width + 1)}")
    return width, height, unfilter_gray8(filtered, width, height, label)


def unfilter_gray8(filtered: bytes, width: int, height: int, label: str) -> bytes:
    """Reverse PNG filters for bpp = 1 (8-bit, one channel)."""
    out = bytearray(width * height)
    prior = bytes(width)
    stride = width + 1
    for y in range(height):
        start = y * stride
        ftype = filtered[start]
        line = filtered[start + 1:start + stride]
        if ftype == 0:
            row = bytes(line)
        elif ftype == 1:
            row = bytes(accumulate(line, lambda a, x: (a + x) & 0xFF))
        elif ftype == 2:
            row = bytes([(x + b) & 0xFF for x, b in zip(line, prior)])
        elif ftype == 3:
            buf = bytearray(width)
            a = 0
            for i in range(width):
                a = (line[i] + ((a + prior[i]) >> 1)) & 0xFF
                buf[i] = a
            row = bytes(buf)
        elif ftype == 4:
            buf = bytearray(width)
            a = 0
            c = 0
            for i in range(width):
                b = prior[i]
                pa = b - c
                pb = a - c
                pc = pa + pb
                if pa < 0:
                    pa = -pa
                if pb < 0:
                    pb = -pb
                if pc < 0:
                    pc = -pc
                if pa <= pb and pa <= pc:
                    pred = a
                elif pb <= pc:
                    pred = b
                else:
                    pred = c
                a = (line[i] + pred) & 0xFF
                buf[i] = a
                c = b
            row = bytes(buf)
        else:
            raise ValueError(f"{label}: invalid filter type {ftype} on row {y}")
        out[y * width:(y + 1) * width] = row
        prior = row
    return bytes(out)


# --------------------------------------------------------------------------- stats

def characterize(payload: bytes) -> dict[str, object]:
    counts = [payload.count(bytes([v])) for v in range(256)]
    if sum(counts) != len(payload):
        raise ValueError("histogram does not cover payload")
    present = [v for v in range(256) if counts[v]]
    mode = max(range(256), key=lambda v: (counts[v], -v))
    return {
        "value_count": len(payload),
        "sample_size_bytes": len(payload),
        "minimum": present[0],
        "maximum": present[-1],
        "distinct_values": len(present),
        "mode_value": mode,
        "mode_share": round(counts[mode] / len(payload), 6),
        "mean": round(sum(v * counts[v] for v in present) / len(payload), 4),
        "sha256": hashlib.sha256(payload).hexdigest(),
    }


def flat_reason(report: dict[str, object]) -> str | None:
    if float(report["mode_share"]) >= MAX_MODE_SHARE:
        return f"mode_share {report['mode_share']} >= {MAX_MODE_SHARE} (value {report['mode_value']})"
    if int(report["distinct_values"]) < MIN_DISTINCT:
        return f"only {report['distinct_values']} distinct values"
    return None


# --------------------------------------------------------------------------- source access

def check_source(row: dict[str, object], path: Path) -> bytes:
    if not path.is_file():
        raise FileNotFoundError(str(path))
    data = path.read_bytes()
    if len(data) != int(row["member_size"]):
        raise SystemExit(f"{path.name}: size {len(data)} != pinned {row['member_size']}")
    if f"{zlib.crc32(data) & 0xFFFFFFFF:08x}" != row["member_crc32"]:
        raise SystemExit(f"{path.name}: CRC32 differs from pinned central directory value")
    return data


def decode_row(row: dict[str, object], download_dir: Path) -> tuple[bytes, dict[str, object]]:
    asset = str(row["asset_id"])
    data = check_source(row, png_path(download_dir, asset))
    width, height, payload = decode_png_gray8(data, asset)
    if (width, height) != (row["width"], row["height"]):
        raise SystemExit(f"{asset}: decoded geometry differs from pinned table")
    return payload, characterize(payload)


def resolve(rows: list[dict[str, object]], download_dir: Path, strict: bool,
            screen_cache: bool = False):
    """Apply the slot rule. Yields (slot, chosen_row|None, payload|None, report|None, skipped, missing)."""
    for group in slots(rows):
        skipped = []
        chosen = payload = report = None
        missing = None
        for row in group:
            asset = str(row["asset_id"])
            if row["ihdr_status"] != "ok":
                skipped.append({"asset_id": asset, "reason": f"ihdr {row['ihdr_status']}"})
                continue
            cache = download_dir / f"{asset}.screen.json"
            if screen_cache and cache.is_file() and png_path(download_dir, asset).is_file():
                cached = json.loads(cache.read_text(encoding="utf-8"))
                if cached.get("member_crc32") == row["member_crc32"] and cached.get("flat"):
                    skipped.append({"asset_id": asset, "reason": cached["flat"]})
                    continue
                if cached.get("member_crc32") == row["member_crc32"]:
                    chosen = row
                    break
            try:
                payload, report = decode_row(row, download_dir)
            except FileNotFoundError:
                if strict:
                    raise SystemExit(f"{asset}: required source member missing; run download.sh")
                missing = row
                break
            reason = flat_reason(report)
            if screen_cache:
                cache.write_text(json.dumps({"member_crc32": row["member_crc32"], "flat": reason,
                                             "mode_share": report["mode_share"]}) + "\n",
                                 encoding="utf-8")
            if reason:
                skipped.append({"asset_id": asset, "reason": reason, "mode_share": report["mode_share"]})
                payload = report = None
                continue
            chosen = row
            break
        yield int(group[0]["slot"]), chosen, payload, report, skipped, missing


# --------------------------------------------------------------------------- selftest

def encode_png(width: int, height: int, samples: bytes, filters: list[int],
               depth: int = 8, color: int = 0) -> bytes:
    rows = [samples[y * width:(y + 1) * width] for y in range(height)]
    out = bytearray()
    prior = bytes(width)
    for y, row in enumerate(rows):
        ftype = filters[y % len(filters)]
        enc = bytearray(width)
        for i in range(width):
            a = row[i - 1] if i >= 1 else 0
            b = prior[i]
            c = prior[i - 1] if i >= 1 else 0
            if ftype == 0:
                pred = 0
            elif ftype == 1:
                pred = a
            elif ftype == 2:
                pred = b
            elif ftype == 3:
                pred = (a + b) // 2
            else:
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                pred = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
            enc[i] = (row[i] - pred) & 0xFF
        out.append(ftype)
        out.extend(enc)
        prior = row

    def chunk(kind: bytes, payload: bytes) -> bytes:
        return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", zlib.crc32(kind + payload) & 0xFFFFFFFF)

    comp = zlib.compress(bytes(out), 9)
    half = len(comp) // 2
    return (PNG_SIG + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, depth, color, 0, 0, 0))
            + chunk(b"tEXt", b"Comment\x00selftest") + chunk(b"IDAT", comp[:half])
            + chunk(b"IDAT", comp[half:]) + chunk(b"IEND", b""))


def expect_reject(fn, label: str) -> None:
    try:
        fn()
    except ValueError:
        return
    raise SystemExit(f"selftest: {label} was not rejected")


def selftest(_args: argparse.Namespace) -> None:
    import zipfile
    rng = random.Random(20261222)
    cases = 0
    for width, height in ((1, 1), (7, 5), (33, 17), (64, 40)):
        for kind in ("random", "smooth", "bright"):
            if kind == "random":
                samples = bytes(rng.randrange(256) for _ in range(width * height))
            elif kind == "smooth":
                samples = bytes(((x * 7 + y * 13) // 3 + rng.randrange(3)) & 0xFF
                                for y in range(height) for x in range(width))
            else:  # AO-like: mostly near 255 with dark crevices, exercises wrap-around
                samples = bytes(255 - (rng.randrange(120) if rng.random() < 0.3 else rng.randrange(4))
                                for _ in range(width * height))
            for filters in ([0], [1], [2], [3], [4], [0, 1, 2, 3, 4], [4, 3, 2, 1, 0]):
                png = encode_png(width, height, samples, filters)
                w, h, payload = decode_png_gray8(png, "synthetic")
                if (w, h) != (width, height) or payload != samples:
                    raise SystemExit(f"selftest decode mismatch {width}x{height} {kind} filters={filters}")
                cases += 1
    good = encode_png(9, 4, bytes(range(36)), [4])
    bad = bytearray(good)
    bad[45] ^= 0x01
    expect_reject(lambda: decode_png_gray8(bytes(bad), "crc"), "corrupted chunk")
    expect_reject(lambda: decode_png_gray8(good + b"x", "trail"), "trailing data")
    expect_reject(lambda: decode_png_gray8(encode_png(3, 3, bytes(27), [0], color=2), "rgb"), "RGB PNG")
    expect_reject(lambda: decode_png_gray8(encode_png(3, 3, bytes(9), [0], depth=16), "d16"), "16-bit PNG")
    raw =bytes([5]) + bytes(4) + bytes([0]) + bytes(4)
    comp = zlib.compress(raw)

    def chunk(kind: bytes, payload: bytes) -> bytes:
        return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", zlib.crc32(kind + payload) & 0xFFFFFFFF)

    bad_png = (PNG_SIG + chunk(b"IHDR", struct.pack(">IIBBBBB", 4, 2, 8, 0, 0, 0, 0))
               + chunk(b"IDAT", comp) + chunk(b"IEND", b""))
    expect_reject(lambda: decode_png_gray8(bad_png, "filter5"), "invalid filter type")
    # flatness rule
    flat = bytes([255] * 800 + [rng.randrange(256) for _ in range(200)])
    if flat_reason(characterize(flat)) is None:
        raise SystemExit("selftest: 80% mode share not flagged")
    varied = bytes(rng.randrange(150, 256) for _ in range(1000))
    if flat_reason(characterize(varied)) is not None:
        raise SystemExit("selftest: varied map flagged as flat")
    # STORED zip member extraction through the pinned-table path
    samples = bytes(rng.randrange(256) for _ in range(20 * 10))
    png = encode_png(20, 10, samples, [0, 1, 2, 3, 4])
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_STORED) as zf:
        zf.writestr("Synth001_2K-PNG_Color.png", b"x" * 1000)
        zf.writestr(member_name("Synth001"), png)
    blob = buf.getvalue()
    info = zipfile.ZipFile(io.BytesIO(blob)).getinfo(member_name("Synth001"))
    lho = info.header_offset
    name_len, extra_len = struct.unpack_from("<HH", blob, lho + 26)
    data_off = lho + 30 + name_len + extra_len
    row = {"asset_id": "Synth001", "member_lho": lho, "member_data_offset": data_off,
           "member_size": len(png), "member_crc32": f"{zlib.crc32(png) & 0xFFFFFFFF:08x}",
           "width": 20, "height": 10}
    tmpdir = Path(os.environ.get("TMPDIR", "/tmp")) / f"{DATASET_ID}_selftest_{os.getpid()}"
    tmpdir.mkdir(parents=True, exist_ok=True)
    try:
        rng_file = tmpdir / "member.range"
        rng_file.write_bytes(blob[lho:data_off + len(png)])
        out_png = tmpdir / "member.png"
        extract_member(row, rng_file, out_png)
        if out_png.read_bytes() != png:
            raise SystemExit("selftest: extracted member differs")
        corrupt = bytearray(blob[lho:data_off + len(png)])
        corrupt[-20] ^= 0xFF
        rng_file.write_bytes(bytes(corrupt))
        try:
            extract_member(row, rng_file, tmpdir / "bad.png")
            raise SystemExit("selftest: CRC-corrupted member was not rejected")
        except SystemExit as exc:
            if "CRC32" not in str(exc):
                raise
        cases += 1
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
    print(json.dumps({"selftest": "ok", "decode_cases": cases}))


# --------------------------------------------------------------------------- build / verify

def sample_name(asset: str) -> str:
    return f"{asset}_AmbientOcclusion_h{SIZE}_w{SIZE}_u8.bin"


def build(args: argparse.Namespace) -> None:
    rows = load_table(args.table)
    family = args.samples_dir / SERIES_ID
    if family.exists():
        shutil.rmtree(family)
    family.mkdir(parents=True)
    index_rows = []
    slot_log = []
    aggregate = hashlib.sha256()
    for slot, chosen, payload, report, skipped, _missing in resolve(rows, args.download_dir, strict=True):
        slot_log.append({"slot": slot, "chosen": chosen["asset_id"] if chosen else None, "skipped": skipped})
        if chosen is None:
            print(f"slot {slot}: no eligible map ({len(skipped)} skipped)", flush=True)
            continue
        assert payload is not None and report is not None
        asset = str(chosen["asset_id"])
        out = family / sample_name(asset)
        out.write_bytes(payload)
        aggregate.update(payload)
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": out.relative_to(args.data_root).as_posix(),
            "source_sample": png_path(args.download_dir, asset).relative_to(args.data_root).as_posix(),
            "asset_id": asset,
            "slot": slot,
            "slot_rank": chosen["slot_rank"],
            "display_category": chosen["display_category"],
            "release_date": chosen["release_date"],
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "value_count": report["value_count"],
            "sample_size_bytes": report["sample_size_bytes"],
            "sample_geometry": "2d_ambient_occlusion_map",
            "sample_shape": [SIZE, SIZE],
            "sample_axes": ["texture_y", "texture_x"],
            "natural_record_kind": "material_ambient_occlusion_map",
            "minimum": report["minimum"],
            "maximum": report["maximum"],
            "distinct_values": report["distinct_values"],
            "mode_value": report["mode_value"],
            "mode_share": report["mode_share"],
            "mean": report["mean"],
            "sha256": report["sha256"],
        })
        print(f"slot {slot}: {asset} (rank {chosen['slot_rank']}) distinct={report['distinct_values']} "
              f"mode={report['mode_value']}@{report['mode_share']} mean={report['mean']} "
              f"skipped={[s['asset_id'] for s in skipped]}", flush=True)
    if not index_rows:
        raise SystemExit("no samples produced")
    args.index.parent.mkdir(parents=True, exist_ok=True)
    args.index.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in index_rows), encoding="utf-8")
    excluded = [s for entry in slot_log for s in entry["skipped"]]
    stats = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "slots": len(slot_log),
        "empty_slots": [e["slot"] for e in slot_log if e["chosen"] is None],
        "sample_count": len(index_rows),
        "value_count": sum(int(r["value_count"]) for r in index_rows),
        "total_size_bytes": sum(int(r["sample_size_bytes"]) for r in index_rows),
        "excluded_flat": sum(1 for s in excluded if not str(s["reason"]).startswith("ihdr")),
        "excluded_ihdr": sum(1 for s in excluded if str(s["reason"]).startswith("ihdr")),
        "aggregate_payload_sha256": aggregate.hexdigest(),
        "slot_log": slot_log,
    }
    args.stats.parent.mkdir(parents=True, exist_ok=True)
    args.stats.write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({k: stats[k] for k in ("dataset_id", "sample_count", "value_count", "total_size_bytes",
                                             "excluded_flat", "excluded_ihdr", "empty_slots",
                                             "aggregate_payload_sha256")}, indent=2))


def verify(args: argparse.Namespace) -> None:
    rows = load_table(args.table)
    if not args.index.is_file() or not args.stats.is_file():
        raise SystemExit("missing index or stats; run build.sh first")
    index_rows = [json.loads(l) for l in args.index.read_text(encoding="utf-8").splitlines() if l.strip()]
    stats = json.loads(args.stats.read_text(encoding="utf-8"))
    expected_paths = set()
    seen_hashes = set()
    aggregate = hashlib.sha256()
    total_values = total_bytes = 0
    pos = 0
    slot_log = []
    for slot, chosen, payload, _report, skipped, _missing in resolve(rows, args.download_dir, strict=True):
        slot_log.append({"slot": slot, "chosen": chosen["asset_id"] if chosen else None, "skipped": skipped})
        if chosen is None:
            continue
        asset = str(chosen["asset_id"])
        if pos >= len(index_rows):
            raise SystemExit(f"index is missing slot {slot} ({asset})")
        entry = index_rows[pos]
        pos += 1
        if (entry.get("asset_id"), entry.get("slot"), entry.get("dataset_id"), entry.get("series_id")) != (
                asset, slot, DATASET_ID, SERIES_ID):
            raise SystemExit(f"slot {slot}: index identity mismatch (want {asset})")
        for key, want in (("numeric_kind", "uint"), ("bit_width", 8), ("endianness", "little"),
                          ("element_size_bytes", 1), ("sample_shape", [SIZE, SIZE])):
            if entry.get(key) != want:
                raise SystemExit(f"{asset}: index {key} = {entry.get(key)!r}")
        out = args.data_root / str(entry["sample_path"])
        if out.name != sample_name(asset) or not out.is_file():
            raise SystemExit(f"{asset}: missing or misnamed sample {out}")
        expected_paths.add(out.resolve())
        stored = out.read_bytes()
        if stored != payload:
            raise SystemExit(f"{asset}: stored sample differs from re-decoded source")
        report = characterize(stored)  # recomputed from the stored file
        for key in ("value_count", "sample_size_bytes", "minimum", "maximum", "distinct_values",
                    "mode_value", "mode_share", "mean", "sha256"):
            if entry.get(key) != report[key]:
                raise SystemExit(f"{asset}: index {key} {entry.get(key)!r} != recomputed {report[key]!r}")
        if report["value_count"] != SIZE * SIZE or report["minimum"] == report["maximum"]:
            raise SystemExit(f"{asset}: wrong size or constant sample")
        if flat_reason(report):
            raise SystemExit(f"{asset}: kept map violates the fill rule: {flat_reason(report)}")
        if report["sha256"] in seen_hashes:
            raise SystemExit(f"{asset}: duplicate sample payload")
        seen_hashes.add(report["sha256"])
        aggregate.update(stored)
        total_values += int(report["value_count"])
        total_bytes += int(report["sample_size_bytes"])
        print(f"slot {slot}: verified {asset}", flush=True)
    if pos != len(index_rows):
        raise SystemExit(f"index has {len(index_rows)} rows, selection resolves to {pos}")
    actual = {p.resolve() for p in (args.data_root / "samples" / DATASET_ID).glob("*/*")}
    if actual != expected_paths:
        raise SystemExit("sample directory contents do not exactly match the index")
    if (stats.get("sample_count") != pos or stats.get("value_count") != total_values
            or stats.get("total_size_bytes") != total_bytes
            or stats.get("aggregate_payload_sha256") != aggregate.hexdigest()
            or stats.get("slot_log") != slot_log):
        raise SystemExit("ingest stats do not match verified totals / selection")
    if args.expect_samples is not None and pos != args.expect_samples:
        raise SystemExit(f"expected {args.expect_samples} samples (manifest), resolved {pos}")
    print(json.dumps({"dataset_id": DATASET_ID, "verified_samples": pos, "verified_values": total_values,
                      "verified_bytes": total_bytes, "aggregate_payload_sha256": aggregate.hexdigest()},
                     indent=2))


def plan(args: argparse.Namespace) -> None:
    rows = load_table(args.table)
    args.download_dir.mkdir(parents=True, exist_ok=True)
    for _slot, _chosen, _payload, _report, _skipped, missing in resolve(
            rows, args.download_dir, strict=False, screen_cache=True):
        if missing is not None:
            start = int(missing["member_lho"])
            end = int(missing["member_data_offset"]) + int(missing["member_size"]) - 1
            print(f"{missing['asset_id']}\t{missing['zip_size']}\t{start}\t{end}\t{end - start + 1}")


def main() -> None:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("selftest")
    p = sub.add_parser("plan")
    p.add_argument("--table", type=Path, required=True)
    p.add_argument("--download-dir", type=Path, required=True)
    p = sub.add_parser("extract")
    p.add_argument("--table", type=Path, required=True)
    p.add_argument("--asset", required=True)
    p.add_argument("--range-file", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p = sub.add_parser("check")
    p.add_argument("--table", type=Path, required=True)
    p.add_argument("--asset", required=True)
    p.add_argument("--png", type=Path, required=True)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--table", type=Path, required=True)
        p.add_argument("--download-dir", type=Path, required=True)
        p.add_argument("--index", type=Path, required=True)
        p.add_argument("--stats", type=Path, required=True)
        p.add_argument("--data-root", type=Path, required=True)
        if name == "build":
            p.add_argument("--samples-dir", type=Path, required=True)
        else:
            p.add_argument("--expect-samples", type=int, default=None)
    args = parser.parse_args()
    if args.command == "selftest":
        selftest(args)
    elif args.command == "plan":
        plan(args)
    elif args.command in ("extract", "check"):
        rows = {str(r["asset_id"]): r for r in load_table(args.table)}
        if args.asset not in rows or rows[args.asset]["ihdr_status"] != "ok":
            raise SystemExit(f"{args.asset} is not an eligible asset")
        if args.command == "extract":
            extract_member(rows[args.asset], args.range_file, args.out)
        else:
            try:
                check_source(rows[args.asset], args.png)
            except FileNotFoundError:
                raise SystemExit(1)
    elif args.command == "build":
        build(args)
    else:
        verify(args)


if __name__ == "__main__":
    main()
