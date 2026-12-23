#!/usr/bin/env python3
"""Streaming decoder + validator for one range-fetched nested AEMO SPARSE member.

A downloaded ``*.zipentry`` file is the exact byte range of one member of a
monthly ARCHIVE zip: a ZIP local file header followed by the raw deflate stream
of a daily zip, which in turn holds one deflated CSV as its first member.
``iter_csv_chunks`` inflates both layers on the fly (never holding the
160-260 MB CSV in memory) and checks both CRC32s and uncompressed sizes.

``scan_member`` parses the AEMO C/I/D CSV line by line and returns the
MAXAVAIL values of the GEN-direction ``D,BIDS,BIDOFFERPERIOD_SPARSE`` rows in
native file order, validating every SPARSE row on the way (used by both
download.sh validation and build.py). Pure standard library.
"""
from __future__ import annotations

import array
import struct
import zlib

READ_CHUNK = 1 << 20
LFH_SIG = 0x04034B50
REPORT = "NEXT_DAY_OFFER_ENERGY_SPARSE"
TABLE = (b"BIDS", b"BIDOFFERPERIOD_SPARSE")
TABLE_VERSION = b"2"
NEEDED = [b"DUID", b"BIDTYPE", b"TRADINGDATE", b"OFFERDATETIME", b"PERIODID",
          b"PERIODIDTO", b"MAXAVAIL", b"DIRECTION"]
MIN_GEN_ROWS = 200_000


class MemberError(Exception):
    pass


def parse_lfh(buf: bytes):
    """Return (name, flag, method, crc, csize, usize, header_len) or None if buf too short."""
    if len(buf) < 30:
        return None
    sig, _ver, flag, method, _t, _d, crc, csize, usize, nl, el = struct.unpack("<IHHHHHIIIHH", buf[:30])
    if sig != LFH_SIG:
        raise MemberError("bad local file header signature")
    if len(buf) < 30 + nl + el:
        return None
    name = buf[30:30 + nl].decode("ascii", "replace")
    return name, flag, method, crc, csize, usize, 30 + nl + el


class _InnerZip:
    """Incremental parser of a zip byte stream: local header + deflated first member."""

    def __init__(self):
        self.head = b""
        self.hdr = None
        self.inflater = None
        self.crc = 0
        self.size = 0
        self.tail = b""
        self.done = False

    def feed(self, data: bytes):
        out = []
        if self.done:
            self.tail += data
            return out
        if self.hdr is None:
            self.head += data
            hdr = parse_lfh(self.head)
            if hdr is None:
                return out
            self.hdr = hdr
            name, _flag, method, _crc, _cs, _us, hlen = hdr
            if method != 8:
                raise MemberError(f"inner member {name} method {method} != 8")
            if not name.upper().endswith(".CSV"):
                raise MemberError(f"inner member {name} is not a CSV")
            data = self.head[hlen:]
            self.head = b""
            self.inflater = zlib.decompressobj(-15)
        chunk = self.inflater.decompress(data)
        if chunk:
            self.crc = zlib.crc32(chunk, self.crc)
            self.size += len(chunk)
            out.append(chunk)
        if self.inflater.eof:
            self.done = True
            self.tail = self.inflater.unused_data
        return out

    def finish(self):
        if not self.done:
            raise MemberError("inner deflate stream truncated")
        name, flag, _m, crc, _cs, usize, _h = self.hdr
        if flag & 0x0008:
            t = self.tail
            if t[:4] == b"PK\x07\x08":
                t = t[4:]
            if len(t) < 12:
                raise MemberError("missing data descriptor")
            crc, _cs, usize = struct.unpack("<III", t[:12])
        if crc != self.crc or usize != (self.size & 0xFFFFFFFF):
            raise MemberError(
                f"inner CSV {name}: crc {self.crc:08x}/{crc:08x} size {self.size}/{usize} mismatch")
        return name, self.size, self.crc


def iter_csv_chunks(entry_path: str, expected_member: str, expected_crc: int,
                    expected_inner_size: int, info: dict | None = None):
    """Yield inflated CSV byte chunks of one nested member; raise on any inconsistency."""
    with open(entry_path, "rb") as fh:
        head = fh.read(4096)
        hdr = parse_lfh(head)
        if hdr is None:
            raise MemberError("entry too short")
        name, flag, method, _crc, _cs, _us, hlen = hdr
        if name != expected_member:
            raise MemberError(f"entry name {name!r} != {expected_member!r}")
        if method != 8 or flag & 0x0008:
            raise MemberError(f"outer member method/flag {method}/{flag}")
        outer = zlib.decompressobj(-15)
        inner = _InnerZip()
        ocrc = 0
        osize = 0
        pending = head[hlen:]
        while True:
            if pending:
                data = outer.decompress(pending)
                pending = b""
                if data:
                    ocrc = zlib.crc32(data, ocrc)
                    osize += len(data)
                    for c in inner.feed(data):
                        yield c
                if outer.eof:
                    break
            pending = fh.read(READ_CHUNK)
            if not pending:
                break
        if not outer.eof:
            raise MemberError("outer deflate stream truncated")
        rest = outer.unused_data + fh.read()
    if rest:
        raise MemberError(f"{len(rest)} trailing bytes after outer deflate stream")
    if ocrc != expected_crc or osize != expected_inner_size:
        raise MemberError(
            f"daily zip crc {ocrc:08x}/{expected_crc:08x} size {osize}/{expected_inner_size} mismatch")
    if inner.tail[:4] not in (b"PK\x01\x02", b"PK\x07\x08"):
        raise MemberError("daily zip: no central directory after first member")
    csv_name, csv_size, csv_crc = inner.finish()
    if info is not None:
        info.update(csv_member=csv_name, csv_size=csv_size, csv_crc=f"{csv_crc:08x}")


def iter_lines(chunks):
    """Split a stream of byte chunks into lines (bytes, without line terminators)."""
    rem = b""
    for chunk in chunks:
        buf = rem + chunk
        lines = buf.split(b"\n")
        rem = lines.pop()
        for line in lines:
            yield line.rstrip(b"\r")
    if rem:
        yield rem.rstrip(b"\r")


def scan_lines(lines, trading_date: str):
    """Validate one SPARSE report and return (array('H') of GEN MAXAVAIL, stats dict).

    trading_date is YYYYMMDD; every SPARSE row's TRADINGDATE must equal it.
    """
    want_td = f'"{trading_date[:4]}/{trading_date[4:6]}/{trading_date[6:]} 00:00:00"'.encode()
    out = array.array("H")
    hdr = None
    ix = {}
    n_lines = 0
    n_sparse = n_gen = n_load = 0
    gen_duids: set = set()
    load_duids: set = set()
    tables = {}
    trailer = None
    c_header = None
    for line in lines:
        n_lines += 1
        if n_lines == 1:
            f = line.decode("ascii").split(",")
            if f[0] != "C" or len(f) < 6 or f[2] != REPORT:
                raise MemberError(f"unexpected C header: {line[:160]!r}")
            c_header = f
            continue
        if line.startswith(b"D,BIDS,BIDOFFERPERIOD_SPARSE,"):
            if hdr is None:
                raise MemberError("SPARSE D row before its I header")
            f = line.split(b",")
            if len(f) != len(hdr):
                raise MemberError(f"SPARSE row has {len(f)} fields, header {len(hdr)}: {line[:160]!r}")
            if f[3] != TABLE_VERSION:
                raise MemberError(f"SPARSE row version {f[3]!r}")
            if f[ix[b"BIDTYPE"]] != b"ENERGY":
                raise MemberError(f"BIDTYPE {f[ix[b'BIDTYPE']]!r} != ENERGY")
            if f[ix[b"TRADINGDATE"]] != want_td:
                raise MemberError(f"TRADINGDATE {f[ix[b'TRADINGDATE']]!r} != {want_td!r}")
            p0 = f[ix[b"PERIODID"]]
            p1 = f[ix[b"PERIODIDTO"]]
            if not (p0.isdigit() and p1.isdigit() and 1 <= int(p0) <= int(p1) <= 288):
                raise MemberError(f"bad period range {p0!r}..{p1!r}")
            v = f[ix[b"MAXAVAIL"]]
            if not v.isdigit():
                raise MemberError(f"MAXAVAIL not a non-negative integer: {v!r} in {line[:160]!r}")
            iv = int(v)
            if iv > 65535:
                raise MemberError(f"MAXAVAIL {iv} exceeds uint16")
            d = f[ix[b"DIRECTION"]]
            n_sparse += 1
            if d == b"GEN":
                n_gen += 1
                out.append(iv)
                gen_duids.add(f[ix[b"DUID"]])
            elif d == b"LOAD":
                n_load += 1
                load_duids.add(f[ix[b"DUID"]])
            else:
                raise MemberError(f"DIRECTION {d!r} not GEN/LOAD")
        elif line.startswith(b"D,"):
            f = line.split(b",", 4)
            key = (f[1] + b"," + f[2] + b"," + f[3]).decode("ascii", "replace")
            if key not in tables:
                raise MemberError(f"D row of {key} before its I header")
            tables[key] += 1
        elif line.startswith(b"I,"):
            f = line.split(b",")
            key = (f[1] + b"," + f[2] + b"," + f[3]).decode("ascii", "replace")
            if key in tables or (tuple(f[1:3]) == TABLE and hdr is not None):
                raise MemberError(f"repeated I header {key}")
            tables[key] = 0
            if tuple(f[1:3]) == TABLE:
                if f[3] != TABLE_VERSION:
                    raise MemberError(f"BIDOFFERPERIOD_SPARSE version {f[3]!r} != 2")
                hdr = f
                ix = {h: k for k, h in enumerate(f)}
                missing = [c.decode() for c in NEEDED if c not in ix]
                if missing:
                    raise MemberError(f"I header lacks {missing}")
        elif line.startswith(b"C,"):
            trailer = line
        elif line.strip():
            raise MemberError(f"unexpected line type: {line[:80]!r}")
    if trailer is None or b"END OF REPORT" not in trailer:
        raise MemberError("missing END OF REPORT trailer")
    if trailer.split(b",")[-1].strip() != str(n_lines).encode():
        raise MemberError(f"trailer {trailer!r} != line count {n_lines}")
    if hdr is None:
        raise MemberError("no BIDOFFERPERIOD_SPARSE table")
    if n_gen < MIN_GEN_ROWS:
        raise MemberError(f"only {n_gen} GEN SPARSE rows")
    stats = dict(csv_lines=n_lines, sparse_rows=n_sparse, gen_rows=n_gen, load_rows=n_load,
                 gen_duids=len(gen_duids), load_duids=len(load_duids),
                 other_tables=tables, published=f"{c_header[5]} {c_header[6]}",
                 report_id=c_header[7] if len(c_header) > 7 else "")
    return out, stats


def scan_member(entry_path: str, member: str, crc_hex: str, inner_size: int, trading_date: str):
    info: dict = {}
    vals, stats = scan_lines(
        iter_lines(iter_csv_chunks(entry_path, member, int(crc_hex, 16), int(inner_size), info)),
        trading_date)
    stats.update(info)
    return vals, stats
