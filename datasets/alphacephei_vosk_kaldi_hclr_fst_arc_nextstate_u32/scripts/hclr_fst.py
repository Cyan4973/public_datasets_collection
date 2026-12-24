#!/usr/bin/env python3
"""Streaming pure-stdlib reader for Vosk/Kaldi graph/HCLr.fst files.

Layout (OpenFST, little-endian on x86 builds):

  outer FstHeader   magic 0x7EB2FDD6, fsttype "olabel_lookahead", arctype
                    "standard", version, flags, properties u64, start i64,
                    numstates i64, numarcs i64
  add-on magic      int32 446681434 (AddOnImpl)
  inner FstHeader   fsttype "const", arctype "standard", version 2, flags
  [pad to 16 if flags & kIsAligned]
  states            numstates x <f32 final, u32 pos, u32 narcs, u32 niepsilons, u32 noepsilons>
  [pad to 16 if flags & kIsAligned]
  arcs              numarcs   x <i32 ilabel, i32 olabel, f32 weight, i32 nextstate>
  add-on data       LabelReachableData pair (not decoded; must be non-empty)

The reader inflates the raw-deflate ZIP member on the fly so the whole
uncompressed FST (up to ~1 GB) never needs to sit in memory or on disk.
"""
from __future__ import annotations

import hashlib
import struct
import zlib
from array import array
from pathlib import Path
import sys

FST_MAGIC = 2125659606  # 0x7EB2FDD6
ADDON_MAGIC = 446681434
HAS_ISYMBOLS = 0x1
HAS_OSYMBOLS = 0x2
IS_ALIGNED = 0x4
ALIGN = 16
STATE_BYTES = 20
ARC_BYTES = 16
ARCS_PER_CHUNK = 1 << 20

assert sys.byteorder == "little", "array-based decoding assumes a little-endian host"


class DeflateReader:
    """Exact-length reads from a raw-deflate file, tracking absolute position."""

    def __init__(self, path: Path):
        self.f = open(path, "rb")
        self.d = zlib.decompressobj(-15)
        self.buf = bytearray()
        self.pos = 0
        self.crc = 0
        self.total = 0
        self.src_eof = False

    def _fill(self, n: int) -> None:
        while len(self.buf) < n and not (self.src_eof and self.d.eof):
            if self.d.eof:
                break
            raw = self.f.read(1 << 22)
            if raw:
                piece = self.d.decompress(raw)
            else:
                self.src_eof = True
                piece = self.d.flush()
            self.crc = zlib.crc32(piece, self.crc)
            self.total += len(piece)
            self.buf += piece
            if not raw and not piece:
                break

    def read(self, n: int) -> bytes:
        self._fill(n)
        if len(self.buf) < n:
            raise ValueError(f"unexpected end of FST at offset {self.pos} (wanted {n} bytes)")
        out = bytes(self.buf[:n])
        del self.buf[:n]
        self.pos += n
        return out

    def drain(self) -> int:
        """Consume the rest of the stream; return number of bytes skipped."""
        n = len(self.buf)
        self.buf.clear()
        while not self.d.eof:
            raw = self.f.read(1 << 22)
            if not raw:
                piece = self.d.flush()
                self.crc = zlib.crc32(piece, self.crc)
                self.total += len(piece)
                n += len(piece)
                break
            piece = self.d.decompress(raw)
            self.crc = zlib.crc32(piece, self.crc)
            self.total += len(piece)
            n += len(piece)
        self.pos += n
        if not self.d.eof:
            raise ValueError("deflate stream did not terminate")
        if self.d.unused_data or self.f.read(1):
            raise ValueError("trailing bytes after deflate stream")
        self.f.close()
        return n

    def align(self) -> int:
        pad = (-self.pos) % ALIGN
        if pad:
            self.read(pad)
        return pad


def _read_string(r: DeflateReader) -> str:
    (n,) = struct.unpack("<i", r.read(4))
    if not 0 < n < 256:
        raise ValueError(f"implausible header string length {n}")
    return r.read(n).decode("ascii")


def read_header(r: DeflateReader) -> dict:
    (magic,) = struct.unpack("<i", r.read(4))
    if magic != FST_MAGIC:
        raise ValueError(f"bad FST magic {magic:#x}")
    fsttype = _read_string(r)
    arctype = _read_string(r)
    version, flags, props, start, nstates, narcs = struct.unpack("<iiQqqq", r.read(40))
    return {
        "fsttype": fsttype,
        "arctype": arctype,
        "version": version,
        "flags": flags,
        "properties": props,
        "start": start,
        "numstates": nstates,
        "numarcs": narcs,
    }


def iter_hclr(path: Path, crc_expected: int, usize_expected: int, info: dict):
    """Yield array('I') chunks of arc nextstate values in stored order.

    Fills `info` with header fields and validation statistics. Raises on any
    structural inconsistency.
    """
    r = DeflateReader(path)
    outer = read_header(r)
    if outer["fsttype"] != "olabel_lookahead":
        raise ValueError(f"outer fst type {outer['fsttype']!r} is not olabel_lookahead")
    if outer["arctype"] != "standard":
        raise ValueError(f"outer arc type {outer['arctype']!r} is not standard")
    if outer["flags"] & (HAS_ISYMBOLS | HAS_OSYMBOLS):
        raise ValueError("outer header declares symbol tables (unsupported)")
    (addon,) = struct.unpack("<i", r.read(4))
    if addon != ADDON_MAGIC:
        raise ValueError(f"bad add-on magic {addon}")
    inner = read_header(r)
    if inner["fsttype"] != "const" or inner["arctype"] != "standard":
        raise ValueError(f"inner fst {inner['fsttype']}/{inner['arctype']} is not const/standard")
    if inner["version"] != 2:
        raise ValueError(f"inner const version {inner['version']} != 2")
    if inner["flags"] & (HAS_ISYMBOLS | HAS_OSYMBOLS):
        raise ValueError("inner header declares symbol tables (unsupported)")
    if (outer["start"], outer["numstates"], outer["numarcs"]) != (-1, 0, 0) or outer["properties"] != inner["properties"]:
        raise ValueError("outer olabel_lookahead header is not the expected add-on wrapper header")
    aligned = bool(inner["flags"] & IS_ALIGNED)
    nstates = inner["numstates"]
    narcs_total = inner["numarcs"]
    if nstates <= 1 or narcs_total <= 0 or nstates >= 2**31 or narcs_total >= 2**32:
        raise ValueError(f"implausible counts states={nstates} arcs={narcs_total}")
    if not 0 <= inner["start"] < nstates:
        raise ValueError("start state out of range")
    pad1 = r.align() if aligned else 0
    states_offset = r.pos

    # States: verify pos prefix sum, eps counts bounded by narcs.
    expect_pos = 0
    left = nstates
    per = 1 << 18
    while left:
        k = min(per, left)
        a = array("I")
        a.frombytes(r.read(k * STATE_BYTES))
        pos = a[1::5]
        na = a[2::5]
        nie = a[3::5]
        noe = a[4::5]
        for p, n, ie, oe in zip(pos, na, nie, noe):
            if p != expect_pos:
                raise ValueError(f"state pos {p} != prefix sum {expect_pos}")
            if ie > n or oe > n:
                raise ValueError("epsilon count exceeds narcs")
            expect_pos += n
        left -= k
    if expect_pos != narcs_total:
        raise ValueError(f"sum(narcs) {expect_pos} != numarcs {narcs_total}")

    pad2 = r.align() if aligned else 0
    arcs_offset = r.pos
    h = hashlib.sha256()
    vmin = None
    vmax = None
    above_u16 = 0
    left = narcs_total
    while left:
        k = min(ARCS_PER_CHUNK, left)
        a = array("I")
        a.frombytes(r.read(k * ARC_BYTES))
        ns = a[3::4]
        lo = min(ns)
        hi = max(ns)
        if hi >= nstates:  # also catches negative int32 (kNoStateId) as huge u32
            raise ValueError(f"nextstate {hi} >= numstates {nstates}")
        vmin = lo if vmin is None else min(vmin, lo)
        vmax = hi if vmax is None else max(vmax, hi)
        above_u16 += sum(1 for v in ns if v > 0xFFFF)
        h.update(ns.tobytes())
        left -= k
        yield ns
    arcs_end = r.pos
    trailing = r.drain()
    if trailing <= 0:
        raise ValueError("missing lookahead add-on data after arcs")
    if r.total != usize_expected:
        raise ValueError(f"inflated size {r.total} != {usize_expected}")
    if r.crc != crc_expected:
        raise ValueError(f"CRC32 {r.crc:08x} != {crc_expected:08x}")
    info.update(
        {
            "outer_header": outer,
            "inner_header": inner,
            "aligned": aligned,
            "pad_before_states": pad1,
            "pad_before_arcs": pad2,
            "states_offset": states_offset,
            "arcs_offset": arcs_offset,
            "arcs_end": arcs_end,
            "addon_bytes": trailing,
            "numstates": nstates,
            "numarcs": narcs_total,
            "nextstate_min": vmin,
            "nextstate_max": vmax,
            "nextstate_above_u16": above_u16,
            "sha256": h.hexdigest(),
        }
    )


def write_synthetic(path_fst: Path, nstates: int, arcs_per_state: list[int], aligned: bool) -> list[int]:
    """Write a synthetic HCLr-like FST (uncompressed) for self-tests; return nextstates."""
    import random

    rnd = random.Random(7)

    def hdr(fsttype: str, version: int, flags: int, nst: int, nar: int, start: int = 0) -> bytes:
        b = struct.pack("<i", FST_MAGIC)
        for s in (fsttype, "standard"):
            b += struct.pack("<i", len(s)) + s.encode()
        b += struct.pack("<iiQqqq", version, flags, 3, start, nst, nar)
        return b

    total = sum(arcs_per_state)
    out = bytearray()
    out += hdr("olabel_lookahead", 1, 0, 0, 0, start=-1)
    out += struct.pack("<i", ADDON_MAGIC)
    out += hdr("const", 2, IS_ALIGNED if aligned else 0, nstates, total)
    if aligned:
        out += b"\0" * ((-len(out)) % ALIGN)
    pos = 0
    for n in arcs_per_state:
        out += struct.pack("<fIIII", 0.5, pos, n, 0, 0)
        pos += n
    if aligned:
        out += b"\0" * ((-len(out)) % ALIGN)
    nexts = []
    for s, n in enumerate(arcs_per_state):
        for _ in range(n):
            ns = rnd.randrange(nstates)
            nexts.append(ns)
            out += struct.pack("<iifi", rnd.randrange(100), 0, 0.693, ns)
    out += b"\x01\x00\x00\x00\x00junk-addon"
    path_fst.write_bytes(bytes(out))
    return nexts


def selftest(workdir: Path) -> None:
    for aligned in (False, True):
        fst = workdir / f"syn_{int(aligned)}.fst"
        aps = [3, 0, 5, 1, 2, 7, 4]
        nexts = write_synthetic(fst, len(aps), aps, aligned)
        raw = fst.read_bytes()
        c = zlib.compressobj(6, zlib.DEFLATED, -15)
        dfl = workdir / f"syn_{int(aligned)}.deflate"
        dfl.write_bytes(c.compress(raw) + c.flush())
        info: dict = {}
        got = array("I")
        for chunk in iter_hclr(dfl, zlib.crc32(raw), len(raw), info):
            got.extend(chunk)
        assert list(got) == nexts, (list(got), nexts)
        assert info["numarcs"] == sum(aps)
        # corruption checks
        bad = bytearray(raw)
        bad[info["states_offset"] + 4] ^= 1  # first state's pos
        c =zlib.compressobj(6, zlib.DEFLATED, -15)
        dfl.write_bytes(c.compress(bytes(bad)) + c.flush())
        try:
            for _ in iter_hclr(dfl, zlib.crc32(bytes(bad)), len(bad), {}):
                pass
        except ValueError:
            pass
        else:
            raise AssertionError("corrupted pos not detected")
    print("hclr_fst selftest ok")


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "selftest":
        selftest(Path(sys.argv[2]))
    elif len(sys.argv) >= 5 and sys.argv[1] == "info":
        import json

        info: dict = {}
        n = 0
        for chunk in iter_hclr(Path(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4]), info):
            n += len(chunk)
        print(json.dumps(info))
    else:
        print(__doc__)
        sys.exit(2)
