#!/usr/bin/env python3
"""Decode a leading DEFLATE slice of one TDHA session CSV into int16 current.

Used by download.sh (payload validation) and build.sh (sample emission).
verify.sh uses an independent implementation in verify_samples.py.

Session CSV layout (ScienceDB 10.57760/sciencedb.13172, README(en).md):

    id,DeviceTime,HomeID,RecvTime,InternalIndex,Channel,Rate,Value\r\n
    0,2023/03/18 14:25:26,1,2023/05/26 10:05:53.590214,74,1,1024,-1323|-1354|...\r\n

One row is one 20 ms mains cycle of one channel (Channel 1 = voltage,
Channel 2 = current) holding Rate = 1024 '|'-separated AD7606 codes.
"""
from __future__ import annotations

import re
import sys
import zlib
from array import array
from dataclasses import dataclass, field

import tdha_zip

PREFIX_BYTES = 8 * 1024 * 1024  # compressed DEFLATE bytes decoded per member
HEADER_SLACK = 1024  # extra bytes fetched for the local header's extra field
EXPECTED_HEADER = b"id,DeviceTime,HomeID,RecvTime,InternalIndex,Channel,Rate,Value"
SAMPLES_PER_CYCLE = 1024
CURRENT_CHANNEL = b"2"
VOLTAGE_CHANNEL = b"1"
MIN_CURRENT_CYCLES = 1000  # every member yields >= 2,329 in an 8 MiB slice (realized)

VALUE_RE = re.compile(rb"-?\d{1,5}(?:\|-?\d{1,5}){%d}" % (SAMPLES_PER_CYCLE - 1))
RECV_RE = re.compile(rb"\d{4}/\d{2}/\d{2} \d{2}:\d{2}:\d{2}\.\d{6}")


class TdhaFormatError(ValueError):
    pass


@dataclass
class DecodeResult:
    values: array
    cycles_current: int = 0
    cycles_voltage: int = 0
    rows: int = 0
    cycle_index_breaks: int = 0
    recv_time_first: str = ""
    recv_time_last: str = ""
    decoded_text_bytes: int = 0
    dropped_tail_bytes: int = 0
    notes: list = field(default_factory=list)


def range_length(member_name: str) -> int:
    """Bytes fetched per member: local header (with slack) + PREFIX_BYTES."""
    return 30 + len(member_name.encode("utf-8")) + HEADER_SLACK + PREFIX_BYTES


def deflate_slice(payload: bytes, member_name: str, method: int) -> bytes:
    offset = tdha_zip.local_data_offset(payload, member_name, method)
    data = payload[offset : offset + PREFIX_BYTES]
    if len(data) != PREFIX_BYTES:
        raise TdhaFormatError(f"{member_name}: only {len(data)} DEFLATE bytes after the local header")
    return data


def decode_prefix(payload: bytes, member_name: str, method: int, compressed_size: int) -> DecodeResult:
    if compressed_size <= PREFIX_BYTES:
        raise TdhaFormatError(f"{member_name}: member is not larger than the prefix")
    data = deflate_slice(payload, member_name, method)
    inflater = zlib.decompressobj(-zlib.MAX_WBITS)
    try:
        text = inflater.decompress(data)
    except zlib.error as exc:
        raise TdhaFormatError(f"{member_name}: corrupt DEFLATE stream: {exc}") from exc
    if inflater.eof:
        raise TdhaFormatError(f"{member_name}: DEFLATE stream ended inside the prefix")
    lines = text.split(b"\n")
    if lines[0].rstrip(b"\r") != EXPECTED_HEADER:
        raise TdhaFormatError(f"{member_name}: unexpected CSV header {lines[0][:120]!r}")
    # The last element is the (possibly partial) row cut by the slice
    # boundary; it is always dropped, whether or not it happens to be whole.
    complete = lines[1:-1]
    result = DecodeResult(values=array("h"))
    result.decoded_text_bytes = len(text)
    result.dropped_tail_bytes = len(lines[-1])
    prev_index = None
    for row_number, line in enumerate(complete):
        if not line.endswith(b"\r"):
            raise TdhaFormatError(f"{member_name}: row {row_number} lacks CRLF terminator")
        fields = line[:-1].split(b",", 7)
        if len(fields) != 8:
            raise TdhaFormatError(f"{member_name}: row {row_number} has {len(fields)} fields")
        rid, _device_time, home_id, recv_time, internal_index, channel, rate, value = fields
        if rid != str(row_number).encode():
            raise TdhaFormatError(f"{member_name}: row {row_number} has id {rid!r}")
        if home_id != b"1":
            raise TdhaFormatError(f"{member_name}: row {row_number} HomeID {home_id!r}")
        if rate != b"1024":
            raise TdhaFormatError(f"{member_name}: row {row_number} Rate {rate!r}")
        if not RECV_RE.fullmatch(recv_time):
            raise TdhaFormatError(f"{member_name}: row {row_number} RecvTime {recv_time!r}")
        if not internal_index.isdigit() or int(internal_index) > 255:
            raise TdhaFormatError(f"{member_name}: row {row_number} InternalIndex {internal_index!r}")
        if not VALUE_RE.fullmatch(value):
            raise TdhaFormatError(f"{member_name}: row {row_number} Value is not {SAMPLES_PER_CYCLE} integers")
        if channel == CURRENT_CHANNEL:
            try:
                result.values.extend(map(int, value.split(b"|")))
            except OverflowError as exc:
                raise TdhaFormatError(f"{member_name}: row {row_number} current code outside int16") from exc
            idx = int(internal_index)
            if prev_index is not None and idx != (prev_index + 1) % 256:
                result.cycle_index_breaks += 1
            prev_index = idx
            recv = recv_time.decode()
            if not result.recv_time_first:
                result.recv_time_first = recv
            result.recv_time_last = recv
            result.cycles_current += 1
        elif channel == VOLTAGE_CHANNEL:
            # Voltage rows are validated for structure and int16 range but not emitted.
            if any(not -32768 <= int(tok) <= 32767 for tok in value.split(b"|")):
                raise TdhaFormatError(f"{member_name}: row {row_number} voltage code outside int16")
            result.cycles_voltage += 1
        else:
            raise TdhaFormatError(f"{member_name}: row {row_number} Channel {channel!r}")
        result.rows += 1
    if result.cycles_current < MIN_CURRENT_CYCLES:
        raise TdhaFormatError(f"{member_name}: only {result.cycles_current} complete current (Channel 2) cycles")
    if abs(result.cycles_current - result.cycles_voltage) > max(2, result.cycles_current // 100):
        raise TdhaFormatError(
            f"{member_name}: current/voltage cycle counts {result.cycles_current}/{result.cycles_voltage} diverge"
        )
    return result


def little_endian_bytes(values: array) -> bytes:
    if sys.byteorder == "little":
        return values.tobytes()
    swapped = array("h", values)
    swapped.byteswap()
    return swapped.tobytes()
