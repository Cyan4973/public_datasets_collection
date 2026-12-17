#!/usr/bin/env python3
"""Pure-stdlib helpers for Stockfish NNUE (HalfKAv2_hm) PSQT extraction.

Subcommands (all local, no network):
  plan <nets.tsv> <commit>           print one line per net: name url hdr_end psqt_start psqt_end_incl
  check <nets.tsv> <name> <hdr.bin> <psqt.bin>
                                     validate a fetched header + PSQT piece, exit !=0 on failure
  selftest                           signed-LEB128 decoder self-test on synthetic values

Piece layout fetched by download.sh for each net:
  header piece = file bytes [0, 12 + desc_len + 4)
      u32 version (0x7AF32F20), u32 arch hash, u32 desc_len, desc, u32 FT hash
  psqt piece   = file bytes [psqt_hdr, psqt_end + 4)
      leb128 : b'COMPRESSED_LEB128' + u32 byte count + signed LEB128 payload
      int32le: 22528*8 little-endian int32 (720,896 bytes)
      followed by the 4-byte layer-stack hash, which must equal arch ^ ft.
"""
import csv
import struct
import sys

ORG = "official-stockfish/networks"
VERSION = 0x7AF32F20
FT_BASE = 0x7F234CB8          # HalfKAv2_hm feature-set hash before ^ (2*L1)
NFEAT = 22528                 # 32 king buckets x 704 (11 piece kinds x 64 squares)
NPSQT = 8                     # PSQT material buckets
NVAL = NFEAT * NPSQT          # 180,224
RAW_BYTES = 4 * NVAL          # 720,896
MAGIC = b"COMPRESSED_LEB128"


def load_nets(path):
    with open(path, newline="") as fh:
        rows = list(csv.DictReader(fh, delimiter="\t"))
    for r in rows:
        for k in ("total", "desc_len", "l1", "psqt_hdr", "psqt_bytes"):
            r[k] = int(r[k])
        for k in ("version", "arch", "ft"):
            r[k] = int(r[k], 16)
    return rows


def url_for(row, commit):
    if row["host"] == "media":
        return f"https://media.githubusercontent.com/media/{ORG}/{commit}/{row['name']}"
    return f"https://raw.githubusercontent.com/{ORG}/{commit}/{row['name']}"


def spans(row):
    hdr_end = 12 + row["desc_len"] + 4
    start = row["psqt_hdr"]
    if row["fmt"] == "leb128":
        end = start + len(MAGIC) + 4 + row["psqt_bytes"]
    elif row["fmt"] == "int32le":
        if row["psqt_bytes"] != RAW_BYTES:
            raise ValueError("uncompressed PSQT block must be 720,896 bytes")
        end = start + RAW_BYTES
    else:
        raise ValueError(f"unknown fmt {row['fmt']}")
    return hdr_end, start, end + 4  # psqt piece includes trailing stack hash


def leb128_signed_decode(buf, count):
    """Decode exactly `count` signed LEB128 integers that must consume all of buf."""
    out = [0] * count
    i = 0
    n = len(buf)
    for k in range(count):
        result = 0
        shift = 0
        while True:
            if i >= n:
                raise ValueError(f"LEB128 payload truncated at value {k}")
            b = buf[i]
            i += 1
            result |= (b & 0x7F) << shift
            shift += 7
            if not b & 0x80:
                if b & 0x40:
                    result -= 1 << shift
                break
            if shift > 35:
                raise ValueError("LEB128 value longer than 5 bytes")
        out[k] = result
    if i != n:
        raise ValueError(f"LEB128 payload has {n - i} trailing bytes after {count} values")
    return out


def leb128_signed_encode(values):
    out = bytearray()
    for v in values:
        while True:
            b = v & 0x7F
            v >>= 7
            if (v == 0 and not b & 0x40) or (v == -1 and b & 0x40):
                out.append(b)
                break
            out.append(b | 0x80)
    return bytes(out)


def check_header(row, hdr):
    if len(hdr) != 12 + row["desc_len"] + 4:
        raise ValueError(f"header piece length {len(hdr)}")
    ver, arch, dlen = struct.unpack_from("<III", hdr, 0)
    (ft,) = struct.unpack_from("<I", hdr, 12 + dlen)
    if (ver, arch, dlen, ft) != (row["version"], row["arch"], row["desc_len"], row["ft"]):
        raise ValueError(f"header mismatch ver={ver:#x} arch={arch:#x} dlen={dlen} ft={ft:#x}")
    if ver != VERSION:
        raise ValueError("not a HalfKA-era NNUE version")
    if ft ^ FT_BASE != 2 * row["l1"]:
        raise ValueError(f"FT hash {ft:#x} is not HalfKAv2_hm with L1={row['l1']}")
    return arch, ft


def decode_psqt(row, hdr, piece):
    """Validate header + psqt piece; return the 180,224 PSQT ints in file order."""
    arch, ft = check_header(row, hdr)
    _, start, end = spans(row)
    if len(piece) != end - start:
        raise ValueError(f"psqt piece length {len(piece)} != {end - start}")
    (stack,) = struct.unpack_from("<I", piece, len(piece) - 4)
    if stack != arch ^ ft:
        raise ValueError(f"trailing layer-stack hash {stack:#x} != arch^ft {arch ^ ft:#x}")
    body = piece[:-4]
    if row["fmt"] == "leb128":
        if body[:len(MAGIC)] != MAGIC:
            raise ValueError("missing COMPRESSED_LEB128 magic")
        (nbytes,) = struct.unpack_from("<I", body, len(MAGIC))
        if nbytes != row["psqt_bytes"] or nbytes != len(body) - len(MAGIC) - 4:
            raise ValueError(f"LEB128 byte count {nbytes} mismatch")
        vals = leb128_signed_decode(body[len(MAGIC) + 4:], NVAL)
    else:
        if len(body) != RAW_BYTES:
            raise ValueError("uncompressed PSQT block size")
        vals = list(struct.unpack(f"<{NVAL}i", body))
    if len(vals) != NVAL:
        raise ValueError("value count")
    for v in (min(vals), max(vals)):
        if not -(1 << 31) <= v < (1 << 31):
            raise ValueError("value outside int32")
    return vals


def selftest():
    import random
    rng = random.Random(20261216)
    vals = [0, 1, -1, 63, 64, -64, -65, 127, 128, -128, -129, 2016, -2016,
            32767, 32768, -32768, -32769, 54943, -54943, 65535, 65536, -65536,
            (1 << 20) + 7, -(1 << 20) - 7, (1 << 31) - 1, -(1 << 31)]
    vals += [rng.randint(-60000, 60000) for _ in range(20000)]
    vals += [rng.randint(-(1 << 31), (1 << 31) - 1) for _ in range(2000)]
    enc = leb128_signed_encode(vals)
    dec = leb128_signed_decode(enc, len(vals))
    assert dec == vals, "round trip mismatch"
    # hand-checked encodings (DWARF signed LEB128 examples)
    assert leb128_signed_encode([2]) == b"\x02"
    assert leb128_signed_encode([-2]) == b"\x7e"
    assert leb128_signed_encode([127]) == b"\xff\x00"
    assert leb128_signed_encode([-127]) == b"\x81\x7f"
    assert leb128_signed_encode([128]) == b"\x80\x01"
    assert leb128_signed_encode([-128]) == b"\x80\x7f"
    assert leb128_signed_decode(b"\xc0\xbb\x78", 1) == [-123456]
    for bad, cnt in ((b"\x80", 1), (b"\x01\x01", 1), (b"\x01", 2)):
        try:
            leb128_signed_decode(bad, cnt)
        except ValueError:
            pass
        else:
            raise AssertionError(f"accepted malformed {bad!r}")
    # synthetic full piece round trip, both formats
    psqt = [rng.randint(-55000, 55000) for _ in range(NVAL)]
    arch, ft, l1 = 0x1C1020F2, FT_BASE ^ (2 * 3072), 3072
    hdr = struct.pack("<III", VERSION, arch, 3) + b"abc" + struct.pack("<I", ft)
    payload = leb128_signed_encode(psqt)
    trail = struct.pack("<I", arch ^ ft)
    base = dict(version=VERSION, arch=arch, desc_len=3, ft=ft, l1=l1, psqt_hdr=1000)
    row = dict(base, fmt="leb128", psqt_bytes=len(payload))
    piece = MAGIC + struct.pack("<I", len(payload)) + payload + trail
    assert decode_psqt(row, hdr, piece) == psqt
    row2 = dict(base, fmt="int32le", psqt_bytes=RAW_BYTES)
    assert decode_psqt(row2, hdr, struct.pack(f"<{NVAL}i", *psqt) + trail) == psqt
    try:
        decode_psqt(row, hdr, piece[:-4] + struct.pack("<I", 0))
    except ValueError:
        pass
    else:
        raise AssertionError("accepted wrong trailing hash")
    print(f"selftest ok: {len(vals)} scalar values, {len(enc)} LEB bytes, 2 synthetic pieces")


def main(argv):
    cmd = argv[1]
    if cmd == "selftest":
        selftest()
    elif cmd == "plan":
        for r in load_nets(argv[2]):
            h, s, e = spans(r)
            print(r["name"], url_for(r, argv[3]), h, s, e - 1)
    elif cmd == "check":
        rows = {r["name"]: r for r in load_nets(argv[2])}
        row = rows[argv[3]]
        with open(argv[4], "rb") as fh:
            hdr = fh.read()
        with open(argv[5], "rb") as fh:
            piece = fh.read()
        vals = decode_psqt(row, hdr, piece)
        print(f"ok {row['name']} fmt={row['fmt']} L1={row['l1']} n={len(vals)} "
              f"min={min(vals)} max={max(vals)}")
    else:
        raise SystemExit(f"unknown command {cmd}")


if __name__ == "__main__":
    main(sys.argv)
