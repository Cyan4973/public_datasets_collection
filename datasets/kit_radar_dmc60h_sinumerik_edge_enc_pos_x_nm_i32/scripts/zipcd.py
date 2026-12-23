#!/usr/bin/env python3
"""ZIP64 central-directory tools for the KIT RADAR Data.zip (inside the BagIt tar).

The RADAR content URL serves one uncompressed tar.  Its member
10.35097-hvvwn1kfwf7qt48z/data/dataset/Data.zip starts at tar offset 17920
(ZIP_BASE) and is 44,584,069,153 bytes long.  The "CD tail" is the zip's last
64,441 bytes: the 64,343-byte central directory (434 entries) followed by the
ZIP64 end record, the ZIP64 locator and the classic end record.

Usage:
  zipcd.py table CD_TAIL                 print the hfdata member table (TSV) to stdout
  zipcd.py check CD_TAIL MEMBERS_TSV     assert MEMBERS_TSV equals the table derived from CD_TAIL
"""
import struct
import sys

ZIP_BASE = 17920
ZIP_SIZE = 44584069153
CD_OFFSET = 44584004712
CD_SIZE = 64343
CD_ENTRIES = 434
TAIL_LEN = ZIP_SIZE - CD_OFFSET  # 64441

HEADER = ["experiment", "member_name", "method", "flags", "crc32", "compressed_size",
          "uncompressed_size", "local_header_offset", "status", "reason"]

# Members whose data rows are 49 fields wide under a 61-name header: the
# ENC2_POS, ENC_POS and LOAD columns are absent from every row (probe.py).
EXCLUDED = {
    "IM-01R-A03": "rows carry 49 of 61 header fields; ENC_POS|1 column absent",
    "IM-01R-A04": "rows carry 49 of 61 header fields; ENC_POS|1 column absent",
}


def parse_tail(data):
    if len(data) != TAIL_LEN:
        raise SystemExit("CD tail length %d != %d" % (len(data), TAIL_LEN))
    eocd = data[-22:]
    if eocd[:4] != b"PK\x05\x06":
        raise SystemExit("no end-of-central-directory record at tail end")
    loc = data[-42:-22]
    if loc[:4] != b"PK\x06\x07":
        raise SystemExit("no ZIP64 locator")
    z64 = data[-98:-42]
    if z64[:4] != b"PK\x06\x06":
        raise SystemExit("no ZIP64 end record")
    (_sig, _sz, _vm, _vn, _dn, _dcd, _ed, entries, cdsize, cdoff) = struct.unpack("<IQHHIIQQQQ", z64)
    if (entries, cdsize, cdoff) != (CD_ENTRIES, CD_SIZE, CD_OFFSET):
        raise SystemExit("ZIP64 end record changed: entries=%d size=%d off=%d" % (entries, cdsize, cdoff))
    z64_off = struct.unpack("<Q", loc[8:16])[0]
    if z64_off != CD_OFFSET + CD_SIZE:
        raise SystemExit("ZIP64 locator offset %d unexpected" % z64_off)
    rows = []
    p = 0
    cd = data[:CD_SIZE]
    while p < len(cd):
        if cd[p:p + 4] != b"PK\x01\x02":
            raise SystemExit("bad central header signature at %d" % p)
        (_s, _vm, _vn, flags, method, _t, _d, crc, csz, usz, nl, el, cl, _dk, _ia, _ea,
         lho) = struct.unpack("<IHHHHHHIIIHHHHHII", cd[p:p + 46])
        name_b = cd[p + 46:p + 46 + nl]
        extra = cd[p + 46 + nl:p + 46 + nl + el]
        q = 0
        while q + 4 <= len(extra):
            hid, hl = struct.unpack("<HH", extra[q:q + 4])
            body = extra[q + 4:q + 4 + hl]
            if hid == 1:
                k = 0
                if usz == 0xFFFFFFFF:
                    usz = struct.unpack("<Q", body[k:k + 8])[0]
                    k += 8
                if csz == 0xFFFFFFFF:
                    csz = struct.unpack("<Q", body[k:k + 8])[0]
                    k += 8
                if lho == 0xFFFFFFFF:
                    lho = struct.unpack("<Q", body[k:k + 8])[0]
                    k += 8
            q += 4 + hl
        name = name_b.decode("utf-8" if flags & 0x800 else "cp437")
        rows.append((name, method, flags, crc, csz, usz, lho))
        p += 46 + nl + el + cl
    if len(rows) != CD_ENTRIES:
        raise SystemExit("parsed %d central entries, expected %d" % (len(rows), CD_ENTRIES))
    return rows


def hfdata_table(rows):
    out = []
    for name, method, flags, crc, csz, usz, lho in rows:
        if not name.endswith("_hfdata.csv") or "/processed_data/" not in name:
            continue
        exp = name.rsplit("/", 1)[1][:-len("_hfdata.csv")]
        status, reason = ("exclude", EXCLUDED[exp]) if exp in EXCLUDED else ("keep", "-")
        out.append([exp, name, str(method), str(flags), str(crc), str(csz), str(usz), str(lho), status, reason])
    return out


def read_members_tsv(path):
    with open(path, encoding="utf-8") as f:
        head = f.readline().rstrip("\n").split("\t")
        if head != HEADER:
            raise SystemExit("members.tsv header changed: %r" % head)
        return [line.rstrip("\n").split("\t") for line in f if line.strip()]


def main():
    mode = sys.argv[1]
    data = open(sys.argv[2], "rb").read()
    table = hfdata_table(parse_tail(data))
    if mode == "table":
        sys.stdout.write("\t".join(HEADER) + "\n")
        for r in table:
            sys.stdout.write("\t".join(r) + "\n")
    elif mode == "check":
        pinned = read_members_tsv(sys.argv[3])
        if pinned != table:
            for a, b in zip(pinned, table):
                if a != b:
                    print("mismatch:\n  pinned  %r\n  derived %r" % (a, b), file=sys.stderr)
            raise SystemExit("members.tsv does not match the central directory (%d vs %d rows)"
                             % (len(pinned), len(table)))
        keep = sum(1 for r in table if r[8] == "keep")
        print("central directory ok: %d entries, %d hfdata members (%d keep, %d exclude)"
              % (CD_ENTRIES, len(table), keep, len(table) - keep))
    else:
        raise SystemExit("unknown mode %s" % mode)


if __name__ == "__main__":
    main()
