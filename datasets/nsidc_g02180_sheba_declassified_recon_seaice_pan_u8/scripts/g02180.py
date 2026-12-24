#!/usr/bin/env python3
"""NOAA@NSIDC G02180 SHEBA Reconnaissance Imagery subset GeoTIFFs -> raw uint8 images.

Pure standard library.  Subcommands:

  selftest         decode synthetic big-endian strip and tile TIFFs (incl. padded
                   edge tiles / padded last strip) with both decoders and check
                   that malformed variants are rejected
  plan             write a curl config for pinned files not yet complete
  check-downloads  size/structure/full-decode check of every pinned file and
                   write the sha256 ledger downloads/<id>/sha256.tsv
  build            decode every pinned file and emit one raw uint8 image each
  verify           re-decode with an independent row assembler, byte-compare
                   every sample, re-check index, value profiles, floors, manifest

TIFF facts this recipe relies on (probed 2026-12-24, all 37 files): header
'MM\\x00\\x2a' (big-endian), a single IFD placed after the pixel data (next IFD
offset 0), 8-bit, 1 sample, uncompressed, MinIsBlack.  34 files are tiled
(64x64 tiles, edge tiles padded to full 4096 bytes); 97aug25, 98jun24 and
98jun25 are stripped (13 or 14 rows per strip; 98jun24's last strip is padded
to a full strip).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import struct
import sys
import tomllib
from pathlib import Path

DATASET_ID = "nsidc_g02180_sheba_declassified_recon_seaice_pan_u8"
SERIES_ID = "sheba_recon_pan_grey_u8"
BASE_URL = "https://noaadata.apps.nsidc.org/NOAA/G02180/subset"
TIFF_MAGIC_BE = b"MM\x00\x2a"

# Tags observed in the 37 files.  Any other tag (predictor, colormap,
# extra samples, sub-IFDs, ...) is rejected rather than ignored.
ALLOWED_TAGS = {
    256, 257, 258, 259, 262, 273, 274, 277, 278, 279, 280, 281, 282, 283, 284,
    296, 305, 322, 323, 324, 325, 339, 33550, 33922, 34735, 34736, 34737,
}
TYPE_SIZES = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 7: 1, 11: 4, 12: 8, 16: 8}
TYPE_FMT = {1: "B", 3: "H", 4: "I", 11: "f", 12: "d", 16: "Q"}
MIN_DIM, MAX_DIM = 3000, 6000
# Value-profile policy shared by build and verify.
FILL_DROP_SHARE = 0.80     # a file whose most frequent code covers >= 80% is dropped (logged)
MIN_DISTINCT_CODES = 32    # fewer distinct codes in a kept image is fatal
MAX_PRIMARY_BYTES = 1_000_000_000


class RecipeError(RuntimeError):
    pass


def log(msg: str) -> None:
    print(msg, flush=True)


# ---------------------------------------------------------------- selection

def load_selection(recipe: Path) -> list[dict]:
    lines = (recipe / "selection.tsv").read_text(encoding="utf-8").splitlines()
    header = lines[0].split("\t")
    want = ["iso_date", "date_code", "filename", "size_bytes", "width", "height", "layout", "ifd_offset", "sha256"]
    if header != want:
        raise RecipeError(f"selection.tsv header {header} != {want}")
    out = []
    for line in lines[1:]:
        if not line.strip():
            continue
        f = dict(zip(header, line.split("\t")))
        if f["filename"] != f"{f['date_code']}_subset.tif":
            raise RecipeError(f"selection row filename mismatch: {line}")
        out.append({
            "iso_date": f["iso_date"],
            "date_code": f["date_code"],
            "filename": f["filename"],
            "size": int(f["size_bytes"]),
            "width": int(f["width"]),
            "height": int(f["height"]),
            "layout": f["layout"],
            "ifd_offset": int(f["ifd_offset"]),
            "sha256": "" if f["sha256"] == "-" else f["sha256"],
            "url": f"{BASE_URL}/{f['date_code']}/{f['filename']}",
        })
    if [e["iso_date"] for e in out] != sorted(e["iso_date"] for e in out):
        raise RecipeError("selection.tsv must be sorted by iso_date")
    if len({e["date_code"] for e in out}) != len(out):
        raise RecipeError("duplicate date in selection.tsv")
    return out


def file_path(downloads: Path, entry: dict) -> Path:
    return downloads / "files" / entry["filename"]


def sample_name(entry: dict) -> str:
    return f"{entry['iso_date']}_{entry['date_code']}_{entry['width']}x{entry['height']}.u8"


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# ---------------------------------------------------------------- TIFF IFD

def parse_ifd(data: bytes) -> dict:
    """Parse and validate the single big-endian IFD.  Returns a layout dict."""
    size = len(data)
    if size < 16 or data[:4] != TIFF_MAGIC_BE:
        raise RecipeError(f"not a big-endian classic TIFF (header {data[:4]!r})")
    ifd = struct.unpack(">I", data[4:8])[0]
    if ifd < 8 or ifd + 2 > size:
        raise RecipeError(f"IFD offset {ifd} outside file of {size} bytes")
    n = struct.unpack(">H", data[ifd:ifd + 2])[0]
    end = ifd + 2 + 12 * n + 4
    if n == 0 or end > size:
        raise RecipeError(f"IFD with {n} entries overruns file")
    tags: dict[int, tuple[int, tuple]] = {}
    last = -1
    for i in range(n):
        p = ifd + 2 + 12 * i
        tag, typ, cnt = struct.unpack(">HHI", data[p:p + 8])
        if tag <= last:
            raise RecipeError(f"IFD tags not ascending at tag {tag}")
        last = tag
        if tag not in ALLOWED_TAGS:
            raise RecipeError(f"unexpected TIFF tag {tag}")
        if typ not in TYPE_SIZES:
            raise RecipeError(f"tag {tag}: unsupported field type {typ}")
        nbytes = TYPE_SIZES[typ] * cnt
        if nbytes <= 4:
            raw = data[p + 8:p + 8 + nbytes]
        else:
            off = struct.unpack(">I", data[p + 8:p + 12])[0]
            if off + nbytes > size:
                raise RecipeError(f"tag {tag}: value array overruns file")
            raw = data[off:off + nbytes]
        if typ in (2, 7):
            val: tuple = (raw,)
        elif typ == 5:
            val = struct.unpack(f">{2 * cnt}I", raw)
        else:
            val = struct.unpack(f">{cnt}{TYPE_FMT[typ]}", raw)
        tags[tag] = (typ, val)
    nxt = struct.unpack(">I", data[end - 4:end])[0]
    if nxt != 0:
        raise RecipeError(f"more than one IFD (next IFD offset {nxt})")

    def scalar(tag: int, default=None):
        if tag not in tags:
            if default is None:
                raise RecipeError(f"missing required tag {tag}")
            return default
        typ, val = tags[tag]
        if typ not in (3, 4) or len(val) != 1:
            raise RecipeError(f"tag {tag}: expected one SHORT/LONG, got type {typ} count {len(val)}")
        return val[0]

    def ints(tag: int) -> tuple:
        typ, val = tags[tag]
        if typ not in (3, 4):
            raise RecipeError(f"tag {tag}: expected SHORT or LONG array, got type {typ}")
        return val

    width, height = scalar(256), scalar(257)
    if not (MIN_DIM <= width <= MAX_DIM and MIN_DIM <= height <= MAX_DIM):
        raise RecipeError(f"image size {width}x{height} outside {MIN_DIM}..{MAX_DIM}")
    bps = ints(258) if 258 in tags else ()
    if bps != (8,):
        raise RecipeError(f"BitsPerSample {bps} != (8,)")
    checks = {259: ("Compression", 1, None), 262: ("PhotometricInterpretation", 1, None),
              277: ("SamplesPerPixel", 1, 1), 284: ("PlanarConfiguration", 1, 1),
              274: ("Orientation", 1, 1), 339: ("SampleFormat", 1, 1)}
    for tag, (name, want, default) in checks.items():
        got = scalar(tag, default)
        if got != want:
            raise RecipeError(f"{name} {got} != {want}")

    striped = 273 in tags or 279 in tags or 278 in tags
    tiled = any(t in tags for t in (322, 323, 324, 325))
    if striped == tiled:
        raise RecipeError("file must be exactly one of stripped or tiled")
    blocks: list[tuple[int, int, int]] = []   # (offset, bytecount, needed bytes per block row)
    if striped:
        rps = scalar(278, height)
        offsets, counts = ints(273), ints(279)
        nstrips = math.ceil(height / rps)
        if len(offsets) != nstrips or len(counts) != nstrips:
            raise RecipeError(f"strip count {len(offsets)}/{len(counts)} != ceil({height}/{rps})")
        for i, (o, c) in enumerate(zip(offsets, counts)):
            rows = min(rps, height - i * rps)
            if c != rows * width and not (i == nstrips - 1 and c == rps * width):
                raise RecipeError(f"strip {i}: byte count {c} != {rows}x{width}")
            blocks.append((o, c, rows * width))
        layout = {"kind": "strip", "rows_per_strip": rps, "offsets": offsets, "counts": counts, "label": f"strip{rps}"}
    else:
        tw, tl = scalar(322), scalar(323)
        if tw % 16 or tl % 16 or tw <= 0 or tl <= 0:
            raise RecipeError(f"tile size {tw}x{tl} not a positive multiple of 16")
        offsets, counts = ints(324), ints(325)
        across, down = math.ceil(width / tw), math.ceil(height / tl)
        if len(offsets) != across * down or len(counts) != across * down:
            raise RecipeError(f"tile count {len(offsets)} != {across}x{down}")
        for o, c in zip(offsets, counts):
            if c != tw * tl:
                raise RecipeError(f"tile byte count {c} != {tw}x{tl}")
            blocks.append((o, c, c))
        layout = {"kind": "tile", "tile_width": tw, "tile_length": tl, "across": across, "down": down,
                  "offsets": offsets, "counts": counts, "label": f"tile{tw}x{tl}"}
    # every block inside the file, after the header, and no two blocks overlapping
    prev_end = 8
    for o, c, _ in sorted(blocks):
        if o < prev_end or o + c > size:
            raise RecipeError(f"data block at {o}+{c} overlaps another block or the file bounds")
        prev_end = o + c
        if o < end and ifd < o + c:
            raise RecipeError("IFD overlaps pixel data")

    def doubles(tag: int):
        if tag not in tags:
            return None
        typ, val = tags[tag]
        return list(val) if typ == 12 else None

    software = tags.get(305, (2, (b"",)))[1][0]
    layout.update({
        "width": width,
        "height": height,
        "ifd_offset": ifd,
        "min_sample_value_tag": scalar(280, -1) if 280 in tags else None,
        "max_sample_value_tag": scalar(281, -1) if 281 in tags else None,
        "model_pixel_scale": doubles(33550),
        "model_tiepoint": doubles(33922),
        "software": software.rstrip(b"\x00").decode("latin-1") if isinstance(software, bytes) else "",
        "has_geokeys": 34735 in tags,
    })
    return layout


# ---------------------------------------------------------------- decoders

def decode_build(data: bytes, lay: dict) -> bytes:
    """Block-major assembler: walk strips/tiles in storage order and scatter."""
    width, height = lay["width"], lay["height"]
    if lay["kind"] == "strip":
        rps = lay["rows_per_strip"]
        parts = []
        for i, o in enumerate(lay["offsets"]):
            rows = min(rps, height - i * rps)
            parts.append(data[o:o + rows * width])
        out = b"".join(parts)
    else:
        tw, tl, across = lay["tile_width"], lay["tile_length"], lay["across"]
        buf = bytearray(width * height)
        mv = memoryview(data)
        for idx, o in enumerate(lay["offsets"]):
            ty, tx = divmod(idx, across)
            x0, y0 = tx * tw, ty * tl
            cols = min(tw, width - x0)
            rows = min(tl, height - y0)
            for r in range(rows):
                dst = (y0 + r) * width + x0
                src = o + r * tw
                buf[dst:dst + cols] = mv[src:src + cols]
        out = bytes(buf)
    if len(out) != width * height:
        raise RecipeError(f"decoded {len(out)} bytes != {width}x{height}")
    return out


def iter_rows_verify(data: bytes, lay: dict):
    """Row-major assembler (independent of decode_build): yield each image row."""
    width, height = lay["width"], lay["height"]
    if lay["kind"] == "strip":
        rps = lay["rows_per_strip"]
        offs = lay["offsets"]
        for y in range(height):
            s, r = divmod(y, rps)
            start = offs[s] + r * width
            yield data[start:start + width]
    else:
        tw, tl, across = lay["tile_width"], lay["tile_length"], lay["across"]
        offs = lay["offsets"]
        last_cols = width - (across - 1) * tw
        for y in range(height):
            ty, r = divmod(y, tl)
            base = ty * across
            pieces = [data[offs[base + tx] + r * tw: offs[base + tx] + r * tw + tw] for tx in range(across - 1)]
            o = offs[base + across - 1] + r * tw
            pieces.append(data[o:o + last_cols])
            row = b"".join(pieces)
            if len(row) != width:
                raise RecipeError(f"row {y}: {len(row)} bytes != {width}")
            yield row


def value_profile(img: bytes) -> dict:
    n = len(img)
    hist = [img.count(bytes((v,))) for v in range(256)]
    if sum(hist) != n:
        raise RecipeError("histogram does not sum to pixel count")
    used = [v for v in range(256) if hist[v]]
    top = max(range(256), key=lambda v: (hist[v], -v))
    h0 = -sum((c / n) * math.log2(c / n) for c in hist if c)
    return {
        "min": used[0],
        "max": used[-1],
        "distinct": len(used),
        "top_value": top,
        "top_share": round(hist[top] / n, 6),
        "frac_0": round(hist[0] / n, 6),
        "frac_254": round(hist[254] / n, 6),
        "frac_255": round(hist[255] / n, 6),
        "entropy_bits": round(h0, 4),
        "hist": hist,
    }


def keep_decision(profile: dict) -> str:
    """'' if kept, else the drop reason.  Shared by build and verify."""
    if profile["top_share"] >= FILL_DROP_SHARE:
        return f"top code {profile['top_value']} covers {profile['top_share']:.3f} >= {FILL_DROP_SHARE}"
    return ""


def check_entry_layout(entry: dict, lay: dict, size: int) -> None:
    if size != entry["size"]:
        raise RecipeError(f"{entry['filename']}: size {size} != pinned {entry['size']}")
    got = (lay["width"], lay["height"], lay["label"], lay["ifd_offset"])
    want = (entry["width"], entry["height"], entry["layout"], entry["ifd_offset"])
    if got != want:
        raise RecipeError(f"{entry['filename']}: layout {got} != pinned {want}")


# ---------------------------------------------------------------- selftest

def make_tiff(width: int, height: int, pixels: bytes, kind: str, block: int, *,
              pad_last_strip: bool = False, compression: int = 1, bps: int = 8,
              magic: bytes = TIFF_MAGIC_BE, extra_tag: tuple | None = None) -> bytes:
    """Build a minimal big-endian TIFF with the IFD after the pixel data."""
    body = bytearray()
    offsets, counts = [], []
    if kind == "strip":
        n = math.ceil(height / block)
        for i in range(n):
            rows = min(block, height - i * block)
            chunk = pixels[i * block * width:(i * block + rows) * width]
            if pad_last_strip and i == n - 1:
                chunk = chunk + bytes([7]) * ((block - rows) * width)
            offsets.append(8 + len(body))
            counts.append(len(chunk))
            body += chunk
    else:
        across, down = math.ceil(width / block), math.ceil(height / block)
        for ty in range(down):
            for tx in range(across):
                tile = bytearray([9]) * (block * block)  # padding value 9
                for r in range(block):
                    y = ty * block + r
                    if y >= height:
                        break
                    x0 = tx * block
                    cols = min(block, width - x0)
                    tile[r * block:r * block + cols] = pixels[y * width + x0:y * width + x0 + cols]
                offsets.append(8 + len(body))
                counts.append(len(tile))
                body += tile
    entries = []
    arrays = bytearray()
    ifd_off = 8 + len(body)
    if ifd_off % 2:
        body += b"\x00"
        ifd_off += 1
    entries_spec = [(256, 3, [width]), (257, 3, [height]), (258, 3, [bps]), (259, 3, [compression]),
                    (262, 3, [1]), (277, 3, [1]), (284, 3, [1])]
    if kind == "strip":
        entries_spec += [(273, 4, offsets), (278, 3, [block]), (279, 4, counts)]
    else:
        entries_spec += [(322, 3, [block]), (323, 3, [block]), (324, 4, offsets), (325, 4, counts)]
    entries_spec.append((33550, 12, [1.0056, 1.0056, 0.0]))
    if extra_tag:
        entries_spec.append(extra_tag)
    entries_spec.sort()
    n = len(entries_spec)
    array_base = ifd_off + 2 + 12 * n + 4
    for tag, typ, vals in entries_spec:
        raw = struct.pack(f">{len(vals)}{TYPE_FMT[typ]}", *vals)
        if len(raw) <= 4:
            entries.append(struct.pack(">HHI", tag, typ, len(vals)) + raw.ljust(4, b"\x00"))
        else:
            entries.append(struct.pack(">HHII", tag, typ, len(vals), array_base + len(arrays)))
            arrays += raw
    return magic + struct.pack(">I", ifd_off) + bytes(body) + struct.pack(">H", n) + b"".join(entries) + b"\x00" * 4 + bytes(arrays)


def cmd_selftest(_args=None) -> None:
    import random
    rng = random.Random(2180)
    cases = [(3001, 3003, "tile", 64, False), (3000, 3017, "strip", 13, False), (3001, 3005, "strip", 13, True),
             (3072, 3072, "tile", 64, False)]
    for w, h, kind, block, pad in cases:
        pixels = bytes(rng.randrange(256) for _ in range(w * 37)) * (h // 37) + bytes(rng.randrange(256) for _ in range(w * (h % 37)))
        assert len(pixels) == w * h
        blob = make_tiff(w, h, pixels, kind, block, pad_last_strip=pad)
        lay = parse_ifd(blob)
        a = decode_build(blob, lay)
        b = b"".join(iter_rows_verify(blob, lay))
        if a != pixels or b != pixels:
            raise RecipeError(f"selftest decode mismatch for {kind} {w}x{h} pad={pad}")
    w, h = 3000, 3000
    pixels = bytes(w * h)
    bad = {
        "little-endian": dict(magic=b"II\x2a\x00"),
        "compressed": dict(compression=5),
        "16-bit": dict(bps=16),
        "predictor tag": dict(extra_tag=(317, 3, [2])),
    }
    for name, kw in bad.items():
        blob = make_tiff(w, h, pixels, "tile", 64, **kw)
        try:
            parse_ifd(blob)
        except RecipeError:
            continue
        raise RecipeError(f"selftest: {name} TIFF was not rejected")
    good = make_tiff(w, h, pixels, "strip", 13)
    try:  # truncated file must be rejected
        parse_ifd(good[:len(good) - 40])
    except (RecipeError, struct.error):
        pass
    else:
        raise RecipeError("selftest: truncated TIFF was not rejected")
    prof = value_profile(bytes([0]) * 900 + bytes(range(100)))
    if prof["top_value"] != 0 or prof["distinct"] != 100 or keep_decision(prof) == "":
        raise RecipeError("selftest: value profile / drop rule wrong")
    log("selftest ok: strip/tile big-endian TIFF decoders agree on synthetic inputs; malformed variants rejected")


# ---------------------------------------------------------------- plan / check

def cmd_plan(args) -> None:
    downloads = Path(args.downloads)
    (downloads / "files").mkdir(parents=True, exist_ok=True)
    selection = load_selection(Path(args.recipe))
    lines, finalized = [], 0
    for entry in selection:
        final = file_path(downloads, entry)
        part = final.with_name(final.name + ".part")
        if final.exists():
            if final.stat().st_size == entry["size"]:
                continue
            log(f"removing wrong-size {final.name} ({final.stat().st_size} != {entry['size']})")
            final.unlink()
        if part.exists():
            size = part.stat().st_size
            if size == entry["size"]:
                with part.open("rb") as fh:
                    head = fh.read(4)
                if head != TIFF_MAGIC_BE:
                    log(f"removing non-TIFF payload {part.name}")
                    part.unlink()
                else:
                    part.rename(final)
                    finalized += 1
                    continue
            elif size > entry["size"]:
                log(f"removing oversized {part.name} ({size} > {entry['size']})")
                part.unlink()
        lines.append(f'url = "{entry["url"]}"\noutput = "{part}"\n')
    Path(args.config).write_text("".join(lines), encoding="utf-8")
    log(f"plan: pinned={len(selection)} finalized_now={finalized} pending={len(lines)}")


def cmd_check_downloads(args) -> None:
    downloads = Path(args.downloads)
    selection = load_selection(Path(args.recipe))
    ledger = ["filename\tsize_bytes\tsha256"]
    for entry in selection:
        path = file_path(downloads, entry)
        if not path.is_file():
            raise RecipeError(f"missing download {path}")
        data = path.read_bytes()
        digest = sha256_bytes(data)
        if entry["sha256"] and digest != entry["sha256"]:
            path.unlink()
            raise RecipeError(f"{entry['filename']}: sha256 {digest} != pinned {entry['sha256']} (file removed)")
        try:
            lay = parse_ifd(data)
            check_entry_layout(entry, lay, len(data))
            img = decode_build(data, lay)
        except RecipeError as exc:
            path.unlink()
            raise RecipeError(f"{entry['filename']}: invalid payload ({exc}); file removed") from exc
        if img.count(img[:1]) == len(img):
            raise RecipeError(f"{entry['filename']}: constant image")
        ledger.append(f"{entry['filename']}\t{len(data)}\t{digest}")
        log(f"ok {entry['filename']} {lay['width']}x{lay['height']} {lay['label']} sha256={digest}")
    (downloads / "sha256.tsv").write_text("\n".join(ledger) + "\n", encoding="utf-8")
    log(f"check-downloads: {len(selection)} files valid; ledger written")


def load_ledger(downloads: Path) -> dict[str, tuple[int, str]]:
    path = downloads / "sha256.tsv"
    if not path.is_file():
        raise RecipeError(f"missing download ledger {path}; run download.sh")
    out = {}
    for line in path.read_text(encoding="utf-8").splitlines()[1:]:
        name, size, digest = line.split("\t")
        out[name] = (int(size), digest)
    return out


def load_source(downloads: Path, entry: dict, ledger: dict) -> tuple[bytes, str]:
    path = file_path(downloads, entry)
    if not path.is_file():
        raise RecipeError(f"missing download {path}")
    data = path.read_bytes()
    digest = sha256_bytes(data)
    if entry["filename"] not in ledger or ledger[entry["filename"]] != (len(data), digest):
        raise RecipeError(f"{entry['filename']}: size/sha256 disagree with download ledger")
    if entry["sha256"] and digest != entry["sha256"]:
        raise RecipeError(f"{entry['filename']}: sha256 != pinned")
    return data, digest


def index_row(entry: dict, lay: dict, prof: dict, src_digest: str, sample_digest: str) -> dict:
    n = lay["width"] * lay["height"]
    return {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{sample_name(entry)}",
        "numeric_kind": "uint",
        "bit_width": 8,
        "endianness": "little",
        "element_size_bytes": 1,
        "sample_size_bytes": n,
        "value_count": n,
        "sample_shape": [lay["height"], lay["width"]],
        "sample_axes": ["row", "col"],
        "acquisition_date": entry["iso_date"],
        "source_file": f"subset/{entry['date_code']}/{entry['filename']}",
        "source_sha256": src_digest,
        "source_layout": lay["label"],
        "min_sample_value_tag": lay["min_sample_value_tag"],
        "max_sample_value_tag": lay["max_sample_value_tag"],
        "model_pixel_scale": lay["model_pixel_scale"],
        "model_tiepoint": lay["model_tiepoint"],
        "min": prof["min"],
        "max": prof["max"],
        "distinct_codes": prof["distinct"],
        "top_value": prof["top_value"],
        "top_share": prof["top_share"],
        "frac_0": prof["frac_0"],
        "frac_254": prof["frac_254"],
        "frac_255": prof["frac_255"],
        "entropy_bits": prof["entropy_bits"],
        "sample_sha256": sample_digest,
    }


# ---------------------------------------------------------------- build

def cmd_build(args) -> None:
    recipe, downloads, root = Path(args.recipe), Path(args.downloads), Path(args.data_root)
    selection = load_selection(recipe)
    ledger = load_ledger(downloads)
    out_dir = root / "samples" / DATASET_ID / SERIES_ID
    idx_dir = root / "index" / DATASET_ID
    flt_dir = root / "filtered" / DATASET_ID
    for d in (out_dir, idx_dir, flt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.u8"):
        old.unlink()
    rows, dropped, profiles = [], [], []
    for entry in selection:
        data, src_digest = load_source(downloads, entry, ledger)
        lay = parse_ifd(data)
        check_entry_layout(entry, lay, len(data))
        img = decode_build(data, lay)
        prof = value_profile(img)
        reason = keep_decision(prof)
        summary = {k: v for k, v in prof.items() if k != "hist"}
        summary.update({"date": entry["iso_date"], "file": entry["filename"], "layout": lay["label"],
                        "width": lay["width"], "height": lay["height"], "dropped": reason})
        profiles.append(summary)
        log(f"{entry['date_code']} {lay['width']}x{lay['height']} {lay['label']:>9} min={prof['min']} max={prof['max']} "
            f"distinct={prof['distinct']} H0={prof['entropy_bits']} top={prof['top_value']}@{prof['top_share']:.3f} "
            f"f0={prof['frac_0']:.3f} f254={prof['frac_254']:.3f} f255={prof['frac_255']:.3f}"
            + (f" DROPPED ({reason})" if reason else ""))
        if reason:
            dropped.append({"file": entry["filename"], "reason": reason})
            continue
        if prof["distinct"] < MIN_DISTINCT_CODES:
            raise RecipeError(f"{entry['filename']}: only {prof['distinct']} distinct codes")
        sample = out_dir / sample_name(entry)
        tmp = sample.with_name(sample.name + ".tmp")
        tmp.write_bytes(img)
        os.replace(tmp, sample)
        rows.append(index_row(entry, lay, prof, src_digest, sha256_bytes(img)))
    if len({r["sample_sha256"] for r in rows}) != len(rows):
        raise RecipeError("two emitted images are byte-identical")
    total = sum(r["sample_size_bytes"] for r in rows)
    if total > MAX_PRIMARY_BYTES:
        raise RecipeError(f"primary bytes {total} exceed cap")
    with (idx_dir / "samples.jsonl").open("w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    stats = {"dataset_id": DATASET_ID, "pinned_files": len(selection), "emitted": len(rows),
             "dropped": dropped, "total_values": total, "fill_drop_share": FILL_DROP_SHARE,
             "per_file": profiles}
    (flt_dir / "ingest_stats.json").write_text(json.dumps(stats, indent=1) + "\n", encoding="utf-8")
    vc = sorted(r["value_count"] for r in rows)
    log(f"build: emitted={len(rows)} dropped={len(dropped)} total_values={total} "
        f"median={vc[len(vc) // 2] if vc else 0} min={vc[0] if vc else 0} max={vc[-1] if vc else 0}")


# ---------------------------------------------------------------- verify

def cmd_verify(args) -> None:
    recipe, downloads, root = Path(args.recipe), Path(args.downloads), Path(args.data_root)
    selection = load_selection(recipe)
    ledger = load_ledger(downloads)
    manifest = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or manifest["dataset_id"] != DATASET_ID:
        raise RecipeError("manifest series/dataset id mismatch")
    series = series[0]
    idx_path = root / "index" / DATASET_ID / "samples.jsonl"
    index = [json.loads(line) for line in idx_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    by_path = {r["sample_path"]: r for r in index}
    if len(by_path) != len(index):
        raise RecipeError("duplicate sample_path in index")
    out_dir = root / "samples" / DATASET_ID / SERIES_ID
    on_disk = {f"samples/{DATASET_ID}/{SERIES_ID}/{p.name}" for p in out_dir.iterdir()}
    expected_paths, seen_digests = [], set()
    for entry in selection:
        data, src_digest = load_source(downloads, entry, ledger)
        lay = parse_ifd(data)
        check_entry_layout(entry, lay, len(data))
        # independent row-major assembly, streamed and hashed row by row
        h = hashlib.sha256()
        hist = [0] * 256
        rows_seen = 0
        acc = bytearray()
        for row in iter_rows_verify(data, lay):
            h.update(row)
            acc += row
            rows_seen += 1
            if len(acc) >= 1 << 22:
                for v in range(256):
                    hist[v] += acc.count(v)
                acc.clear()
        for v in range(256):
            hist[v] += acc.count(v)
        n = lay["width"] * lay["height"]
        if rows_seen != lay["height"] or sum(hist) != n:
            raise RecipeError(f"{entry['filename']}: row assembly incomplete")
        top = max(range(256), key=lambda v: (hist[v], -v))
        prof = {"top_value": top, "top_share": round(hist[top] / n, 6)}
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{sample_name(entry)}"
        reason = keep_decision(prof)
        if reason:
            if rel in by_path or rel in on_disk:
                raise RecipeError(f"{entry['filename']}: should have been dropped ({reason}) but is emitted")
            log(f"verify: {entry['date_code']} dropped as expected ({reason})")
            continue
        expected_paths.append(rel)
        row = by_path.get(rel)
        if row is None:
            raise RecipeError(f"{rel}: missing from index")
        sample = root / rel
        sdata = sample.read_bytes()
        digest = h.hexdigest()
        if sha256_bytes(sdata) != digest or len(sdata) != n:
            raise RecipeError(f"{rel}: sample bytes differ from independent re-decode")
        if digest in seen_digests:
            raise RecipeError(f"{rel}: byte-identical to another sample")
        seen_digests.add(digest)
        used = [v for v in range(256) if hist[v]]
        if len(used) < MIN_DISTINCT_CODES:
            raise RecipeError(f"{rel}: only {len(used)} distinct codes (degenerate)")
        want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 8,
                "endianness": "little", "element_size_bytes": 1, "sample_size_bytes": n, "value_count": n,
                "sample_sha256": digest, "source_sha256": src_digest, "min": used[0], "max": used[-1],
                "distinct_codes": len(used), "top_value": top, "top_share": prof["top_share"]}
        for k, v in want.items():
            if row.get(k) != v:
                raise RecipeError(f"{rel}: index field {k}={row.get(k)!r} != recomputed {v!r}")
        log(f"verify ok {entry['date_code']} {lay['width']}x{lay['height']} distinct={len(used)} top={top}@{prof['top_share']:.3f}")
    if [r["sample_path"] for r in index] != expected_paths:
        raise RecipeError("index rows do not match the expected kept files in selection order")
    if on_disk != set(expected_paths):
        raise RecipeError(f"stray or missing sample files: {sorted(on_disk ^ set(expected_paths))[:5]}")
    total = sum(r["sample_size_bytes"] for r in index)
    vc = sorted(r["value_count"] for r in index)
    median = (vc[len(vc) // 2] if len(vc) % 2 else (vc[len(vc) // 2 - 1] + vc[len(vc) // 2]) / 2) if vc else 0
    if not index or total < 100_000 or median < 1000:
        raise RecipeError(f"below floor: samples={len(index)} total={total} median={median}")
    if total > MAX_PRIMARY_BYTES:
        raise RecipeError(f"primary bytes {total} exceed cap")
    if series["sample_count"] != len(index) or series["total_size_bytes"] != total:
        raise RecipeError(f"manifest sample_count/total_size_bytes {series['sample_count']}/{series['total_size_bytes']} "
                          f"!= realized {len(index)}/{total}")
    log(f"verify: {len(index)} samples, {total} values, median {median}; all byte-identical to independent re-decode")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    p = sub.add_parser("plan")
    p.add_argument("--recipe", required=True)
    p.add_argument("--downloads", required=True)
    p.add_argument("--config", required=True)
    p = sub.add_parser("check-downloads")
    p.add_argument("--recipe", required=True)
    p.add_argument("--downloads", required=True)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--recipe", required=True)
        p.add_argument("--downloads", required=True)
        p.add_argument("--data-root", required=True)
    args = ap.parse_args()
    fn = {"selftest": cmd_selftest, "plan": cmd_plan, "check-downloads": cmd_check_downloads,
          "build": cmd_build, "verify": cmd_verify}[args.cmd]
    try:
        fn(args)
    except RecipeError as exc:
        print(f"FATAL: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
