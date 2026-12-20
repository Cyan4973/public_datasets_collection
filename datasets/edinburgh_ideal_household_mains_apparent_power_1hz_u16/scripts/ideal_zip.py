#!/usr/bin/env python3
"""ZIP64 helpers for the IDEAL household_sensors.zip range recipe.

Pure standard library. No network access: download.sh / discover.sh fetch the
bytes with curl and call this helper to parse and validate them.

Subcommands
  centraldir  parse the ZIP64 end records + central directory from a tail range
  select      apply the deterministic home-id rule to the central directory
  pin         combine the selection with fetched local headers -> members.tsv
  check       compare a freshly derived selection with the pinned members.tsv
  member      validate one fetched member range (local header, raw DEFLATE
              boundary, CRC32 + size of the inflated .csv.gz, gzip integrity,
              first-line shape)
"""
from __future__ import annotations

import argparse
import csv
import re
import struct
import sys
import zlib
from pathlib import Path

ARCHIVE_ENTRIES = 1595
CD_SIZE = 252337
CD_OFFSET = 15862885959
MEMBER_RE = re.compile(r"^sensordata/home(\d+)_[a-z]+\d+_sensor\d+(?:c\d+)?_electric-mains_electric-combined\.csv\.gz$")
LINE_RE = re.compile(rb"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d,\d+$")
CD_FIELDS = ["member", "method", "flags", "crc32", "csize", "usize", "lho"]
SEL_FIELDS = ["home", "member", "lho", "csize", "usize", "crc32"]
PIN_FIELDS = SEL_FIELDS + ["data_offset", "range_end", "range_bytes"]
CHUNK = 1 << 20


def fail(msg: str) -> None:
    raise SystemExit(f"FATAL: {msg}")


def parse_central_directory(tail: bytes, archive_bytes: int) -> list[dict]:
    base = archive_bytes - len(tail)
    i = tail.rfind(b"PK\x05\x06")
    if i < 0:
        fail("no end-of-central-directory record in tail")
    j = tail.rfind(b"PK\x06\x06", 0, i)
    if j < 0:
        fail("no ZIP64 end-of-central-directory record in tail")
    (sig, _rsize, _vm, _vn, _disk, _cddisk, n_disk, n_total, cd_size, cd_off) = struct.unpack("<IQHHIIQQQQ", tail[j : j + 56])
    if (n_disk, n_total, cd_size, cd_off) != (ARCHIVE_ENTRIES, ARCHIVE_ENTRIES, CD_SIZE, CD_OFFSET):
        fail(f"ZIP64 EOCD changed: entries={n_total} cd_size={cd_size} cd_offset={cd_off}")
    p = cd_off - base
    if p < 0 or p + cd_size > len(tail):
        fail("central directory not contained in tail range")
    entries = []
    for _ in range(n_total):
        fields = struct.unpack("<IHHHHHHIIIHHHHHII", tail[p : p + 46])
        (sig, _vm, _vn, flags, method, _mt, _md, crc, csize, usize, nl, el, cl, _dn, _ia, _ea, lho) = fields
        if sig != 0x02014B50:
            fail(f"bad central directory signature at {base + p}")
        name = tail[p + 46 : p + 46 + nl].decode("utf-8")
        extra = tail[p + 46 + nl : p + 46 + nl + el]
        q = 0
        while q + 4 <= len(extra):
            hid, hl = struct.unpack("<HH", extra[q : q + 4])
            data = extra[q + 4 : q + 4 + hl]
            if hid == 1:
                r = 0
                if usize == 0xFFFFFFFF:
                    usize = struct.unpack("<Q", data[r : r + 8])[0]
                    r += 8
                if csize == 0xFFFFFFFF:
                    csize = struct.unpack("<Q", data[r : r + 8])[0]
                    r += 8
                if lho == 0xFFFFFFFF:
                    lho = struct.unpack("<Q", data[r : r + 8])[0]
                    r += 8
            q += 4 + hl
        entries.append({"member": name, "method": method, "flags": flags, "crc32": crc, "csize": csize, "usize": usize, "lho": lho})
        p += 46 + nl + el + cl
    if p != cd_off - base + cd_size:
        fail("central directory length mismatch")
    return entries


def read_tsv(path: Path) -> list[dict]:
    with path.open(encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh, delimiter="\t"))


def write_tsv(path: Path, fields: list[str], rows: list[dict]) -> None:
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields, delimiter="\t", lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({k: row[k] for k in fields})


def select(entries: list[dict], modulus: int) -> list[dict]:
    homes: dict[int, dict] = {}
    combined = 0
    for e in entries:
        m = MEMBER_RE.match(e["member"])
        if not m:
            continue
        combined += 1
        home = int(m.group(1))
        if home in homes:
            fail(f"home {home} has more than one electric-combined member")
        if home % modulus == 0:
            if int(e["method"]) != 8 or int(e["flags"]) & 0x8:
                fail(f"unexpected method/flags for {e['member']}")
            homes[home] = dict(e, home=home)
    if combined != 254:
        fail(f"expected 254 electric-mains_electric-combined members, found {combined}")
    return [homes[h] for h in sorted(homes)]


def local_header(buf: bytes, member: str) -> tuple[int, int, int]:
    """Return (header_length, local crc32, flags) after checking the name."""
    if len(buf) < 30:
        fail("short local header")
    sig, _ver, flags, method, _mt, _md, crc, _cs, _us, nl, el = struct.unpack("<IHHHHHIIIHH", buf[:30])
    if sig != 0x04034B50:
        fail(f"bad local header signature for {member}")
    if method != 8:
        fail(f"local header method {method} for {member}")
    if len(buf) < 30 + nl + el:
        fail("local header truncated")
    name = buf[30 : 30 + nl].decode("utf-8")
    if name != member:
        fail(f"local header name {name!r} != {member!r}")
    return 30 + nl + el, crc, flags


def cmd_centraldir(args: argparse.Namespace) -> None:
    entries = parse_central_directory(Path(args.tail).read_bytes(), args.archive_bytes)
    write_tsv(Path(args.out), CD_FIELDS, entries)
    print(f"centraldir=ok entries={len(entries)}")


def cmd_select(args: argparse.Namespace) -> None:
    rows = select(read_tsv(Path(args.cd)), args.modulus)
    write_tsv(Path(args.out), SEL_FIELDS, rows)
    print(f"select=ok homes={len(rows)} ids={','.join(str(r['home']) for r in rows)} csize_total={sum(int(r['csize']) for r in rows)}")


def cmd_pin(args: argparse.Namespace) -> None:
    rows = read_tsv(Path(args.selection))
    out = []
    for r in rows:
        buf = (Path(args.headers_dir) / f"home{r['home']}.lochdr").read_bytes()
        hlen, crc, flags = local_header(buf, r["member"])
        if flags & 0x8 or (crc not in (0, int(r["crc32"]))):
            fail(f"local header crc/flags disagree for {r['member']}")
        lho = int(r["lho"])
        data_offset = lho + hlen
        range_end = data_offset + int(r["csize"]) - 1
        out.append(dict(r, data_offset=data_offset, range_end=range_end, range_bytes=range_end - lho + 1))
    write_tsv(Path(args.out), PIN_FIELDS, out)
    print(f"pin=ok members={len(out)} range_bytes={sum(int(r['range_bytes']) for r in out)}")


def cmd_check(args: argparse.Namespace) -> None:
    derived = read_tsv(Path(args.selection))
    pinned = read_tsv(Path(args.pinned))
    a = [tuple(str(r[k]) for k in SEL_FIELDS) for r in derived]
    b = [tuple(str(r[k]) for k in SEL_FIELDS) for r in pinned]
    if a != b:
        fail(f"derived selection differs from pinned members.tsv: derived={len(a)} pinned={len(b)} first_diff={next((x, y) for x, y in zip(a + [None], b + [None]) if x != y)}")
    print(f"selection=ok members={len(a)}")


def cmd_member(args: argparse.Namespace) -> None:
    pinned = {r["home"]: r for r in read_tsv(Path(args.pinned))}
    r = pinned.get(str(args.home))
    if r is None:
        fail(f"home {args.home} not pinned")
    path = Path(args.range_file)
    size = path.stat().st_size
    if size != int(r["range_bytes"]):
        fail(f"home {args.home}: range file {size} B != pinned {r['range_bytes']} B")
    with path.open("rb") as fh:
        head = fh.read(1024)
        hlen, crc, flags = local_header(head, r["member"])
        if int(r["lho"]) + hlen != int(r["data_offset"]):
            fail(f"home {args.home}: data offset changed")
        if flags & 0x8 or crc not in (0, int(r["crc32"])):
            fail(f"home {args.home}: local crc/flags disagree with central directory")
        fh.seek(hlen)
        inflater = zlib.decompressobj(-15)
        gunzip = zlib.decompressobj(31)
        crc_acc = 0
        inflated = 0
        text_bytes = 0
        lines = 0
        first = b""
        gz_members = 1
        while True:
            raw = fh.read(CHUNK)
            if not raw:
                break
            if inflater.eof:
                fail(f"home {args.home}: data after end of DEFLATE stream")
            gz = inflater.decompress(raw)
            if inflater.unused_data:
                fail(f"home {args.home}: DEFLATE stream ends before range end")
            crc_acc = zlib.crc32(gz, crc_acc)
            inflated += len(gz)
            while gz:
                txt = gunzip.decompress(gz)
                text_bytes += len(txt)
                lines += txt.count(b"\n")
                if len(first) < 256:
                    first += txt[: 256 - len(first)]
                if gunzip.eof:
                    gz = gunzip.unused_data
                    if gz:
                        gz_members += 1
                        gunzip = zlib.decompressobj(31)
                else:
                    gz = b""
        tail = inflater.flush()
        if tail:
            crc_acc = zlib.crc32(tail, crc_acc)
            inflated += len(tail)
            fail(f"home {args.home}: unexpected flushed DEFLATE output")
    if not inflater.eof:
        fail(f"home {args.home}: DEFLATE stream truncated")
    if not gunzip.eof:
        fail(f"home {args.home}: inner gzip stream truncated")
    if inflated != int(r["usize"]) or (crc_acc & 0xFFFFFFFF) != int(r["crc32"]):
        fail(f"home {args.home}: inflated size/CRC32 {inflated}/{crc_acc:08x} != pinned {r['usize']}/{int(r['crc32']):08x}")
    first_line = first.split(b"\n", 1)[0]
    if not LINE_RE.match(first_line):
        fail(f"home {args.home}: first line {first_line[:60]!r} is not 'YYYY-MM-DD hh:mm:ss,<int>'")
    print(f"member=ok home={args.home} csv_gz_bytes={inflated} crc32={crc_acc:08x} gzip_members={gz_members} text_bytes={text_bytes} lines={lines}")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("centraldir")
    p.add_argument("--tail", required=True)
    p.add_argument("--archive-bytes", type=int, required=True)
    p.add_argument("--out", required=True)
    p.set_defaults(func=cmd_centraldir)
    p = sub.add_parser("select")
    p.add_argument("--cd", required=True)
    p.add_argument("--modulus", type=int, required=True)
    p.add_argument("--out", required=True)
    p.set_defaults(func=cmd_select)
    p = sub.add_parser("pin")
    p.add_argument("--selection", required=True)
    p.add_argument("--headers-dir", required=True)
    p.add_argument("--out", required=True)
    p.set_defaults(func=cmd_pin)
    p = sub.add_parser("check")
    p.add_argument("--selection", required=True)
    p.add_argument("--pinned", required=True)
    p.set_defaults(func=cmd_check)
    p = sub.add_parser("member")
    p.add_argument("--range-file", required=True)
    p.add_argument("--home", type=int, required=True)
    p.add_argument("--pinned", required=True)
    p.set_defaults(func=cmd_member)
    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
