#!/usr/bin/env python3
"""Semantic validation of the CADICA downloads (stdlib only, no network).

  cadica_download_check.py meta  <dataset_v5.json>
  cadica_download_check.py files <files_root_v5.json>
  cadica_download_check.py zip   <p9bpx9ctcv-5.zip> [--quick]

`zip` checks the outer container structure against the pins, then (unless
--quick) inflates the single outer member in one streaming pass, checking its
CRC32, size and the sha256 the Mendeley files API publishes for CADICA.zip,
and parses the inner zip's end-of-central-directory record from the tail of
the inflated stream. --quick only checks size and the outer central directory.
"""
from __future__ import annotations

import hashlib
import json
import os
import struct
import sys
import zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cadica_pins as P  # noqa: E402


def fail(msg: str) -> None:
    print(f"FATAL: {msg}", file=sys.stderr)
    sys.exit(1)


def check_meta(path: str) -> None:
    with open(path, "rb") as fh:
        d = json.load(fh)
    if d.get("id") != P.MENDELEY_ID:
        fail(f"metadata id {d.get('id')!r} != {P.MENDELEY_ID}")
    if d.get("version") != P.VERSION:
        fail(f"metadata version {d.get('version')!r} != {P.VERSION}")
    if (d.get("doi") or {}).get("id") != P.DOI:
        fail(f"metadata DOI {(d.get('doi') or {}).get('id')!r} != {P.DOI}")
    if d.get("name") != P.TITLE:
        fail(f"metadata title {d.get('name')!r} != {P.TITLE!r}")
    lic = d.get("data_licence") or {}
    if lic.get("short_name") != P.LICENCE_SHORT or lic.get("url") != P.LICENCE_URL:
        fail(f"licence changed: {lic!r}")
    method = d.get("method") or ""
    for needle in ("Artis Zee", "512 x 512", "10 frames per second", "PNG"):
        if needle not in method:
            fail(f"metadata method text lacks {needle!r}")
    print(f"meta ok id={d['id']} version={d['version']} doi={P.DOI} licence={lic['short_name']} "
          f"published={d.get('publish_date')}")


def check_files(path: str) -> None:
    with open(path, "rb") as fh:
        d = json.load(fh)
    if not isinstance(d, list) or len(d) != 1:
        fail(f"files listing should hold exactly one file, got {type(d).__name__} len={len(d) if isinstance(d, list) else '?'}")
    f = d[0]
    cd = f.get("content_details") or {}
    if f.get("filename") != "CADICA.zip" or f.get("id") != P.INNER_FILE_ID:
        fail(f"unexpected file entry {f.get('filename')!r} {f.get('id')!r}")
    if cd.get("sha256_hash") != P.INNER_SHA256 or int(cd.get("size", -1)) != P.OUTER_MEMBER_USIZE:
        fail(f"CADICA.zip sha256/size changed: {cd.get('sha256_hash')} {cd.get('size')}")
    print(f"files ok CADICA.zip size={cd['size']} sha256={cd['sha256_hash']}")


def check_outer_structure(path: str, fh) -> int:
    size = os.path.getsize(path)
    if size != P.ZIP_SIZE:
        fail(f"zip size {size} != {P.ZIP_SIZE}")
    fh.seek(size - 22)
    eocd = fh.read(22)
    sig, disk, cddisk, n_here, n_total, cd_size, cd_off, clen = struct.unpack("<4s4H2LH", eocd)
    if sig != b"PK\x05\x06" or n_here != 1 or n_total != 1 or clen != 0:
        fail("outer EOCD malformed or not a single-member archive")
    if cd_off != P.OUTER_CD_OFFSET or cd_size != P.OUTER_CD_SIZE:
        fail(f"outer central directory at {cd_off}/{cd_size}, pinned {P.OUTER_CD_OFFSET}/{P.OUTER_CD_SIZE}")
    fh.seek(cd_off)
    cd = fh.read(cd_size)
    (sig, _vm, _vn, flags, meth, _t, _d, crc, csize, usize, nlen, elen, clen2, _dn, _ia, _ea,
     lho) = struct.unpack_from("<4s6H3L5H2L", cd, 0)
    name = cd[46:46 + nlen].decode("utf-8")
    if sig != b"PK\x01\x02" or meth != 8 or name != P.OUTER_MEMBER:
        fail(f"outer central directory entry unexpected: method={meth} name={name!r}")
    if (crc, csize, usize, lho) != (P.OUTER_MEMBER_CRC32, P.OUTER_MEMBER_CSIZE, P.OUTER_MEMBER_USIZE,
                                     P.OUTER_LOCAL_HEADER_OFFSET):
        fail(f"outer member crc/sizes/offset changed: {crc:#x} {csize} {usize} {lho}")
    fh.seek(lho)
    lh = fh.read(30)
    sig, _v, _fl, meth2, _t, _d, _c, _cs, _us, nlen2, elen2 = struct.unpack("<4s5H3L2H", lh)
    if sig != b"PK\x03\x04" or meth2 != 8:
        fail("outer local header malformed")
    lname = fh.read(nlen2).decode("utf-8")
    if lname != P.OUTER_MEMBER:
        fail(f"outer local header name {lname!r}")
    data_start = lho + 30 + nlen2 + elen2
    if data_start + csize + 16 != cd_off:
        fail(f"outer member data span {data_start}+{csize}+16 does not end at the central directory")
    fh.seek(data_start + csize)
    dd = fh.read(16)
    if dd[:4] != b"PK\x07\x08" or struct.unpack("<3L", dd[4:]) != (crc, csize, usize):
        fail("outer data descriptor does not match the central directory")
    return data_start


def check_zip(path: str, quick: bool) -> None:
    with open(path, "rb") as fh:
        data_start = check_outer_structure(path, fh)
        if quick:
            print(f"zip structure ok size={P.ZIP_SIZE}")
            return
        fh.seek(data_start)
        remaining = P.OUTER_MEMBER_CSIZE
        dec = zlib.decompressobj(-15)
        crc = 0
        total = 0
        sha = hashlib.sha256()
        tail = b""
        while remaining > 0:
            chunk = fh.read(min(8 << 20, remaining))
            if not chunk:
                fail("unexpected EOF inside the outer member")
            remaining -= len(chunk)
            out = dec.decompress(chunk)
            if out:
                crc = zlib.crc32(out, crc)
                total += len(out)
                sha.update(out)
                tail = (tail + out)[-(1 << 16):]
        out = dec.flush()
        if out:
            crc = zlib.crc32(out, crc)
            total += len(out)
            sha.update(out)
            tail = (tail + out)[-(1 << 16):]
    if not dec.eof or dec.unused_data:
        fail("outer deflate stream did not end exactly at the member end")
    if total != P.OUTER_MEMBER_USIZE or crc != P.OUTER_MEMBER_CRC32:
        fail(f"inflated size/crc {total}/{crc:#x} != {P.OUTER_MEMBER_USIZE}/{P.OUTER_MEMBER_CRC32:#x}")
    digest = sha.hexdigest()
    if digest != P.INNER_SHA256:
        fail(f"CADICA.zip sha256 {digest} != API {P.INNER_SHA256}")
    i = tail.rfind(b"PK\x05\x06")
    if i < 0:
        fail("inner end-of-central-directory record not found")
    _sig, _a, _b, n_here, n_total, cd_size, cd_off, clen = struct.unpack("<4s4H2LH", tail[i:i + 22])
    if cd_off + cd_size + 22 + clen != total and n_total != 0xFFFF:
        fail(f"inner EOCD inconsistent: cd_off={cd_off} cd_size={cd_size} total={total}")
    print(f"zip ok size={P.ZIP_SIZE} inner_size={total} inner_crc32={crc:#010x} inner_sha256={digest} "
          f"inner_entries={n_total} inner_cd_bytes={cd_size}")


def main() -> None:
    if len(sys.argv) < 3:
        fail(__doc__)
    mode, path = sys.argv[1], sys.argv[2]
    if mode == "meta":
        check_meta(path)
    elif mode == "files":
        check_files(path)
    elif mode == "zip":
        check_zip(path, "--quick" in sys.argv[3:])
    else:
        fail(f"unknown mode {mode}")


if __name__ == "__main__":
    main()
