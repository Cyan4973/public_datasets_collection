#!/usr/bin/env python3
"""ESA CCI Biomass v6.0 AGB 100 m GeoTIFF tiles -> raw little-endian uint16.

Pure standard library.  Subcommands:

  check-downloads  validate licence artefacts and the pinned tiles (size, MD5,
                   TIFF/GeoTIFF structure, three decodable strips per tile)
  build            decode every strip of every tile (decoder A) and write one
                   raw uint16 sample per tile plus the sample index
  verify           re-parse every tile with an independent IFD reader and an
                   independent LZW decoder (decoder B), byte-compare every
                   sample, re-check the value policy, index rows and manifest

Decoder A and decoder B differ in their bit readers (streaming accumulator vs.
random-access 3-byte window), table-growth bookkeeping and output assembly; a
synthetic self-test (selftest_agb.py) checks both against an independent LZW
encoder before build and verify.
"""
from __future__ import annotations

import argparse
import array
import collections
import hashlib
import json
import struct
import sys
import tomllib
from pathlib import Path

DATASET_ID = "esacci_biomass_v6_agb_100m_tiles_u16"
SERIES_ID = "esacci_biomass_v6_agb_2020_100m_mg_per_ha_u16"
HERE = Path(__file__).resolve().parent
TILES_TSV = HERE / "tiles.tsv"
TILES_TSV_SHA256 = "e7276e30af89feb4a7e02e7145bd769e0a5964c8e8d72df0722c7cb1541c9205"

README_NAME = "00README_catalogue_and_licence.txt"
README_SIZE = 933
README_SHA256 = "1cbebaf2d0919890a17c950ba3542d042da388a6ad2bd1b22806538682e89d46"
TERMS_NAME = "esacci_biomass_terms_and_conditions_v2.pdf"
TERMS_SIZE = 110335
TERMS_SHA256 = "f13640321f7bb396a24228350e47b621ec790272d317bb3d463f0da64d4aceb5"

DIM = 11250                     # pixels per side (10 degrees / (1/1125 degree))
ROW_BYTES = DIM * 2             # one decoded strip = one row of uint16
SAMPLE_BYTES = DIM * ROW_BYTES  # 253,125,000
PIXEL_DEG = 1.0 / 1125.0

# Value policy (identical in build and verify).
MAX_PLAUSIBLE_AGB = 10000       # Mg/ha; anything >= this is an undeclared sentinel -> fatal
MAX_ZERO_SHARE = 0.60
MIN_DISTINCT = 200


# --------------------------------------------------------------------------
# inventory
# --------------------------------------------------------------------------

def load_tiles() -> list[dict]:
    raw = TILES_TSV.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if digest != TILES_TSV_SHA256:
        raise SystemExit(f"FATAL: {TILES_TSV.name} sha256 {digest} != pinned {TILES_TSV_SHA256}")
    lines = raw.decode("ascii").splitlines()
    header = lines[0].split("\t")
    if header != ["tile", "file_name", "size_bytes", "md5", "ul_lon", "ul_lat", "continent"]:
        raise SystemExit(f"FATAL: unexpected tiles.tsv header {header}")
    tiles = []
    for line in lines[1:]:
        if not line.strip():
            continue
        f = dict(zip(header, line.split("\t")))
        f["size_bytes"] = int(f["size_bytes"])
        f["ul_lon"] = int(f["ul_lon"])
        f["ul_lat"] = int(f["ul_lat"])
        expect_name = f"{f['tile']}_ESACCI-BIOMASS-L4-AGB-MERGED-100m-2020-fv6.0.tif"
        if f["file_name"] != expect_name:
            raise SystemExit(f"FATAL: tiles.tsv name {f['file_name']} != {expect_name}")
        tiles.append(f)
    if len(tiles) != 3:
        raise SystemExit(f"FATAL: expected 3 tiles, got {len(tiles)}")
    return tiles


def file_digest(path: Path, algo: str) -> str:
    h = hashlib.new(algo)
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(1 << 22)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


# --------------------------------------------------------------------------
# TIFF reader A (build): tag table via struct, generic field types
# --------------------------------------------------------------------------

_TYPE_SIZE = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4, 10: 8, 11: 4, 12: 8}
_TYPE_FMT = {1: "B", 3: "H", 4: "I", 6: "b", 8: "h", 9: "i", 11: "f", 12: "d"}


def read_ifd_a(data: bytes) -> dict[int, object]:
    """Parse the first IFD of a little-endian classic TIFF held in `data`."""
    if data[:4] != b"II*\x00":
        raise ValueError(f"not a little-endian classic TIFF: {data[:4]!r}")
    ifd = struct.unpack_from("<I", data, 4)[0]
    count = struct.unpack_from("<H", data, ifd)[0]
    tags: dict[int, object] = {}
    for i in range(count):
        base = ifd + 2 + 12 * i
        tag, ftype, n = struct.unpack_from("<HHI", data, base)
        if ftype not in _TYPE_SIZE:
            raise ValueError(f"tag {tag}: unsupported field type {ftype}")
        nbytes = _TYPE_SIZE[ftype] * n
        voff = base + 8 if nbytes <= 4 else struct.unpack_from("<I", data, base + 8)[0]
        if voff + nbytes > len(data):
            raise ValueError(f"tag {tag}: value outside header buffer")
        if ftype in (2, 7):
            tags[tag] = bytes(data[voff:voff + nbytes])
        elif ftype in (5, 10):
            tags[tag] = struct.unpack_from("<%d%s" % (2 * n, "I" if ftype == 5 else "i"), data, voff)
        else:
            tags[tag] = struct.unpack_from("<%d%s" % (n, _TYPE_FMT[ftype]), data, voff)
    next_ifd = struct.unpack_from("<I", data, ifd + 2 + 12 * count)[0]
    tags[-1] = next_ifd
    return tags


def layout_from_tags_a(tags: dict[int, object]) -> dict:
    def one(tag: int, default: int | None = None) -> int:
        if tag not in tags:
            if default is None:
                raise ValueError(f"missing TIFF tag {tag}")
            return default
        v = tags[tag]
        if len(v) != 1:
            raise ValueError(f"tag {tag}: expected one value, got {len(v)}")
        return int(v[0])

    return {
        "width": one(256), "height": one(257), "bits": one(258), "compression": one(259),
        "photometric": one(262), "spp": one(277, 1), "rows_per_strip": one(278),
        "planar": one(284, 1), "predictor": one(317, 1), "sample_format": one(339, 1),
        "offsets": list(tags[273]), "counts": list(tags[279]),
        "pixel_scale": tuple(tags.get(33550, ())), "tiepoint": tuple(tags.get(33922, ())),
        "nodata": tags.get(42113), "gdal_metadata": tags.get(42112, b""),
        "next_ifd": tags[-1],
    }


def check_layout(lay: dict, tile: dict, file_size: int) -> None:
    """Strict structural checks shared by download-check and build."""
    name = tile["tile"]
    want = {"width": DIM, "height": DIM, "bits": 16, "compression": 5, "photometric": 1,
            "spp": 1, "rows_per_strip": 1, "planar": 1, "predictor": 1, "sample_format": 1,
            "next_ifd": 0}
    for key, value in want.items():
        if lay[key] != value:
            raise ValueError(f"{name}: {key}={lay[key]} expected {value}")
    if len(lay["offsets"]) != DIM or len(lay["counts"]) != DIM:
        raise ValueError(f"{name}: strip table length != {DIM}")
    if lay["nodata"] is not None:
        raise ValueError(f"{name}: unexpected GDAL_NODATA tag {lay['nodata']!r}")
    ps = lay["pixel_scale"]
    if len(ps) != 3 or abs(ps[0] - PIXEL_DEG) > 1e-12 or abs(ps[1] - PIXEL_DEG) > 1e-12:
        raise ValueError(f"{name}: pixel scale {ps}")
    tp = lay["tiepoint"]
    if len(tp) != 6 or tp[:3] != (0.0, 0.0, 0.0) or tp[3] != float(tile["ul_lon"]) or tp[4] != float(tile["ul_lat"]):
        raise ValueError(f"{name}: tiepoint {tp} != UL ({tile['ul_lon']},{tile['ul_lat']})")
    md = lay["gdal_metadata"].decode("utf-8", "replace")
    for needle in (f'<Item name="id">{tile["file_name"]}</Item>',
                   '<Item name="product_version">6.0</Item>',
                   '<Item name="key_variables">AGB</Item>',
                   '<Item name="time_coverage_start">20200101T000000Z</Item>',
                   '<Item name="license">ESA CCI Data Policy: free and open access</Item>'):
        if needle not in md:
            raise ValueError(f"{name}: GDAL metadata lacks {needle}")
    prev_end = 0
    for row, (off, cnt) in enumerate(zip(lay["offsets"], lay["counts"])):
        if cnt <= 0 or off < prev_end or off + cnt > file_size:
            raise ValueError(f"{name}: strip {row} offset={off} count={cnt} out of order/bounds")
        prev_end = off + cnt


# --------------------------------------------------------------------------
# LZW decoder A (build): streaming bit accumulator, list-of-bytes table
# --------------------------------------------------------------------------

def lzw_decode_a(data: bytes, expected_len: int) -> bytes:
    """TIFF LZW (MSB-first codes, 9..12 bits, early change, Clear=256, EOI=257)."""
    table = [bytes((i,)) for i in range(256)] + [b"", b""]
    out = bytearray()
    bitbuf = 0
    nbits = 0
    pos = 0
    n = len(data)
    width = 9
    mask = 511
    prev = None
    while True:
        while nbits < width:
            if pos >= n:
                raise ValueError("LZW-A: data exhausted before EOI")
            bitbuf = ((bitbuf << 8) | data[pos]) & 0xFFFFFF
            pos += 1
            nbits += 8
        nbits -= width
        code = (bitbuf >> nbits) & mask
        if code == 256:
            del table[258:]
            width = 9
            mask = 511
            prev = None
            continue
        if code == 257:
            break
        if prev is None:
            if code > 255:
                raise ValueError("LZW-A: first code after Clear is not a literal")
            entry = table[code]
        else:
            size = len(table)
            if code < size:
                entry = table[code]
                table.append(prev + entry[:1])
            elif code == size:
                entry = prev + prev[:1]
                table.append(entry)
            else:
                raise ValueError(f"LZW-A: code {code} beyond table size {size}")
            if size + 2 > mask and width < 12:
                width += 1
                mask = (1 << width) - 1
        out += entry
        prev = entry
    if len(out) != expected_len:
        raise ValueError(f"LZW-A: decoded {len(out)} bytes, expected {expected_len}")
    return bytes(out)


# --------------------------------------------------------------------------
# TIFF reader B + LZW decoder B (verify): independent implementations
# --------------------------------------------------------------------------

def read_ifd_b(data: bytes) -> dict[int, tuple[int, int, int]]:
    """Return {tag: (type, count, value_offset_or_inline_position)} via int.from_bytes."""
    if data[0:2] != b"II" or int.from_bytes(data[2:4], "little") != 42:
        raise ValueError("TIFF-B: not II/42")
    ifd = int.from_bytes(data[4:8], "little")
    n = int.from_bytes(data[ifd:ifd + 2], "little")
    out = {}
    for i in range(n):
        e = data[ifd + 2 + 12 * i: ifd + 14 + 12 * i]
        tag = int.from_bytes(e[0:2], "little")
        ftype = int.from_bytes(e[2:4], "little")
        cnt = int.from_bytes(e[4:8], "little")
        size = {3: 2, 4: 4, 12: 8, 2: 1}.get(ftype, 0) * cnt
        where = ifd + 2 + 12 * i + 8 if size <= 4 else int.from_bytes(e[8:12], "little")
        out[tag] = (ftype, cnt, where)
    out[-1] = (0, 0, int.from_bytes(data[ifd + 2 + 12 * n: ifd + 6 + 12 * n], "little"))
    return out


def ints_b(data: bytes, ent: tuple[int, int, int]) -> list[int]:
    ftype, cnt, where = ent
    step = {3: 2, 4: 4}[ftype]
    return [int.from_bytes(data[where + step * k: where + step * (k + 1)], "little") for k in range(cnt)]


def doubles_b(data: bytes, ent: tuple[int, int, int]) -> list[float]:
    ftype, cnt, where = ent
    if ftype != 12:
        raise ValueError("TIFF-B: expected DOUBLE")
    return [struct.unpack("<d", data[where + 8 * k: where + 8 * k + 8])[0] for k in range(cnt)]


def lzw_decode_b(data: bytes, expected_len: int) -> bytes:
    """Independent TIFF LZW: random-access bit window, width from entry count."""
    padded = data + b"\x00\x00\x00"
    total_bits = len(data) * 8
    bitpos = 0
    dictionary: list[bytes] = []
    parts: list[bytes] = []
    produced = 0
    last = b""
    fresh = True
    while True:
        # code width is a function of how many entries the decoder holds:
        # 9 bits while next free code < 511, 10 < 1023, 11 < 2047, else 12
        next_code = 258 + len(dictionary)
        if fresh or next_code < 511:
            w = 9
        elif next_code < 1023:
            w = 10
        elif next_code < 2047:
            w = 11
        else:
            w = 12
        if bitpos + w > total_bits:
            raise ValueError("LZW-B: truncated stream (no EOI)")
        byte = bitpos >> 3
        window = (padded[byte] << 16) | (padded[byte + 1] << 8) | padded[byte + 2]
        code = (window >> (24 - (bitpos & 7) - w)) & ((1 << w) - 1)
        bitpos += w
        if code == 257:
            break
        if code == 256:
            dictionary = []
            fresh = True
            continue
        if code < 256:
            cur = bytes((code,))
        elif 258 <= code < next_code:
            cur = dictionary[code - 258]
        elif code == next_code and not fresh:
            cur = last + last[:1]
        else:
            raise ValueError(f"LZW-B: invalid code {code} (next {next_code}, fresh={fresh})")
        if not fresh:
            dictionary.append(last + cur[:1])
        fresh = False
        parts.append(cur)
        produced += len(cur)
        last = cur
    out = b"".join(parts)
    if produced != expected_len:
        raise ValueError(f"LZW-B: decoded {produced} bytes, expected {expected_len}")
    return out


def strip_table_b(data: bytes) -> tuple[list[int], list[int]]:
    t = read_ifd_b(data)
    checks = {256: DIM, 257: DIM, 258: 16, 259: 5, 277: 1, 278: 1, 317: 1, 339: 1}
    for tag, val in checks.items():
        got = ints_b(data, t[tag])
        if got != [val]:
            raise ValueError(f"TIFF-B: tag {tag} = {got}, expected {val}")
    if t[-1][2] != 0:
        raise ValueError("TIFF-B: more than one IFD")
    if 42113 in t:
        raise ValueError("TIFF-B: GDAL_NODATA present")
    return ints_b(data, t[273]), ints_b(data, t[279])


# --------------------------------------------------------------------------
# value statistics
# --------------------------------------------------------------------------

def _u16_view(raw):
    """Iterable of uint16 values of little-endian bytes `raw` (bytes/bytearray)."""
    if sys.byteorder == "little":
        return memoryview(raw).cast("H")
    vals = array.array("H")
    vals.frombytes(bytes(raw))
    vals.byteswap()
    return vals


def summarize(counts: collections.Counter) -> dict:
    n = sum(counts.values())
    total = sum(v * c for v, c in counts.items())
    zero = counts.get(0, 0)
    top_value, top_count = max(counts.items(), key=lambda kv: (kv[1], -kv[0]))
    return {
        "value_count": n, "min": min(counts), "max": max(counts), "distinct": len(counts),
        "zero_count": zero, "zero_share": zero / n, "mean": total / n,
        "mean_nonzero": (total / (n - zero)) if n > zero else 0.0,
        "top_value": top_value, "top_share": top_count / n,
    }


def stats_of(raw) -> dict:
    """Histogram of a whole decoded tile in one pass (build path)."""
    return summarize(collections.Counter(_u16_view(raw)))


def enforce_policy(name: str, st: dict) -> None:
    if st["value_count"] != DIM * DIM:
        raise SystemExit(f"FATAL: {name}: value_count {st['value_count']}")
    if st["max"] >= MAX_PLAUSIBLE_AGB:
        raise SystemExit(f"FATAL: {name}: max {st['max']} >= {MAX_PLAUSIBLE_AGB} (undeclared sentinel?)")
    if st["min"] == st["max"]:
        raise SystemExit(f"FATAL: {name}: constant tile")
    if st["zero_share"] > MAX_ZERO_SHARE:
        raise SystemExit(f"FATAL: {name}: zero share {st['zero_share']:.3f} > {MAX_ZERO_SHARE}")
    if st["distinct"] < MIN_DISTINCT:
        raise SystemExit(f"FATAL: {name}: only {st['distinct']} distinct values")


# --------------------------------------------------------------------------
# subcommands
# --------------------------------------------------------------------------

def read_header(path: Path) -> bytes:
    with path.open("rb") as fh:
        return fh.read(131072)


def cmd_check_downloads(args) -> None:
    dl = Path(args.downloads)
    for name, size, sha in ((README_NAME, README_SIZE, README_SHA256), (TERMS_NAME, TERMS_SIZE, TERMS_SHA256)):
        p = dl / name
        if not p.is_file() or p.stat().st_size != size or file_digest(p, "sha256") != sha:
            raise SystemExit(f"FATAL: licence artefact {name} missing or changed (re-review the licence)")
    readme = (dl / README_NAME).read_text("utf-8", "replace")
    if "esacci_biomass_terms_and_conditions_v2.pdf" not in readme or "95913ffb6467447ca72c4e9d8cf30501" not in readme:
        raise SystemExit("FATAL: 00README lacks the licence URL or catalogue uuid")
    terms = (dl / TERMS_NAME).read_bytes()
    if not terms.startswith(b"%PDF-"):
        raise SystemExit("FATAL: terms artefact is not a PDF")
    print(f"licence artefacts ok: {README_NAME} {TERMS_NAME}")
    report = []
    for tile in load_tiles():
        p = dl / "tif" / tile["file_name"]
        if not p.is_file():
            raise SystemExit(f"FATAL: missing {p}")
        size = p.stat().st_size
        if size != tile["size_bytes"]:
            raise SystemExit(f"FATAL: {p.name}: size {size} != {tile['size_bytes']}")
        md5 = file_digest(p, "md5")
        if md5 != tile["md5"]:
            raise SystemExit(f"FATAL: {p.name}: md5 {md5} != {tile['md5']}")
        lay = layout_from_tags_a(read_ifd_a(read_header(p)))
        check_layout(lay, tile, size)
        with p.open("rb") as fh:
            for row in (0, DIM // 2, DIM - 1):
                fh.seek(lay["offsets"][row])
                lzw_decode_a(fh.read(lay["counts"][row]), ROW_BYTES)
        sha = file_digest(p, "sha256")
        report.append({"tile": tile["tile"], "file": p.name, "size_bytes": size, "md5": md5, "sha256": sha})
        print(f"tile ok: {tile['tile']} size={size} md5={md5} sha256={sha}")
    (dl / "download_check.json").write_text(json.dumps(report, indent=2) + "\n")


def sample_rel(tile: dict) -> str:
    return f"samples/{DATASET_ID}/{SERIES_ID}/{tile['tile']}_agb_2020_11250x11250.u16le.bin"


def index_row(tile: dict) -> dict:
    return {
        "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": sample_rel(tile),
        "numeric_kind": "uint", "bit_width": 16, "endianness": "little",
        "element_size_bytes": 2, "sample_size_bytes": SAMPLE_BYTES, "value_count": DIM * DIM,
        "source_file": tile["file_name"], "tile": tile["tile"], "continent": tile["continent"],
        "ul_lon": tile["ul_lon"], "ul_lat": tile["ul_lat"], "shape": [DIM, DIM],
        "axes": ["lat_row_north_to_south", "lon_col_west_to_east"],
    }


def cmd_build(args) -> None:
    dl = Path(args.downloads)
    root = Path(args.data_root)
    out_dir = root / "samples" / DATASET_ID / SERIES_ID
    out_dir.mkdir(parents=True, exist_ok=True)
    idx_dir = root / "index" / DATASET_ID
    idx_dir.mkdir(parents=True, exist_ok=True)
    filt_dir = root / "filtered" / DATASET_ID
    filt_dir.mkdir(parents=True, exist_ok=True)
    rows, stats = [], {}
    for tile in load_tiles():
        p = dl / "tif" / tile["file_name"]
        size = p.stat().st_size
        if size != tile["size_bytes"]:
            raise SystemExit(f"FATAL: {p.name}: size {size} != pinned {tile['size_bytes']} (run download.sh)")
        data = p.read_bytes()
        lay = layout_from_tags_a(read_ifd_a(data[:131072]))
        check_layout(lay, tile, size)
        out = bytearray()
        for row in range(DIM):
            off = lay["offsets"][row]
            out += lzw_decode_a(data[off:off + lay["counts"][row]], ROW_BYTES)
        del data
        if len(out) != SAMPLE_BYTES:
            raise SystemExit(f"FATAL: {tile['tile']}: decoded {len(out)} bytes")
        # TIFF is 'II' (little-endian) so decoded strip bytes are already LE uint16.
        raw = out
        st = stats_of(raw)
        enforce_policy(tile["tile"], st)
        target = root / sample_rel(tile)
        tmp = target.with_suffix(".tmp")
        tmp.write_bytes(raw)
        tmp.replace(target)
        st["sha256"] = hashlib.sha256(raw).hexdigest()
        stats[tile["tile"]] = st
        row = index_row(tile)
        row.update({"min": st["min"], "max": st["max"], "zero_share": round(st["zero_share"], 6),
                    "distinct_values": st["distinct"], "sha256": st["sha256"]})
        rows.append(row)
        print(f"sample {tile['tile']}: bytes={SAMPLE_BYTES} zero_share={st['zero_share']:.4f} "
              f"min={st['min']} max={st['max']} distinct={st['distinct']} mean_nonzero={st['mean_nonzero']:.1f}")
        del raw
    keep = {sample_rel(t) for t in load_tiles()}
    for stray in out_dir.iterdir():
        if f"samples/{DATASET_ID}/{SERIES_ID}/{stray.name}" not in keep:
            stray.unlink()
            print(f"removed stray {stray.name}")
    with (idx_dir / "samples.jsonl").open("w") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    (filt_dir / "ingest_stats.json").write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n")
    print(f"build: samples={len(rows)} total_bytes={SAMPLE_BYTES * len(rows)}")


def cmd_verify(args) -> None:
    dl = Path(args.downloads)
    root = Path(args.data_root)
    manifest = tomllib.loads(Path(args.manifest).read_text())
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1:
        raise SystemExit("FATAL: manifest must declare exactly the one series")
    s = series[0]
    for key, val in (("role", "primary"), ("numeric_kind", "uint"), ("bit_width", 16), ("endianness", "little"),
                     ("representation_class", "native_numeric")):
        if s.get(key) != val:
            raise SystemExit(f"FATAL: manifest series {key}={s.get(key)!r} expected {val!r}")
    tiles = load_tiles()
    idx_path = root / "index" / DATASET_ID / "samples.jsonl"
    idx = [json.loads(line) for line in idx_path.read_text().splitlines() if line.strip()]
    if len(idx) != len(tiles):
        raise SystemExit(f"FATAL: index rows {len(idx)} != tiles {len(tiles)}")
    out_dir = root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(x.name for x in out_dir.iterdir())
    expected_names = sorted(Path(sample_rel(t)).name for t in tiles)
    if on_disk != expected_names:
        raise SystemExit(f"FATAL: sample dir holds {on_disk}, expected {expected_names}")
    total = 0
    for tile, row in zip(tiles, idx):
        want = index_row(tile)
        for key, val in want.items():
            if row.get(key) != val:
                raise SystemExit(f"FATAL: index {tile['tile']} {key}={row.get(key)!r} expected {val!r}")
        sample = root / row["sample_path"]
        if sample.stat().st_size != SAMPLE_BYTES:
            raise SystemExit(f"FATAL: {sample} size {sample.stat().st_size}")
        src = dl / "tif" / tile["file_name"]
        data = src.read_bytes()
        if len(data) != tile["size_bytes"]:
            raise SystemExit(f"FATAL: {src.name} size changed")
        # independent geo checks (reader B)
        t = read_ifd_b(data[:131072])
        ps = doubles_b(data, t[33550])
        tp = doubles_b(data, t[33922])
        if round(1 / ps[0], 6) != 1125 or round(1 / ps[1], 6) != 1125:
            raise SystemExit(f"FATAL: {tile['tile']} pixel scale {ps}")
        if (tp[3], tp[4]) != (tile["ul_lon"], tile["ul_lat"]):
            raise SystemExit(f"FATAL: {tile['tile']} tiepoint {tp}")
        offs, cnts = strip_table_b(data)
        counts: collections.Counter = collections.Counter()
        with sample.open("rb") as fh:
            for r in range(DIM):
                dec = lzw_decode_b(data[offs[r]:offs[r] + cnts[r]], ROW_BYTES)
                got = fh.read(ROW_BYTES)
                if got != dec:
                    raise SystemExit(f"FATAL: {tile['tile']} row {r} differs from independent decode")
                # row-wise histogram via unpack (independent of build's memoryview cast)
                counts.update(struct.unpack("<%dH" % DIM, dec))
        del data
        st = summarize(counts)
        enforce_policy(tile["tile"], st)
        for key, rkey in (("min", "min"), ("max", "max"), ("distinct", "distinct_values")):
            if row.get(rkey) != st[key]:
                raise SystemExit(f"FATAL: index {tile['tile']} {rkey}={row.get(rkey)} recomputed {st[key]}")
        if abs(row.get("zero_share", -1) - round(st["zero_share"], 6)) > 1e-9:
            raise SystemExit(f"FATAL: index {tile['tile']} zero_share mismatch")
        if file_digest(sample, "sha256") != row.get("sha256"):
            raise SystemExit(f"FATAL: {tile['tile']} sample sha256 mismatch with index")
        total += SAMPLE_BYTES
        print(f"verified {tile['tile']}: rows={DIM} zero_share={st['zero_share']:.4f} min={st['min']} "
              f"max={st['max']} distinct={st['distinct']} top_value={st['top_value']} top_share={st['top_share']:.4f}")
    if s.get("sample_count") != len(tiles) or s.get("total_size_bytes") != total:
        raise SystemExit(f"FATAL: manifest sample_count/total_size_bytes {s.get('sample_count')}/"
                         f"{s.get('total_size_bytes')} != realized {len(tiles)}/{total}")
    if total > 1_000_000_000:
        raise SystemExit("FATAL: primary output above 1e9 bytes")
    print(f"verify ok: samples={len(tiles)} total_bytes={total}")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check-downloads")
    c.add_argument("--downloads", required=True)
    for name in ("build", "verify"):
        b = sub.add_parser(name)
        b.add_argument("--downloads", required=True)
        b.add_argument("--data-root", required=True)
        b.add_argument("--manifest", required=True)
    args = ap.parse_args()
    {"check-downloads": cmd_check_downloads, "build": cmd_build, "verify": cmd_verify}[args.cmd](args)


if __name__ == "__main__":
    main()
