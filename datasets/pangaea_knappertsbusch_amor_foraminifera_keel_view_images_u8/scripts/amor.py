#!/usr/bin/env python3
"""Shared helpers for the PANGAEA.855899 AMOR keel-view TIFF recipe (pure stdlib).

Subcommands (used by download.sh / build.sh):
  selftest                                  synthetic TIFF / zip / table round-trips
  table --table T --selection S             re-derive the slide selection from the PANGAEA textfile
  list --selection S                        print "<zip name>\t<url>\t<size>" per selected slide
  check-zip --file Z --selection S          validate one downloaded slide zip against its pins
"""
from __future__ import annotations

import argparse
import hashlib
import io
import re
import struct
import sys
import zipfile
import zlib
from pathlib import Path

DATASET_DOI = "10.1594/PANGAEA.855899"
LICENSE_LINE = "License:\tCreative Commons Attribution 3.0 Unported (CC-BY-3.0) (URI: https://creativecommons.org/licenses/by/3.0/)"
TABLE_HEADER = [
    "Event",
    "Sample label",
    "Slide",
    "URL file (Text files containing analyse...)",
    "URL file (Raw images of menardiform glo...)",
    "URL file (Tiff images of menardiform gl...)",
]
TABLE_ROWS = 140
SELECT_EVERY = 4  # data rows 0, 4, 8, ... (0-based, table order)
URL_PREFIX = "https://store.pangaea.de/Publications/KnappertsbuschM_2016/IMAGES/"
WIDTH, HEIGHT = 640, 480
PIXELS = WIDTH * HEIGHT
SELECTION_FIELDS = ["row", "event", "sample_label", "slide", "zip_name", "url", "size", "etag", "cd_sha256", "sha256", "n_tif", "n_other"]
AUX_SUFFIXES = ("list_of_files.txt", "list_of_files_corr.txt", "log.txt", ".ini")


# --------------------------------------------------------------------------- PANGAEA table
def parse_table(text: str) -> list[dict]:
    if "/* DATA DESCRIPTION:" not in text or "*/" not in text:
        raise ValueError("not a PANGAEA textfile (no metadata header)")
    head, body = text.split("*/", 1)
    if DATASET_DOI not in head:
        raise ValueError("textfile does not cite " + DATASET_DOI)
    if LICENSE_LINE not in head:
        raise ValueError("license line changed or missing (expected CC-BY-3.0)")
    lines = [line for line in body.strip("\r\n").splitlines() if line.strip()]
    header = lines[0].rstrip("\r").split("\t")
    if header != TABLE_HEADER:
        raise ValueError(f"unexpected table header {header!r}")
    rows = []
    for number, line in enumerate(lines[1:]):
        cols = line.rstrip("\r").split("\t")
        if len(cols) != len(TABLE_HEADER):
            raise ValueError(f"row {number}: {len(cols)} columns")
        tiff_url = cols[5]
        if not tiff_url.startswith(URL_PREFIX) or not tiff_url.endswith("K_Tiff.zip"):
            raise ValueError(f"row {number}: unexpected TIFF url {tiff_url!r}")
        rows.append({"row": number, "event": cols[0], "sample_label": cols[1], "slide": cols[2], "url": tiff_url,
                     "zip_name": tiff_url.rsplit("/", 1)[1]})
    if len(rows) != TABLE_ROWS:
        raise ValueError(f"expected {TABLE_ROWS} data rows, got {len(rows)}")
    if len({row["zip_name"] for row in rows}) != TABLE_ROWS:
        raise ValueError("duplicate TIFF zip names in table")
    return rows


def select_rows(rows: list[dict]) -> list[dict]:
    return [row for row in rows if row["row"] % SELECT_EVERY == 0]


def read_selection(path: Path) -> list[dict]:
    lines = path.read_text(encoding="utf-8").splitlines()
    if lines[0].split("\t") != SELECTION_FIELDS:
        raise ValueError("selection.tsv header mismatch")
    out = []
    for line in lines[1:]:
        cols = line.split("\t")
        rec = dict(zip(SELECTION_FIELDS, cols))
        for key in ("row", "size", "n_tif", "n_other"):
            rec[key] = int(rec[key])
        out.append(rec)
    return out


def check_table(table: Path, selection: Path) -> list[dict]:
    rows = parse_table(table.read_text(encoding="utf-8"))
    chosen = select_rows(rows)
    pinned = read_selection(selection)
    if len(chosen) != len(pinned):
        raise ValueError(f"selection re-derivation: {len(chosen)} rows vs {len(pinned)} pinned")
    for got, pin in zip(chosen, pinned):
        for key in ("row", "event", "sample_label", "slide", "url", "zip_name"):
            if got[key] != pin[key]:
                raise ValueError(f"selection mismatch at row {pin['row']} field {key}: {got[key]!r} != {pin[key]!r}")
    holes = {row["event"] for row in chosen}
    if holes != {"154-925B", "154-926A"}:
        raise ValueError(f"selection must keep both holes, got {sorted(holes)}")
    return pinned


# --------------------------------------------------------------------------- zip central directory
def central_directory(blob: bytes, total_size: int) -> tuple[int, bytes]:
    """Return (offset, bytes) of the central directory + end record given the file tail.

    `blob` holds the last len(blob) bytes of a file of `total_size` bytes.
    """
    eocd = blob.rfind(b"PK\x05\x06")
    if eocd < 0 or len(blob) - eocd < 22:
        raise ValueError("zip end-of-central-directory record not found")
    (_sig, disk, cd_disk, n_disk, n_total, cd_size, cd_off, comment_len) = struct.unpack_from("<IHHHHIIH", blob, eocd)
    if disk or cd_disk or n_disk != n_total:
        raise ValueError("multi-disk zip not supported")
    if eocd + 22 + comment_len != len(blob):
        raise ValueError("trailing data after zip end record")
    start_in_blob = cd_off - (total_size - len(blob))
    if start_in_blob < 0 or start_in_blob + cd_size != eocd:
        raise ValueError("central directory not contained in tail / inconsistent offsets")
    return cd_off, blob[start_in_blob:]


def cd_entries(cd: bytes) -> list[tuple[str, int, int, int]]:
    """(name, crc32, compressed, uncompressed) for every central directory entry."""
    out = []
    pos = 0
    while cd[pos:pos + 4] == b"PK\x01\x02":
        (crc, csize, usize, nlen, xlen, clen) = struct.unpack_from("<IIIHHH", cd, pos + 16)
        name = cd[pos + 46:pos + 46 + nlen].decode("cp437")
        out.append((name, crc, csize, usize))
        pos += 46 + nlen + xlen + clen
    if cd[pos:pos + 4] != b"PK\x05\x06":
        raise ValueError("malformed central directory")
    return out


def classify_member(name: str) -> str:
    """'tif' for specimen TIFFs, 'aux' for AMOR text/ini files, 'dir', else 'unknown'."""
    if name.endswith("/"):
        return "dir"
    base = name.rsplit("/", 1)[-1]
    if base.lower().endswith(".tif"):
        return "tif"
    if base.lower().endswith(AUX_SUFFIXES):
        return "aux"
    return "unknown"


# --------------------------------------------------------------------------- TIFF
TYPE_SIZES = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8}


def parse_tiff(data: bytes) -> bytes:
    """Validate a baseline AMOR TIFF and return its 307,200-byte strip raster. Reject anything else."""
    if len(data) < 8 or data[:4] != b"II*\x00":
        raise ValueError("not a little-endian (II) classic TIFF")
    ifd = struct.unpack_from("<I", data, 4)[0]
    if ifd < 8 or ifd + 2 > len(data):
        raise ValueError("IFD offset out of range")
    count = struct.unpack_from("<H", data, ifd)[0]
    if ifd + 2 + 12 * count + 4 > len(data):
        raise ValueError("IFD truncated")
    tags: dict[int, tuple[int, int, int, list[int]]] = {}
    for k in range(count):
        tag, typ, n, raw = struct.unpack_from("<HHI4s", data, ifd + 2 + 12 * k)
        if tag in tags:
            raise ValueError(f"duplicate tag {tag}")
        values: list[int] = []
        if typ in (3, 4) and n >= 1:
            size = TYPE_SIZES[typ] * n
            if size <= 4:
                buf, base = raw, 0
            else:
                base = struct.unpack("<I", raw)[0]
                if base + size > len(data):
                    raise ValueError(f"tag {tag} values out of range")
                buf = data
            fmt = "<H" if typ == 3 else "<I"
            values = [struct.unpack_from(fmt, buf, base + TYPE_SIZES[typ] * i)[0] for i in range(n)]
        tags[tag] = (typ, n, struct.unpack("<I", raw)[0], values)
    next_ifd = struct.unpack_from("<I", data, ifd + 2 + 12 * count)[0]
    if next_ifd != 0:
        raise ValueError("multi-page TIFF")

    def scalar(tag: int, default: int | None = None) -> int:
        if tag not in tags:
            if default is None:
                raise ValueError(f"missing tag {tag}")
            return default
        typ, n, _raw, values = tags[tag]
        if typ not in (3, 4) or n != 1:
            raise ValueError(f"tag {tag}: expected one SHORT/LONG, got type {typ} count {n}")
        return values[0]

    checks = {256: WIDTH, 257: HEIGHT, 258: 8, 259: 1, 262: 1, 277: 1}
    for tag, want in checks.items():
        got = scalar(tag)
        if got != want:
            raise ValueError(f"tag {tag} = {got}, expected {want}")
    if scalar(284, 1) != 1:
        raise ValueError("PlanarConfiguration != 1")
    if scalar(266, 1) != 1:
        raise ValueError("FillOrder != 1")
    if scalar(274, 1) != 1:
        raise ValueError("Orientation != 1 (top-left)")
    if 317 in tags and scalar(317) != 1:
        raise ValueError("Predictor present")
    if 320 in tags:
        raise ValueError("ColorMap present")
    if 338 in tags:
        raise ValueError("ExtraSamples present")
    rows_per_strip = scalar(278, HEIGHT)
    if rows_per_strip < HEIGHT:
        raise ValueError("more than one strip")
    for tag in (273, 279):
        if tag not in tags or tags[tag][0] not in (3, 4) or tags[tag][1] != 1:
            raise ValueError(f"tag {tag}: expected a single SHORT/LONG strip entry")
    offset = tags[273][3][0]
    nbytes = tags[279][3][0]
    if nbytes != PIXELS:
        raise ValueError(f"StripByteCounts {nbytes} != {PIXELS}")
    if offset + nbytes > len(data):
        raise ValueError("strip out of range")
    return data[offset:offset + nbytes]


AMOR_SOFTWARE = b"National Instruments IMAQ"
# Contents.htm: "The name of each Tiff image is always 15 characters long" (3 hole + 6 core/section/depth
# + slide letter + 'K' keel view + 2 field + 2 specimen digits). Names outside this convention are
# hand-edited derivatives (e.g. 925075072aK2701keelpainted.tif) and are excluded.
AMOR_NAME_RE = re.compile(r"^[0-9]{3}[0-9A-Z]{6}[a-z]K[0-9]{4}\.tif$")


def name_reason(member: str, zip_name: str) -> str:
    """'' when the TIFF member's base name follows the AMOR convention and starts with the slide
    stem (zip name minus '_Tiff.zip'); otherwise 'nonstandard_name:<base>'."""
    base = member.rsplit("/", 1)[-1]
    stem = zip_name.removesuffix("_Tiff.zip")
    if AMOR_NAME_RE.match(base) and base.startswith(stem):
        return ""
    return "nonstandard_name:" + base


def tiff_software(data: bytes) -> bytes:
    """ASCII value of the Software tag (305), without trailing NUL/space; b'' when absent."""
    ifd = struct.unpack_from("<I", data, 4)[0]
    count = struct.unpack_from("<H", data, ifd)[0]
    for k in range(count):
        tag, typ, n, raw = struct.unpack_from("<HHI4s", data, ifd + 2 + 12 * k)
        if tag == 305 and typ == 2:
            if n <= 4:
                value = raw[:n]
            else:
                off = struct.unpack("<I", raw)[0]
                value = data[off:off + n]
            return value.rstrip(b"\x00 ")
    return b""


def amor_raster(data: bytes) -> tuple[bytes | None, str]:
    """(raster, '') for an AMOR/IMAQ-written frame; (None, reason) for a valid-format TIFF that a
    different program re-saved (excluded, never coerced). Format violations raise ValueError."""
    raster = parse_tiff(data)
    software = tiff_software(data)
    if software != AMOR_SOFTWARE:
        return None, "foreign_writer:" + software.decode("latin-1")
    return raster, ""


def make_tiff(pixels: bytes, short_offsets: bool = False, strip_first: bool = True, override: dict | None = None,
              software: bytes = AMOR_SOFTWARE + b"\x00") -> bytes:
    """Build a synthetic baseline TIFF (self-test only); the Software string is appended after the IFD."""
    vals = {256: WIDTH, 257: HEIGHT, 258: 8, 259: 1, 262: 1, 277: 1, 278: HEIGHT, 279: len(pixels)}
    vals.update(override or {})
    entries = sorted(set(vals) | {273, 305})
    ifd_size = 2 + 12 * len(entries) + 4
    if strip_first:
        strip_off, ifd_off = 8, 8 + len(pixels)
    else:
        ifd_off, strip_off = 8, 8 + ifd_size
    out = bytearray(b"II*\x00" + struct.pack("<I", ifd_off))
    ifd = bytearray(struct.pack("<H", len(entries)))
    for tag in entries:
        if tag == 273:
            if short_offsets:
                ifd += struct.pack("<HHIHH", 273, 3, 1, strip_off, 0)
            else:
                ifd += struct.pack("<HHII", 273, 4, 1, strip_off)
        elif tag == 279:
            ifd += struct.pack("<HHII", 279, 4, 1, vals[tag])
        elif tag == 305 and len(software) <= 4:
            ifd += struct.pack("<HHI", 305, 2, len(software)) + software.ljust(4, b"\x00")
        elif tag == 305:
            ifd += struct.pack("<HHII", 305, 2, len(software), 8 + len(pixels) + ifd_size)
        else:
            ifd += struct.pack("<HHIHH", tag, 3, 1, vals[tag], 0)
    ifd += struct.pack("<I", 0)
    if strip_first:
        out += pixels + ifd
    else:
        out += ifd + pixels
    if len(software) > 4:
        out += software
    return bytes(out)


# --------------------------------------------------------------------------- zip validation
def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def check_zip(path: Path, pin: dict) -> tuple[list[str], list[str]]:
    """Validate a slide zip against its pins; return (TIFF member names in archive order,
    'member (reason)' for members excluded at build by the name or writer rule)."""
    size = path.stat().st_size
    if size != pin["size"]:
        raise ValueError(f"{path.name}: size {size} != pinned {pin['size']}")
    if len(pin["sha256"]) != 64:
        raise ValueError(f"{path.name}: no whole-file sha256 pin in selection.tsv")
    whole = file_sha256(path)
    if whole != pin["sha256"]:
        raise ValueError(f"{path.name}: sha256 {whole} != pinned {pin['sha256']}")
    with path.open("rb") as fh:
        tail_len = min(size, 1 << 16)
        fh.seek(size - tail_len)
        tail = fh.read()
    _off, cd = central_directory(tail, size)
    digest = hashlib.sha256(cd).hexdigest()
    if digest != pin["cd_sha256"]:
        raise ValueError(f"{path.name}: central directory sha256 {digest} != pinned {pin['cd_sha256']}")
    tifs = []
    foreign = []
    other = 0
    with zipfile.ZipFile(path) as zf:
        bad = zf.testzip()
        if bad is not None:
            raise ValueError(f"{path.name}: CRC failure in member {bad}")
        for info in zf.infolist():
            kind = classify_member(info.filename)
            if kind == "unknown":
                raise ValueError(f"{path.name}: unexpected member {info.filename!r}")
            if kind == "tif":
                try:
                    raster, reason = amor_raster(zf.read(info))
                except (ValueError, struct.error) as exc:
                    raise ValueError(f"{path.name}: {info.filename}: {exc}") from exc
                tifs.append(info.filename)
                reason = name_reason(info.filename, pin["zip_name"]) or reason
                if reason:
                    foreign.append(f"{info.filename} ({reason})")
            elif kind == "aux":
                other += 1
    if len(tifs) != pin["n_tif"] or other != pin["n_other"]:
        raise ValueError(f"{path.name}: {len(tifs)} tif / {other} aux members, pinned {pin['n_tif']} / {pin['n_other']}")
    if len({t.rsplit('/', 1)[-1] for t in tifs}) != len(tifs):
        raise ValueError(f"{path.name}: duplicate TIFF base names")
    if len(foreign) == len(tifs):
        raise ValueError(f"{path.name}: no keepable AMOR TIFF in archive")
    return tifs, foreign


# --------------------------------------------------------------------------- self-test
def selftest() -> None:
    px = bytes((i * 7 + (i // WIDTH) * 3) & 0xFF for i in range(PIXELS))
    for short in (False, True):
        for first in (True, False):
            blob = make_tiff(px, short_offsets=short, strip_first=first)
            assert parse_tiff(blob) == px
            assert amor_raster(blob) == (px, "")
    raster, reason = amor_raster(make_tiff(px, software=b"Adobe Photoshop 7.0\x00"))
    assert raster is None and reason == "foreign_writer:Adobe Photoshop 7.0", reason
    raster, reason = amor_raster(make_tiff(px, software=b"abc\x00"))  # inline (<= 4 bytes) value
    assert raster is None and reason == "foreign_writer:abc", reason
    bad_cases = [
        make_tiff(px, override={258: 16}),
        make_tiff(px, override={259: 5}),
        make_tiff(px, override={262: 0}),
        make_tiff(px, override={277: 3}),
        make_tiff(px, override={256: 641}),
        make_tiff(px, override={278: 240}),
        make_tiff(px[:-1] + b"", override={279: PIXELS - 1}),
        b"MM\x00*" + make_tiff(px)[4:],
        make_tiff(px)[:1000],
    ]
    for case in bad_cases:
        try:
            parse_tiff(case)
        except (ValueError, struct.error):
            continue
        raise AssertionError("invalid TIFF accepted")
    assert name_reason("925011002aK_Tiff/925011002aK0101.tif", "925011002aK_Tiff.zip") == ""
    assert name_reason("925075072aK_Tiff/925075072aK2701keelpainted.tif", "925075072aK_Tiff.zip") == \
        "nonstandard_name:925075072aK2701keelpainted.tif"
    assert name_reason("925011002aK_Tiff/925011002aK0101.tif", "925011002eK_Tiff.zip").startswith("nonstandard_name:")
    assert name_reason("925011002aK_Tiff/925011002aK101.tif", "925011002aK_Tiff.zip").startswith("nonstandard_name:")
    # zip central directory round trip
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("S_Tiff/", b"")
        zf.writestr("S_Tiff/SK0101.tif", make_tiff(px))
        zf.writestr("S_Tiff/log.txt", b"AMOR")
    blob = buf.getvalue()
    for tail in (blob, blob[-200:]):
        off, cd = central_directory(tail, len(blob))
        assert blob[off:] == cd
        names = [e[0] for e in cd_entries(cd)]
        assert names == ["S_Tiff/", "S_Tiff/SK0101.tif", "S_Tiff/log.txt"], names
        crc = [e[1] for e in cd_entries(cd)][1]
        assert crc == zlib.crc32(make_tiff(px))
    assert [classify_member(n) for n in ("a/", "a/x.tif", "a/CAL_x.ini", "a/List_of_files_corr.txt", "a/x.r")] == ["dir", "tif", "aux", "aux", "unknown"]
    # table parser
    head = "/* DATA DESCRIPTION:\nCitation:\tx https://doi.org/" + DATASET_DOI + "\n" + LICENSE_LINE + "\n*/\n"
    rows = ["\t".join(TABLE_HEADER)]
    for i in range(TABLE_ROWS):
        ev = "154-926A" if i >= 136 else "154-925B"
        rows.append("\t".join([ev, f"lab{i}", "a", "t", "r", f"{URL_PREFIX}d/{i:03d}aK_Tiff.zip"]))
    parsed = parse_table(head + "\n".join(rows) + "\n")
    sel = select_rows(parsed)
    assert len(sel) == 35 and sel[0]["row"] == 0 and sel[-1]["row"] == 136 and sel[-1]["event"] == "154-926A"
    try:
        parse_table(head.replace("CC-BY-3.0", "CC-BY-NC-3.0") + "\n".join(rows))
        raise AssertionError("license change not detected")
    except ValueError:
        pass
    print("amor selftest ok")


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    p = sub.add_parser("table"); p.add_argument("--table", required=True); p.add_argument("--selection", required=True)
    p = sub.add_parser("list"); p.add_argument("--selection", required=True)
    p = sub.add_parser("check-zip"); p.add_argument("--file", required=True); p.add_argument("--selection", required=True)
    p.add_argument("--name", help="zip name to look up (default: basename of --file without .part)")
    args = ap.parse_args()
    if args.cmd == "selftest":
        selftest()
    elif args.cmd == "table":
        pinned = check_table(Path(args.table), Path(args.selection))
        print(f"table ok: {len(pinned)} selected slides re-derived from {TABLE_ROWS} rows")
    elif args.cmd == "list":
        for rec in read_selection(Path(args.selection)):
            print(f"{rec['zip_name']}\t{rec['url']}\t{rec['size']}")
    elif args.cmd == "check-zip":
        path = Path(args.file)
        name = args.name or path.name.removesuffix(".part")
        pins = {rec["zip_name"]: rec for rec in read_selection(Path(args.selection))}
        if name not in pins:
            raise SystemExit(f"{name} is not in the selection")
        try:
            tifs, foreign = check_zip(path, pins[name])
        except (ValueError, zipfile.BadZipFile, struct.error) as exc:
            print(f"INVALID {exc}", file=sys.stderr)
            return 1
        print(f"zip ok {name}: {len(tifs)} TIFFs, {len(foreign)} excluded at build (name/writer rule)" +
              "".join(f"\n  excluded {f}" for f in foreign))
    return 0


if __name__ == "__main__":
    sys.exit(main())
