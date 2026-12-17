"""Minimal pure-stdlib ROS1 bag (format V2.0) reader, uncompressed chunks only.

Record layout (http://wiki.ros.org/Bags/Format/2.0):
    u32 header_len | header (repeated: u32 field_len, b"name=value") |
    u32 data_len   | data
Ops used here:
    0x03 bag header   (index_pos u64, conn_count u32, chunk_count u32)
    0x05 chunk        (compression str, size u32) -> data holds op 0x07/0x02 records
    0x04 index data   (ver, conn, count)          -> skipped
    0x07 connection   (conn u32, topic str)        -> data is a connection header
    0x06 chunk info   (ver u32, chunk_pos u64, start_time, end_time, count u32)
    0x02 message data (conn u32, time u64)

Any chunk compression other than b"none" raises BagError: the recipe never
decompresses bz2/lz4 chunks silently.
"""
from __future__ import annotations

import struct

MAGIC = b"#ROSBAG V2.0\n"
OP_MSG = 0x02
OP_BAG_HEADER = 0x03
OP_INDEX = 0x04
OP_CHUNK = 0x05
OP_CHUNK_INFO = 0x06
OP_CONNECTION = 0x07


class BagError(ValueError):
    pass


def parse_header(buf) -> dict[bytes, bytes]:
    fields: dict[bytes, bytes] = {}
    mv = memoryview(buf)
    pos, end = 0, len(mv)
    while pos < end:
        if pos + 4 > end:
            raise BagError("truncated header field length")
        (flen,) = struct.unpack_from("<I", mv, pos)
        pos += 4
        if flen == 0 or pos + flen > end:
            raise BagError(f"bad header field length {flen}")
        field = bytes(mv[pos:pos + flen])
        pos += flen
        eq = field.find(b"=")
        if eq <= 0:
            raise BagError("header field without '='")
        fields[field[:eq]] = field[eq + 1:]
    return fields


def op_of(fields: dict[bytes, bytes]) -> int:
    op = fields.get(b"op")
    if op is None or len(op) != 1:
        raise BagError("record header without 1-byte op")
    return op[0]


def u32(fields, name) -> int:
    v = fields[name]
    if len(v) != 4:
        raise BagError(f"field {name!r} is not 4 bytes")
    return struct.unpack("<I", v)[0]


def u64(fields, name) -> int:
    v = fields[name]
    if len(v) != 8:
        raise BagError(f"field {name!r} is not 8 bytes")
    return struct.unpack("<Q", v)[0]


def time_ns(fields, name) -> int:
    v = fields[name]
    if len(v) != 8:
        raise BagError(f"field {name!r} is not 8 bytes")
    s, ns = struct.unpack("<II", v)
    return s * 1_000_000_000 + ns


def read_record(f, limit: int | None = None):
    """Read one record at the current position. Returns (fields, data, start) or None at EOF."""
    start = f.tell()
    raw = f.read(4)
    if not raw:
        return None
    if len(raw) < 4:
        raise BagError(f"truncated record at {start}")
    (hlen,) = struct.unpack("<I", raw)
    hbuf = f.read(hlen)
    if len(hbuf) != hlen:
        raise BagError(f"truncated record header at {start}")
    raw = f.read(4)
    if len(raw) != 4:
        raise BagError(f"truncated data length at {start}")
    (dlen,) = struct.unpack("<I", raw)
    if limit is not None and f.tell() + dlen > limit:
        raise BagError(f"record at {start} overruns limit")
    data = f.read(dlen)
    if len(data) != dlen:
        raise BagError(f"truncated record data at {start}")
    return parse_header(hbuf), data, start


def iter_buffer_records(buf):
    """Iterate (fields, data_memoryview) over records packed in an in-memory chunk."""
    mv = memoryview(buf)
    pos, end = 0, len(mv)
    while pos < end:
        if pos + 4 > end:
            raise BagError("truncated record in chunk")
        (hlen,) = struct.unpack_from("<I", mv, pos)
        pos += 4
        if pos + hlen + 4 > end:
            raise BagError("truncated record header in chunk")
        fields = parse_header(mv[pos:pos + hlen])
        pos += hlen
        (dlen,) = struct.unpack_from("<I", mv, pos)
        pos += 4
        if pos + dlen > end:
            raise BagError("truncated record data in chunk")
        yield fields, mv[pos:pos + dlen]
        pos += dlen


def read_bag_header(f) -> dict:
    f.seek(0)
    if f.read(len(MAGIC)) != MAGIC:
        raise BagError("missing '#ROSBAG V2.0' magic")
    rec = read_record(f)
    if rec is None:
        raise BagError("no bag header record")
    fields, _data, _ = rec
    if op_of(fields) != OP_BAG_HEADER:
        raise BagError("first record is not a bag header")
    return {
        "index_pos": u64(fields, b"index_pos"),
        "conn_count": u32(fields, b"conn_count"),
        "chunk_count": u32(fields, b"chunk_count"),
        "body_start": f.tell(),
    }


def connection_info(fields, data) -> dict:
    hdr = parse_header(data)
    return {
        "conn": u32(fields, b"conn"),
        "topic": fields[b"topic"].decode(),
        "type": hdr.get(b"type", b"").decode(),
        "md5sum": hdr.get(b"md5sum", b"").decode(),
        "message_definition": hdr.get(b"message_definition", b"").decode(errors="replace"),
    }


def read_index_section(f, bag_header: dict, file_size: int) -> dict:
    """Parse the trailing connection + chunk-info records (from index_pos to EOF)."""
    f.seek(bag_header["index_pos"])
    conns: dict[int, dict] = {}
    chunks: list[dict] = []
    while f.tell() < file_size:
        rec = read_record(f, limit=file_size)
        if rec is None:
            break
        fields, data, _ = rec
        op = op_of(fields)
        if op == OP_CONNECTION:
            c = connection_info(fields, data)
            conns[c["conn"]] = c
        elif op == OP_CHUNK_INFO:
            if u32(fields, b"ver") != 1:
                raise BagError("unsupported chunk info version")
            count = u32(fields, b"count")
            if len(data) != 8 * count:
                raise BagError("chunk info data size mismatch")
            per_conn = dict(struct.iter_unpack("<II", data)) if count else {}
            chunks.append({
                "chunk_pos": u64(fields, b"chunk_pos"),
                "start_ns": time_ns(fields, b"start_time"),
                "end_ns": time_ns(fields, b"end_time"),
                "per_conn": per_conn,
            })
        else:
            raise BagError(f"unexpected op {op} in index section")
    if len(conns) != bag_header["conn_count"]:
        raise BagError(f"index has {len(conns)} connections, header says {bag_header['conn_count']}")
    if len(chunks) != bag_header["chunk_count"]:
        raise BagError(f"index has {len(chunks)} chunk infos, header says {bag_header['chunk_count']}")
    return {"conns": conns, "chunks": chunks}


def iter_chunk_messages(f, bag_header: dict, end_pos: int, stats: dict | None = None):
    """Walk the body sequentially (body_start .. end_pos).

    Yields ("conn", info) for every connection record inside a chunk and
    ("msg", conn, time_ns, data_memoryview, chunk_pos) for every message record.
    Index-data records (op 4) between chunks are skipped. Raises on any
    compressed chunk or unexpected op.
    """
    f.seek(bag_header["body_start"])
    while f.tell() < end_pos:
        rec = read_record(f, limit=end_pos)
        if rec is None:
            raise BagError("EOF before index section")
        fields, data, start = rec
        op = op_of(fields)
        if op == OP_INDEX:
            if stats is not None:
                stats["index_records"] = stats.get("index_records", 0) + 1
            continue
        if op != OP_CHUNK:
            raise BagError(f"unexpected op {op} in body at {start}")
        comp = fields.get(b"compression")
        if comp != b"none":
            raise BagError(f"chunk at {start} has compression={comp!r}; only 'none' is supported")
        if u32(fields, b"size") != len(data):
            raise BagError(f"chunk at {start}: size field != data length")
        if stats is not None:
            stats["chunks"] = stats.get("chunks", 0) + 1
        for cf, cdata in iter_buffer_records(data):
            cop = op_of(cf)
            if cop == OP_MSG:
                yield ("msg", u32(cf, b"conn"), time_ns(cf, b"time"), cdata, start)
            elif cop == OP_CONNECTION:
                yield ("conn", connection_info(cf, cdata))
            else:
                raise BagError(f"unexpected op {cop} inside chunk at {start}")


# ---- dvs_msgs/EventArray ---------------------------------------------------

EVENT_SIZE = 13  # uint16 x, uint16 y, time ts (uint32 secs, uint32 nsecs), bool polarity


def parse_event_array_header(data) -> tuple[dict, int]:
    """Return (header dict, offset of the first event) for a dvs_msgs/EventArray body."""
    mv = memoryview(data)
    if len(mv) < 16:
        raise BagError("EventArray too short")
    seq, s, ns, flen = struct.unpack_from("<IIII", mv, 0)
    pos = 16 + flen
    if pos + 12 > len(mv):
        raise BagError("EventArray truncated after frame_id")
    frame_id = bytes(mv[16:pos]).decode(errors="replace")
    height, width, n = struct.unpack_from("<III", mv, pos)
    pos += 12
    if pos + n * EVENT_SIZE != len(mv):
        raise BagError(f"EventArray length mismatch: n={n}, body={len(mv)}, events start at {pos}")
    return {"seq": seq, "stamp_ns": s * 1_000_000_000 + ns, "frame_id": frame_id,
            "height": height, "width": width, "n": n}, pos
