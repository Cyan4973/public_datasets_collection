#!/usr/bin/env python3
"""MouseLight default.0.tif (Horta 2-D low-resolution octree level) decoder.

Pure standard library. Subcommands:
  selftest                      synthetic-TIFF parser tests
  check-file  FILE ROW-DATE     validate one downloaded TIFF against sources.tsv
  build                         emit one little-endian uint16 volume per brain
  verify                        independently re-derive and check the output
  discover  LISTDIR             summarize discover.sh probes (documentation)
"""

from __future__ import annotations

import argparse
import collections
import hashlib
import io
import json
import os
import struct
import sys
import tempfile
import tomllib
from array import array
from pathlib import Path

DATASET_ID = "janelia_mouselight_wholebrain_2p_lowres_volume_u16"
SERIES_ID = "mouselight_ch0_lowres_volume_u16"
EXPECTED_SAMPLES = 10
EXPECTED_VALUES = 349_614_080
EXPECTED_BYTES = 699_228_160
EXPECTED_SOURCE_BYTES = 699_636_864

TYPE_SIZES = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4, 10: 8, 11: 4, 12: 8, 16: 8}
INT_FORMATS = {1: "B", 3: "H", 4: "I", 16: "Q"}
MiB = 1024 * 1024
ETAG_PART_SIZES = [8 * MiB, 5 * MiB, 16 * MiB, 15 * MiB, 32 * MiB, 64 * MiB, 100 * MiB, 128 * MiB]

# Era/baseline acceptance band (see README): nonzero 1st percentile of the volume.
BASELINE_P01_RANGE = (8_000, 15_000)
NONZERO_P50_RANGE = (10_000, 30_000)


class TiffError(ValueError):
    pass


# --------------------------------------------------------------------------
# Build-side TIFF reader (classic little-endian TIFF, chained IFDs)
# --------------------------------------------------------------------------

def read_ifd(fh, offset: int, file_size: int) -> tuple[dict[int, list[int]], int]:
    if offset < 8 or offset + 2 > file_size:
        raise TiffError(f"IFD offset {offset} out of range")
    fh.seek(offset)
    (count,) = struct.unpack("<H", fh.read(2))
    if count == 0 or offset + 2 + 12 * count + 4 > file_size:
        raise TiffError(f"bad IFD entry count {count} at {offset}")
    raw = fh.read(12 * count + 4)
    tags: dict[int, list[int]] = {}
    for i in range(count):
        tag, typ, cnt, val = struct.unpack_from("<HHII", raw, 12 * i)
        if typ not in TYPE_SIZES:
            raise TiffError(f"tag {tag}: unknown type {typ}")
        size = TYPE_SIZES[typ] * cnt
        if typ not in INT_FORMATS:
            continue  # rationals/ASCII are not needed for decoding
        if size <= 4:
            data = raw[12 * i + 8: 12 * i + 8 + size]
        else:
            if val + size > file_size:
                raise TiffError(f"tag {tag}: value array out of range")
            here = fh.tell()
            fh.seek(val)
            data = fh.read(size)
            fh.seek(here)
        tags[tag] = list(struct.unpack("<%d%s" % (cnt, INT_FORMATS[typ]), data))
    (next_offset,) = struct.unpack_from("<I", raw, 12 * count)
    return tags, next_offset


def one(tags: dict[int, list[int]], tag: int, default: int | None = None) -> int | None:
    values = tags.get(tag)
    if values is None:
        return default
    if len(values) != 1:
        raise TiffError(f"tag {tag}: expected one value, got {len(values)}")
    return values[0]


def parse_pages(path: Path) -> dict:
    """Walk every IFD, assert the uint16 single-sample uncompressed layout and
    return per-page strip lists. Raises TiffError on anything unexpected."""
    file_size = path.stat().st_size
    with path.open("rb") as fh:
        header = fh.read(8)
        if len(header) != 8 or header[:2] != b"II":
            raise TiffError("not a little-endian (II) TIFF")
        magic, first = struct.unpack("<HI", header[2:])
        if magic != 42:
            raise TiffError(f"TIFF magic {magic} (BigTIFF or not TIFF)")
        pages = []
        seen = set()
        offset = first
        width = height = None
        while offset:
            if offset in seen:
                raise TiffError("IFD loop")
            seen.add(offset)
            tags, nxt = read_ifd(fh, offset, file_size)
            w, h = one(tags, 256), one(tags, 257)
            if not w or not h:
                raise TiffError("missing ImageWidth/ImageLength")
            bps = tags.get(258)
            if bps != [16]:
                raise TiffError(f"BitsPerSample {bps} != [16]")
            if one(tags, 277, 1) != 1:
                raise TiffError(f"SamplesPerPixel {one(tags, 277, 1)} != 1")
            if one(tags, 259, 1) != 1:
                raise TiffError(f"Compression {one(tags, 259, 1)} != 1")
            if one(tags, 284, 1) != 1:
                raise TiffError(f"PlanarConfiguration {one(tags, 284, 1)} != 1")
            if one(tags, 317, 1) != 1:
                raise TiffError(f"Predictor {one(tags, 317, 1)} != 1")
            if one(tags, 339, 1) != 1:
                raise TiffError(f"SampleFormat {one(tags, 339, 1)} != 1 (unsigned)")
            if one(tags, 262) != 1:
                raise TiffError(f"PhotometricInterpretation {one(tags, 262)} != 1 (BlackIsZero)")
            if one(tags, 266, 1) != 1:
                raise TiffError(f"FillOrder {one(tags, 266, 1)} != 1")
            if 322 in tags or 323 in tags:
                raise TiffError("tiled TIFF not supported")
            if width is None:
                width, height = w, h
            elif (w, h) != (width, height):
                raise TiffError(f"page {len(pages)}: size {w}x{h} != {width}x{height}")
            offsets, counts = tags.get(273), tags.get(279)
            if not offsets or not counts or len(offsets) != len(counts):
                raise TiffError("StripOffsets/StripByteCounts missing or mismatched")
            rps = one(tags, 278, h)
            rps = min(rps, h)
            expected_strips = (h + rps - 1) // rps
            if len(offsets) != expected_strips:
                raise TiffError(f"{len(offsets)} strips, expected {expected_strips} for RowsPerStrip {rps}")
            for k, (o, c) in enumerate(zip(offsets, counts)):
                rows = min(rps, h - k * rps)
                if c != rows * w * 2:
                    raise TiffError(f"strip {k}: {c} bytes, expected {rows * w * 2}")
                if o + c > file_size:
                    raise TiffError(f"strip {k} out of range")
            pages.append({"strips": list(zip(offsets, counts)), "page_number": tags.get(297)})
            offset = nxt
    if not pages:
        raise TiffError("no pages")
    n = len(pages)
    for i, page in enumerate(pages):
        pn = page["page_number"]
        if pn is not None and pn != [i, n]:
            raise TiffError(f"page {i}: PageNumber {pn} != [{i}, {n}]")
    return {"width": width, "height": height, "pages": pages}


def iter_volume_chunks(path: Path, layout: dict):
    """Yield raw little-endian uint16 bytes page by page (z), rows (y), x."""
    with path.open("rb") as fh:
        for page in layout["pages"]:
            parts = []
            for o, c in page["strips"]:
                fh.seek(o)
                data = fh.read(c)
                if len(data) != c:
                    raise TiffError("short strip read")
                parts.append(data)
            yield b"".join(parts)


# --------------------------------------------------------------------------
# Verify-side reader: separate, minimal implementation (entry scan by tag)
# --------------------------------------------------------------------------

def verify_pages(blob: memoryview) -> tuple[int, int, list[bytes]]:
    if bytes(blob[:4]) != b"II*\x00":
        raise TiffError("verify: bad header")
    off = int.from_bytes(blob[4:8], "little")
    width = height = None
    pages = []
    guard = 0
    while off:
        guard += 1
        if guard > 100_000:
            raise TiffError("verify: too many IFDs")
        n = int.from_bytes(blob[off:off + 2], "little")
        entries = {}
        for i in range(n):
            e = off + 2 + 12 * i
            tag = int.from_bytes(blob[e:e + 2], "little")
            typ = int.from_bytes(blob[e + 2:e + 4], "little")
            cnt = int.from_bytes(blob[e + 4:e + 8], "little")
            entries[tag] = (typ, cnt, e + 8)

        def vals(tag):
            typ, cnt, pos = entries[tag]
            size = {3: 2, 4: 4}[typ]
            if size * cnt > 4:
                pos = int.from_bytes(blob[pos:pos + 4], "little")
            return [int.from_bytes(blob[pos + size * k: pos + size * (k + 1)], "little") for k in range(cnt)]

        def get(tag, default):
            return vals(tag) if tag in entries else [default]

        w, h = vals(256)[0], vals(257)[0]
        checks = {258: (get(258, 1), [16]), 277: (get(277, 1), [1]), 259: (get(259, 1), [1]),
                  284: (get(284, 1), [1]), 317: (get(317, 1), [1]), 339: (get(339, 1), [1])}
        for tag, (got, want) in checks.items():
            if got != want:
                raise TiffError(f"verify: tag {tag} = {got}, want {want}")
        if width is None:
            width, height = w, h
        if (w, h) != (width, height):
            raise TiffError("verify: page size changes")
        so, sc = vals(273), vals(279)
        if len(so) != len(sc) or sum(sc) != w * h * 2:
            raise TiffError("verify: strip byte total mismatch")
        pages.append(b"".join(bytes(blob[o:o + c]) for o, c in zip(so, sc)))
        off = int.from_bytes(blob[off + 2 + 12 * n: off + 6 + 12 * n], "little")
    return width, height, pages


# --------------------------------------------------------------------------
# Checksums and statistics
# --------------------------------------------------------------------------

def s3_etag_ok(path: Path, etag: str) -> tuple[bool, str]:
    size = path.stat().st_size
    if "-" not in etag:
        h = hashlib.md5()
        with path.open("rb") as fh:
            for block in iter(lambda: fh.read(8 * MiB), b""):
                h.update(block)
        return h.hexdigest() == etag, "single-part md5"
    want, parts = etag.split("-")
    parts = int(parts)
    for ps in ETAG_PART_SIZES:
        if (size + ps - 1) // ps != parts:
            continue
        digests = []
        with path.open("rb") as fh:
            for block in iter(lambda: fh.read(ps), b""):
                digests.append(hashlib.md5(block).digest())
        if hashlib.md5(b"".join(digests)).hexdigest() == want:
            return True, f"multipart md5 part_size={ps}"
    return False, "no part size reproduces the ETag"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(8 * MiB), b""):
            h.update(block)
    return h.hexdigest()


def histogram_stats(counter: collections.Counter, total: int) -> dict:
    zeros = counter.get(0, 0)
    nonzero = total - zeros
    keys = sorted(counter)
    stats = {"min": keys[0], "max": keys[-1], "distinct": len(keys), "zero_count": zeros,
             "zero_fraction": round(zeros / total, 6),
             "modal_fraction": round(max(counter.values()) / total, 6)}
    targets = {"nonzero_p01": 0.01, "nonzero_p50": 0.50, "nonzero_p99": 0.99}
    if nonzero:
        cum = 0
        pending = sorted(targets.items(), key=lambda kv: kv[1])
        for k in keys:
            if k == 0:
                continue
            cum += counter[k]
            while pending and cum >= pending[0][1] * nonzero:
                stats[pending[0][0]] = k
                pending.pop(0)
        s = sum(k * c for k, c in counter.items())
        stats["nonzero_mean"] = round(s / nonzero, 3)
    return stats


def degeneracy_problems(stats: dict, total: int) -> list[str]:
    p = []
    if stats["min"] == stats["max"]:
        p.append("constant volume")
    if stats["distinct"] < 1000:
        p.append(f"only {stats['distinct']} distinct values")
    if stats["max"] < 20_000:
        p.append(f"max {stats['max']} < 20000: no bright labelled structures")
    if stats["zero_fraction"] > 0.70:
        p.append(f"zero padding fraction {stats['zero_fraction']} > 0.70")
    if total - stats["zero_count"] < total * 0.30:
        p.append("fewer than 30% imaged (nonzero) voxels")
    lo, hi = BASELINE_P01_RANGE
    if not lo <= stats.get("nonzero_p01", -1) <= hi:
        p.append(f"nonzero p01 {stats.get('nonzero_p01')} outside era baseline band {BASELINE_P01_RANGE}")
    lo, hi = NONZERO_P50_RANGE
    if not lo <= stats.get("nonzero_p50", -1) <= hi:
        p.append(f"nonzero p50 {stats.get('nonzero_p50')} outside {NONZERO_P50_RANGE}")
    return p


# --------------------------------------------------------------------------
# Sources
# --------------------------------------------------------------------------

def load_sources(path: Path) -> list[dict]:
    rows = []
    lines = path.read_text(encoding="utf-8").splitlines()
    header = lines[0].split("\t")
    for line in lines[1:]:
        if line.strip():
            row = dict(zip(header, line.split("\t")))
            for k in ("size_bytes", "width", "height", "pages", "value_count"):
                row[k] = int(row[k])
            rows.append(row)
    if len(rows) != EXPECTED_SAMPLES:
        raise SystemExit(f"sources.tsv has {len(rows)} rows, expected {EXPECTED_SAMPLES}")
    if sum(r["size_bytes"] for r in rows) != EXPECTED_SOURCE_BYTES:
        raise SystemExit("sources.tsv source byte total changed")
    if sum(r["value_count"] for r in rows) != EXPECTED_VALUES:
        raise SystemExit("sources.tsv value total changed")
    for r in rows:
        if r["width"] * r["height"] * r["pages"] != r["value_count"]:
            raise SystemExit(f"{r['date']}: value_count != width*height*pages")
    return rows


def check_file(path: Path, row: dict, etag: bool = True) -> dict:
    size = path.stat().st_size
    if size != row["size_bytes"]:
        raise TiffError(f"{row['date']}: size {size} != pinned {row['size_bytes']}")
    if etag:
        ok, how = s3_etag_ok(path, row["s3_etag"])
        if not ok:
            raise TiffError(f"{row['date']}: S3 ETag {row['s3_etag']} not reproduced ({how})")
    else:
        how = "skipped"
    layout = parse_pages(path)
    got = (layout["width"], layout["height"], len(layout["pages"]))
    want = (row["width"], row["height"], row["pages"])
    if got != want:
        raise TiffError(f"{row['date']}: (width,height,pages) {got} != pinned {want}")
    return {"layout": layout, "etag_check": how}


# --------------------------------------------------------------------------
# Self-test
# --------------------------------------------------------------------------

def make_tiff(pages: list[list[list[int]]], *, rows_per_strip=None, data_first=False, bps=16, spp=1,
              compression=1, planar=1, big_endian=False, page_number=True, sample_format=None) -> bytes:
    """Write a minimal classic TIFF. pages: list of 2-D lists [y][x]."""
    end = ">" if big_endian else "<"
    buf = io.BytesIO()
    buf.write((b"MM" if big_endian else b"II") + struct.pack(end + "HI", 42, 0))
    ifd_offsets = []
    n = len(pages)
    for i, img in enumerate(pages):
        h, w = len(img), len(img[0])
        rps = rows_per_strip or h
        strips = [b"".join(struct.pack(end + "%dH" % w, *row) for row in img[r:r + rps]) for r in range(0, h, rps)]

        def write_strips():
            offs = []
            for s in strips:
                offs.append(buf.tell())
                buf.write(s)
            if buf.tell() % 2:
                buf.write(b"\0")
            return offs

        def write_ifd(offs):
            entries = [(256, 3, [w]), (257, 3, [h]), (258, 3, [bps]), (259, 3, [compression]), (262, 3, [1]),
                       (273, 4, offs), (277, 3, [spp]), (278, 3, [rps]), (279, 4, [len(s) for s in strips]),
                       (284, 3, [planar])]
            if page_number:
                entries.append((297, 3, [i, n]))
            if sample_format is not None:
                entries.append((339, 3, [sample_format]))
            entries.sort()
            ext = buf.tell() + 2 + 12 * len(entries) + 4
            extra = b""
            table = struct.pack(end + "H", len(entries))
            for tag, typ, vals in entries:
                fmt = {3: "H", 4: "I"}[typ]
                data = struct.pack(end + "%d%s" % (len(vals), fmt), *vals)
                if len(data) <= 4:
                    table += struct.pack(end + "HHI", tag, typ, len(vals)) + data.ljust(4, b"\0")
                else:
                    table += struct.pack(end + "HHII", tag, typ, len(vals), ext + len(extra))
                    extra += data
            pos = buf.tell()
            buf.write(table + b"\0\0\0\0" + extra)
            if buf.tell() % 2:
                buf.write(b"\0")
            return pos

        if data_first:
            offs = write_strips()
            ifd_offsets.append(write_ifd(offs))
        else:
            # Reserve the IFD position by writing strips after a placeholder IFD.
            pos = buf.tell()
            n_entries = 10 + (1 if page_number else 0) + (1 if sample_format is not None else 0)
            nstrip = len(strips)
            extra_len = (4 * nstrip if nstrip > 1 else 0) * 2
            buf.write(b"\0" * (2 + 12 * n_entries + 4 + extra_len))
            offs = write_strips()
            end_pos = buf.tell()
            buf.seek(pos)
            write_ifd(offs)
            buf.seek(end_pos)
            ifd_offsets.append(pos)
    data = bytearray(buf.getvalue())
    struct.pack_into(end + "I", data, 4, ifd_offsets[0])
    for a, b in zip(ifd_offsets, ifd_offsets[1:] + [0]):
        cnt = struct.unpack_from(end + "H", data, a)[0]
        struct.pack_into(end + "I", data, a + 2 + 12 * cnt, b)
    return bytes(data)


def selftest() -> None:
    import random
    rnd = random.Random(1234)
    w, h, z = 7, 5, 4
    vol = [[[rnd.randrange(65536) for _ in range(w)] for _ in range(h)] for _ in range(z)]
    vol[0][0][0] = 0
    expected = b"".join(struct.pack("<%dH" % w, *row) for page in vol for row in page)
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / "t.tif"
        for kwargs in ({}, {"data_first": True}, {"rows_per_strip": 2}, {"rows_per_strip": 2, "data_first": True},
                       {"rows_per_strip": 1}, {"page_number": False}, {"sample_format": 1}):
            p.write_bytes(make_tiff(vol, **kwargs))
            layout = parse_pages(p)
            got = b"".join(iter_volume_chunks(p, layout))
            assert (layout["width"], layout["height"], len(layout["pages"])) == (w, h, z), kwargs
            assert got == expected, f"build decode mismatch {kwargs}"
            vw, vh, vpages = verify_pages(memoryview(p.read_bytes()))
            assert (vw, vh) == (w, h) and b"".join(vpages) == expected, f"verify decode mismatch {kwargs}"
        bad_cases = [
            ({"big_endian": True}, "little-endian"),
            ({"bps": 8}, "BitsPerSample"),
            ({"spp": 2}, "SamplesPerPixel"),
            ({"compression": 8}, "Compression"),
            ({"planar": 2}, "PlanarConfiguration"),
            ({"sample_format": 2}, "SampleFormat"),
        ]
        for kwargs, needle in bad_cases:
            p.write_bytes(make_tiff(vol, **kwargs))
            try:
                parse_pages(p)
            except TiffError as exc:
                assert needle in str(exc), (kwargs, exc)
            else:
                raise AssertionError(f"accepted bad TIFF {kwargs}")
        # page size change
        vol2 = [page for page in vol] + [[[1] * (w + 1) for _ in range(h)]]
        p.write_bytes(make_tiff(vol2))
        try:
            parse_pages(p)
        except TiffError as exc:
            assert "size" in str(exc)
        else:
            raise AssertionError("accepted page-size change")
        # PageNumber mismatch: corrupt total count
        data = bytearray(make_tiff(vol, data_first=True))
        layout_ok = parse_pages_bytes(bytes(data))
        assert layout_ok == z
        idx = data.find(struct.pack("<HHIHH", 297, 3, 2, 0, z))
        assert idx > 0
        struct.pack_into("<H", data, idx + 10, z + 1)
        p.write_bytes(bytes(data))
        try:
            parse_pages(p)
        except TiffError as exc:
            assert "PageNumber" in str(exc)
        else:
            raise AssertionError("accepted PageNumber mismatch")
        # ETag: single-part and multipart
        p.write_bytes(expected)
        md5 = hashlib.md5(expected).hexdigest()
        assert s3_etag_ok(p, md5)[0] and not s3_etag_ok(p, "0" * 32)[0]
        mp = hashlib.md5(hashlib.md5(expected).digest()).hexdigest() + "-1"
        assert s3_etag_ok(p, mp)[0]
    # statistics
    c = collections.Counter([0, 0, 12000, 12001, 12002, 50000])
    st = histogram_stats(c, 6)
    assert st["min"] == 0 and st["max"] == 50000 and st["zero_count"] == 2 and st["nonzero_p50"] == 12001
    print("selftest ok")


def parse_pages_bytes(data: bytes) -> int:
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / "x.tif"
        p.write_bytes(data)
        return len(parse_pages(p)["pages"])


# --------------------------------------------------------------------------
# Build / verify
# --------------------------------------------------------------------------

def paths(args) -> dict:
    root = Path(args.repo_root) / args.data_dir
    return {
        "root": root,
        "downloads": root / "downloads" / DATASET_ID / "tif",
        "samples": root / "samples" / DATASET_ID / SERIES_ID,
        "index": root / "index" / DATASET_ID / "samples.jsonl",
        "filtered": root / "filtered" / DATASET_ID,
    }


def sample_name(row: dict) -> str:
    return f"{row['date']}_default0_z{row['pages']}_y{row['height']}_x{row['width']}.u16"


def volume_stats_from_bytes(chunks) -> tuple[dict, int, str, int]:
    counter: collections.Counter = collections.Counter()
    total = 0
    zero_pages = 0
    h = hashlib.sha256()
    for chunk in chunks:
        a = array("H")
        a.frombytes(chunk)
        if sys.byteorder != "little":
            a.byteswap()
        counter.update(a)
        if not any(a):
            zero_pages += 1
        total += len(a)
        h.update(chunk)
    return histogram_stats(counter, total), total, h.hexdigest(), zero_pages


def cmd_build(args) -> None:
    selftest()
    p = paths(args)
    rows = load_sources(Path(args.sources))
    p["samples"].mkdir(parents=True, exist_ok=True)
    p["index"].parent.mkdir(parents=True, exist_ok=True)
    p["filtered"].mkdir(parents=True, exist_ok=True)
    for stale in p["samples"].glob("*"):
        stale.unlink()
    index_rows = []
    hashes = set()
    for row in rows:
        src = p["downloads"] / f"{row['date']}__default.0.tif"
        if not src.is_file():
            raise SystemExit(f"missing download {src}")
        info = check_file(src, row, etag=True)
        layout = info["layout"]
        out = p["samples"] / sample_name(row)
        tmp = out.with_suffix(".part")
        sha = hashlib.sha256()
        with tmp.open("wb") as fh:
            for chunk in iter_volume_chunks(src, layout):
                fh.write(chunk)
                sha.update(chunk)
        stats, total, digest, zero_pages = volume_stats_from_bytes(iter_volume_chunks(src, layout))
        assert digest == sha.hexdigest()
        if total != row["value_count"]:
            raise SystemExit(f"{row['date']}: {total} values != pinned {row['value_count']}")
        problems = degeneracy_problems(stats, total)
        if problems:
            raise SystemExit(f"{row['date']}: degenerate/out-of-era volume: {problems}")
        if digest in hashes:
            raise SystemExit(f"{row['date']}: duplicate volume payload")
        hashes.add(digest)
        tmp.rename(out)
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(out.relative_to(p["root"])),
            "numeric_kind": "uint",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": out.stat().st_size,
            "value_count": total,
            "shape_zyx": [row["pages"], row["height"], row["width"]],
            "axes": ["z_page", "y_row", "x_column"],
            "brain_date": row["date"],
            "source_key": row["key"],
            "source_etag": row["s3_etag"],
            "sha256": digest,
            "missing_value_policy": "0 = native out-of-volume padding, kept",
            "zero_pages": zero_pages,
            **stats,
        })
        print(f"built {row['date']} shape={row['pages']}x{row['height']}x{row['width']} "
              f"zero={stats['zero_fraction']} p01={stats.get('nonzero_p01')} p50={stats.get('nonzero_p50')} "
              f"p99={stats.get('nonzero_p99')} max={stats['max']} distinct={stats['distinct']} "
              f"zero_pages={zero_pages} etag={info['etag_check']}", flush=True)
    with p["index"].open("w", encoding="utf-8") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    total_values = sum(r["value_count"] for r in index_rows)
    total_bytes = sum(r["sample_size_bytes"] for r in index_rows)
    (p["filtered"] / "build_stats.json").write_text(json.dumps(
        {"samples": len(index_rows), "values": total_values, "bytes": total_bytes}, indent=2) + "\n")
    if (len(index_rows), total_values, total_bytes) != (EXPECTED_SAMPLES, EXPECTED_VALUES, EXPECTED_BYTES):
        raise SystemExit(f"totals {(len(index_rows), total_values, total_bytes)} != expected")
    print(f"build ok samples={len(index_rows)} values={total_values} bytes={total_bytes}")


def cmd_verify(args) -> None:
    selftest()
    p = paths(args)
    rows = load_sources(Path(args.sources))
    manifest = tomllib.loads((Path(args.recipe_dir) / "manifest.toml").read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or series[0]["role"] != "primary":
        raise SystemExit("manifest primary series missing")
    series = series[0]
    index = [json.loads(line) for line in p["index"].read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(index) != len(rows):
        raise SystemExit(f"index has {len(index)} rows, expected {len(rows)}")
    expected_files = {sample_name(r) for r in rows}
    actual_files = {f.name for f in p["samples"].iterdir()}
    if expected_files != actual_files:
        raise SystemExit(f"sample directory mismatch: extra={actual_files - expected_files} missing={expected_files - actual_files}")
    digests = set()
    for row, irow in zip(rows, index):
        src = p["downloads"] / f"{row['date']}__default.0.tif"
        if src.stat().st_size != row["size_bytes"]:
            raise SystemExit(f"{row['date']}: source size changed")
        blob = src.read_bytes()
        width, height, pages = verify_pages(memoryview(blob))
        if (width, height, len(pages)) != (row["width"], row["height"], row["pages"]):
            raise SystemExit(f"{row['date']}: verify geometry {(width, height, len(pages))} != pinned")
        del blob
        out = p["root"] / irow["sample_path"]
        if out.name != sample_name(row):
            raise SystemExit(f"{row['date']}: index order/name mismatch")
        stats, total, digest, zero_pages = volume_stats_from_bytes(pages)
        with out.open("rb") as fh:
            for k, page in enumerate(pages):
                if fh.read(len(page)) != page:
                    raise SystemExit(f"{row['date']}: sample differs from re-derived page {k}")
            if fh.read(1):
                raise SystemExit(f"{row['date']}: sample has trailing bytes")
        del pages
        problems = degeneracy_problems(stats, total)
        if problems:
            raise SystemExit(f"{row['date']}: {problems}")
        if digest in digests:
            raise SystemExit(f"{row['date']}: duplicate payload")
        digests.add(digest)
        want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 16,
                "endianness": "little", "element_size_bytes": 2, "value_count": total,
                "sample_size_bytes": 2 * total, "sha256": digest, "zero_pages": zero_pages,
                "shape_zyx": [row["pages"], row["height"], row["width"]], **stats}
        for k, v in want.items():
            if irow.get(k) != v:
                raise SystemExit(f"{row['date']}: index field {k}={irow.get(k)!r} != recomputed {v!r}")
        if out.stat().st_size != 2 * total:
            raise SystemExit(f"{row['date']}: sample size mismatch")
        print(f"verified {row['date']} values={total} zero={stats['zero_fraction']} "
              f"p01={stats.get('nonzero_p01')} p50={stats.get('nonzero_p50')} max={stats['max']}", flush=True)
    total_values = sum(r["value_count"] for r in index)
    total_bytes = sum(r["sample_size_bytes"] for r in index)
    if series["sample_count"] != len(index) or series["total_size_bytes"] != total_bytes:
        raise SystemExit("manifest sample_count/total_size_bytes disagree with output")
    if (len(index), total_values, total_bytes) != (EXPECTED_SAMPLES, EXPECTED_VALUES, EXPECTED_BYTES):
        raise SystemExit("totals disagree with pinned expectations")
    values = sorted(r["value_count"] for r in index)
    if values[len(values) // 2] < 1000:
        raise SystemExit("median sample below floor")
    print(f"verify ok samples={len(index)} values={total_values} bytes={total_bytes}")


def cmd_check_file(args) -> None:
    rows = {r["date"]: r for r in load_sources(Path(args.sources))}
    row = rows[args.date]
    info = check_file(Path(args.file), row, etag=True)
    print(f"ok {args.date} {row['width']}x{row['height']}x{row['pages']} etag={info['etag_check']} "
          f"sha256={sha256_file(Path(args.file))}")


def cmd_discover(args) -> None:
    """Summarize discover.sh output: one line per date with default.0.tif."""
    import re
    listdir = Path(args.listdir)
    for xml in sorted(listdir.glob("top_*.xml")):
        date = xml.stem[4:]
        text = xml.read_text(encoding="utf-8", errors="replace")
        m = re.search(r"<Key>images/%s/default\.0\.tif</Key><LastModified>(.*?)</LastModified>"
                      r"<ETag>(.*?)</ETag><Size>(\d+)</Size>" % re.escape(date), text)
        if not m:
            print(f"{date}\tno default.0.tif")
            continue
        head = listdir / f"head_{date}.bin"
        line = f"{date}\tsize={m.group(3)}\tetag={m.group(2).replace('&quot;', '')}"
        if head.is_file():
            data = head.read_bytes()
            try:
                with tempfile.TemporaryDirectory() as tmp:
                    fh = io.BytesIO(data)
                    off = struct.unpack_from("<I", data, 4)[0]
                    tags, nxt = read_ifd(fh, off, len(data))
                    line += (f"\twidth={one(tags, 256)}\theight={one(tags, 257)}\tcompression={one(tags, 259, 1)}"
                             f"\tplanar={one(tags, 284, 1)}\tstrips={len(tags[273])}\tfirst_ifd={off}"
                             f"\tstrip_before_ifd={tags[273][0] < off}\tpage_number={tags.get(297)}")
            except Exception as exc:  # documentation helper only
                line += f"\theader_parse_error={exc}"
        print(line)


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    for name in ("build", "verify", "check-file"):
        sp = sub.add_parser(name)
        sp.add_argument("--repo-root", default=".")
        sp.add_argument("--data-dir", default=".data")
        sp.add_argument("--sources", required=True)
        sp.add_argument("--recipe-dir", default=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        if name == "check-file":
            sp.add_argument("--file", required=True)
            sp.add_argument("--date", required=True)
    sd = sub.add_parser("discover")
    sd.add_argument("listdir")
    args = ap.parse_args()
    if args.cmd == "selftest":
        selftest()
    elif args.cmd == "build":
        cmd_build(args)
    elif args.cmd == "verify":
        cmd_verify(args)
    elif args.cmd == "check-file":
        cmd_check_file(args)
    elif args.cmd == "discover":
        cmd_discover(args)


if __name__ == "__main__":
    main()
