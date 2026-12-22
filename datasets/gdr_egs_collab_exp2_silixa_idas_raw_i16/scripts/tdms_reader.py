"""Minimal pure-stdlib NI TDMS segment/metadata reader for Silixa iDAS files.

Only what the recipe needs: parse every segment lead-in, the object list with
raw-data indices and properties, and locate the raw-data region of each
segment. Values are never reinterpreted here; callers decide what to accept.

TDMS lead-in (28 bytes, little-endian unless kTocBigEndian):
  0  'TDSm'
  4  u32 ToC mask
  8  u32 version (4712 or 4713)
  12 u64 next-segment offset (bytes after the lead-in)
  20 u64 raw-data offset (bytes after the lead-in)
"""

from __future__ import annotations

import struct

TOC_META = 1 << 1
TOC_NEW_OBJ_LIST = 1 << 2
TOC_RAW = 1 << 3
TOC_INTERLEAVED = 1 << 5
TOC_BIG_ENDIAN = 1 << 6
TOC_DAQMX = 1 << 7

LEAD_IN = 28

# fixed-size TDMS data types: code -> (struct fmt, size)
FIXED_TYPES = {
    0x01: ("b", 1),
    0x02: ("h", 2),
    0x03: ("i", 4),
    0x04: ("q", 8),
    0x05: ("B", 1),
    0x06: ("H", 2),
    0x07: ("I", 4),
    0x08: ("Q", 8),
    0x09: ("f", 4),
    0x0A: ("d", 8),
    0x19: ("f", 4),
    0x1A: ("d", 8),
    0x21: ("?", 1),
}
TYPE_STRING = 0x20
TYPE_TIMESTAMP = 0x44


class TdmsError(ValueError):
    pass


class _Cursor:
    def __init__(self, buf: bytes, endian: str):
        self.buf = buf
        self.pos = 0
        self.e = endian

    def take(self, n: int) -> bytes:
        if self.pos + n > len(self.buf):
            raise TdmsError("metadata truncated")
        out = self.buf[self.pos : self.pos + n]
        self.pos += n
        return out

    def u32(self) -> int:
        return struct.unpack(self.e + "I", self.take(4))[0]

    def u64(self) -> int:
        return struct.unpack(self.e + "Q", self.take(8))[0]

    def string(self) -> str:
        n = self.u32()
        if n > 1_000_000:
            raise TdmsError(f"implausible string length {n}")
        try:
            return self.take(n).decode("utf-8", errors="strict")
        except UnicodeDecodeError as exc:
            raise TdmsError(f"invalid UTF-8 string in metadata: {exc}") from None

    def value(self, dtype: int):
        if dtype in FIXED_TYPES:
            fmt, size = FIXED_TYPES[dtype]
            return struct.unpack(self.e + fmt, self.take(size))[0]
        if dtype == TYPE_STRING:
            return self.string()
        if dtype == TYPE_TIMESTAMP:
            frac, secs = struct.unpack(self.e + "Qq", self.take(16))
            return ("timestamp", secs, frac)
        raise TdmsError(f"unsupported property data type 0x{dtype:x}")


def parse_metadata(meta: bytes, endian: str, prev_objects: dict) -> list[dict]:
    """Return ordered objects [{path, raw:(dtype,dim,nvalues)|None, props}]."""
    cur = _Cursor(meta, endian)
    count = cur.u32()
    if count > 100_000:
        raise TdmsError(f"implausible object count {count}")
    objects = []
    for _ in range(count):
        path = cur.string()
        idx = cur.u32()
        if idx == 0xFFFFFFFF:
            raw = None
        elif idx == 0x00000000:
            prev = prev_objects.get(path)
            if prev is None or prev.get("raw") is None:
                raise TdmsError(f"object {path!r} reuses a missing raw index")
            raw = prev["raw"]
        elif idx in (0x69120000, 0x69130000):
            raise TdmsError("DAQmx raw data index is not supported")
        else:
            dtype = cur.u32()
            dim = cur.u32()
            nvalues = cur.u64()
            if dtype == TYPE_STRING:
                cur.u64()
            raw = (dtype, dim, nvalues)
            if idx != 20:
                raise TdmsError(f"object {path!r}: unexpected raw index length {idx}")
        nprops = cur.u32()
        props = {}
        for _ in range(nprops):
            name = cur.string()
            dtype = cur.u32()
            props[name] = cur.value(dtype)
        objects.append({"path": path, "raw": raw, "props": props})
    # Silixa iDAS pads the metadata block with zero bytes up to the raw-data
    # offset; accept zero padding only.
    if meta[cur.pos :].strip(b"\x00"):
        raise TdmsError(f"metadata has {len(meta) - cur.pos} non-zero trailing bytes")
    return objects


def parse_file(fh, file_size: int) -> list[dict]:
    """Parse every segment of an open binary file handle.

    Returns a list of segments with keys: offset, toc, version, seg_len,
    raw_start, raw_size, objects (the active ordered object list).
    """
    segments = []
    active: list[dict] = []
    by_path: dict = {}
    pos = 0
    while pos < file_size:
        fh.seek(pos)
        lead = fh.read(LEAD_IN)
        if len(lead) != LEAD_IN:
            raise TdmsError(f"truncated lead-in at {pos}")
        if lead[:4] != b"TDSm":
            raise TdmsError(f"bad segment tag {lead[:4]!r} at {pos}")
        toc = struct.unpack("<I", lead[4:8])[0]
        endian = ">" if toc & TOC_BIG_ENDIAN else "<"
        version, next_off, raw_off = struct.unpack(endian + "IQQ", lead[8:28])
        if version not in (4712, 4713):
            raise TdmsError(f"unsupported TDMS version {version}")
        incomplete = next_off == 0xFFFFFFFFFFFFFFFF
        if incomplete:
            # TDMS spec: a writer that did not finalize the file leaves the
            # next-segment offset as all ones; the segment runs to EOF.
            next_off = file_size - pos - LEAD_IN
        if raw_off > next_off or pos + LEAD_IN + next_off > file_size:
            raise TdmsError(f"segment at {pos} overruns file")
        if toc & TOC_DAQMX:
            raise TdmsError("DAQmx raw data is not supported")
        if toc & TOC_META:
            meta = fh.read(raw_off)
            objs = parse_metadata(meta, endian, by_path)
            if toc & TOC_NEW_OBJ_LIST or not active:
                active = objs
            else:
                order = [o["path"] for o in active]
                for o in objs:
                    if o["path"] in order:
                        active[order.index(o["path"])] = o
                    else:
                        active.append(o)
            for o in objs:
                by_path[o["path"]] = o
        segments.append(
            {
                "offset": pos,
                "toc": toc,
                "endian": endian,
                "version": version,
                "incomplete_lead_in": incomplete,
                "seg_len": LEAD_IN + next_off,
                "raw_start": pos + LEAD_IN + raw_off,
                "raw_size": next_off - raw_off if toc & TOC_RAW else 0,
                "objects": list(active),
            }
        )
        pos += LEAD_IN + next_off
    if pos != file_size:
        raise TdmsError(f"segments end at {pos}, file size {file_size}")
    return segments


def parse_header_bytes(buf: bytes, file_size: int) -> dict:
    """Parse only the first segment lead-in and metadata from a byte prefix."""
    if buf[:4] != b"TDSm":
        raise TdmsError("bad tag")
    toc = struct.unpack("<I", buf[4:8])[0]
    endian = ">" if toc & TOC_BIG_ENDIAN else "<"
    version, next_off, raw_off = struct.unpack(endian + "IQQ", buf[8:28])
    incomplete = next_off == 0xFFFFFFFFFFFFFFFF
    if incomplete:
        next_off = file_size - LEAD_IN
    if len(buf) < LEAD_IN + raw_off:
        raise TdmsError("prefix shorter than metadata")
    objs = parse_metadata(buf[LEAD_IN : LEAD_IN + raw_off], endian, {}) if toc & TOC_META else []
    return {
        "toc": toc,
        "endian": endian,
        "version": version,
        "incomplete_lead_in": incomplete,
        "seg_len": LEAD_IN + next_off,
        "raw_start": LEAD_IN + raw_off,
        "raw_size": next_off - raw_off,
        "objects": objs,
    }
