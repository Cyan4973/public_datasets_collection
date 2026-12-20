"""Zip helpers for the pinned stk-assets.zip (SuperTuxKart stk-assets-mobile 1.5).

Subcommands (all local, no network):
  cd TAIL OUT_JSON           parse the central directory + EOCD bytes
                             (TAIL = bytes [CD_OFFSET, ZIP_SIZE) of the zip),
                             check the pinned geometry, write the entry list
  list ENTRIES KIND          print "name<TAB>offset<TAB>end" for range GETs:
                             KIND = licenses (every */licenses.txt) or
                             a selection TSV path (selected meshes)
  extract SLAB ENTRIES NAME OUT
                             validate the local header of NAME at the start of
                             SLAB (name + extra lengths re-read from the local
                             header, not the central directory), inflate
                             (method 8, raw deflate) or copy (method 0), check
                             size and CRC-32, write OUT
  check ENTRIES NAME FILE    exit 0 iff FILE has NAME's size and CRC-32
"""
import hashlib
import json
import struct
import sys
import zlib

ZIP_SIZE = 228773938
CD_OFFSET = 228299738
CD_SIZE = 474178
N_ENTRIES = 4559
TAIL_SHA256 = "55c43d09d958a3c11a6082ede47318488f7e40e4c993fb93a7fe8ae3d925a710"
LOCAL_SLACK = 1024


def parse_cd(tail):
    if len(tail) != ZIP_SIZE - CD_OFFSET:
        raise SystemExit("tail length %d != %d" % (len(tail), ZIP_SIZE - CD_OFFSET))
    if hashlib.sha256(tail).hexdigest() != TAIL_SHA256:
        raise SystemExit("central directory sha256 mismatch (zip changed?)")
    eo = len(tail) - 22
    sig, _dn, _dcd, _nd, n, cdsz, cdoff, clen = struct.unpack_from("<IHHHHIIH", tail, eo)
    if sig != 0x06054B50 or clen != 0:
        raise SystemExit("EOCD not at the end of the archive")
    if (n, cdsz, cdoff) != (N_ENTRIES, CD_SIZE, CD_OFFSET):
        raise SystemExit("EOCD geometry %r differs from the pinned one" % ((n, cdsz, cdoff),))
    ents, p = [], 0
    for _ in range(n):
        s = struct.unpack_from("<IHHHHHHIIIHHHHHII", tail, p)
        if s[0] != 0x02014B50:
            raise SystemExit("bad central directory signature at %d" % p)
        nl, el, cl = s[10], s[11], s[12]
        name = tail[p + 46:p + 46 + nl].decode("utf-8")
        if s[3] & 0x0001:
            raise SystemExit("encrypted member %s" % name)
        ents.append({"name": name, "method": s[4], "crc": s[7], "csize": s[8],
                     "usize": s[9], "offset": s[16], "flags": s[3]})
        p += 46 + nl + el + cl
    if p != CD_SIZE:
        raise SystemExit("central directory walk ended at %d, expected %d" % (p, CD_SIZE))
    names = [e["name"] for e in ents]
    if len(set(names)) != len(names):
        raise SystemExit("duplicate member names")
    return ents


def load(path):
    return {e["name"]: e for e in json.load(open(path))}


def range_end(e):
    end = e["offset"] + 30 + len(e["name"].encode("utf-8")) + LOCAL_SLACK + e["csize"] - 1
    return min(end, CD_OFFSET - 1)


def extract(slab, e):
    if len(slab) < 30:
        raise SystemExit("slab too short for %s" % e["name"])
    s = struct.unpack_from("<IHHHHHIIIHH", slab, 0)
    if s[0] != 0x04034B50:
        raise SystemExit("bad local header signature for %s" % e["name"])
    method, nl, el = s[3], s[9], s[10]
    name = slab[30:30 + nl].decode("utf-8")
    if name != e["name"]:
        raise SystemExit("local header name %r != %r" % (name, e["name"]))
    if method != e["method"]:
        raise SystemExit("local method %d != central %d for %s" % (method, e["method"], name))
    start = 30 + nl + el
    comp = slab[start:start + e["csize"]]
    if len(comp) != e["csize"]:
        raise SystemExit("slab too short for %s (local extra %d)" % (name, el))
    if method == 8:
        d = zlib.decompressobj(-15)
        data = d.decompress(comp) + d.flush()
        if not d.eof:
            raise SystemExit("truncated deflate stream for %s" % name)
    elif method == 0:
        data = comp
    else:
        raise SystemExit("unsupported method %d for %s" % (method, name))
    if len(data) != e["usize"] or zlib.crc32(data) != e["crc"]:
        raise SystemExit("size/CRC-32 mismatch for %s" % name)
    return data


def matches(e, path):
    try:
        data = open(path, "rb").read()
    except OSError:
        return False
    return len(data) == e["usize"] and zlib.crc32(data) == e["crc"]


def main(argv):
    cmd = argv[1]
    if cmd == "cd":
        ents = parse_cd(open(argv[2], "rb").read())
        with open(argv[3], "w") as f:
            json.dump(ents, f, indent=0, sort_keys=True)
        print("central directory ok: %d entries" % len(ents))
    elif cmd == "list":
        ents = load(argv[2])
        if argv[3] == "licenses":
            names = sorted(n for n in ents if n.rsplit("/", 1)[-1] == "licenses.txt")
        else:
            names = [line.split("\t", 1)[0] for line in open(argv[3]).read().splitlines()[1:]]
        for n in names:
            e = ents[n]
            print("%s\t%d\t%d" % (n, e["offset"], range_end(e)))
    elif cmd == "extract":
        e = load(argv[3])[argv[4]]
        data = extract(open(argv[2], "rb").read(), e)
        with open(argv[5], "wb") as f:
            f.write(data)
    elif cmd == "check":
        e = load(argv[2])[argv[3]]
        sys.exit(0 if matches(e, argv[4]) else 1)
    else:
        raise SystemExit("unknown command %s" % cmd)


if __name__ == "__main__":
    main(sys.argv)
