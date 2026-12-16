#!/usr/bin/env python3
"""Pinned layer selection, ZIP local-header checks and streaming inflate for the
XYPT_L####.csv members of NIST mds2-2309.

Selection rule (pinned): read members.tsv (all 250 layer members), drop every
member whose CRC-32 repeats the CRC-32 of a lower-numbered layer (5 byte-identical
repeats: 20=8, 22=10, 24=12, 25=13, 26=14), then keep K=50 evenly spaced
entries of the 245 unique layers: index_i = (2*i*(N-1) + (K-1)) // (2*(K-1)).

CLI:
  xypt_member.py select MEMBERS_TSV
      print the selected members.tsv rows (tab separated, no header)
  xypt_member.py trim RAW_RANGE_FILE MEMBERS_TSV LAYER OUT_MEMBER
      validate a fetched byte range starting at the member's local header,
      cut it to exactly header + compressed data, inflate it completely and
      check the uncompressed size and CRC-32 against members.tsv, check the
      first and last text lines, then write OUT_MEMBER (exit 0)
  xypt_member.py reuse MEMBER_FILE MEMBERS_TSV LAYER
      re-validate an existing trimmed member (exit 0 when valid, 1 otherwise)
"""

import json
import re
import struct
import sys
import zlib

HEADER = ["layer", "member_name", "zip_name", "zip_size", "zip_sha256",
          "local_header_offset", "compressed_size", "uncompressed_size", "crc32", "method"]
K_LAYERS = 50
EXPECTED_MEMBERS = 250
EXPECTED_UNIQUE = 245
CHUNK = 1 << 20
LINE_RE = re.compile(rb"-?\d+\.\d{6}, -?\d+\.\d{6}, -?\d+\.\d{6}, -?\d+\.\d{6}\r")


class MemberError(ValueError):
    pass


def read_members(path):
    with open(path) as f:
        head = f.readline().rstrip("\n").split("\t")
        if head != HEADER:
            raise MemberError("members.tsv header changed")
        rows = [dict(zip(HEADER, line.rstrip("\n").split("\t"))) for line in f if line.strip()]
    if len(rows) != EXPECTED_MEMBERS:
        raise MemberError("members.tsv has %d rows, expected %d" % (len(rows), EXPECTED_MEMBERS))
    if sorted(int(r["layer"]) for r in rows) != list(range(1, EXPECTED_MEMBERS + 1)):
        raise MemberError("members.tsv does not hold layers 1..250 exactly once")
    return rows


def unique_layers(rows):
    seen = set()
    out = []
    for r in sorted(rows, key=lambda r: int(r["layer"])):
        if r["crc32"] in seen:
            continue
        seen.add(r["crc32"])
        out.append(r)
    if len(out) != EXPECTED_UNIQUE:
        raise MemberError("%d unique layers, expected %d" % (len(out), EXPECTED_UNIQUE))
    return out


def select(rows):
    uniq = unique_layers(rows)
    n, k = len(uniq), K_LAYERS
    idx = [(2 * i * (n - 1) + (k - 1)) // (2 * (k - 1)) for i in range(k)]
    if len(set(idx)) != k:
        raise MemberError("selection indices collide")
    return [uniq[j] for j in idx]


def row_for(rows, layer):
    for r in rows:
        if int(r["layer"]) == int(layer):
            return r
    raise MemberError("layer %s not in members.tsv" % layer)


def parse_local_header(buf, row):
    """Return the offset of the compressed data inside buf (which starts at the
    member's local header) after checking the header against the pinned row."""
    if len(buf) < 30:
        raise MemberError("short local header")
    (sig, _ver, flags, method, _mt, _md, crc, cs, us, nl, el) = struct.unpack_from("<IHHHHHIIIHH", buf, 0)
    if sig != 0x04034B50:
        raise MemberError("bad local header signature")
    name = buf[30:30 + nl].decode("utf-8", "replace")
    if name != row["member_name"]:
        raise MemberError("local header name %r != %r" % (name, row["member_name"]))
    if method != 8 or int(row["method"]) != 8:
        raise MemberError("method %d is not deflate" % method)
    if flags & 0x09:
        raise MemberError("unexpected flags 0x%x (encryption or data descriptor)" % flags)
    if "%08x" % crc != row["crc32"] or cs != int(row["compressed_size"]) or us != int(row["uncompressed_size"]):
        raise MemberError("local header crc/sizes differ from central directory")
    return 30 + nl + el


def iter_text_chunks(member_bytes, row):
    """Stream-inflate one trimmed member; yield decompressed chunks, then check
    total size, end of stream and CRC-32 against the pinned row."""
    start = parse_local_header(member_bytes, row)
    cs = int(row["compressed_size"])
    if len(member_bytes) != start + cs:
        raise MemberError("member file length %d != header+data %d" % (len(member_bytes), start + cs))
    d = zlib.decompressobj(-15)
    crc = 0
    total = 0
    view = memoryview(member_bytes)[start:]
    for off in range(0, cs, CHUNK):
        out = d.decompress(view[off:off + CHUNK])
        if out:
            crc = zlib.crc32(out, crc)
            total += len(out)
            yield out
    out = d.flush()
    if out:
        crc = zlib.crc32(out, crc)
        total += len(out)
        yield out
    if not d.eof or d.unused_data:
        raise MemberError("deflate stream did not end exactly at the member end")
    if total != int(row["uncompressed_size"]):
        raise MemberError("uncompressed size %d != %s" % (total, row["uncompressed_size"]))
    if "%08x" % crc != row["crc32"]:
        raise MemberError("CRC-32 %08x != %s" % (crc, row["crc32"]))


def check_member(member_bytes, row):
    head = b""
    tail = b""
    for chunk in iter_text_chunks(member_bytes, row):
        if len(head) < 65536:
            head += chunk[:65536]
        tail = (tail + chunk)[-65536:]
    first = head.split(b"\n")[:-1][:1000]
    last = tail.split(b"\n")
    if last[-1] != b"":
        raise MemberError("text does not end with a line terminator")
    last = last[1:-1][-1000:]
    for ln in first + last:
        if not LINE_RE.fullmatch(ln):
            raise MemberError("malformed XYPT line %r" % ln[:80])
    return {"layer": int(row["layer"]), "member_name": row["member_name"], "crc32": row["crc32"],
            "compressed_size": int(row["compressed_size"]), "uncompressed_size": int(row["uncompressed_size"]),
            "member_file_bytes": len(member_bytes)}


def main(argv):
    if len(argv) == 3 and argv[1] == "select":
        for r in select(read_members(argv[2])):
            print("\t".join(r[h] for h in HEADER))
        return 0
    if len(argv) == 6 and argv[1] == "trim":
        raw_path, members, layer, out_path = argv[2], argv[3], argv[4], argv[5]
        row = row_for(read_members(members), layer)
        with open(raw_path, "rb") as f:
            raw = f.read()
        start = parse_local_header(raw, row)
        need = start + int(row["compressed_size"])
        if len(raw) < need:
            raise MemberError("fetched range %d bytes < member %d bytes" % (len(raw), need))
        member = raw[:need]
        info = check_member(member, row)
        with open(out_path, "wb") as f:
            f.write(member)
        print(json.dumps(info, sort_keys=True))
        return 0
    if len(argv) == 5 and argv[1] == "reuse":
        member_path, members, layer = argv[2], argv[3], argv[4]
        try:
            row = row_for(read_members(members), layer)
            with open(member_path, "rb") as f:
                member = f.read()
            check_member(member, row)
        except (MemberError, OSError, zlib.error) as exc:
            print("reuse rejected for layer %s: %s" % (layer, exc), file=sys.stderr)
            return 1
        return 0
    raise SystemExit("usage: xypt_member.py select|trim|reuse ...")


if __name__ == "__main__":
    sys.exit(main(sys.argv))
