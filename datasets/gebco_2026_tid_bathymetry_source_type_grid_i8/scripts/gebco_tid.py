#!/usr/bin/env python3
"""GEBCO_2026 Type Identifier (TID) grid: download validation and sample build.

Pure standard library. Subcommands:
  selftest                      synthetic TIFF/zip parser tests (run before every use)
  check-download --zip PATH     validate the pinned zip (members, sizes, CRC32 of every
                                member, TIFF tags and TID code set of the selected tiles)
  build --data-dir D --recipe-dir R
                                emit one raw int8 sample per selected 90x90-degree tile

The TIFF reader parses the IFD generically (no hard-coded offsets): it accepts
StripOffsets / StripByteCounts stored as SHORT or LONG, any RowsPerStrip, strips
stored in any file order, and an IFD placed anywhere in the file. It requires a
single-band, uncompressed, 8-bit signed (SampleFormat 2) chunky raster.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import struct
import sys
import zipfile
import zlib
from pathlib import Path

DATASET_ID = "gebco_2026_tid_bathymetry_source_type_grid_i8"
SERIES_ID = "gebco_2026_tid_cell_code_i8"
ZIP_NAME = "gebco_2026_tid_geotiff.zip"
ZIP_BYTES = 96_150_976
GRID = 21600
NODATA = 127
# Documented GEBCO_2026 TID flag_values (GDAL metadata tid#flag_values) plus nodata 127.
DOCUMENTED_CODES = (0, 10, 11, 12, 13, 14, 15, 16, 17, 40, 41, 42, 43, 44, 45, 46, 47, 48, 70, 71, 72)
ALLOWED_CODES = DOCUMENTED_CODES + (NODATA,)
DIRECT = tuple(range(10, 18))
INDIRECT = tuple(range(40, 49))
PREGEN = (70, 71, 72)

# Central directory of the pinned zip (probed 2026-12-21; Last-Modified 22 Apr 2026).
MEMBERS = {
    "gebco_2026_tid_n0.0_s-90.0_w0.0_e90.0_geotiff.tif": (466_699_868, 11_061_765, 0x4F7EB028),
    "gebco_2026_tid_n0.0_s-90.0_w-180.0_e-90.0_geotiff.tif": (466_699_854, 12_413_248, 0xCBD0BE63),
    "gebco_2026_tid_n0.0_s-90.0_w-90.0_e0.0_geotiff.tif": (466_699_850, 12_458_189, 0x8770189F),
    "gebco_2026_tid_n0.0_s-90.0_w90.0_e180.0_geotiff.tif": (466_699_864, 14_450_615, 0x582D7DF8),
    "gebco_2026_tid_n90.0_s0.0_w0.0_e90.0_geotiff.tif": (466_699_848, 6_932_942, 0x4F0FC4F2),
    "gebco_2026_tid_n90.0_s0.0_w-180.0_e-90.0_geotiff.tif": (466_699_834, 12_010_754, 0x32FBC289),
    "gebco_2026_tid_n90.0_s0.0_w-90.0_e0.0_geotiff.tif": (466_699_830, 15_442_224, 0xE56BFFD0),
    "gebco_2026_tid_n90.0_s0.0_w90.0_e180.0_geotiff.tif": (466_699_844, 11_025_512, 0xF7D4EABD),
    "GEBCO_Grid_documentation.pdf": (266_395, 248_829, 0xC0A753E5),
    "GEBCO_Grid_terms_of_use.pdf": (145_503, 104_682, 0x6DDBC0F9),
}
# The two tiles with the largest deflated size (most heterogeneous) -- see README.
SELECTED = (
    ("n90.0_s0.0_w-90.0_e0.0", "gebco_2026_tid_n90.0_s0.0_w-90.0_e0.0_geotiff.tif", -90.0, 90.0),
    ("n0.0_s-90.0_w90.0_e180.0", "gebco_2026_tid_n0.0_s-90.0_w90.0_e180.0_geotiff.tif", 90.0, 0.0),
)
MAX_DOMINANT_FRACTION = 0.80

TYPE_SIZES = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4, 10: 8, 11: 4, 12: 8, 16: 8}
TYPE_FMT = {1: "B", 3: "H", 4: "I", 6: "b", 8: "h", 9: "i", 11: "f", 12: "d", 16: "Q"}
ALLOWED_DELETE = bytes(ALLOWED_CODES)  # used with bytes.translate(None, delete=...)


class TiffError(ValueError):
    pass


def _read_at(fh, offset: int, size: int) -> bytes:
    fh.seek(offset)
    data = fh.read(size)
    if len(data) != size:
        raise TiffError(f"short read at {offset} (+{size})")
    return data


def parse_tiff(fh, expect_width: int = -1, expect_height: int = -1) -> dict:
    """Parse the first IFD of a classic little-endian TIFF from a seekable file object.

    expect_width/height default (-1) to the GEBCO tile size GRID x GRID.
    """
    if expect_width == -1:
        expect_width, expect_height = GRID, GRID
    head = _read_at(fh, 0, 8)
    if head[:4] != b"II*\x00":
        raise TiffError(f"not a classic little-endian TIFF: {head[:4]!r}")
    ifd = struct.unpack_from("<I", head, 4)[0]
    count = struct.unpack("<H", _read_at(fh, ifd, 2))[0]
    if not 1 <= count <= 500:
        raise TiffError(f"implausible IFD entry count {count}")
    raw = _read_at(fh, ifd + 2, 12 * count)
    tags: dict[int, tuple] = {}
    for i in range(count):
        tag, typ, n, _ = struct.unpack_from("<HHII", raw, 12 * i)
        if typ not in TYPE_SIZES:
            raise TiffError(f"tag {tag}: unsupported field type {typ}")
        nbytes = TYPE_SIZES[typ] * n
        payload = raw[12 * i + 8 : 12 * i + 12][:nbytes] if nbytes <= 4 else _read_at(fh, struct.unpack_from("<I", raw, 12 * i + 8)[0], nbytes)
        if typ == 2:
            value = payload.split(b"\x00", 1)[0].decode("latin-1")
        elif typ in (5, 10):
            value = struct.unpack("<%d%s" % (2 * n, "I" if typ == 5 else "i"), payload)
        elif typ == 7:
            value = payload
        else:
            value = struct.unpack("<%d%s" % (n, TYPE_FMT[typ]), payload)
        tags[tag] = (typ, value)

    def scalar(tag: int, default=None):
        if tag not in tags:
            if default is None:
                raise TiffError(f"missing required tag {tag}")
            return default
        typ, value = tags[tag]
        if typ not in (3, 4) or len(value) != 1:
            raise TiffError(f"tag {tag}: expected one SHORT/LONG, got type {typ} count {len(value)}")
        return value[0]

    width, height = scalar(256), scalar(257)
    bits = tags.get(258, (3, (1,)))[1]
    info = {
        "width": width,
        "height": height,
        "bits_per_sample": bits,
        "compression": scalar(259, 1),
        "samples_per_pixel": scalar(277, 1),
        "planar": scalar(284, 1),
        "sample_format": tags.get(339, (3, (1,)))[1],
        "rows_per_strip": scalar(278, 2**32 - 1),
        "gdal_nodata": tags.get(42113, (2, None))[1],
    }
    if (width, height) != (expect_width, expect_height):
        raise TiffError(f"raster is {width}x{height}, expected {expect_width}x{expect_height}")
    if tuple(bits) != (8,):
        raise TiffError(f"BitsPerSample {bits} != (8,)")
    if info["compression"] != 1:
        raise TiffError(f"Compression {info['compression']} != 1 (none)")
    if info["samples_per_pixel"] != 1:
        raise TiffError(f"SamplesPerPixel {info['samples_per_pixel']} != 1")
    if tuple(info["sample_format"]) != (2,):
        raise TiffError(f"SampleFormat {info['sample_format']} != (2,) signed integer")
    if 322 in tags or 324 in tags:
        raise TiffError("tiled TIFF not supported")
    for tag in (273, 279):
        if tag not in tags or tags[tag][0] not in (3, 4):
            raise TiffError(f"tag {tag} must be SHORT or LONG")
    offsets, counts = tags[273][1], tags[279][1]
    rps = min(info["rows_per_strip"], height)
    nstrips = (height + rps - 1) // rps
    if len(offsets) != nstrips or len(counts) != nstrips:
        raise TiffError(f"strip arrays {len(offsets)}/{len(counts)} != expected {nstrips}")
    for i, c in enumerate(counts):
        rows = min(rps, height - i * rps)
        if c != rows * width:
            raise TiffError(f"strip {i}: byte count {c} != {rows}*{width}")
    info.update(rows_per_strip=rps, strip_offsets=offsets, strip_counts=counts)
    return info


def extract_raster(fh, out, info: dict, chunk_cb=None) -> None:
    """Write the raster in row order to `out` (seekable), reading strips in file order."""
    width, rps = info["width"], info["rows_per_strip"]
    order = sorted(range(len(info["strip_offsets"])), key=lambda i: info["strip_offsets"][i])
    for i in order:
        data = _read_at(fh, info["strip_offsets"][i], info["strip_counts"][i])
        out.seek(i * rps * width)
        out.write(data)
        if chunk_cb is not None:
            chunk_cb(data)
    out.seek(0, os.SEEK_END)
    if out.tell() != info["width"] * info["height"]:
        raise TiffError("output size mismatch after extraction")


def histogram(data: bytes) -> dict[int, int]:
    bad = data.translate(None, ALLOWED_DELETE)
    if bad:
        raise ValueError(f"value outside TID code set: {sorted(set(bad))[:8]} ({len(bad)} cells)")
    return {code: data.count(bytes((code,))) for code in ALLOWED_CODES}


def summarize(hist: dict[int, int], total: int) -> dict:
    if sum(hist.values()) != total:
        raise ValueError("histogram does not cover every cell")
    nonzero = {k: v for k, v in hist.items() if v}
    dominant = max(nonzero, key=lambda k: nonzero[k])
    return {
        "code_counts": {str(k): v for k, v in sorted(nonzero.items())},
        "distinct_codes": len(nonzero),
        "dominant_code": dominant,
        "dominant_fraction": round(nonzero[dominant] / total, 6),
        "nodata_count": hist.get(NODATA, 0),
        "direct_count": sum(hist[c] for c in DIRECT),
        "indirect_count": sum(hist[c] for c in INDIRECT),
        "pregenerated_count": sum(hist[c] for c in PREGEN),
        "land_count": hist[0],
    }


def check_regime(summary: dict, label: str) -> None:
    if summary["dominant_fraction"] >= MAX_DOMINANT_FRACTION:
        raise ValueError(f"{label}: code {summary['dominant_code']} fills {summary['dominant_fraction']:.3f} >= {MAX_DOMINANT_FRACTION}")
    if summary["distinct_codes"] < 6 or not summary["direct_count"] or not summary["indirect_count"]:
        raise ValueError(f"{label}: degenerate code mix {summary['code_counts']}")


def open_zip_checked(path: Path, full_crc: bool) -> zipfile.ZipFile:
    if path.stat().st_size != ZIP_BYTES:
        raise SystemExit(f"zip size {path.stat().st_size} != pinned {ZIP_BYTES}")
    zf = zipfile.ZipFile(path)
    infos = {i.filename: i for i in zf.infolist()}
    if set(infos) != set(MEMBERS):
        raise SystemExit(f"zip member list changed: {sorted(set(infos) ^ set(MEMBERS))}")
    tifs = [n for n in infos if n.endswith(".tif")]
    if len(tifs) != 8:
        raise SystemExit(f"expected 8 TID tiles, found {len(tifs)}")
    for name, (usize, csize, crc) in MEMBERS.items():
        i = infos[name]
        if (i.file_size, i.compress_size, i.CRC, i.compress_type) != (usize, csize, crc, zipfile.ZIP_DEFLATED):
            raise SystemExit(f"{name}: central directory entry changed")
    if full_crc:
        for name in sorted(MEMBERS):
            crc = 0
            n = 0
            with zf.open(name) as fh:
                while block := fh.read(16 << 20):
                    crc = zlib.crc32(block, crc)
                    n += len(block)
            if n != MEMBERS[name][0] or crc != MEMBERS[name][2]:
                raise SystemExit(f"{name}: CRC32/size mismatch ({crc:08x}, {n})")
            print(f"member_crc=ok name={name} bytes={n} crc32={crc:08x}", flush=True)
    return zf


def cmd_check_download(args) -> None:
    zf = open_zip_checked(Path(args.zip), full_crc=True)
    for label, member, _, _ in SELECTED:
        with zf.open(member) as fh:
            info = parse_tiff(fh)
            if info["gdal_nodata"] != str(NODATA):
                raise SystemExit(f"{member}: GDAL_NODATA {info['gdal_nodata']!r} != '127'")
            hist = dict.fromkeys(ALLOWED_CODES, 0)

            def acc(data: bytes) -> None:
                for k, v in histogram(data).items():
                    hist[k] += v

            extract_raster(fh, _NullSink(), info, acc)
        summary = summarize(hist, GRID * GRID)
        check_regime(summary, label)
        print(f"tile_ok label={label} dominant={summary['dominant_code']}:{summary['dominant_fraction']} "
              f"distinct={summary['distinct_codes']} nodata={summary['nodata_count']}", flush=True)
    print("download_validation=ok")


class _NullSink:
    def __init__(self):
        self.pos = 0
        self.end = 0

    def seek(self, pos, whence=0):
        if whence == os.SEEK_END:
            self.pos = self.end
        else:
            self.pos = pos
        return self.pos

    def write(self, data):
        self.pos += len(data)
        self.end = max(self.end, self.pos)

    def tell(self):
        return self.pos


def cmd_build(args) -> None:
    data_root = Path(args.data_dir)
    zip_path = data_root / "downloads" / DATASET_ID / ZIP_NAME
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_dir = data_root / "index" / DATASET_ID
    filt_dir = data_root / "filtered" / DATASET_ID
    for d in (out_dir, index_dir, filt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("*"):
        stale.unlink()
    zf = open_zip_checked(zip_path, full_crc=False)
    rows = []
    for label, member, west, north in SELECTED:
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/gebco_2026_tid_{label}.bin"
        dest = data_root / rel
        part = dest.with_suffix(".bin.part")
        hist = dict.fromkeys(ALLOWED_CODES, 0)
        crc = 0
        with zf.open(member) as fh:
            info = parse_tiff(fh)
            if info["gdal_nodata"] != str(NODATA):
                raise SystemExit(f"{member}: GDAL_NODATA {info['gdal_nodata']!r} != '127'")

            def acc(data: bytes) -> None:
                for k, v in histogram(data).items():
                    hist[k] += v

            with part.open("wb") as out:
                extract_raster(fh, out, info, acc)
            # CRC of the whole member, re-read from the zip (ZipExtFile checks it at EOF).
            with zf.open(member) as fh2:
                while block := fh2.read(16 << 20):
                    crc = zlib.crc32(block, crc)
        if crc != MEMBERS[member][2]:
            raise SystemExit(f"{member}: CRC32 mismatch")
        size = part.stat().st_size
        if size != GRID * GRID:
            raise SystemExit(f"{member}: wrote {size} bytes")
        sha = hashlib.sha256()
        lo, hi = 127, -128
        with part.open("rb") as fh:
            while block := fh.read(16 << 20):
                sha.update(block)
        present = [k for k, v in hist.items() if v]
        lo, hi = min(present), max(present)
        summary = summarize(hist, size)
        check_regime(summary, label)
        os.replace(part, dest)
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "int",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": size,
            "value_count": size,
            "tile": label,
            "source_member": member,
            "source_member_crc32": f"{MEMBERS[member][2]:08x}",
            "raster_width": info["width"],
            "raster_height": info["height"],
            "west_deg": west,
            "north_deg": north,
            "cell_deg": "1/240",
            "row_order": "north_to_south_rows_west_to_east_cells",
            "min": lo,
            "max": hi,
            "sha256": sha.hexdigest(),
            **summary,
        }
        rows.append(row)
        print(f"sample label={label} bytes={size} dominant={summary['dominant_code']}:{summary['dominant_fraction']} "
              f"distinct={summary['distinct_codes']} nodata={summary['nodata_count']} sha256={row['sha256']}", flush=True)
    with (index_dir / "samples.jsonl.part").open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(index_dir / "samples.jsonl.part", index_dir / "samples.jsonl")
    stats = {
        "dataset_id": DATASET_ID,
        "zip": ZIP_NAME,
        "zip_bytes": ZIP_BYTES,
        "selected_tiles": [s[0] for s in SELECTED],
        "samples": len(rows),
        "total_bytes": sum(r["sample_size_bytes"] for r in rows),
        "per_tile": {r["tile"]: r["code_counts"] for r in rows},
    }
    (filt_dir / "ingest_stats.json").write_text(json.dumps(stats, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"build_ok samples={len(rows)} total_bytes={stats['total_bytes']}")


# ---------------------------------------------------------------- self-test

def make_tiff(width: int, height: int, cells: bytes, *, rps: int = 1, long_counts: bool = False,
              shuffle: bool = False, ifd_last: bool = False, compression: int = 1, bits: int = 8,
              sample_format: int = 2, nodata: str = "127", geo: tuple | None = None) -> bytes:
    nstrips = (height + rps - 1) // rps
    strips = [cells[i * rps * width : min(height, (i + 1) * rps) * width] for i in range(nstrips)]
    order = list(range(nstrips))
    if shuffle:
        order = order[::2][::-1] + order[1::2]

    def ifd_bytes(ifd_off: int, offsets: list[int]) -> bytes:
        entries = []

        def add(tag, typ, values):
            fmt = TYPE_FMT.get(typ, "B")
            if typ == 2:
                payload = values.encode() + b"\x00"
                n = len(payload)
            else:
                payload = struct.pack("<%d%s" % (len(values), fmt), *values)
                n = len(values)
            entries.append((tag, typ, n, payload))

        add(256, 3, [width])
        add(257, 3, [height])
        add(258, 3, [bits])
        add(259, 3, [compression])
        add(262, 3, [1])
        add(273, 4, offsets)
        add(277, 3, [1])
        add(278, 3, [rps])
        add(279, 4 if long_counts else 3, [len(s) for s in strips])
        add(284, 3, [1])
        add(339, 3, [sample_format])
        if geo is not None:
            add(33550, 12, [1 / 240, 1 / 240, 0.0])
            add(33922, 12, [0.0, 0.0, 0.0, geo[0], geo[1], 0.0])
        add(42113, 2, nodata)
        ext_base = ifd_off + 2 + 12 * len(entries) + 4
        raw = bytearray(struct.pack("<H", len(entries)))
        extra = bytearray()
        for tag, typ, n, payload in entries:
            if len(payload) <= 4:
                raw += struct.pack("<HHI", tag, typ, n) + payload.ljust(4, b"\x00")
            else:
                raw += struct.pack("<HHII", tag, typ, n, ext_base + len(extra))
                extra += payload
                if len(extra) & 1:
                    extra += b"\x00"
        raw += b"\x00\x00\x00\x00"
        return bytes(raw + extra)

    def lay_strips(body: bytearray) -> list[int]:
        offsets = [0] * nstrips
        for i in order:
            offsets[i] = len(body)
            body += strips[i] + b"\xee"  # junk byte between strips
        return offsets

    body = bytearray(b"II*\x00\x00\x00\x00\x00")
    if ifd_last:
        offsets = lay_strips(body)
        if len(body) & 1:
            body += b"\x00"
        ifd_off = len(body)
        body += ifd_bytes(ifd_off, offsets)
    else:
        ifd_off = 8
        ifd_len = len(ifd_bytes(ifd_off, [0] * nstrips))
        body += b"\x00" * (ifd_len + 64)  # IFD placeholder plus a gap before the data
        offsets = lay_strips(body)
        body[8 : 8 + ifd_len] = ifd_bytes(ifd_off, offsets)
    struct.pack_into("<I", body, 4, ifd_off)
    return bytes(body)


def selftest() -> None:
    import random

    rng = random.Random(2026)
    codes = list(ALLOWED_CODES)
    for width, height, rps, long_counts, shuffle, ifd_last in [
        (37, 23, 1, False, False, False),
        (37, 23, 7, True, True, True),
        (300, 260, 1, False, True, False),  # 260 strips -> arrays out-of-line, SHORT counts
        (5, 9, 4, False, False, True),
    ]:
        cells = bytes(rng.choice(codes) for _ in range(width * height))
        blob = make_tiff(width, height, cells, rps=rps, long_counts=long_counts, shuffle=shuffle, ifd_last=ifd_last)
        for wrap in ("plain", "zip"):
            if wrap == "plain":
                fh = io.BytesIO(blob)
            else:
                buf = io.BytesIO()
                with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
                    z.writestr("t.tif", blob)
                fh = zipfile.ZipFile(io.BytesIO(buf.getvalue())).open("t.tif")
            info = parse_tiff(fh, width, height)
            out = io.BytesIO()
            extract_raster(fh, out, info)
            assert out.getvalue() == cells, (width, height, rps, wrap)
            assert info["gdal_nodata"] == "127"
        h = histogram(cells)
        assert sum(h.values()) == len(cells) and h[NODATA] == cells.count(bytes((NODATA,)))
    # Negative (signed) interpretation of a stray value and rejection paths.
    try:
        histogram(bytes([0, 40, 0x80]))
        raise AssertionError("out-of-set value accepted")
    except ValueError:
        pass
    cells = bytes(rng.choice(codes) for _ in range(12))
    for kwargs in ({"compression": 5}, {"bits": 16}, {"sample_format": 1}):
        try:
            parse_tiff(io.BytesIO(make_tiff(4, 3, cells, **kwargs)), 4, 3)
            raise AssertionError(f"accepted bad TIFF {kwargs}")
        except TiffError:
            pass
    try:
        parse_tiff(io.BytesIO(make_tiff(4, 3, cells)), 3, 4)
        raise AssertionError("accepted wrong dimensions")
    except TiffError:
        pass
    s = summarize(histogram(bytes([40] * 81 + [0] * 9 + [11] * 10)), 100)
    try:
        check_regime(s, "synthetic")
        raise AssertionError("accepted >=80% fill")
    except ValueError:
        pass
    print("selftest=ok")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    p = sub.add_parser("check-download")
    p.add_argument("--zip", required=True)
    p = sub.add_parser("build")
    p.add_argument("--data-dir", required=True)
    p.add_argument("--recipe-dir", required=True)
    args = ap.parse_args()
    if args.cmd == "selftest":
        selftest()
    elif args.cmd == "check-download":
        selftest()
        cmd_check_download(args)
    else:
        cmd_build(args)


if __name__ == "__main__":
    main()
