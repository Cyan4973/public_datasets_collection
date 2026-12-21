"""Minimal pure-stdlib MCAP + ROS 2 CDR reader for the RevoHuman tactile topic.

Only the pieces needed by this recipe are implemented:

* footer / summary-section parsing (Schema, Channel, ChunkIndex, Statistics)
  with the footer summary CRC check;
* Chunk record decoding (zstd via Python 3.14 stdlib ``compression.zstd`` or
  uncompressed) with the uncompressed CRC32 check;
* Message record iteration inside a chunk;
* CDR decoding of ``revohuman_msgs/msg/TactileArray``
  (``std_msgs/Header header`` + ``float32[] data``).

Spec: https://mcap.dev/spec (records are opcode u8 + length u64 + content,
all integers little-endian).
"""

from __future__ import annotations

import math
import struct
import zlib

MAGIC = b"\x89MCAP0\r\n"
OP_FOOTER = 0x02
OP_SCHEMA = 0x03
OP_CHANNEL = 0x04
OP_MESSAGE = 0x05
OP_CHUNK = 0x06
OP_CHUNK_INDEX = 0x08
OP_STATISTICS = 0x0B
FOOTER_RECORD_LEN = 1 + 8 + 20
TAIL_LEN = FOOTER_RECORD_LEN + len(MAGIC)  # 37 bytes

TACTILE_SCHEMA = "revohuman_msgs/msg/TactileArray"
TACTILE_POINTS = 241


class McapError(ValueError):
    pass


def _zstd_decompress(data: bytes) -> bytes:
    try:
        from compression import zstd  # Python >= 3.14 stdlib
    except ImportError as exc:  # pragma: no cover - environment dependent
        raise SystemExit(
            "needs_tooling: Python 3.14+ stdlib compression.zstd is required "
            f"to decompress MCAP chunks ({exc})"
        )
    return zstd.decompress(data)


class _Reader:
    __slots__ = ("b", "p", "end")

    def __init__(self, b: bytes, p: int = 0, end: int | None = None):
        self.b = b
        self.p = p
        self.end = len(b) if end is None else end

    def take(self, n: int) -> bytes:
        if n < 0 or self.p + n > self.end:
            raise McapError(f"truncated field at {self.p} (+{n} > {self.end})")
        v = self.b[self.p:self.p + n]
        self.p += n
        return v

    def u8(self) -> int:
        return self.take(1)[0]

    def u16(self) -> int:
        return struct.unpack("<H", self.take(2))[0]

    def u32(self) -> int:
        return struct.unpack("<I", self.take(4))[0]

    def u64(self) -> int:
        return struct.unpack("<Q", self.take(8))[0]

    def string(self) -> str:
        return self.take(self.u32()).decode("utf-8")

    def bytes32(self) -> bytes:
        return self.take(self.u32())

    def str_map(self) -> dict[str, str]:
        n = self.u32()
        sub = _Reader(self.b, self.p, self.p + n)
        out = {}
        while sub.p < sub.end:
            k = sub.string()
            out[k] = sub.string()
        self.take(n)
        return out

    def u16_u64_map(self) -> dict[int, int]:
        n = self.u32()
        if n % 10:
            raise McapError("bad map<u16,u64> byte length")
        raw = self.take(n)
        return {k: v for k, v in struct.iter_unpack("<HQ", raw)}


def iter_records(buf: bytes, start: int = 0, end: int | None = None):
    """Yield (opcode, content_start, content_end) for consecutive records."""
    end = len(buf) if end is None else end
    p = start
    while p < end:
        if p + 9 > end:
            raise McapError(f"truncated record header at {p}")
        op = buf[p]
        (ln,) = struct.unpack_from("<Q", buf, p + 1)
        cs = p + 9
        ce = cs + ln
        if ce > end:
            raise McapError(f"record op=0x{op:02x} at {p} overruns buffer")
        yield op, cs, ce
        p = ce


def parse_footer(tail: bytes) -> tuple[int, int, int]:
    """Return (summary_start, summary_offset_start, summary_crc) from file tail."""
    if len(tail) < TAIL_LEN or tail[-8:] != MAGIC:
        raise McapError("missing trailing MCAP magic")
    f = tail[-TAIL_LEN:-8]
    op, ln = struct.unpack_from("<BQ", f, 0)
    if op != OP_FOOTER or ln != 20:
        raise McapError(f"bad footer record op=0x{op:02x} len={ln}")
    return struct.unpack_from("<QQI", f, 9)


def parse_summary(summary_and_tail: bytes) -> dict:
    """Parse bytes [summary_start, EOF) of an MCAP file.

    Checks trailing magic, footer opcode and the footer summary CRC, then
    decodes Schema, Channel, ChunkIndex and Statistics records.
    """
    b = summary_and_tail
    summary_start, summary_offset_start, summary_crc = parse_footer(b)
    footer_pos = len(b) - TAIL_LEN
    if summary_start == 0:
        raise McapError("file has no summary section")
    # CRC covers summary start .. end of footer.summary_offset_start field.
    crc = zlib.crc32(b[: footer_pos + 1 + 8 + 16])
    if summary_crc != 0 and crc != summary_crc:
        raise McapError(f"summary CRC mismatch {crc} != {summary_crc}")
    schemas: dict[int, dict] = {}
    channels: dict[int, dict] = {}
    chunk_indexes: list[dict] = []
    stats = None
    for op, cs, ce in iter_records(b, 0, footer_pos):
        r = _Reader(b, cs, ce)
        if op == OP_SCHEMA:
            sid = r.u16()
            schemas[sid] = {"id": sid, "name": r.string(), "encoding": r.string(), "data": r.bytes32()}
        elif op == OP_CHANNEL:
            cid = r.u16()
            channels[cid] = {
                "id": cid,
                "schema_id": r.u16(),
                "topic": r.string(),
                "message_encoding": r.string(),
                "metadata": r.str_map(),
            }
        elif op == OP_CHUNK_INDEX:
            chunk_indexes.append({
                "message_start_time": r.u64(),
                "message_end_time": r.u64(),
                "chunk_start_offset": r.u64(),
                "chunk_length": r.u64(),
                "message_index_offsets": r.u16_u64_map(),
                "message_index_length": r.u64(),
                "compression": r.string(),
                "compressed_size": r.u64(),
                "uncompressed_size": r.u64(),
            })
        elif op == OP_STATISTICS:
            stats = {
                "message_count": r.u64(),
                "schema_count": r.u16(),
                "channel_count": r.u32(),
                "attachment_count": r.u32(),
                "metadata_count": r.u32(),
                "chunk_count": r.u32(),
                "message_start_time": r.u64(),
                "message_end_time": r.u64(),
                "channel_message_counts": r.u16_u64_map(),
            }
    if stats is None:
        raise McapError("summary has no Statistics record")
    return {
        "summary_start": summary_start,
        "summary_offset_start": summary_offset_start,
        "summary_crc": summary_crc,
        "schemas": schemas,
        "channels": channels,
        "chunk_indexes": chunk_indexes,
        "statistics": stats,
    }


def find_channel(summary: dict, topic: str) -> int:
    hits = [c for c in summary["channels"].values() if c["topic"] == topic]
    if len(hits) != 1:
        raise McapError(f"expected exactly one channel for {topic}, found {len(hits)}")
    ch = hits[0]
    schema = summary["schemas"].get(ch["schema_id"])
    if schema is None or schema["name"] != TACTILE_SCHEMA:
        raise McapError(f"{topic} schema is not {TACTILE_SCHEMA}")
    if ch["message_encoding"] != "cdr" or schema["encoding"] != "ros2msg":
        raise McapError(f"{topic} encoding is {ch['message_encoding']}/{schema['encoding']}")
    return ch["id"]


def chunks_for_channel(summary: dict, channel_id: int) -> list[dict]:
    out = [ci for ci in summary["chunk_indexes"] if channel_id in ci["message_index_offsets"]]
    out.sort(key=lambda ci: ci["chunk_start_offset"])
    return out


def decode_chunk_record(rec: bytes, expected_len: int | None = None) -> bytes:
    """Validate a complete Chunk record (opcode + length + content), return records."""
    if len(rec) < 9 or rec[0] != OP_CHUNK:
        raise McapError("range does not start with a Chunk record")
    (ln,) = struct.unpack_from("<Q", rec, 1)
    if 9 + ln != len(rec) or (expected_len is not None and len(rec) != expected_len):
        raise McapError(f"chunk length mismatch: header={9 + ln} bytes={len(rec)} expected={expected_len}")
    r = _Reader(rec, 9)
    r.u64()  # message_start_time
    r.u64()  # message_end_time
    usize = r.u64()
    ucrc = r.u32()
    comp = r.string()
    rlen = r.u64()
    payload = r.take(rlen)
    if r.p != len(rec):
        raise McapError("trailing bytes after chunk records")
    if comp == "zstd":
        data = _zstd_decompress(payload)
    elif comp == "":
        data = payload
    else:
        raise McapError(f"unsupported chunk compression {comp!r}")
    if len(data) != usize:
        raise McapError(f"uncompressed size mismatch {len(data)} != {usize}")
    if ucrc != 0 and zlib.crc32(data) != ucrc:
        raise McapError("chunk uncompressed CRC mismatch")
    return data


def iter_channel_messages(records: bytes, channel_id: int):
    """Yield (log_time, sequence, data) for Message records of one channel."""
    for op, cs, ce in iter_records(records):
        if op != OP_MESSAGE:
            continue
        (cid,) = struct.unpack_from("<H", records, cs)
        if cid != channel_id:
            continue
        seq, log_time, _pub = struct.unpack_from("<IQQ", records, cs + 2)
        yield log_time, seq, records[cs + 22:ce]


def decode_tactile_cdr(msg: bytes) -> tuple[int, int, str, bytes]:
    """Decode a CDR TactileArray; return (sec, nanosec, frame_id, raw LE float32 bytes)."""
    if len(msg) < 4 or msg[0] != 0x00 or msg[1] != 0x01:
        raise McapError(f"not CDR little-endian encapsulation: {msg[:4].hex()}")
    body = msg[4:]
    if len(body) < 12:
        raise McapError("truncated CDR header")
    sec, nsec, slen = struct.unpack_from("<iII", body, 0)
    p = 12
    if slen < 1 or p + slen > len(body) or body[p + slen - 1] != 0:
        raise McapError("bad CDR frame_id string")
    frame_id = body[p:p + slen - 1].decode("utf-8")
    p += slen
    p = (p + 3) & ~3
    if p + 4 > len(body):
        raise McapError("truncated CDR sequence length")
    (count,) = struct.unpack_from("<I", body, p)
    p += 4
    if count != TACTILE_POINTS:
        raise McapError(f"tactile count {count} != {TACTILE_POINTS}")
    raw = body[p:p + 4 * count]
    if len(raw) != 4 * count:
        raise McapError("truncated tactile float array")
    tail = body[p + 4 * count:]
    if any(tail):
        raise McapError("unexpected non-padding bytes after tactile array")
    return sec, nsec, frame_id, raw


def check_forces(raw: bytes) -> int:
    """Reject NaN/Inf/negative forces; return the number of exact zeros."""
    vals = struct.unpack(f"<{len(raw) // 4}f", raw)
    if not all(0.0 <= v < math.inf for v in vals):  # NaN fails both comparisons
        bad = next(v for v in vals if not (0.0 <= v < math.inf))
        raise McapError(f"invalid tactile force value {bad!r}")
    return vals.count(0.0)


def merge_ranges(chunks: list[dict], max_gap: int = 0) -> list[tuple[int, int]]:
    """Coalesce chunk byte ranges [start, start+len) that touch (gap <= max_gap)."""
    out: list[list[int]] = []
    for ci in chunks:
        s = ci["chunk_start_offset"]
        e = s + ci["chunk_length"]
        if out and s - out[-1][1] <= max_gap:
            out[-1][1] = max(out[-1][1], e)
        else:
            out.append([s, e])
    return [(s, e) for s, e in out]
