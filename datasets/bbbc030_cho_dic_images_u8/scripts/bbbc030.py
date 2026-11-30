#!/usr/bin/env python3
"""BBBC030 CHO DIC images: pins, archive/licence checks, PNG decode, build.

Pure standard library. Subcommands:
  check-license <html>          licence sentence present on the landing page
  check-zip <zip>               pinned size / central directory / 60 PNGs / CRCs
  build <data_root>             decode the 60 PNGs and write samples + index
"""
from __future__ import annotations

import hashlib
import html
import json
import math
import re
import struct
import sys
import zipfile
import zlib
from pathlib import Path

DATASET_ID = "bbbc030_cho_dic_images_u8"
SERIES_ID = "cho_dic_intensity_u8"

ZIP_URL = "https://data.broadinstitute.org/bbbc/BBBC030/images.zip"
ZIP_NAME = "images.zip"
ZIP_SIZE = 51142753
# Central directory of images.zip (bytes 51,132,985 .. end, 9,768 bytes incl.
# the end-of-central-directory record), probed 2026-11-30 by range request. It
# lists every member's name, CRC-32 and sizes, so this pin fixes all payloads.
CD_OFFSET = 51132985
CD_SHA256 = "48416c52e0b9dad7562c3939ec35195e024a867e617afb35210e8b4cc1895de2"
# Whole-archive SHA-256: pinned after the first verified download. When empty,
# download.sh prints the digest and the pin above (central directory + per
# member CRC-32) is the binding check.
ZIP_SHA256 = "a6c3e4e5b22e959aef2d003d4b2112e18cdc45116af9ec49dd827b26d7c3df0c"

LICENSE_URL = "https://bbbc.broadinstitute.org/BBBC030"
LICENSE_SENTENCE = (
    "The BBBC030v1 image set are licensed under a Creative Commons "
    "Attribution 3.0 Unported License by Peter Horvath and Krisztián Koós"
)

WIDTH = 1376
HEIGHT = 1032
N_IMAGES = 60
IMAGE_NAMES = [f"images/cho{i:02d}.png" for i in range(1, N_IMAGES + 1)]
NAME_RE = re.compile(r"^images/cho(\d{2})\.png$")

PNG_SIG = b"\x89PNG\r\n\x1a\n"
MIN_DISTINCT = 32
MAX_MODAL_FRACTION = 0.5


class PNGError(ValueError):
    pass


# ---------------------------------------------------------------- PNG decode
def parse_png(data: bytes):
    """Return (width, height, colour_type, channels, idat_bytes) after strict
    chunk validation. Accepts bit depth 8, colour type 0 or 2, no interlace."""
    if data[:8] != PNG_SIG:
        raise PNGError("bad PNG signature")
    pos = 8
    ihdr = None
    idat = []
    idat_state = 0  # 0 before IDAT, 1 inside run, 2 after run
    seen_iend = False
    while pos < len(data):
        if pos + 12 > len(data):
            raise PNGError("truncated chunk header")
        (length,) = struct.unpack(">I", data[pos:pos + 4])
        ctype = data[pos + 4:pos + 8]
        body = data[pos + 8:pos + 8 + length]
        if len(body) != length or pos + 12 + length > len(data):
            raise PNGError("truncated chunk")
        (crc,) = struct.unpack(">I", data[pos + 8 + length:pos + 12 + length])
        if zlib.crc32(ctype + body) & 0xFFFFFFFF != crc:
            raise PNGError(f"CRC mismatch in {ctype!r}")
        pos += 12 + length
        if ihdr is None and ctype != b"IHDR":
            raise PNGError("first chunk is not IHDR")
        if ctype == b"IHDR":
            if ihdr is not None or length != 13:
                raise PNGError("bad IHDR")
            ihdr = struct.unpack(">IIBBBBB", body)
        elif ctype == b"IDAT":
            if idat_state == 2:
                raise PNGError("non-consecutive IDAT chunks")
            idat_state = 1
            idat.append(body)
        elif ctype == b"IEND":
            seen_iend = True
            if pos != len(data):
                raise PNGError("data after IEND")
            break
        else:
            if idat_state == 1:
                idat_state = 2
            if ctype in (b"PLTE", b"tRNS"):
                raise PNGError(f"unsupported chunk {ctype!r}")
            if not (ctype[0] & 0x20):  # critical chunk we do not know
                raise PNGError(f"unknown critical chunk {ctype!r}")
    if not seen_iend:
        raise PNGError("missing IEND")
    if not idat:
        raise PNGError("no IDAT")
    width, height, depth, colour, comp, filt, interlace = ihdr
    if depth != 8:
        raise PNGError(f"bit depth {depth} unsupported")
    if colour not in (0, 2):
        raise PNGError(f"colour type {colour} unsupported")
    if comp != 0 or filt != 0:
        raise PNGError("bad compression/filter method")
    if interlace != 0:
        raise PNGError("interlaced PNG unsupported")
    if width == 0 or height == 0:
        raise PNGError("zero dimension")
    channels = 1 if colour == 0 else 3
    return width, height, colour, channels, b"".join(idat)


def _add_rows(a: bytes, b: bytes) -> bytes:
    """Bytewise (a + b) mod 256 using SWAR on Python big integers."""
    n = len(a)
    m7 = int.from_bytes(b"\x7f" * n, "little")
    m8 = int.from_bytes(b"\x80" * n, "little")
    x = int.from_bytes(a, "little")
    y = int.from_bytes(b, "little")
    s = ((x & m7) + (y & m7)) ^ ((x ^ y) & m8)
    return s.to_bytes(n, "little")


def unfilter(raw: bytes, width: int, height: int, bpp: int) -> bytes:
    stride = width * bpp
    if len(raw) != height * (stride + 1):
        raise PNGError(f"inflated length {len(raw)} != {height * (stride + 1)}")
    out = bytearray(height * stride)
    prev = bytes(stride)
    for y in range(height):
        base = y * (stride + 1)
        ftype = raw[base]
        line = raw[base + 1:base + 1 + stride]
        if ftype == 0:
            cur = bytes(line)
        elif ftype == 2:
            cur = _add_rows(line, prev)
        elif ftype == 1:
            c = bytearray(line)
            for i in range(bpp, stride):
                c[i] = (c[i] + c[i - bpp]) & 0xFF
            cur = bytes(c)
        elif ftype == 3:
            c = bytearray(line)
            p = prev
            for i in range(bpp):
                c[i] = (c[i] + (p[i] >> 1)) & 0xFF
            for i in range(bpp, stride):
                c[i] = (c[i] + ((c[i - bpp] + p[i]) >> 1)) & 0xFF
            cur = bytes(c)
        elif ftype == 4:
            c = bytearray(line)
            p = prev
            for i in range(stride):
                a = c[i - bpp] if i >= bpp else 0
                b = p[i]
                cc = p[i - bpp] if i >= bpp else 0
                pa = abs(b - cc)
                pb = abs(a - cc)
                pc = abs(a + b - 2 * cc)
                if pa <= pb and pa <= pc:
                    pr = a
                elif pb <= pc:
                    pr = b
                else:
                    pr = cc
                c[i] = (c[i] + pr) & 0xFF
            cur = bytes(c)
        else:
            raise PNGError(f"bad filter type {ftype} in row {y}")
        out[y * stride:(y + 1) * stride] = cur
        prev = cur
    return bytes(out)


def decode_png(data: bytes):
    """Return (width, height, colour_type, channels, pixel_bytes)."""
    width, height, colour, channels, idat = parse_png(data)
    d = zlib.decompressobj()
    raw = d.decompress(idat)
    if not d.eof or d.unused_data:
        raise PNGError("IDAT zlib stream incomplete or with trailing data")
    return width, height, colour, channels, unfilter(raw, width, height, channels)


def gray_plane(width: int, height: int, colour: int, pixels: bytes) -> bytes:
    """Lossless single plane: grayscale as-is, or RGB with R==G==B asserted."""
    if colour == 0:
        return pixels
    r, g, b = pixels[0::3], pixels[1::3], pixels[2::3]
    if r != g or g != b:
        bad = next(i for i in range(len(g)) if not (r[i] == g[i] == b[i]))
        raise PNGError(f"R/G/B differ at pixel {bad} (row {bad // width}, col {bad % width})")
    return g


# ---------------------------------------------------------------- statistics
def plane_stats(plane: bytes) -> dict:
    # bytes.count per value runs in C
    counts = [plane.count(bytes([v])) for v in range(256)]
    n = len(plane)
    total = sum(v * c for v, c in enumerate(counts))
    mean = total / n
    var = sum(c * (v - mean) ** 2 for v, c in enumerate(counts)) / n
    present = [v for v in range(256) if counts[v]]
    modal = max(range(256), key=lambda v: (counts[v], -v))
    entropy = -sum((c / n) * math.log2(c / n) for c in counts if c)
    return {
        "min": present[0],
        "max": present[-1],
        "mean": round(mean, 6),
        "std": round(var ** 0.5, 6),
        "distinct_values": len(present),
        "modal_value": modal,
        "modal_fraction": round(counts[modal] / n, 6),
        "zero_fraction": round(counts[0] / n, 6),
        "saturated_fraction": round(counts[255] / n, 6),
        "order0_entropy_bits": round(entropy, 6),
    }


def degenerate_reason(stats: dict) -> str | None:
    if stats["min"] == stats["max"]:
        return "constant image"
    if stats["distinct_values"] < MIN_DISTINCT:
        return f"only {stats['distinct_values']} distinct values"
    if stats["modal_fraction"] > MAX_MODAL_FRACTION:
        return f"modal value fraction {stats['modal_fraction']}"
    return None


# ---------------------------------------------------------------- archive
def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def check_archive_pins(path: Path) -> None:
    size = path.stat().st_size
    if size != ZIP_SIZE:
        raise SystemExit(f"FATAL: {path.name} is {size} bytes, pinned {ZIP_SIZE}")
    with open(path, "rb") as f:
        f.seek(CD_OFFSET)
        cd = f.read()
    if hashlib.sha256(cd).hexdigest() != CD_SHA256:
        raise SystemExit("FATAL: central directory SHA-256 differs from the pin")
    if ZIP_SHA256:
        got = sha256_file(path)
        if got != ZIP_SHA256:
            raise SystemExit(f"FATAL: archive SHA-256 {got} != pinned {ZIP_SHA256}")


def image_members(zf: zipfile.ZipFile) -> list[zipfile.ZipInfo]:
    imgs = []
    for info in zf.infolist():
        name = info.filename
        if name.startswith("__MACOSX/") or name.endswith("/"):
            continue  # AppleDouble resource forks and directory entries
        if not NAME_RE.match(name):
            raise SystemExit(f"FATAL: unexpected archive member {name!r}")
        imgs.append(info)
    names = sorted(i.filename for i in imgs)
    if names != IMAGE_NAMES:
        raise SystemExit(f"FATAL: expected exactly {IMAGE_NAMES[0]}..{IMAGE_NAMES[-1]} ({N_IMAGES}), got {len(names)}")
    return sorted(imgs, key=lambda i: i.filename)


def cmd_check_license(path: Path) -> None:
    text = path.read_text("utf-8", errors="replace")
    text = re.sub(r"<script.*?</script>|<style.*?</style>", " ", text, flags=re.S)
    text = html.unescape(re.sub(r"<[^>]+>", " ", text))
    text = re.sub(r"\s+", " ", text)
    if LICENSE_SENTENCE not in text:
        raise SystemExit("FATAL: BBBC030 licence sentence not found on the landing page")
    if "60 Differential Interference Contrast (DIC) images of Chinese Hamster Ovary" not in text:
        raise SystemExit("FATAL: BBBC030 description not found on the landing page")
    print("license_check=ok (CC BY 3.0 Unported, Horvath & Koos)")


def cmd_check_zip(path: Path) -> None:
    check_archive_pins(path)
    with zipfile.ZipFile(path) as zf:
        imgs = image_members(zf)
        for info in imgs:
            data = zf.read(info)  # zipfile verifies CRC-32
            width, height, colour, channels, _ = parse_png(data)
            if (width, height) != (WIDTH, HEIGHT):
                raise SystemExit(f"FATAL: {info.filename} is {width}x{height}")
    print(f"zip_check=ok members={len(imgs)} size={ZIP_SIZE} sha256={sha256_file(path)}")


def cmd_build(data_root: Path) -> None:
    dl = data_root / "downloads" / DATASET_ID
    zpath = dl / ZIP_NAME
    check_archive_pins(zpath)
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    idx_dir = data_root / "index" / DATASET_ID
    flt_dir = data_root / "filtered" / DATASET_ID
    for d in (out_dir, idx_dir, flt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.bin"):
        old.unlink()
    rows, skipped, digests = [], [], set()
    with zipfile.ZipFile(zpath) as zf:
        for info in image_members(zf):
            stem = Path(info.filename).stem
            data = zf.read(info)
            try:
                width, height, colour, channels, pixels = decode_png(data)
                if (width, height) != (WIDTH, HEIGHT):
                    raise PNGError(f"geometry {width}x{height}")
                plane = gray_plane(width, height, colour, pixels)
            except PNGError as exc:
                skipped.append({"member": info.filename, "reason": str(exc)})
                print(f"skip {info.filename}: {exc}")
                continue
            stats = plane_stats(plane)
            reason = degenerate_reason(stats)
            if reason:
                raise SystemExit(f"FATAL: {info.filename} is degenerate: {reason}")
            digest = hashlib.sha256(plane).hexdigest()
            if digest in digests:
                raise SystemExit(f"FATAL: duplicate pixel payload {info.filename}")
            digests.add(digest)
            rel = Path("samples") / DATASET_ID / SERIES_ID / f"{stem}.bin"
            (data_root / rel).write_bytes(plane)
            row = {
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": rel.as_posix(),
                "numeric_kind": "uint",
                "bit_width": 8,
                "endianness": "little",
                "element_size_bytes": 1,
                "sample_size_bytes": len(plane),
                "value_count": len(plane),
                "sample_shape": [HEIGHT, WIDTH],
                "source_member": info.filename,
                "source_colour_type": colour,
                "source_member_crc32": f"{info.CRC:08x}",
                "sha256": digest,
                **stats,
            }
            rows.append(row)
            print(f"sample {stem} colour_type={colour} min={stats['min']} max={stats['max']} "
                  f"distinct={stats['distinct_values']} modal={stats['modal_value']}@{stats['modal_fraction']} "
                  f"sat0={stats['zero_fraction']} sat255={stats['saturated_fraction']}")
    if not rows:
        raise SystemExit("FATAL: no samples produced")
    with open(idx_dir / "samples.jsonl", "w") as f:
        for row in rows:
            f.write(json.dumps(row, sort_keys=True) + "\n")
    agg = hashlib.sha256("".join(f"{Path(r['sample_path']).name}\t{r['sha256']}\n" for r in rows).encode()).hexdigest()
    summary = {
        "dataset_id": DATASET_ID,
        "samples": len(rows),
        "skipped": skipped,
        "total_bytes": sum(r["sample_size_bytes"] for r in rows),
        "aggregate_sha256": agg,
        "max_modal_fraction": max(r["modal_fraction"] for r in rows),
        "max_zero_fraction": max(r["zero_fraction"] for r in rows),
        "max_saturated_fraction": max(r["saturated_fraction"] for r in rows),
        "colour_types": sorted({r["source_colour_type"] for r in rows}),
    }
    (flt_dir / "ingest_stats.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    print("summary " + json.dumps(summary, sort_keys=True))


def main(argv: list[str]) -> None:
    if len(argv) != 3:
        raise SystemExit(__doc__)
    cmd, arg = argv[1], Path(argv[2])
    if cmd == "check-license":
        cmd_check_license(arg)
    elif cmd == "check-zip":
        cmd_check_zip(arg)
    elif cmd == "build":
        cmd_build(arg)
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main(sys.argv)
