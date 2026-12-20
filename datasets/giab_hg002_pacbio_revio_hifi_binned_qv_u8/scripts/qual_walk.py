"""Independent QUAL extractor used only by verify.sh.

Deliberately shares no code with revio_bam.py: gzip members are inflated
with zlib's gzip wrapper (wbits=31) member by member via unused_data, the BAM
stream is walked with fixed struct offsets, and QUAL is sliced at
32 + l_read_name + 4*n_cigar + (l_seq+1)//2 inside each record. Aux tags are
located by skipping, without full parsing, only to read RG and rq.
"""
from __future__ import annotations

import struct
import zlib

_FIXED = {ord(c): s for c, s in zip("AcCsSiIf", (1, 1, 1, 2, 2, 4, 4, 4))}
_BW = {ord(c): s for c, s in zip("cCsSiIf", (1, 1, 2, 2, 4, 4, 4))}


def inflate_members(buf: bytes):
    """Yield inflated payloads of complete gzip members; stop at an incomplete one."""
    pos, n, view = 0, len(buf), memoryview(buf)
    while pos < n:
        d = zlib.decompressobj(31)
        parts, p = [], pos
        while not d.eof and p < n:
            chunk = view[p : p + 65536]
            parts.append(d.decompress(chunk))
            p += len(chunk)
        if not d.eof:
            return
        yield b"".join(parts)
        pos = p - len(d.unused_data)


def _aux_lookup(rec: bytes, q: int, want: tuple[bytes, ...]) -> dict:
    found = {}
    bs = len(rec)
    while q < bs:
        tag, t = rec[q : q + 2], rec[q + 2]
        q += 3
        if t in _FIXED:
            if tag in want:
                raw = rec[q : q + _FIXED[t]]
                found[tag] = struct.unpack("<f", raw)[0] if t == ord("f") else raw
            q += _FIXED[t]
        elif t in (ord("Z"), ord("H")):
            e = rec.index(b"\x00", q)
            if tag in want:
                found[tag] = rec[q:e].decode("ascii")
            q = e + 1
        elif t == ord("B"):
            (cnt,) = struct.unpack_from("<I", rec, q + 1)
            q += 5 + cnt * _BW[rec[q]]
        else:
            raise ValueError(f"unknown aux type {t}")
    if q != bs:
        raise ValueError("aux walk overran the record")
    return found


def walk(data: bytes):
    """Return (header_text, n_ref, records) where records is a list of
    dicts {ordinal, name, flag, ref_id, qual, rg, rq} for every complete record."""
    stream = b"".join(inflate_members(data))
    if stream[:4] != b"BAM\x01":
        raise ValueError("bad BAM magic")
    (l_text,) = struct.unpack_from("<i", stream, 4)
    header = stream[8 : 8 + l_text].split(b"\x00", 1)[0].decode("ascii")
    p = 8 + l_text
    (n_ref,) = struct.unpack_from("<i", stream, p)
    p += 4
    for _ in range(n_ref):
        (ln,) = struct.unpack_from("<i", stream, p)
        p += 4 + ln + 4
    out = []
    k = 0
    while p + 4 <= len(stream):
        (bs,) = struct.unpack_from("<i", stream, p)
        if not 32 <= bs < (1 << 26):
            raise ValueError(f"bad block size {bs}")
        if p + 4 + bs > len(stream):
            break
        rec = stream[p + 4 : p + 4 + bs]
        p += 4 + bs
        k += 1
        (ref_id,) = struct.unpack_from("<i", rec, 0)
        l_name = rec[8]
        (n_cig,) = struct.unpack_from("<H", rec, 12)
        (flag,) = struct.unpack_from("<H", rec, 14)
        (l_seq,) = struct.unpack_from("<i", rec, 16)
        name = rec[32 : 32 + l_name - 1].decode("ascii")
        q0 = 32 + l_name + 4 * n_cig + (l_seq + 1) // 2
        qual = rec[q0 : q0 + l_seq]
        if len(qual) != l_seq:
            raise ValueError(f"record {k}: QUAL overruns block")
        aux = _aux_lookup(rec, q0 + l_seq, (b"RG", b"rq"))
        out.append({"ordinal": k, "name": name, "flag": flag, "ref_id": ref_id, "qual": qual,
                    "rg": aux.get(b"RG"), "rq": aux.get(b"rq")})
    return header, n_ref, out
