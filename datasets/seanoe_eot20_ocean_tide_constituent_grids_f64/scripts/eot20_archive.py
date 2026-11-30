#!/usr/bin/env python3
"""Archive helpers for the EOT20 download step (pure standard library).

``check-landing``  confirm the SEANOE record still carries the CC BY 4.0 grant.
``inflate-member`` validate the byte-range copy of the ``ocean_tides.zip``
                   member of the outer SEANOE archive (local file header, pinned
                   CRC-32 and sizes) and inflate it to the inner zip.
``check-inner``    validate the inner zip: pinned size and CRC-32, exactly the
                   17 expected constituent NetCDF members (macOS ``__MACOSX/._*``
                   AppleDouble metadata entries are ignored), every member CRC
                   (``ZipFile.testzip``) and the HDF5 signature of each member.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import struct
import sys
import zipfile
import zlib
from pathlib import Path

CONSTITUENTS = ("2N2", "J1", "K1", "K2", "M2", "M4", "MF", "MM", "N2",
                "O1", "P1", "Q1", "S1", "S2", "SA", "SSA", "T2")
MEMBER_NAME = b"ocean_tides.zip"
MEMBER_CRC32 = 0x918A5225
MEMBER_COMPRESSED = 1206356971
MEMBER_UNCOMPRESSED = 1207143982
APPLEDOUBLE_PREFIX = "__MACOSX/"
HDF5_SIGNATURE = b"\x89HDF\r\n\x1a\n"
BLOCK = 8 << 20


def member_name(constituent: str) -> str:
    return f"ocean_tides/{constituent}_ocean_eot20.nc"


def check_landing(path: Path) -> None:
    text = path.read_text(encoding="utf-8", errors="replace")
    required = (
        '"license":"https://creativecommons.org/licenses/by/4.0/"',
        "https://doi.org/10.17882/79489",
        "EOT20 - A global Empirical Ocean Tide model from multi-mission satellite altimetry",
    )
    missing = [item for item in required if item not in text]
    if missing:
        raise SystemExit(f"landing page lacks expected record fields: {missing}")
    if not re.search(r"66&deg;s to 66&deg;n|66°s to 66°n|66&deg;S to 66&deg;N", text, flags=re.IGNORECASE):
        print("warning: landing page no longer states the 66S-66N EOT20 window", file=sys.stderr)
    print("landing_ok=1 license=CC-BY-4.0 doi=10.17882/79489")


def inflate_member(member: Path, out: Path) -> None:
    with member.open("rb") as fh:
        header = fh.read(30)
        sig, _ver, flags, method, _t, _d, crc, csize, usize, nlen, elen = struct.unpack("<IHHHHHIIIHH", header)
        if sig != 0x04034B50:
            raise SystemExit("range does not start with a zip local file header")
        name = fh.read(nlen)
        fh.read(elen)
        if name != MEMBER_NAME or method != 8 or flags & 0x08:
            raise SystemExit(f"unexpected local header name={name!r} method={method} flags={flags:#x}")
        if (crc, csize, usize) != (MEMBER_CRC32, MEMBER_COMPRESSED, MEMBER_UNCOMPRESSED):
            raise SystemExit(f"local header crc/sizes {crc:#x}/{csize}/{usize} differ from the pinned central directory")
        data_start = 30 + nlen + elen
        if member.stat().st_size != data_start + csize:
            raise SystemExit(f"range size {member.stat().st_size} != {data_start + csize}")
        decomp = zlib.decompressobj(-15)
        running = 0
        written = 0
        consumed = 0
        tmp = out.with_name(out.name + ".part")
        with tmp.open("wb") as dst:
            while True:
                block = fh.read(BLOCK)
                if not block:
                    break
                consumed += len(block)
                chunk = decomp.decompress(block)
                running = zlib.crc32(chunk, running)
                written += len(chunk)
                dst.write(chunk)
            tail = decomp.flush()
            running = zlib.crc32(tail, running)
            written += len(tail)
            dst.write(tail)
        if not decomp.eof or decomp.unused_data or consumed != csize:
            raise SystemExit(f"deflate stream ended badly (eof={decomp.eof} unused={len(decomp.unused_data)} consumed={consumed})")
        if running != MEMBER_CRC32 or written != MEMBER_UNCOMPRESSED:
            raise SystemExit(f"inflated crc/size {running:#x}/{written} != pinned {MEMBER_CRC32:#x}/{MEMBER_UNCOMPRESSED}")
        tmp.replace(out)
    print(f"inflate_ok=1 bytes={written} crc32={running:08x}")


def check_inner(path: Path, report: Path | None) -> None:
    size = path.stat().st_size
    if size != MEMBER_UNCOMPRESSED:
        raise SystemExit(f"inner zip size {size} != {MEMBER_UNCOMPRESSED}")
    running = 0
    sha = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            block = fh.read(BLOCK)
            if not block:
                break
            running = zlib.crc32(block, running)
            sha.update(block)
    if running != MEMBER_CRC32:
        raise SystemExit(f"inner zip crc {running:#x} != {MEMBER_CRC32:#x}")
    with zipfile.ZipFile(path) as zf:
        all_files = [info for info in zf.infolist() if not info.is_dir()]
        # The archive was zipped on macOS and carries AppleDouble resource-fork
        # entries (__MACOSX/.../._*). They are Finder metadata, not data: they
        # are CRC-tested with the rest but otherwise ignored.
        apple = [info for info in all_files if info.filename.startswith(APPLEDOUBLE_PREFIX)]
        for info in apple:
            if not info.filename.rsplit("/", 1)[-1].startswith("._") or info.file_size > 1 << 20:
                raise SystemExit(f"unexpected __MACOSX entry {info.filename} ({info.file_size} bytes)")
        infos = [info for info in all_files if not info.filename.startswith(APPLEDOUBLE_PREFIX)]
        names = sorted(info.filename for info in infos)
        expected = sorted(member_name(c) for c in CONSTITUENTS)
        if names != expected:
            raise SystemExit(f"inner zip members differ from the 17 expected constituents: {names}")
        print(f"ignored_appledouble={[info.filename for info in apple]}")
        bad = zf.testzip()
        if bad is not None:
            raise SystemExit(f"inner zip member {bad} fails its CRC check")
        members = {}
        for info in infos:
            with zf.open(info) as fh:
                if fh.read(8) != HDF5_SIGNATURE:
                    raise SystemExit(f"{info.filename} is not an HDF5/NetCDF4 file")
            members[info.filename] = {"file_size": info.file_size, "compress_size": info.compress_size,
                                      "crc32": f"{info.CRC:08x}"}
    summary = {"inner_zip_bytes": size, "inner_zip_crc32": f"{running:08x}", "inner_zip_sha256": sha.hexdigest(),
               "members": members, "ignored_appledouble": sorted(info.filename for info in apple)}
    if report:
        report.write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n")
    print(f"inner_ok=1 members={len(members)} sha256={sha.hexdigest()}")


def main() -> None:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check-landing")
    p.add_argument("path", type=Path)
    p = sub.add_parser("inflate-member")
    p.add_argument("member", type=Path)
    p.add_argument("out", type=Path)
    p = sub.add_parser("check-inner")
    p.add_argument("path", type=Path)
    p.add_argument("--report", type=Path)
    args = parser.parse_args()
    if args.cmd == "check-landing":
        check_landing(args.path)
    elif args.cmd == "inflate-member":
        inflate_member(args.member, args.out)
    else:
        check_inner(args.path, args.report)


if __name__ == "__main__":
    main()
