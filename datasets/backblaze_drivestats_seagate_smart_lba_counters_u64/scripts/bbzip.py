#!/usr/bin/env python3
"""Pure-stdlib ZIP helpers for range-fetching single members of the Backblaze
Drive Stats quarterly zips.

Subcommands
  selftest                       build synthetic zips (plain + zip64 + data descriptor)
                                 and check the parsers round-trip
  tail --zip-size N --tail F     parse EOCD (+zip64) and central directory from a tail
                                 range file; print TSV of members
  local --head F                 parse a local file header range; print header length
  check --members TSV --member NAME --file F
                                 validate a fetched member range (local header, sizes,
                                 full inflate, CRC32 against the pinned central directory)

Network I/O is done by curl in the shell scripts; this module only parses bytes.
"""
import argparse
import io
import struct
import sys
import zipfile
import zlib

EOCD_SIG = b"PK\x05\x06"
Z64_LOC_SIG = b"PK\x06\x07"
Z64_EOCD_SIG = b"PK\x06\x06"
CD_SIG = b"PK\x01\x02"
LFH_SIG = b"PK\x03\x04"


def parse_tail(tail: bytes, zip_size: int):
    """Return (entries, cd_offset, cd_size) given the last len(tail) bytes of a zip.

    entries: list of dicts name, method, flags, crc, csize, usize, offset, zip64.
    Raises ValueError if the central directory is not fully inside the tail.
    """
    tail_start = zip_size - len(tail)
    pos = tail.rfind(EOCD_SIG)
    if pos < 0 or pos + 22 > len(tail):
        raise ValueError("EOCD not found in tail")
    (_sig, disk, cd_disk, n_disk, n_total, cd_size, cd_off, clen) = struct.unpack_from(
        "<4sHHHHIIH", tail, pos)
    if disk != 0 or cd_disk != 0:
        raise ValueError("multi-disk zip not supported")
    zip64 = False
    if n_total == 0xFFFF or cd_size == 0xFFFFFFFF or cd_off == 0xFFFFFFFF:
        lpos = pos - 20
        if lpos < 0 or tail[lpos:lpos + 4] != Z64_LOC_SIG:
            raise ValueError("zip64 locator missing")
        (_s, _d, z64_eocd_off, _nd) = struct.unpack_from("<4sIQI", tail, lpos)
        rel = z64_eocd_off - tail_start
        if rel < 0 or tail[rel:rel + 4] != Z64_EOCD_SIG:
            raise ValueError("zip64 EOCD not inside tail")
        (_s, _sz, _vm, _vn, _dn, _dcd, _ndisk, n_total, cd_size, cd_off) = struct.unpack_from(
            "<4sQHHIIQQQQ", tail, rel)
        zip64 = True
    rel = cd_off - tail_start
    if rel < 0:
        raise ValueError(f"central directory starts {-rel} bytes before tail")
    if rel + cd_size > len(tail):
        raise ValueError("central directory truncated")
    cd = tail[rel:rel + cd_size]
    entries = []
    p = 0
    while p < len(cd):
        if cd[p:p + 4] != CD_SIG:
            raise ValueError(f"bad central directory signature at {p}")
        (_sig, _vm, _vn, flags, method, _t, _d, crc, csize, usize, nlen, xlen, klen,
         _dn, _ia, _ea, off) = struct.unpack_from("<4sHHHHHHIIIHHHHHII", cd, p)
        name = cd[p + 46:p + 46 + nlen].decode("utf-8", "replace")
        extra = cd[p + 46 + nlen:p + 46 + nlen + xlen]
        ez64 = False
        if usize == 0xFFFFFFFF or csize == 0xFFFFFFFF or off == 0xFFFFFFFF:
            q = 0
            while q + 4 <= len(extra):
                hid, hsz = struct.unpack_from("<HH", extra, q)
                if hid == 0x0001:
                    body = extra[q + 4:q + 4 + hsz]
                    b = 0
                    if usize == 0xFFFFFFFF:
                        usize = struct.unpack_from("<Q", body, b)[0]; b += 8
                    if csize == 0xFFFFFFFF:
                        csize = struct.unpack_from("<Q", body, b)[0]; b += 8
                    if off == 0xFFFFFFFF:
                        off = struct.unpack_from("<Q", body, b)[0]; b += 8
                    ez64 = True
                    break
                q += 4 + hsz
            if not ez64:
                raise ValueError(f"zip64 extra missing for {name}")
        entries.append(dict(name=name, method=method, flags=flags, crc=crc, csize=csize,
                            usize=usize, offset=off, zip64=ez64))
        p += 46 + nlen + xlen + klen
    if len(entries) != n_total:
        raise ValueError(f"central directory count {len(entries)} != EOCD {n_total}")
    return entries, cd_off, cd_size, zip64


def parse_local(head: bytes):
    """Return (name, header_len, method, flags, crc, csize, usize) from a local file header."""
    if len(head) < 30 or head[:4] != LFH_SIG:
        raise ValueError("bad local file header signature")
    (_sig, _vn, flags, method, _t, _d, crc, csize, usize, nlen, xlen) = struct.unpack_from(
        "<4sHHHHHIIIHH", head, 0)
    if len(head) < 30 + nlen + xlen:
        raise ValueError("local header truncated")
    name = head[30:30 + nlen].decode("utf-8", "replace")
    return name, 30 + nlen + xlen, method, flags, crc, csize, usize


def inflate_member(blob: bytes, entry: dict) -> bytes:
    """blob = local header + compressed data (+ optional trailing bytes). Returns raw member."""
    name, hlen, method, flags, _crc, _cs, _us = parse_local(blob)
    if name != entry["name"]:
        raise ValueError(f"local name {name!r} != central {entry['name']!r}")
    if method != entry["method"]:
        raise ValueError("local/central method mismatch")
    comp = blob[hlen:hlen + entry["csize"]]
    if len(comp) != entry["csize"]:
        raise ValueError(f"compressed bytes truncated: {len(comp)} < {entry['csize']}")
    if method == 8:
        d = zlib.decompressobj(-15)
        raw = d.decompress(comp) + d.flush()
        if not d.eof:
            raise ValueError("deflate stream incomplete")
    elif method == 0:
        raw = comp
    else:
        raise ValueError(f"unsupported compression method {method}")
    if len(raw) != entry["usize"]:
        raise ValueError(f"inflated size {len(raw)} != {entry['usize']}")
    crc = zlib.crc32(raw) & 0xFFFFFFFF
    if crc != entry["crc"]:
        raise ValueError(f"CRC32 mismatch {crc:08x} != {entry['crc']:08x}")
    return raw


def read_members_tsv(path):
    rows = {}
    with open(path, encoding="utf-8") as fh:
        header = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            if not line.strip():
                continue
            r = dict(zip(header, line.rstrip("\n").split("\t")))
            for k in ("zip_size", "method", "crc", "csize", "usize", "offset", "header_len",
                      "range_start", "range_end", "range_len"):
                if k in r:
                    r[k] = int(r[k], 16) if k == "crc" else int(r[k])
            rows[r["member"]] = r
    return header, rows


def _selftest():
    raw1 = b"date,serial_number,model\n" + b"2024-01-01,ABC,ST12000NM0008\n" * 5000
    raw2 = b"x" * 1000
    # plain zip
    bio = io.BytesIO()
    with zipfile.ZipFile(bio, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("data/2024-01-01.csv", raw1)
        z.writestr("__MACOSX/data/._2024-01-01.csv", raw2)
    blob = bio.getvalue()
    for tail_len in (len(blob), 200):
        tail = blob[-tail_len:]
        ents, _o, _s, z64 = parse_tail(tail, len(blob))
        assert not z64 and len(ents) == 2
        e = ents[0]
        assert e["name"] == "data/2024-01-01.csv" and e["usize"] == len(raw1)
        assert inflate_member(blob[e["offset"]:], e) == raw1
    # data-descriptor style (streamed write sets flag bit 3)
    bio = io.BytesIO()

    class NoSeek(io.RawIOBase):
        def __init__(self, sink): self.sink = sink
        def writable(self): return True
        def write(self, b): self.sink.write(b); return len(b)
    sink = io.BytesIO()
    with zipfile.ZipFile(NoSeek(sink), "w", zipfile.ZIP_DEFLATED) as z:
        with z.open("data/2024-02-01.csv", "w") as fh:
            fh.write(raw1)
    blob = sink.getvalue()
    ents, *_ = parse_tail(blob, len(blob))
    e = ents[0]
    assert e["flags"] & 0x08, "expected data-descriptor flag"
    name, hlen, *_ = parse_local(blob[e["offset"]:])
    assert inflate_member(blob[e["offset"]:e["offset"] + hlen + e["csize"]], e) == raw1
    # zip64 (forced)
    bio = io.BytesIO()
    with zipfile.ZipFile(bio, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as z:
        with z.open("data/2024-03-01.csv", "w", force_zip64=True) as fh:
            fh.write(raw1)
    blob = bio.getvalue()
    ents, *_ = parse_tail(blob, len(blob))
    e = ents[0]
    assert inflate_member(blob[e["offset"]:], e) == raw1
    # corruption must be caught
    e2 = dict(e); e2["crc"] ^= 1
    try:
        inflate_member(blob[e["offset"]:], e2)
        raise AssertionError("CRC corruption not detected")
    except ValueError:
        pass
    try:
        inflate_member(blob[e["offset"]:e["offset"] + 60], e)
        raise AssertionError("truncation not detected")
    except ValueError:
        pass
    print("bbzip selftest ok")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    t = sub.add_parser("tail")
    t.add_argument("--zip-size", type=int, required=True)
    t.add_argument("--tail", required=True)
    lo = sub.add_parser("local")
    lo.add_argument("--head", required=True)
    c = sub.add_parser("check")
    c.add_argument("--members", required=True)
    c.add_argument("--member", required=True)
    c.add_argument("--file", required=True)
    a = ap.parse_args()
    if a.cmd == "selftest":
        _selftest()
    elif a.cmd == "tail":
        tail = open(a.tail, "rb").read()
        ents, cd_off, cd_size, z64 = parse_tail(tail, a.zip_size)
        print(f"# entries={len(ents)} cd_offset={cd_off} cd_size={cd_size} zip64={int(z64)}")
        for e in ents:
            print("\t".join(str(x) for x in (e["name"], e["method"], e["flags"], f"{e['crc']:08x}",
                                             e["csize"], e["usize"], e["offset"], int(e["zip64"]))))
    elif a.cmd == "local":
        head = open(a.head, "rb").read()
        name, hlen, method, flags, *_ = parse_local(head)
        print(f"{name}\t{hlen}\t{method}\t{flags}")
    elif a.cmd == "check":
        _h, rows = read_members_tsv(a.members)
        r = rows[a.member]
        blob = open(a.file, "rb").read()
        if len(blob) != r["range_len"]:
            raise SystemExit(f"range file {len(blob)} bytes, expected {r['range_len']}")
        name, hlen, *_ = parse_local(blob)
        if hlen != r["header_len"]:
            raise SystemExit(f"local header length {hlen} != pinned {r['header_len']}")
        entry = dict(name=r["zip_member"], method=r["method"], crc=r["crc"], csize=r["csize"],
                     usize=r["usize"])
        raw = inflate_member(blob, entry)
        first = raw[:raw.find(b"\n")].decode("ascii", "replace")
        if not first.startswith("date,serial_number,model"):
            raise SystemExit(f"unexpected CSV header start: {first[:60]!r}")
        print(f"ok {a.member} usize={len(raw)} crc={r['crc']:08x}")


if __name__ == "__main__":
    main()
