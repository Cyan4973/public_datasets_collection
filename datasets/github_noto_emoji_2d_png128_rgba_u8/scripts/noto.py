#!/usr/bin/env python3
"""Noto Color Emoji 2D/png/128 helper: download validation and sample build.

Pure standard library. Network I/O is done by download.sh with curl; this
module only inspects files that curl already wrote.

Subcommands
  curl-config  FILES_TSV PNG_DIR CONFIG_OUT  write a curl -K config for every
                                             frozen file not yet present
  check-pngs   FILES_TSV PNG_DIR CENSUS_JSON validate (git blob SHA-1, PNG
                                             chunk structure, IHDR) and
                                             promote *.part files
  check-license README SVG_LICENSE           pinned licence evidence
  build        DATA_ROOT FILES_TSV           emit decoded RGBA samples
"""

from __future__ import annotations

import hashlib
import json
import os
import struct
import sys
import zlib
from pathlib import Path

DATASET_ID = "github_noto_emoji_2d_png128_rgba_u8"
SERIES_ID = "noto_2d_emoji_rgba_u8"
COMMIT = "99701e07d3d1fe1bdbcdb14964547f0fd592966f"
RAW_BASE = f"https://raw.githubusercontent.com/googlefonts/noto-emoji/{COMMIT}"
PNG_SUBDIR = "2D/png/128"
EXPECTED_FILES = 1711
WIDTH = HEIGHT = 128
CHANNELS = 4
SAMPLE_BYTES = WIDTH * HEIGHT * CHANNELS
MAX_PNG_BYTES = 262_144
HIGH_FILL_THRESHOLD = 0.80

README_BLOB = "3eb01a84fac777db9afb8359af53a32fe9b3151c"
SVG_LICENSE_BLOB = "230517d8bd0f98a1c1789526878ed746ab2c939a"

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
KNOWN_CRITICAL = {b"IHDR", b"PLTE", b"IDAT", b"IEND"}

# Aggregate SHA-256 over "<sample file name>\t<sample sha256>\n" lines in
# name order; pinned after the first verified build (None = not yet pinned).
AGGREGATE_SHA256 = "921b79c0caec54d96060c8bc0a5b0bfd37ed0bd0658ca8daf100f0a1d7c36468"


class FormatExcluded(Exception):
    """A structurally valid PNG whose pixel format is outside the recipe scope."""


class PngError(Exception):
    """A malformed or unsupported PNG stream (fatal)."""


def git_blob_sha1(data: bytes) -> str:
    return hashlib.sha1(b"blob %d\x00" % len(data) + data).hexdigest()


def load_files(files_tsv: Path) -> list[tuple[str, str]]:
    rows = []
    for line in files_tsv.read_text(encoding="ascii").splitlines():
        name, blob = line.split("\t")
        if not (name.startswith("emoji_u") and name.endswith(".png")) or len(blob) != 40:
            raise SystemExit(f"FATAL: bad files.tsv row {line!r}")
        rows.append((name, blob))
    names = [n for n, _ in rows]
    if len(rows) != EXPECTED_FILES or names != sorted(names) or len(set(names)) != len(names):
        raise SystemExit(f"FATAL: files.tsv must list {EXPECTED_FILES} unique sorted names, got {len(rows)}")
    if len({b for _, b in rows}) != len(rows):
        raise SystemExit("FATAL: files.tsv lists a git blob twice")
    return rows


def load_excluded_names(files_tsv: Path) -> set[str]:
    """Names listed in the sibling excluded.tsv (frozen by discover.sh)."""
    lines = (files_tsv.parent / "excluded.tsv").read_text(encoding="ascii").splitlines()
    if not lines or lines[0].split("\t")[0] != "name":
        raise SystemExit("FATAL: excluded.tsv header missing")
    return {line.split("\t")[0] for line in lines[1:]}


# --------------------------------------------------------------------------
# PNG parsing
# --------------------------------------------------------------------------

def read_chunks(data: bytes) -> list[tuple[bytes, bytes]]:
    if data[:8] != PNG_SIGNATURE:
        raise PngError("bad PNG signature")
    chunks = []
    pos = 8
    while True:
        if pos + 12 > len(data):
            raise PngError("truncated chunk header")
        (length,) = struct.unpack(">I", data[pos:pos + 4])
        ctype = data[pos + 4:pos + 8]
        end = pos + 12 + length
        if end > len(data):
            raise PngError(f"truncated {ctype!r} chunk")
        body = data[pos + 8:pos + 8 + length]
        (crc,) = struct.unpack(">I", data[pos + 8 + length:end])
        if zlib.crc32(ctype + body) & 0xFFFFFFFF != crc:
            raise PngError(f"CRC mismatch in {ctype!r}")
        if not all(65 <= c <= 90 or 97 <= c <= 122 for c in ctype):
            raise PngError(f"invalid chunk type {ctype!r}")
        chunks.append((ctype, body))
        pos = end
        if ctype == b"IEND":
            break
    if pos != len(data):
        raise PngError("trailing bytes after IEND")
    return chunks


def parse_ihdr(chunks: list[tuple[bytes, bytes]]) -> dict:
    if not chunks or chunks[0][0] != b"IHDR" or len(chunks[0][1]) != 13:
        raise PngError("IHDR must be the first chunk, 13 bytes")
    w, h, depth, ctype, comp, filt, interlace = struct.unpack(">IIBBBBB", chunks[0][1])
    if comp != 0 or filt != 0 or interlace not in (0, 1):
        raise PngError("bad compression/filter/interlace method")
    return {"width": w, "height": h, "bit_depth": depth, "colour_type": ctype, "interlace": interlace}


def software_tag(chunks: list[tuple[bytes, bytes]]) -> str:
    for ctype, body in chunks:
        if ctype == b"tEXt" and b"\x00" in body:
            key, value = body.split(b"\x00", 1)
            if key == b"Software":
                return value.decode("latin-1")
    return ""


def structure_check(data: bytes) -> dict:
    """Chunk/CRC/IHDR validation used by download.sh (no pixel decoding)."""
    chunks = read_chunks(data)
    info = parse_ihdr(chunks)
    types = [c for c, _ in chunks]
    if b"IDAT" not in types:
        raise PngError("no IDAT")
    for ctype in types:
        if ctype[0] < 97 and ctype not in KNOWN_CRITICAL:
            raise PngError(f"unknown critical chunk {ctype!r}")
    info["software"] = software_tag(chunks)
    info["chunks"] = ",".join(dict.fromkeys(c.decode("ascii") for c in types))
    return info


def unfilter_rows(raw: bytes, width: int, height: int, bpp: int) -> bytearray:
    stride = width * bpp
    if len(raw) != height * (stride + 1):
        raise PngError(f"inflated IDAT is {len(raw)} bytes, expected {height * (stride + 1)}")
    out = bytearray(height * stride)
    prev = bytearray(stride)
    pos = 0
    for y in range(height):
        ftype = raw[pos]
        line = bytearray(raw[pos + 1:pos + 1 + stride])
        pos += stride + 1
        if ftype == 0:
            pass
        elif ftype == 1:
            for i in range(bpp, stride):
                line[i] = (line[i] + line[i - bpp]) & 0xFF
        elif ftype == 2:
            for i in range(stride):
                line[i] = (line[i] + prev[i]) & 0xFF
        elif ftype == 3:
            for i in range(bpp):
                line[i] = (line[i] + (prev[i] >> 1)) & 0xFF
            for i in range(bpp, stride):
                line[i] = (line[i] + ((line[i - bpp] + prev[i]) >> 1)) & 0xFF
        elif ftype == 4:
            for i in range(stride):
                a = line[i - bpp] if i >= bpp else 0
                b = prev[i]
                c = prev[i - bpp] if i >= bpp else 0
                p = a + b - c
                pa = abs(p - a)
                pb = abs(p - b)
                pc = abs(p - c)
                if pa <= pb and pa <= pc:
                    pred = a
                elif pb <= pc:
                    pred = b
                else:
                    pred = c
                line[i] = (line[i] + pred) & 0xFF
        else:
            raise PngError(f"bad filter type {ftype} on row {y}")
        out[y * stride:(y + 1) * stride] = line
        prev = line
    return out


def decode_rgba(data: bytes) -> bytes:
    """Decode a 128x128 8-bit RGBA (colour type 6) non-interlaced PNG.

    Raises FormatExcluded for valid PNGs in any other pixel format and
    PngError for malformed streams.
    """
    chunks = read_chunks(data)
    info = parse_ihdr(chunks)
    if (info["width"], info["height"]) != (WIDTH, HEIGHT):
        raise FormatExcluded(f"geometry {info['width']}x{info['height']}")
    if info["colour_type"] != 6 or info["bit_depth"] != 8:
        raise FormatExcluded(f"colour_type {info['colour_type']} bit_depth {info['bit_depth']}")
    if info["interlace"] != 0:
        raise FormatExcluded("Adam7 interlaced")
    idat = []
    seen_idat = ended_idat = False
    for ctype, body in chunks[1:]:
        if ctype == b"IHDR":
            raise PngError("second IHDR")
        if ctype in (b"PLTE", b"tRNS"):
            raise PngError(f"{ctype!r} chunk in an RGBA PNG")
        if ctype == b"IDAT":
            if ended_idat:
                raise PngError("non-consecutive IDAT chunks")
            seen_idat = True
            idat.append(body)
        else:
            if seen_idat:
                ended_idat = True
            if ctype[0] < 97 and ctype not in KNOWN_CRITICAL:
                raise PngError(f"unknown critical chunk {ctype!r}")
    if not idat:
        raise PngError("no IDAT")
    inflater = zlib.decompressobj()
    try:
        raw = inflater.decompress(b"".join(idat))
        raw += inflater.flush()
    except zlib.error as exc:
        raise PngError(f"zlib: {exc}") from exc
    if not inflater.eof or inflater.unused_data:
        raise PngError("IDAT zlib stream incomplete or followed by extra data")
    return bytes(unfilter_rows(raw, WIDTH, HEIGHT, CHANNELS))


# --------------------------------------------------------------------------
# Per-sample statistics (shared definition, re-implemented in noto_verify.py)
# --------------------------------------------------------------------------

def sample_stats(raster: bytes) -> dict:
    alpha = raster[3::4]
    pixels = WIDTH * HEIGHT
    alpha_zero = alpha.count(0)
    alpha_full = alpha.count(255)
    counts = [raster.count(bytes((v,))) for v in range(256)]
    modal_value = max(range(256), key=lambda v: (counts[v], -v))
    words = memoryview(raster).cast("I")
    distinct_rgba = len(set(words))
    hidden_rgb = sum(1 for w in words if 0 < w < 0x1000000) if sys.byteorder == "little" else None
    if hidden_rgb is None:
        raise SystemExit("FATAL: big-endian host not supported")
    alpha_zero_fraction = alpha_zero / pixels
    modal_fraction = counts[modal_value] / len(raster)
    return {
        "alpha_zero_fraction": round(alpha_zero_fraction, 6),
        "alpha_opaque_fraction": round(alpha_full / pixels, 6),
        "modal_byte_value": modal_value,
        "modal_byte_fraction": round(modal_fraction, 6),
        "distinct_byte_values": sum(1 for c in counts if c),
        "distinct_rgba_colours": distinct_rgba,
        "transparent_pixels_with_nonzero_rgb": hidden_rgb,
        "high_fill_flag": alpha_zero_fraction > HIGH_FILL_THRESHOLD or modal_fraction > HIGH_FILL_THRESHOLD,
        "min": min(v for v in range(256) if counts[v]),
        "max": max(v for v in range(256) if counts[v]),
    }


def degenerate_reason(raster: bytes, stats: dict) -> str | None:
    if stats["distinct_byte_values"] < 2:
        return "constant raster"
    if stats["alpha_zero_fraction"] >= 1.0:
        return "fully transparent"
    if stats["distinct_rgba_colours"] < 3:
        return "fewer than 3 distinct RGBA colours"
    return None


def codepoints_of(name: str) -> list[str]:
    return name[len("emoji_u"):-len(".png")].split("_")


# --------------------------------------------------------------------------
# Subcommands
# --------------------------------------------------------------------------

def cmd_curl_config(files_tsv: Path, png_dir: Path, config_out: Path) -> int:
    rows = load_files(files_tsv)
    png_dir.mkdir(parents=True, exist_ok=True)
    pending = 0
    with config_out.open("w", encoding="ascii") as out:
        for name, _blob in rows:
            if (png_dir / name).is_file():
                continue
            part = png_dir / (name + ".part")
            if part.exists():
                part.unlink()
            out.write(f'url = "{RAW_BASE}/{PNG_SUBDIR}/{name}"\n')
            out.write(f'output = "{part}"\n')
            pending += 1
    print(f"curl_config pending={pending} present={len(rows) - pending}")
    return 0


def cmd_check_pngs(files_tsv: Path, png_dir: Path, census_json: Path) -> int:
    rows = load_files(files_tsv)
    expected = {name for name, _ in rows}
    excluded_names = load_excluded_names(files_tsv)
    ignored_excluded = 0
    for path in png_dir.iterdir():
        stem = path.name[:-5] if path.name.endswith(".part") else path.name
        if stem in excluded_names and stem not in expected:
            # Left over from an earlier, wider file list (e.g. skin-tone
            # variants dropped in the repair); never fetched again, never
            # read by build, not part of the census.
            ignored_excluded += 1
            continue
        if stem not in expected:
            print(f"FATAL: unexpected file in download dir: {path.name}", file=sys.stderr)
            return 1
    if ignored_excluded:
        print(f"check_pngs ignored {ignored_excluded} leftover files listed in excluded.tsv")
    missing, bad = [], []
    formats: dict[str, int] = {}
    software: dict[str, int] = {}
    total_bytes = 0
    listing = hashlib.sha256()
    for name, blob in rows:
        final = png_dir / name
        part = png_dir / (name + ".part")
        path = final if final.is_file() else part if part.is_file() else None
        if path is None:
            missing.append(name)
            continue
        data = path.read_bytes()
        reason = None
        if not data or len(data) > MAX_PNG_BYTES:
            reason = f"size {len(data)}"
        elif git_blob_sha1(data) != blob:
            reason = "git blob SHA-1 mismatch"
        else:
            try:
                info = structure_check(data)
            except PngError as exc:
                reason = f"PNG structure: {exc}"
        if reason is not None:
            bad.append(f"{name}: {reason}")
            path.unlink()
            if path is final and part.exists():
                part.unlink()
            continue
        if path is part:
            os.replace(part, final)
        key = f"{info['width']}x{info['height']} depth={info['bit_depth']} colour_type={info['colour_type']} interlace={info['interlace']}"
        formats[key] = formats.get(key, 0) + 1
        software[info["software"] or "(none)"] = software.get(info["software"] or "(none)", 0) + 1
        total_bytes += len(data)
        listing.update(f"{name}\t{blob}\t{len(data)}\n".encode("ascii"))
    for line in bad[:20]:
        print(f"invalid (removed): {line}", file=sys.stderr)
    census = {
        "commit": COMMIT,
        "expected_files": len(rows),
        "valid_files": len(rows) - len(missing) - len(bad),
        "missing": len(missing),
        "invalid_removed": len(bad),
        "total_png_bytes": total_bytes,
        "ihdr_formats": formats,
        "software_tags": software,
        "listing_sha256": listing.hexdigest(),
    }
    census_json.write_text(json.dumps(census, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(census, sort_keys=True))
    if missing or bad:
        print(f"FATAL: {len(missing)} missing and {len(bad)} invalid PNGs; re-run download.sh to fetch them", file=sys.stderr)
        return 1
    return 0


def cmd_check_license(readme: Path, svg_license: Path) -> int:
    rdata = readme.read_bytes()
    ldata = svg_license.read_bytes()
    if git_blob_sha1(rdata) != README_BLOB:
        print("FATAL: README.md does not match the pinned git blob", file=sys.stderr)
        return 1
    if git_blob_sha1(ldata) != SVG_LICENSE_BLOB:
        print("FATAL: 2D/svg/LICENSE does not match the pinned git blob", file=sys.stderr)
        return 1
    rtext = " ".join(rdata.decode("utf-8").split())
    ltext = " ".join(ldata.decode("utf-8").split())
    for needle in ("Tools and most image resources are under the [Apache license, version 2.0]",):
        if needle not in rtext:
            print(f"FATAL: README licence sentence missing: {needle!r}", file=sys.stderr)
            return 1
    for needle in ("Copyright 2013 Google, Inc.", 'Licensed under the Apache License, Version 2.0 (the "License")'):
        if needle not in ltext:
            print(f"FATAL: 2D/svg/LICENSE text missing: {needle!r}", file=sys.stderr)
            return 1
    print("license_ok README.md + 2D/svg/LICENSE (Apache-2.0) at pinned commit")
    return 0


def cmd_build(data_root: Path, files_tsv: Path) -> int:
    rows = load_files(files_tsv)
    png_dir = data_root / "downloads" / DATASET_ID / "png128"
    series_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_dir = data_root / "index" / DATASET_ID
    filtered_dir = data_root / "filtered" / DATASET_ID
    for d in (series_dir, index_dir, filtered_dir):
        d.mkdir(parents=True, exist_ok=True)
    for old in series_dir.glob("*.bin"):
        old.unlink()

    index_rows = []
    excluded_format = []
    duplicate_rasters = []
    software: dict[str, int] = {}
    seen: dict[str, str] = {}
    aggregate = hashlib.sha256()
    for count, (name, blob) in enumerate(rows, 1):
        data = (png_dir / name).read_bytes()
        if git_blob_sha1(data) != blob:
            raise SystemExit(f"FATAL: {name} does not match its pinned git blob; re-run download.sh")
        try:
            raster = decode_rgba(data)
        except FormatExcluded as exc:
            excluded_format.append({"source_file": name, "reason": str(exc)})
            continue
        except PngError as exc:
            raise SystemExit(f"FATAL: {name}: {exc}")
        digest = hashlib.sha256(raster).hexdigest()
        if digest in seen:
            duplicate_rasters.append({"source_file": name, "same_raster_as": seen[digest]})
            continue
        seen[digest] = name
        stats = sample_stats(raster)
        bad = degenerate_reason(raster, stats)
        if bad:
            raise SystemExit(f"FATAL: {name}: degenerate sample ({bad})")
        tag = software_tag(read_chunks(data)) or "(none)"
        software[tag] = software.get(tag, 0) + 1
        out_name = name[:-4] + ".bin"
        (series_dir / out_name).write_bytes(raster)
        aggregate.update(f"{out_name}\t{digest}\n".encode("ascii"))
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{out_name}",
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": SAMPLE_BYTES,
            "value_count": SAMPLE_BYTES,
            "sample_shape": [HEIGHT, WIDTH, CHANNELS],
            "sample_axes": ["image_row_y", "image_column_x", "channel_rgba"],
            "source_file": f"{PNG_SUBDIR}/{name}",
            "source_git_blob_sha1": blob,
            "source_commit": COMMIT,
            "codepoints": codepoints_of(name),
            "png_software_tag": tag,
            "sha256": digest,
        }
        row.update(stats)
        index_rows.append(row)
        if count % 500 == 0:
            print(f"progress decoded={count}/{len(rows)}", flush=True)

    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as out:
        for row in index_rows:
            out.write(json.dumps(row, sort_keys=True) + "\n")
    n = len(index_rows)
    high_fill = [r["source_file"] for r in index_rows if r["high_fill_flag"]]
    summary = {
        "dataset_id": DATASET_ID,
        "commit": COMMIT,
        "frozen_files": len(rows),
        "emitted_samples": n,
        "emitted_bytes": n * SAMPLE_BYTES,
        "excluded_pixel_format": excluded_format,
        "duplicate_decoded_rasters": duplicate_rasters,
        "png_software_tags": software,
        "alpha_zero_fraction_mean": round(sum(r["alpha_zero_fraction"] for r in index_rows) / n, 6) if n else None,
        "alpha_zero_fraction_min": min((r["alpha_zero_fraction"] for r in index_rows), default=None),
        "alpha_zero_fraction_max": max((r["alpha_zero_fraction"] for r in index_rows), default=None),
        "modal_byte_fraction_max": max((r["modal_byte_fraction"] for r in index_rows), default=None),
        "high_fill_threshold": HIGH_FILL_THRESHOLD,
        "high_fill_samples": high_fill,
        "aggregate_sha256": aggregate.hexdigest(),
    }
    (filtered_dir / "ingest_stats.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(
        f"build_summary samples={n} bytes={n * SAMPLE_BYTES} excluded_format={len(excluded_format)} "
        f"duplicate_rasters={len(duplicate_rasters)} high_fill={len(high_fill)} "
        f"alpha_zero_mean={summary['alpha_zero_fraction_mean']} aggregate_sha256={summary['aggregate_sha256']}"
    )
    if AGGREGATE_SHA256 is not None and summary["aggregate_sha256"] != AGGREGATE_SHA256:
        raise SystemExit(f"FATAL: aggregate sha256 {summary['aggregate_sha256']} != pinned {AGGREGATE_SHA256}")
    if n == 0:
        raise SystemExit("FATAL: no samples emitted")
    return 0


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__, file=sys.stderr)
        return 2
    cmd, args = argv[1], [Path(a) for a in argv[2:]]
    if cmd == "curl-config" and len(args) == 3:
        return cmd_curl_config(*args)
    if cmd == "check-pngs" and len(args) == 3:
        return cmd_check_pngs(*args)
    if cmd == "check-license" and len(args) == 2:
        return cmd_check_license(*args)
    if cmd == "build" and len(args) == 2:
        return cmd_build(*args)
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
