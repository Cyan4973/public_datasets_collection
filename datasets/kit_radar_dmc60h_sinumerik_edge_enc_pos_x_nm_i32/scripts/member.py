#!/usr/bin/env python3
"""Trim, validate and re-validate one range-fetched hfdata.csv ZIP member.

A ".member" file is exactly the zip bytes [lho, lho + 30 + n + e + csize): the
local file header (its own name length n and extra length e, read from the
local header, not the central directory) followed by the raw-deflate data.

Usage:
  member.py range MEMBERS_TSV EXP SLACK            print "start end" tar byte range to fetch
  member.py trim RAW MEMBERS_TSV EXP OUT           trim RAW (starts at the local header) to OUT,
                                                   inflate fully, check size/CRC-32/CSV header,
                                                   print a JSON sidecar on stdout
  member.py reuse MEMBER SIDECAR MEMBERS_TSV EXP   exit 0 iff MEMBER matches its sidecar and pin
"""
import hashlib
import json
import os
import struct
import sys
import zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from zipcd import ZIP_BASE, read_members_tsv  # noqa: E402

CHUNK = 1 << 22


def pinned_row(tsv, exp):
    rows = [r for r in read_members_tsv(tsv) if r[0] == exp]
    if len(rows) != 1:
        raise SystemExit("experiment %r not pinned exactly once" % exp)
    r = rows[0]
    return {"experiment": r[0], "member_name": r[1], "method": int(r[2]), "flags": int(r[3]),
            "crc32": int(r[4]), "compressed_size": int(r[5]), "uncompressed_size": int(r[6]),
            "local_header_offset": int(r[7]), "status": r[8]}


def parse_local_header(head, pin):
    if len(head) < 30 or head[:4] != b"PK\x03\x04":
        raise SystemExit("%s: no local file header signature" % pin["experiment"])
    (_sig, _ver, flags, method, _t, _d, _crc, _cs, _us, nl, el) = struct.unpack("<IHHHHHIIIHH", head[:30])
    name = head[30:30 + nl].decode("utf-8" if flags & 0x800 else "cp437")
    if name != pin["member_name"]:
        raise SystemExit("%s: local header name %r != pinned %r" % (pin["experiment"], name, pin["member_name"]))
    if method != 8 or pin["method"] != 8:
        raise SystemExit("%s: compression method %d is not deflate" % (pin["experiment"], method))
    return 30 + nl + el


def inflate_check(path, pin):
    """Inflate the member; return (sha256 of member file, header fields, first data row fields)."""
    sha = hashlib.sha256()
    crc = 0
    total = 0
    first = b""
    d = zlib.decompressobj(-15)
    with open(path, "rb") as f:
        head = f.read(30 + 65535 * 2)
        data_off = parse_local_header(head, pin)
        sha.update(head)
        buf = head[data_off:]
        remaining = pin["compressed_size"] - len(buf)
        while True:
            if buf:
                out = d.decompress(buf)
                crc = zlib.crc32(out, crc)
                total += len(out)
                if len(first) < 1 << 16:
                    first += out[:1 << 16]
            if remaining <= 0:
                break
            buf = f.read(min(CHUNK, remaining))
            if not buf:
                raise SystemExit("%s: member truncated" % pin["experiment"])
            sha.update(buf)
            remaining -= len(buf)
        if f.read(1):
            raise SystemExit("%s: trailing bytes after compressed data" % pin["experiment"])
    out = d.flush()
    crc = zlib.crc32(out, crc)
    total += len(out)
    if not d.eof:
        raise SystemExit("%s: deflate stream did not end" % pin["experiment"])
    if total != pin["uncompressed_size"] or (crc & 0xFFFFFFFF) != pin["crc32"]:
        raise SystemExit("%s: inflated size/CRC %d/%08x != pinned %d/%08x"
                         % (pin["experiment"], total, crc & 0xFFFFFFFF, pin["uncompressed_size"], pin["crc32"]))
    lines = first.split(b"\r\n")
    header = lines[0].decode("ascii").split(",")
    row1 = lines[1].decode("ascii").split(",")
    if header[0] != "CYCLE" or header.count("ENC_POS|1") != 1:
        raise SystemExit("%s: CSV header lacks CYCLE/ENC_POS|1" % pin["experiment"])
    if len(row1) != len(header):
        raise SystemExit("%s: first data row has %d fields, header %d" % (pin["experiment"], len(row1), len(header)))
    return sha.hexdigest(), header, row1


def main():
    mode = sys.argv[1]
    if mode == "range":
        pin = pinned_row(sys.argv[2], sys.argv[3])
        slack = int(sys.argv[4])
        nl = len(pin["member_name"].encode("utf-8"))
        start = ZIP_BASE + pin["local_header_offset"]
        print(start, start + 30 + nl + slack + pin["compressed_size"] - 1)
    elif mode == "trim":
        raw, tsv, exp, out = sys.argv[2:6]
        pin = pinned_row(tsv, exp)
        if pin["status"] != "keep":
            raise SystemExit("%s is not a kept member" % exp)
        with open(raw, "rb") as f:
            head = f.read(30 + 65535 * 2)
        data_off = parse_local_header(head, pin)
        want = data_off + pin["compressed_size"]
        if os.path.getsize(raw) < want:
            raise SystemExit("%s: fetched %d bytes < needed %d" % (exp, os.path.getsize(raw), want))
        with open(raw, "rb") as f, open(out, "wb") as g:
            left = want
            while left:
                b = f.read(min(CHUNK, left))
                if not b:
                    raise SystemExit("short read")
                g.write(b)
                left -= len(b)
        sha, header, row1 = inflate_check(out, pin)
        side = {"experiment": exp, "member_name": pin["member_name"], "member_bytes": want,
                "member_sha256": sha, "crc32": pin["crc32"], "uncompressed_size": pin["uncompressed_size"],
                "ncols": len(header), "enc_pos_x_col": header.index("ENC_POS|1"), "first_cycle": row1[0]}
        print(json.dumps(side, sort_keys=True))
    elif mode == "reuse":
        member, sidecar, tsv, exp = sys.argv[2:6]
        pin = pinned_row(tsv, exp)
        try:
            side = json.load(open(sidecar))
        except (OSError, ValueError):
            raise SystemExit(1)
        if side.get("crc32") != pin["crc32"] or side.get("member_bytes") != os.path.getsize(member):
            raise SystemExit(1)
        h = hashlib.sha256()
        with open(member, "rb") as f:
            for b in iter(lambda: f.read(CHUNK), b""):
                h.update(b)
        if h.hexdigest() != side.get("member_sha256"):
            raise SystemExit(1)
    else:
        raise SystemExit("unknown mode %s" % mode)


if __name__ == "__main__":
    main()
