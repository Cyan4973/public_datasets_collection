#!/usr/bin/env python3
"""Minimal pure-stdlib protobuf walker for ONNX ModelProto files.

It never materializes the whole file: every read goes through a `reader` object
exposing `read(offset, n) -> bytes` and `size`, so the same code walks a local
file (FileReader) or, during authoring probes, HTTP byte ranges.

Schema subset used (onnx/onnx.proto3, field numbers are stable across ONNX IR
versions):
  ModelProto : 7 graph (GraphProto, length-delimited)
  GraphProto : 1 node (NodeProto), 5 initializer (TensorProto),
               15 sparse_initializer (SparseTensorProto; must be absent here)
  NodeProto  : 1 input (string, repeated), 2 output (string, repeated),
               3 name (string), 4 op_type (string)
  TensorProto: 1 dims (int64, repeated; packed OR unpacked), 2 data_type (int32),
               4 float_data, 5 int32_data, 7 int64_data, 8 name, 9 raw_data,
               10 double_data, 11 uint64_data, 13 external_data, 14 data_location
TensorProto.DataType: 1 FLOAT, 2 UINT8, 3 INT8, 6 INT32, 7 INT64.
"""
from __future__ import annotations

import os

WT_VARINT, WT_I64, WT_LEN, WT_I32 = 0, 1, 2, 5


class PBError(ValueError):
    pass


class FileReader:
    def __init__(self, path):
        self.f = open(path, "rb")
        self.size = os.fstat(self.f.fileno()).st_size

    def read(self, offset: int, n: int) -> bytes:
        if offset < 0 or n < 0 or offset + n > self.size:
            raise PBError(f"read {offset}+{n} beyond file size {self.size}")
        self.f.seek(offset)
        b = self.f.read(n)
        if len(b) != n:
            raise PBError("short read")
        return b


class BytesReader:
    def __init__(self, data: bytes):
        self.data = data
        self.size = len(data)

    def read(self, offset: int, n: int) -> bytes:
        if offset < 0 or n < 0 or offset + n > self.size:
            raise PBError(f"read {offset}+{n} beyond buffer size {self.size}")
        return self.data[offset:offset + n]


def decode_varint(buf: bytes, pos: int) -> tuple[int, int]:
    result = 0
    shift = 0
    while True:
        if pos >= len(buf):
            raise PBError("truncated varint")
        b = buf[pos]
        pos += 1
        result |= (b & 0x7F) << shift
        if not b & 0x80:
            return result, pos
        shift += 7
        if shift > 63:
            raise PBError("varint too long")


def read_varint(reader, offset: int) -> tuple[int, int]:
    """Varint at absolute offset -> (value, next_offset)."""
    n = min(10, reader.size - offset)
    if n <= 0:
        raise PBError("varint at end of message")
    v, p = decode_varint(reader.read(offset, n), 0)
    return v, offset + p


def iter_fields(reader, start: int, end: int):
    """Yield (field_number, wire_type, value, payload_offset, payload_len).

    value is the int for varint/fixed fields and None for length-delimited fields
    (whose payload sits at [payload_offset, payload_offset+payload_len)).
    """
    pos = start
    while pos < end:
        key, pos = read_varint(reader, pos)
        field, wt = key >> 3, key & 7
        if field == 0:
            raise PBError(f"field number 0 at offset {pos}")
        if wt == WT_VARINT:
            v, pos = read_varint(reader, pos)
            yield field, wt, v, None, None
        elif wt == WT_I64:
            yield field, wt, int.from_bytes(reader.read(pos, 8), "little"), pos, 8
            pos += 8
        elif wt == WT_I32:
            yield field, wt, int.from_bytes(reader.read(pos, 4), "little"), pos, 4
            pos += 4
        elif wt == WT_LEN:
            ln, pos = read_varint(reader, pos)
            if pos + ln > end:
                raise PBError(f"length-delimited field {field} overruns its message ({pos}+{ln} > {end})")
            yield field, wt, None, pos, ln
            pos += ln
        else:
            raise PBError(f"unsupported wire type {wt} for field {field} at offset {pos}")
    if pos != end:
        raise PBError("message does not end on a field boundary")


def signed64(v: int) -> int:
    return v - (1 << 64) if v >= 1 << 63 else v


def parse_tensor(reader, start: int, end: int) -> dict:
    """TensorProto header; payload is referenced by offset, never copied."""
    t = {"dims": [], "data_type": 0, "name": None, "raw_offset": None, "raw_len": None,
         "typed_fields": [], "external_data": False, "data_location": 0,
         "start": start, "end": end}
    for field, wt, v, off, ln in iter_fields(reader, start, end):
        if field == 1:
            if wt == WT_VARINT:          # unpacked repeated int64
                t["dims"].append(signed64(v))
            elif wt == WT_LEN:           # packed repeated int64
                buf = reader.read(off, ln)
                p = 0
                while p < ln:
                    d, p = decode_varint(buf, p)
                    t["dims"].append(signed64(d))
            else:
                raise PBError("bad wire type for TensorProto.dims")
        elif field == 2 and wt == WT_VARINT:
            t["data_type"] = v
        elif field == 8 and wt == WT_LEN:
            t["name"] = reader.read(off, ln).decode("utf-8")
        elif field == 9 and wt == WT_LEN:
            if t["raw_offset"] is not None:
                raise PBError("duplicate raw_data")
            t["raw_offset"], t["raw_len"] = off, ln
        elif field in (4, 5, 6, 7, 10, 11):
            t["typed_fields"].append(field)
        elif field == 13:
            t["external_data"] = True
        elif field == 14 and wt == WT_VARINT:
            t["data_location"] = v
    return t


def parse_node(reader, start: int, end: int) -> dict:
    n = {"inputs": [], "outputs": [], "name": "", "op_type": ""}
    for field, wt, v, off, ln in iter_fields(reader, start, end):
        if wt != WT_LEN:
            continue
        if field == 1:
            n["inputs"].append(reader.read(off, ln).decode("utf-8"))
        elif field == 2:
            n["outputs"].append(reader.read(off, ln).decode("utf-8"))
        elif field == 3:
            n["name"] = reader.read(off, ln).decode("utf-8")
        elif field == 4:
            n["op_type"] = reader.read(off, ln).decode("utf-8")
    return n


def walk_model(reader) -> dict:
    """Locate the single GraphProto and return its initializers and nodes."""
    graphs = [(off, ln) for f, wt, v, off, ln in iter_fields(reader, 0, reader.size) if f == 7 and wt == WT_LEN]
    if len(graphs) != 1:
        raise PBError(f"expected exactly one ModelProto.graph, found {len(graphs)}")
    g0, gl = graphs[0]
    inits, nodes, sparse = [], [], 0
    for f, wt, v, off, ln in iter_fields(reader, g0, g0 + gl):
        if f == 5 and wt == WT_LEN:
            inits.append(parse_tensor(reader, off, off + ln))
        elif f == 1 and wt == WT_LEN:
            nodes.append(parse_node(reader, off, off + ln))
        elif f == 15:
            sparse += 1
    return {"graph_offset": g0, "graph_len": gl, "initializers": inits, "nodes": nodes,
            "sparse_initializers": sparse}


# ---------------------------------------------------------------- encoder (self-test)

def enc_varint(v: int) -> bytes:
    if v < 0:
        v += 1 << 64
    out = bytearray()
    while True:
        b = v & 0x7F
        v >>= 7
        if v:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def enc_field(field: int, wt: int, payload) -> bytes:
    key = enc_varint((field << 3) | wt)
    if wt == WT_VARINT:
        return key + enc_varint(payload)
    if wt == WT_LEN:
        return key + enc_varint(len(payload)) + payload
    if wt == WT_I32:
        return key + payload
    raise ValueError(wt)
