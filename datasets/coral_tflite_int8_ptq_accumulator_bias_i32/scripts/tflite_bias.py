#!/usr/bin/env python3
"""Pure-stdlib TensorFlow Lite flatbuffer reader for int32 layer biases.

Only the parts of the TFLite schema (tensorflow/lite/schema/schema.fbs) that
this recipe needs are decoded:

  Model:       1 operator_codes [OperatorCode], 2 subgraphs [SubGraph],
               4 buffers [Buffer]
  OperatorCode 0 deprecated_builtin_code (int8), 1 custom_code (string),
               3 builtin_code (int32)
  SubGraph:    0 tensors [Tensor], 3 operators [Operator]
  Tensor:      0 shape [int32], 1 type (int8), 2 buffer (uint32), 3 name,
               4 quantization (QuantizationParameters)
  QuantizationParameters: 2 scale [float32], 3 zero_point [int64],
               6 quantized_dimension (int32)
  Operator:    0 opcode_index (uint32), 1 inputs [int32]
  Buffer:      0 data [ubyte], 1 offset (uint64), 2 size (uint64)

Every offset is bounds-checked; anything malformed raises TFLiteError.
"""
from __future__ import annotations

import hashlib
import struct

TENSOR_TYPES = {
    0: "FLOAT32", 1: "FLOAT16", 2: "INT32", 3: "UINT8", 4: "INT64",
    5: "STRING", 6: "BOOL", 7: "INT16", 8: "COMPLEX64", 9: "INT8",
    10: "FLOAT64", 11: "COMPLEX128", 12: "UINT64", 13: "RESOURCE",
    14: "VARIANT", 15: "UINT32", 16: "UINT16", 17: "INT4",
}
INT32, UINT8, INT8 = 2, 3, 9

CONV_2D, DEPTHWISE_CONV_2D, FULLY_CONNECTED, TRANSPOSE_CONV = 3, 4, 9, 67
# (weights input index, bias input index) per selected builtin operator.
# CONV_2D / DEPTHWISE_CONV_2D / FULLY_CONNECTED: [input, filter, bias].
# TRANSPOSE_CONV: [output_shape, weights, input, bias] (bias optional).
BIAS_OPS = {
    CONV_2D: ("CONV_2D", 1, 2),
    DEPTHWISE_CONV_2D: ("DEPTHWISE_CONV_2D", 1, 2),
    FULLY_CONNECTED: ("FULLY_CONNECTED", 1, 2),
    TRANSPOSE_CONV: ("TRANSPOSE_CONV", 1, 3),
}
PER_CHANNEL_REQUIRED = {CONV_2D, DEPTHWISE_CONV_2D}


class TFLiteError(ValueError):
    pass


class FB:
    """Bounds-checked flatbuffer accessor over a bytes-like object."""

    def __init__(self, buf: bytes):
        self.buf = buf
        self.n = len(buf)

    def _need(self, pos: int, size: int) -> None:
        if pos < 0 or pos + size > self.n:
            raise TFLiteError(f"out of range read pos={pos} size={size} len={self.n}")

    def u8(self, p): self._need(p, 1); return self.buf[p]
    def i8(self, p): self._need(p, 1); return struct.unpack_from("<b", self.buf, p)[0]
    def u16(self, p): self._need(p, 2); return struct.unpack_from("<H", self.buf, p)[0]
    def i32(self, p): self._need(p, 4); return struct.unpack_from("<i", self.buf, p)[0]
    def u32(self, p): self._need(p, 4); return struct.unpack_from("<I", self.buf, p)[0]
    def u64(self, p): self._need(p, 8); return struct.unpack_from("<Q", self.buf, p)[0]

    def field_pos(self, table: int, field: int):
        vt = table - self.i32(table)
        vt_size = self.u16(vt)
        if vt_size < 4 or vt_size % 2:
            raise TFLiteError(f"bad vtable size {vt_size} at {vt}")
        slot = 4 + 2 * field
        if slot + 2 > vt_size:
            return None
        off = self.u16(vt + slot)
        if off == 0:
            return None
        if off >= self.u16(vt + 2):
            raise TFLiteError("field offset beyond table size")
        return table + off

    def scalar(self, table, field, kind, default=0):
        p = self.field_pos(table, field)
        if p is None:
            return default
        return getattr(self, kind)(p)

    def ref(self, table, field):
        p = self.field_pos(table, field)
        if p is None:
            return None
        return p + self.u32(p)

    def vector(self, table, field):
        """Return (start, length) of a vector field, or None if absent."""
        v = self.ref(table, field)
        if v is None:
            return None
        length = self.u32(v)
        return v + 4, length

    def vec_tables(self, table, field):
        vec = self.vector(table, field)
        if vec is None:
            return []
        start, length = vec
        self._need(start, 4 * length)
        return [start + 4 * i + self.u32(start + 4 * i) for i in range(length)]

    def vec_scalars(self, table, field, fmt, size):
        vec = self.vector(table, field)
        if vec is None:
            return None
        start, length = vec
        self._need(start, size * length)
        return list(struct.unpack_from("<%d%s" % (length, fmt), self.buf, start))

    def string(self, table, field):
        vec = self.vector(table, field)
        if vec is None:
            return None
        start, length = vec
        self._need(start, length)
        return bytes(self.buf[start:start + length]).decode("utf-8", "replace")


def parse_model(buf: bytes, read_buffers: bool = True) -> dict:
    """Parse the needed parts of a TFLite model.

    When read_buffers is False, the buffers vector is not walked at all (the
    converter interleaves Buffer tables with their data); this is only used by
    probe.py on sparse header+suffix range fetches to classify a model.
    """
    fb = FB(buf)
    if fb.n < 8:
        raise TFLiteError("file too short")
    if bytes(buf[4:8]) != b"TFL3":
        raise TFLiteError(f"missing TFL3 file identifier: {bytes(buf[4:8])!r}")
    root = fb.u32(0)
    version = fb.scalar(root, 0, "u32")
    opcodes = []
    for oc in fb.vec_tables(root, 1):
        dep = fb.scalar(oc, 0, "i8")
        bc = fb.scalar(oc, 3, "i32")
        custom = fb.string(oc, 1)
        opcodes.append({"builtin": max(dep, bc), "custom": custom})
    subgraphs = []
    for sg in fb.vec_tables(root, 2):
        tensors = []
        for t in fb.vec_tables(sg, 0):
            q = fb.ref(t, 4)
            scale = zp = None
            qdim = 0
            if q is not None:
                scale = fb.vec_scalars(q, 2, "f", 4)
                zp = fb.vec_scalars(q, 3, "q", 8)
                qdim = fb.scalar(q, 6, "i32")
            tensors.append({
                "shape": fb.vec_scalars(t, 0, "i", 4) or [],
                "type": fb.scalar(t, 1, "i8"),
                "buffer": fb.scalar(t, 2, "u32"),
                "name": fb.string(t, 3) or "",
                "scale": scale or [],
                "zero_point": zp or [],
                "quantized_dimension": qdim,
            })
        operators = []
        for op in fb.vec_tables(sg, 3):
            operators.append({
                "opcode_index": fb.scalar(op, 0, "u32"),
                "inputs": fb.vec_scalars(op, 1, "i", 4) or [],
            })
        subgraphs.append({"tensors": tensors, "operators": operators})
    buffers = []
    for b in (fb.vec_tables(root, 4) if read_buffers else []):
        ext_off = fb.scalar(b, 1, "u64")
        ext_size = fb.scalar(b, 2, "u64")
        if ext_off or ext_size:
            raise TFLiteError("external (offset/size) buffers are not supported")
        vec = fb.vector(b, 0)
        if vec is None:
            buffers.append((0, 0))
        else:
            start, length = vec
            fb._need(start, length)
            buffers.append((start, length))
    return {"version": version, "opcodes": opcodes, "subgraphs": subgraphs,
            "buffers": buffers, "size": fb.n}


def analyze(model: dict, buf: bytes | None = None) -> dict:
    """Walk subgraph-0 operators in stored order and collect bias tensors.

    Returns per-op records plus model-level eligibility diagnostics. If buf is
    given, the int32 bias values are decoded and concatenated in operator
    order.
    """
    if not model["subgraphs"]:
        raise TFLiteError("model has no subgraphs")
    sg = model["subgraphs"][0]
    tensors = sg["tensors"]
    ops = []
    problems = []
    values = [] if buf is not None else None
    opcounts = {}
    weight_hash = hashlib.sha256()
    for oi, op in enumerate(sg["operators"]):
        if op["opcode_index"] >= len(model["opcodes"]):
            raise TFLiteError("opcode_index out of range")
        code = model["opcodes"][op["opcode_index"]]
        b = code["builtin"]
        if code["custom"] is not None and b == 32:  # CUSTOM
            opcounts["CUSTOM:" + code["custom"]] = opcounts.get("CUSTOM:" + code["custom"], 0) + 1
        if b not in BIAS_OPS:
            continue
        name, wi, bi = BIAS_OPS[b]
        opcounts[name] = opcounts.get(name, 0) + 1
        ins = op["inputs"]
        if len(ins) <= wi or ins[wi] < 0:
            problems.append(f"op{oi}:{name}:no_weights")
            continue
        w = tensors[ins[wi]]
        rec = {"op_index": oi, "op": name, "weight_type": w["type"],
               "weight_scale_len": len(w["scale"])}
        if w["type"] != INT8:
            problems.append(f"op{oi}:{name}:weight_type={TENSOR_TYPES.get(w['type'], w['type'])}")
        elif b in PER_CHANNEL_REQUIRED:
            # Per-channel: one scale per output channel along quantized_dimension
            # (a single-output-channel conv legitimately has one scale).
            qd = w["quantized_dimension"]
            channels = w["shape"][qd] if 0 <= qd < len(w["shape"]) else -1
            if len(w["scale"]) != channels or (channels > 1 and len(w["scale"]) <= 1):
                problems.append(f"op{oi}:{name}:per_tensor_weights")
            rec["weight_channels"] = channels
        if buf is not None and model["buffers"] and w["buffer"] < len(model["buffers"]):
            ws_, wl_ = model["buffers"][w["buffer"]]
            weight_hash.update(struct.pack("<I", wl_))
            weight_hash.update(buf[ws_:ws_ + wl_])
            rec["weight_sha256"] = hashlib.sha256(buf[ws_:ws_ + wl_]).hexdigest() if wl_ else None
        if len(ins) <= bi or ins[bi] < 0:
            rec["bias"] = None
            ops.append(rec)
            continue
        bt = tensors[ins[bi]]
        rec["bias_name"] = bt["name"]
        rec["bias_type"] = bt["type"]
        if bt["type"] != INT32:
            problems.append(f"op{oi}:{name}:bias_type={TENSOR_TYPES.get(bt['type'], bt['type'])}")
            ops.append(rec)
            continue
        if buf is None and not model["buffers"]:
            rec["bias"] = -1  # probe mode: buffer contents not resolved
            ops.append(rec)
            continue
        if bt["buffer"] >= len(model["buffers"]):
            raise TFLiteError("bias buffer index out of range")
        start, length = model["buffers"][bt["buffer"]]
        if length == 0:
            problems.append(f"op{oi}:{name}:empty_bias_buffer")
            ops.append(rec)
            continue
        count = 1
        for d in bt["shape"]:
            count *= d
        if length != 4 * count:
            raise TFLiteError(f"op{oi}: bias buffer length {length} != 4*{count}")
        rec["bias"] = count
        # Accumulator-lattice consistency: bias_scale[c] == input_scale * weight_scale[c].
        act_idx = 2 if b == TRANSPOSE_CONV else 0
        a = tensors[ins[act_idx]] if len(ins) > act_idx and ins[act_idx] >= 0 else None
        if a is not None and a["scale"] and w["scale"] and bt["scale"]:
            ws = w["scale"]
            bs = bt["scale"]
            worst = 0.0
            for c in range(len(bs)):
                expect = a["scale"][0] * ws[c if len(ws) > 1 else 0]
                if expect > 0:
                    worst = max(worst, abs(bs[c] - expect) / expect)
            rec["bias_scale_relerr"] = worst
            rec["bias_scale_len"] = len(bs)
        else:
            rec["bias_scale_relerr"] = None
        if buf is not None:
            values.extend(struct.unpack_from("<%di" % count, buf, start))
            rec["bias_sha256"] = hashlib.sha256(buf[start:start + length]).hexdigest()
        ops.append(rec)
    return {"ops": ops, "problems": problems, "opcounts": opcounts,
            "values": values, "subgraph_count": len(model["subgraphs"]),
            "weight_sha256": weight_hash.hexdigest() if buf is not None else None}
