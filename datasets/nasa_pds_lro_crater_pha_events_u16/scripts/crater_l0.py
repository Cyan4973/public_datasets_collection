#!/usr/bin/env python3
"""Pure-stdlib decoder for LRO CRaTER Level-0 primary-science (CRAT_L0_PRI) files.

File layout (PDS3 label + LABEL/CRAT_L0_PRI.FMT, CRAT_L0_HDR.FMT, LROHDR.FMT):
  * 64-byte LRO standard header (FILEID u32 BE = 200 for primary science,
    FILENAME ASCII at bytes 24..63).
  * a sequence of variable-length CCSDS packets. Packet byte length is
    7 + PACKETLENGTH (u16 BE at packet offset 4). Each packet:
      - 12-byte header: 6-byte CCSDS primary header (version 3 bits, type 1,
        sec-hdr flag 1, APID 11 bits = 120, seg flags 2 bits = 3, seq count
        14 bits, packet length 16 bits) and a 6-byte secondary header
        (reserved 1 bit = 0, TIME 31 bits, FRACTIME 4 bits, RESERVED2 5 bits = 0,
        TESTFLAG 1 bit, ONEHERTZ 1 bit, SERIALNUMBER 5 bits)
      - 0..48 events of 9 bytes. Each event is 72 bits = six consecutive
        12-bit MSB-first unsigned PHA amplitudes EVENTAMP1..EVENTAMP6
        (detectors D1..D6), no padding or reserved bits.

The decoder yields one tuple per event (D1..D6) in file order. It is shared by
build.sh (via scripts/build.py) and is re-implemented independently (different
bit-extraction code path) in scripts/verify.py.
"""
from __future__ import annotations

import struct

LRO_HEADER_BYTES = 64
PKT_HEADER_BYTES = 12
EVENT_BYTES = 9
MAX_EVENTS = 48
MAX_PACKET_BYTES = PKT_HEADER_BYTES + MAX_EVENTS * EVENT_BYTES  # 444
APID_PRIMARY = 120
FILEID_PRIMARY = 200


class DecodeError(ValueError):
    pass


def parse_lro_header(buf: bytes) -> dict:
    if len(buf) < LRO_HEADER_BYTES:
        raise DecodeError("file shorter than 64-byte LRO header")
    fileid, _spare, t0, t0sub, _p0, t1, t1sub = struct.unpack(">IIIB3sIB", buf[:21])
    name = buf[24:64].split(b"\x00", 1)[0].decode("ascii", "replace").strip()
    return {"fileid": fileid, "start_sec": t0, "start_sub": t0sub,
            "stop_sec": t1, "stop_sub": t1sub, "filename": name}


def parse_packet_header(h: bytes) -> dict:
    w0, w1, plen = struct.unpack(">HHH", h[0:6])
    sec = int.from_bytes(h[6:12], "big")  # 48 bits
    return {
        "version": w0 >> 13,
        "type": (w0 >> 12) & 1,
        "sechdr": (w0 >> 11) & 1,
        "apid": w0 & 0x7FF,
        "segflags": w1 >> 14,
        "seqcount": w1 & 0x3FFF,
        "plen": plen,
        "reserved1": sec >> 47,
        "time": (sec >> 16) & 0x7FFFFFFF,
        "fractime": (sec >> 12) & 0xF,
        "reserved2": (sec >> 7) & 0x1F,
        "testflag": (sec >> 6) & 1,
        "onehertz": (sec >> 5) & 1,
        "serial": sec & 0x1F,
    }


def iter_packets(buf: bytes, start: int = LRO_HEADER_BYTES):
    """Yield (offset, header_dict, event_bytes) for every COMPLETE packet.

    Stops at the first packet that does not fit entirely in buf (a byte-range
    prefix ends mid-packet); returns the offset where decoding stopped via the
    generator's StopIteration value. Structural violations raise DecodeError.
    """
    off = start
    n = len(buf)
    while off + 6 <= n:
        plen = struct.unpack_from(">H", buf, off + 4)[0]
        total = plen + 7
        if off + total > n:
            break
        if total < PKT_HEADER_BYTES or total > MAX_PACKET_BYTES:
            raise DecodeError(f"packet at {off}: length {total} outside 12..444")
        body = total - PKT_HEADER_BYTES
        if body % EVENT_BYTES:
            raise DecodeError(f"packet at {off}: body {body} not a multiple of 9")
        hdr = parse_packet_header(buf[off:off + PKT_HEADER_BYTES])
        yield off, hdr, buf[off + PKT_HEADER_BYTES:off + total]
        off += total
    return off


def unpack_events(ev: bytes):
    """Yield 6-tuples of 12-bit amplitudes from concatenated 9-byte events."""
    for i in range(0, len(ev), EVENT_BYTES):
        v = int.from_bytes(ev[i:i + EVENT_BYTES], "big")
        yield ((v >> 60) & 0xFFF, (v >> 48) & 0xFFF, (v >> 36) & 0xFFF,
               (v >> 24) & 0xFFF, (v >> 12) & 0xFFF, v & 0xFFF)


def _selftest() -> None:
    import random
    rng = random.Random(12345)
    events = [tuple(rng.randrange(4096) for _ in range(6)) for _ in range(200)]
    events[0] = (0xABC, 0x123, 0xFFF, 0x000, 0x801, 0x7FE)

    def pack_event(e):
        v = 0
        for a in e:
            v = (v << 12) | a
        return v.to_bytes(9, "big")

    # hand-checked packing of the first event: ABC123FFF000801 7FE
    assert pack_event(events[0]) == bytes.fromhex("abc123fff0008017fe"), pack_event(events[0]).hex()

    def mk_packet(seq, evs, test=0):
        body = b"".join(pack_event(e) for e in evs)
        total = PKT_HEADER_BYTES + len(body)
        w0 = (0 << 13) | (0 << 12) | (1 << 11) | APID_PRIMARY
        w1 = (3 << 14) | (seq & 0x3FFF)
        sec = (0 << 47) | (292550400 << 16) | (5 << 12) | (0 << 7) | (test << 6) | (0 << 5) | 2
        return struct.pack(">HHH", w0, w1, total - 7) + sec.to_bytes(6, "big") + body

    hdr = struct.pack(">IIIB3sIB3s", FILEID_PRIMARY, 0, 292550400, 0, b"\0\0\0", 292636799, 0, b"\0\0\0")
    hdr += b"CRAT_L0_PRI_2010100_V01.DAT".ljust(40, b"\0")
    assert len(hdr) == 64
    sizes = [48, 48, 3, 0, 17, 48, 36]
    pkts, k = [], 0
    for s, sz in enumerate(sizes):
        pkts.append(mk_packet(s, events[k:k + sz]))
        k += sz
    blob = hdr + b"".join(pkts)
    h = parse_lro_header(blob)
    assert h["fileid"] == 200 and h["filename"] == "CRAT_L0_PRI_2010100_V01.DAT", h
    out = []
    for _off, ph, ev in iter_packets(blob):
        assert ph["apid"] == 120 and ph["segflags"] == 3 and ph["sechdr"] == 1
        assert ph["time"] == 292550400 and ph["fractime"] == 5 and ph["serial"] == 2
        assert ph["testflag"] == 0 and ph["reserved1"] == 0 and ph["reserved2"] == 0
        out.extend(unpack_events(ev))
    assert out == events[:k], "event roundtrip mismatch"
    # truncated prefix: cut mid-way through the last packet
    cut = blob[:-10]
    out2 = []
    g = iter_packets(cut)
    for _off, _ph, ev in g:
        out2.extend(unpack_events(ev))
    assert out2 == events[:k - sizes[-1]], "truncated prefix should drop the partial last packet"
    # malformed length
    bad = bytearray(blob)
    struct.pack_into(">H", bad, 64 + 4, 444)  # 451 bytes > 444
    try:
        list(iter_packets(bytes(bad)))
        raise AssertionError("expected DecodeError")
    except DecodeError:
        pass
    print("crater_l0 selftest OK: %d events, %d packets" % (k, len(sizes)))


if __name__ == "__main__":
    _selftest()
