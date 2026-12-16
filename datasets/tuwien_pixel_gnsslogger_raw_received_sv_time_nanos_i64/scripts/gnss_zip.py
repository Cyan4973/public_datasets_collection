#!/usr/bin/env python3
"""ZIP helpers for the TU Wien Pixel GnssLogger recipe (pure stdlib).

Subcommands (all network I/O happens in download.sh / discover.sh via curl):
  check-record  validate the InvenioRDM record JSON (license, file size, md5)
  locate-cd     print "start<TAB>end" of the central directory from a tail range
  derive        parse the central directory, write the member table (TSV)
  check-range   check a 206 response header file's Content-Range
  check-member  inflate one range-fetched member, check DEFLATE end, size, CRC-32
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import struct
import sys
import zlib
from pathlib import Path

RECORD_ID = "y6gxm-6mg51"
ZIP_KEY = "collected_data.zip"
ZIP_SIZE = 650971340
ZIP_MD5 = "45f3edeb907137409a3eb4847c6f01ed"
MEMBER_RE = re.compile(r"^collected_data/\d\d_\d\d_\d{4}/dataset_\d\d/Pixel_(7pro|9a)/gnss_log_[0-9_]+(\(1\))?\.txt$")
TABLE_HEADER = ["member", "crc32", "compressed_size", "uncompressed_size",
                "local_header_offset", "range_start", "range_end"]


def die(msg: str) -> None:
    print(f"FATAL: {msg}", file=sys.stderr)
    sys.exit(1)


def cmd_check_record(a: argparse.Namespace) -> None:
    rec = json.loads(Path(a.record).read_text(encoding="utf-8"))
    if rec.get("id") != RECORD_ID:
        die(f"record id {rec.get('id')!r} != {RECORD_ID}")
    rights = rec.get("metadata", {}).get("rights", [])
    ids = sorted(r.get("id") for r in rights)
    if ids != ["cc-by-4.0"]:
        die(f"unexpected rights {ids}")
    access = rec.get("access", {})
    if access.get("record") != "public" or access.get("files") != "public":
        die(f"record/files not public: {access}")
    entry = rec.get("files", {}).get("entries", {}).get(ZIP_KEY)
    if not entry:
        die(f"{ZIP_KEY} missing from record files")
    if entry.get("size") != ZIP_SIZE or entry.get("checksum") != f"md5:{ZIP_MD5}":
        die(f"{ZIP_KEY} size/checksum changed: {entry.get('size')} {entry.get('checksum')}")
    print(f"record ok id={RECORD_ID} rights=cc-by-4.0 {ZIP_KEY} size={ZIP_SIZE} md5={ZIP_MD5}")


def parse_content_range(headers: str) -> tuple[int, int, int]:
    blocks = [b for b in re.split(r"\r?\n\r?\n", headers.strip()) if b.strip()]
    last = blocks[-1]
    status = re.match(r"HTTP/\S+\s+(\d+)", last)
    if not status or status.group(1) != "206":
        die(f"final response is not 206: {last.splitlines()[0] if last else ''!r}")
    m = re.search(r"(?im)^content-range:\s*bytes\s+(\d+)-(\d+)/(\d+)\s*$", last)
    if not m:
        die("no Content-Range in final response")
    return int(m.group(1)), int(m.group(2)), int(m.group(3))


def cmd_check_range(a: argparse.Namespace) -> None:
    s, e, t = parse_content_range(Path(a.headers).read_text(encoding="latin-1"))
    if (s, e, t) != (a.start, a.end, ZIP_SIZE):
        die(f"Content-Range {s}-{e}/{t} != {a.start}-{a.end}/{ZIP_SIZE}")


def find_eocd(tail: bytes) -> tuple[int, int, int]:
    i = tail.rfind(b"PK\x05\x06")
    if i < 0 or len(tail) - i < 22:
        die("EOCD not found in tail")
    _sig, disk, cd_disk, n_disk, n, cd_size, cd_off, _cl = struct.unpack("<IHHHHIIH", tail[i:i + 22])
    if disk != 0 or cd_disk != 0 or n_disk != n or 0xFFFF in (n,) or 0xFFFFFFFF in (cd_size, cd_off):
        die("multi-disk or ZIP64 archive is not expected")
    if tail.rfind(b"PK\x06\x06") >= 0:
        die("unexpected ZIP64 EOCD record")
    return n, cd_size, cd_off


def cmd_locate_cd(a: argparse.Namespace) -> None:
    tail = Path(a.tail).read_bytes()
    _n, cd_size, cd_off = find_eocd(tail)
    if cd_off + cd_size > ZIP_SIZE:
        die("central directory beyond archive end")
    print(f"{cd_off}\t{cd_off + cd_size - 1}")


def parse_cd(cd: bytes) -> list[tuple]:
    out = []
    p = 0
    while p < len(cd):
        if cd[p:p + 4] != b"PK\x01\x02":
            die(f"bad central directory signature at {p}")
        (_sig, _vm, _vn, flags, method, _mt, _md, crc, csize, usize, nl, el, cl,
         _dn, _ia, _ea, lho) = struct.unpack("<IHHHHHHIIIHHHHHII", cd[p:p + 46])
        name = cd[p + 46:p + 46 + nl].decode("utf-8")
        out.append((name, flags, method, crc, csize, usize, lho))
        p += 46 + nl + el + cl
    return out


def cmd_derive(a: argparse.Namespace) -> None:
    tail = Path(a.tail).read_bytes()
    n, cd_size, cd_off = find_eocd(tail)
    tail_start = ZIP_SIZE - len(tail)
    if cd_off < tail_start:
        die("tail does not contain the whole central directory")
    cd = tail[cd_off - tail_start:cd_off - tail_start + cd_size]
    entries = parse_cd(cd)
    if len(entries) != n:
        die(f"central directory has {len(entries)} entries, EOCD says {n}")
    offsets = sorted(e[6] for e in entries) + [cd_off]
    nxt = {offsets[i]: offsets[i + 1] for i in range(len(offsets) - 1)}
    rows = []
    for name, flags, method, crc, csize, usize, lho in entries:
        if not MEMBER_RE.match(name):
            continue
        if method != 8 or flags & 0x0809:
            die(f"{name}: unexpected method {method} / flags {flags:#x}")
        rows.append([name, f"{crc:08x}", str(csize), str(usize), str(lho), str(lho), str(nxt[lho] - 1)])
    rows.sort(key=lambda r: r[0])
    with open(a.out, "w", encoding="utf-8") as fh:
        fh.write("\t".join(TABLE_HEADER) + "\n")
        for r in rows:
            fh.write("\t".join(r) + "\n")
    sha = hashlib.sha256(cd).hexdigest()
    print(f"central_directory entries={n} bytes={cd_size} offset={cd_off} sha256={sha} gnss_members={len(rows)}")
    if a.cd_sha256 and sha != a.cd_sha256:
        die(f"central directory sha256 {sha} != pinned {a.cd_sha256}")


def load_table(path: str) -> dict[str, dict]:
    lines = Path(path).read_text(encoding="utf-8").splitlines()
    if lines[0].split("\t") != TABLE_HEADER:
        die(f"bad member table header in {path}")
    out = {}
    for line in lines[1:]:
        f = line.split("\t")
        out[f[0]] = {"crc32": int(f[1], 16), "csize": int(f[2]), "usize": int(f[3]),
                     "lho": int(f[4]), "start": int(f[5]), "end": int(f[6])}
    return out


def inflate_member(raw: bytes, name: str, meta: dict, chunk: int = 1 << 22):
    """Yield inflated chunks of one member; validates header, DEFLATE end, size and CRC."""
    if len(raw) != meta["end"] - meta["start"] + 1:
        die(f"{name}: range file has {len(raw)} bytes, expected {meta['end'] - meta['start'] + 1}")
    sig, _ver, flags, method, _mt, _md, _crc, _cs, _us, nl, el = struct.unpack("<IHHHHHIIIHH", raw[:30])
    if sig != 0x04034B50 or method != 8 or flags & 0x0809:
        die(f"{name}: bad local file header")
    if raw[30:30 + nl].decode("utf-8") != name:
        die(f"{name}: local header name mismatch")
    data_start = 30 + nl + el
    if len(raw) - data_start != meta["csize"]:
        die(f"{name}: compressed span {len(raw) - data_start} != central directory {meta['csize']}")
    d = zlib.decompressobj(-15)
    crc = 0
    total = 0
    pos = data_start
    while pos < len(raw):
        block = d.decompress(raw[pos:pos + chunk])
        pos += chunk
        if block:
            crc = zlib.crc32(block, crc)
            total += len(block)
            yield block
    block = d.flush()
    if block:
        crc = zlib.crc32(block, crc)
        total += len(block)
        yield block
    if not d.eof or d.unused_data:
        die(f"{name}: DEFLATE stream does not end exactly at the member boundary")
    if total != meta["usize"] or crc != meta["crc32"]:
        die(f"{name}: inflated size/CRC {total}/{crc:08x} != {meta['usize']}/{meta['crc32']:08x}")


def cmd_check_member(a: argparse.Namespace) -> None:
    table = load_table(a.table)
    meta = table.get(a.member)
    if meta is None:
        die(f"{a.member} not in pinned table")
    raw = Path(a.range_file).read_bytes()
    head = b""
    for block in inflate_member(raw, a.member, meta):
        if len(head) < 4096:
            head += block[:4096]
    text = head.decode("utf-8", "replace")
    if "# Version: v3.1.1.1" not in text or "Manufacturer: Google" not in text:
        die(f"{a.member}: not a GnssLogger v3.1.1.1 Google log")
    print(f"member ok {a.member} usize={meta['usize']} crc32={meta['crc32']:08x}")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check-record"); p.add_argument("--record", required=True)
    p = sub.add_parser("locate-cd"); p.add_argument("--tail", required=True)
    p = sub.add_parser("derive"); p.add_argument("--tail", required=True); p.add_argument("--out", required=True)
    p.add_argument("--cd-sha256", default="")
    p = sub.add_parser("check-range"); p.add_argument("--headers", required=True)
    p.add_argument("--start", type=int, required=True); p.add_argument("--end", type=int, required=True)
    p = sub.add_parser("check-member"); p.add_argument("--table", required=True)
    p.add_argument("--member", required=True); p.add_argument("--range-file", required=True)
    a = ap.parse_args()
    {"check-record": cmd_check_record, "locate-cd": cmd_locate_cd, "derive": cmd_derive,
     "check-range": cmd_check_range, "check-member": cmd_check_member}[a.cmd](a)


if __name__ == "__main__":
    main()
