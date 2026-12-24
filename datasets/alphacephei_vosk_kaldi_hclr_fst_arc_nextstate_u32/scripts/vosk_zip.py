#!/usr/bin/env python3
"""Pure-stdlib helpers for the Vosk HCLr recipe: models-page parsing and ZIP
central-directory / local-header / raw-deflate member handling.

All network I/O is done by curl in the shell scripts; this module only parses
bytes that curl already fetched.

Subcommands
  models-page  <models.html>                 -> TSV: name, license_cell, url
  central-dir  <tail.bin> <zip_size>         -> JSON list of CD entries
  local-header <hdr.bin> <name> <lh_offset> [method] -> prints data_start (absolute)
  inflate-check <member.deflate> <crc32> <usize> [--out PATH]
"""
from __future__ import annotations

import html
import json
import re
import struct
import sys
import zlib
from pathlib import Path

EOCD_SIG = 0x06054B50
ZIP64_EOCD_SIG = 0x06064B50
ZIP64_LOC_SIG = 0x07064B50
CD_SIG = 0x02014B50
LH_SIG = 0x04034B50


# --------------------------------------------------------------------------
# Models page
# --------------------------------------------------------------------------
def parse_models_page(text: str) -> list[tuple[str, str, str]]:
    """Return (model_name, license_cell, zip_url) for every table row with a zip link."""
    rows = []
    for row in re.findall(r"<tr>(.*?)</tr>", text, re.S):
        links = re.findall(r'href="([^"]*\.zip)"', row)
        cells = [
            html.unescape(re.sub(r"<[^>]+>", "", c)).strip()
            for c in re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)
        ]
        if not links or not cells:
            continue
        rows.append((cells[0], cells[-1], links[0]))
    return rows


# --------------------------------------------------------------------------
# ZIP central directory
# --------------------------------------------------------------------------
def parse_central_directory(tail: bytes, zip_size: int) -> list[dict]:
    """Parse the central directory from the last len(tail) bytes of a zip of zip_size bytes."""
    base = zip_size - len(tail)  # absolute offset of tail[0]
    pos = tail.rfind(struct.pack("<I", EOCD_SIG))
    if pos < 0:
        raise ValueError("EOCD signature not found in tail")
    (_sig, _disk, _cd_disk, _n_disk, n_total, cd_size, cd_off, _clen) = struct.unpack_from(
        "<IHHHHIIH", tail, pos
    )
    if n_total == 0xFFFF or cd_size == 0xFFFFFFFF or cd_off == 0xFFFFFFFF:
        loc = pos - 20
        if loc < 0 or struct.unpack_from("<I", tail, loc)[0] != ZIP64_LOC_SIG:
            raise ValueError("zip64 locator missing")
        _s, _d, z64_off, _nd = struct.unpack_from("<IIQI", tail, loc)
        rel = z64_off - base
        if rel < 0:
            raise ValueError("zip64 EOCD outside fetched tail")
        if struct.unpack_from("<I", tail, rel)[0] != ZIP64_EOCD_SIG:
            raise ValueError("bad zip64 EOCD signature")
        (_s, _sz, _vm, _vn, _dn, _dcd, _ndisk, n_total, cd_size, cd_off) = struct.unpack_from(
            "<IQHHIIQQQQ", tail, rel
        )
    rel = cd_off - base
    if rel < 0:
        raise ValueError(f"central directory starts before fetched tail (need {zip_size - cd_off} bytes)")
    entries = []
    p = rel
    for _ in range(n_total):
        if struct.unpack_from("<I", tail, p)[0] != CD_SIG:
            raise ValueError(f"bad CD signature at {base + p}")
        (
            _sig, _vmade, _vneed, gpflag, method, _mtime, _mdate, crc, csize, usize,
            nlen, xlen, klen, _dstart, _iattr, _eattr, lh_off,
        ) = struct.unpack_from("<IHHHHHHIIIHHHHHII", tail, p)
        name = tail[p + 46 : p + 46 + nlen].decode("utf-8", errors="strict")
        extra = tail[p + 46 + nlen : p + 46 + nlen + xlen]
        # zip64 extended information
        q = 0
        while q + 4 <= len(extra):
            hid, hlen = struct.unpack_from("<HH", extra, q)
            if hid == 0x0001:
                vals = extra[q + 4 : q + 4 + hlen]
                k = 0
                if usize == 0xFFFFFFFF:
                    usize = struct.unpack_from("<Q", vals, k)[0]
                    k += 8
                if csize == 0xFFFFFFFF:
                    csize = struct.unpack_from("<Q", vals, k)[0]
                    k += 8
                if lh_off == 0xFFFFFFFF:
                    lh_off = struct.unpack_from("<Q", vals, k)[0]
                    k += 8
            q += 4 + hlen
        entries.append(
            {
                "name": name,
                "method": method,
                "gpflag": gpflag,
                "crc32": crc,
                "compressed_size": csize,
                "uncompressed_size": usize,
                "local_header_offset": lh_off,
                "cd_name_len": nlen,
                "cd_extra_len": xlen,
            }
        )
        p += 46 + nlen + xlen + klen
    if p - rel != cd_size:
        raise ValueError(f"CD size mismatch: parsed {p - rel} declared {cd_size}")
    return entries


def parse_local_header(hdr: bytes, expected_name: str, expected_method: int = 8) -> int:
    """Return the offset of the member data relative to the local header start."""
    if len(hdr) < 30 or struct.unpack_from("<I", hdr, 0)[0] != LH_SIG:
        raise ValueError("bad local header signature")
    (_sig, _vneed, _flag, method, _t, _d, _crc, _cs, _us, nlen, xlen) = struct.unpack_from(
        "<IHHHHHIIIHH", hdr, 0
    )
    if method != expected_method:
        raise ValueError(f"local header method {method} != expected {expected_method}")
    if len(hdr) < 30 + nlen:
        raise ValueError("local header truncated")
    name = hdr[30 : 30 + nlen].decode("utf-8", errors="strict")
    if name != expected_name:
        raise ValueError(f"local header name {name!r} != {expected_name!r}")
    return 30 + nlen + xlen


def inflate_member(path: Path, crc_expected: int, usize_expected: int, out: Path | None = None) -> bytes | None:
    """Raw-inflate a deflate stream, check CRC32 and size; optionally write output.

    Returns the data if out is None, else streams to out and returns None.
    """
    d = zlib.decompressobj(-15)
    crc = 0
    total = 0
    chunks = [] if out is None else None
    fo = open(out, "wb") if out is not None else None
    try:
        with open(path, "rb") as f:
            while True:
                buf = f.read(1 << 22)
                if not buf:
                    break
                piece = d.decompress(buf)
                crc = zlib.crc32(piece, crc)
                total += len(piece)
                if fo is not None:
                    fo.write(piece)
                else:
                    chunks.append(piece)
        piece = d.flush()
        crc = zlib.crc32(piece, crc)
        total += len(piece)
        if fo is not None:
            fo.write(piece)
        else:
            chunks.append(piece)
    finally:
        if fo is not None:
            fo.close()
    if not d.eof:
        raise ValueError(f"{path}: deflate stream did not terminate")
    if d.unused_data:
        raise ValueError(f"{path}: {len(d.unused_data)} trailing bytes after deflate stream")
    if total != usize_expected:
        raise ValueError(f"{path}: inflated size {total} != {usize_expected}")
    if crc != crc_expected:
        raise ValueError(f"{path}: CRC32 {crc:08x} != {crc_expected:08x}")
    return None if chunks is None else b"".join(chunks)


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__, file=sys.stderr)
        return 2
    cmd = argv[0]
    if cmd == "models-page":
        text = Path(argv[1]).read_text(encoding="utf-8")
        for name, lic, url in parse_models_page(text):
            print(f"{name}\t{lic}\t{url}")
        return 0
    if cmd == "central-dir":
        tail = Path(argv[1]).read_bytes()
        print(json.dumps(parse_central_directory(tail, int(argv[2]))))
        return 0
    if cmd == "local-header":
        hdr = Path(argv[1]).read_bytes()
        rel = parse_local_header(hdr, argv[2], int(argv[4]) if len(argv) > 4 else 8)
        print(int(argv[3]) + rel)
        return 0
    if cmd == "inflate-check":
        out = None
        if len(argv) > 4 and argv[4] == "--out":
            out = Path(argv[5])
        inflate_member(Path(argv[1]), int(argv[2]), int(argv[3]), out=out or Path("/dev/null"))
        print("inflate_ok")
        return 0
    if cmd == "sources-table":
        # argv: probe.tsv (name, license, url, zip_bytes) and the tails dir
        print("\t".join(SOURCES_COLUMNS))
        for line in Path(argv[1]).read_text(encoding="utf-8").splitlines():
            name, lic, url, size = line.split("\t")
            tail = (Path(argv[2]) / f"{name}.tail").read_bytes()
            ents = parse_central_directory(tail, int(size))
            h = [e for e in ents if e["name"] == f"{name}/graph/HCLr.fst" or e["name"] == f"{name}/HCLr.fst"]
            if not h:
                print(f"skip {name}: no HCLr.fst member", file=sys.stderr)
                continue
            if len(h) != 1 or h[0]["method"] != 8:
                raise SystemExit(f"{name}: unexpected HCLr member set {h}")
            r = [e for e in ents if e["name"] == f"{name}/README"]
            e = h[0]
            row = [name, lic, url, size, e["name"], e["local_header_offset"], e["compressed_size"],
                   e["uncompressed_size"], e["crc32"], e["cd_extra_len"]]
            if r:
                rr = r[0]
                row += [rr["name"], rr["local_header_offset"], rr["compressed_size"],
                        rr["uncompressed_size"], rr["crc32"], rr["method"]]
            else:
                row += ["-", "-", "-", "-", "-", "-"]
            print("\t".join(str(x) for x in row))
        return 0
    if cmd == "check-entry":
        # argv: tail.bin zip_bytes member lh_offset csize usize crc32
        tail = Path(argv[1]).read_bytes()
        ents = {e["name"]: e for e in parse_central_directory(tail, int(argv[2]))}
        e = ents.get(argv[3])
        if e is None:
            raise SystemExit(f"member {argv[3]} not in central directory")
        got = (e["local_header_offset"], e["compressed_size"], e["uncompressed_size"], e["crc32"])
        want = tuple(int(x) for x in argv[4:8])
        if got != want:
            raise SystemExit(f"central directory entry changed for {argv[3]}: {got} != pinned {want}")
        print("entry_ok")
        return 0
    print(f"unknown command {cmd}", file=sys.stderr)
    return 2


SOURCES_COLUMNS = [
    "model", "license_cell", "zip_url", "zip_bytes",
    "hclr_member", "hclr_lh_offset", "hclr_csize", "hclr_usize", "hclr_crc32", "hclr_cd_extra_len",
    "readme_member", "readme_lh_offset", "readme_csize", "readme_usize", "readme_crc32", "readme_method",
]


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
