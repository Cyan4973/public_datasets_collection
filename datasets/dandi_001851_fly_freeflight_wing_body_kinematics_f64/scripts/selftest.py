#!/usr/bin/env python3
"""Synthetic self-test of the DANDI:001851 decode path (fly.py and verify_fly.py).

Writes a tiny NWB-like HDF5 file byte by byte, shaped like the real trials:
superblock v0, v1 object headers (one with a continuation block), symbol-table
groups, /acquisition/WingAngles and /acquisition/BodyOrientation
(CompassDirection) holding the 6 + 3 SpatialSeries groups, each with a
deflate-filtered chunked float64 `data` (unit 'degrees', conversion 1.0,
offset 0.0) and `timestamps` (1/8000 s steps from -10 ms), plus a decoy
OptogeneticSeries. One channel uses two chunks (the last one padded) to
exercise the chunk grid. fly.decode_trial and verify_fly.rederive must return
exactly the synthetic bytes in the documented channel order; the policies must
agree on a NaN-heavy trial (excluded) and a clean one (kept); and every
corrupted variant (wrong unit, description, conversion, member set, filter,
dtype, chunk geometry, timestamps, +-Inf, out-of-range angle) must be rejected.
"""

from __future__ import annotations

import math
import struct
import sys
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fly as F  # noqa: E402
import verify_fly as V  # noqa: E402

H = F.H
UNDEF = 0xFFFFFFFFFFFFFFFF
F32LE = bytes.fromhex("11201f000400000000002000170800177f000000")
VLEN_STR = bytes.fromhex("1901010010000000") + bytes.fromhex("1300000001000000")
FRAMES = 100


def pad8(data: bytes) -> bytes:
    return data + b"\0" * (-len(data) % 8)


class Writer:
    def __init__(self) -> None:
        self.buf = bytearray(96)

    def add(self, data: bytes) -> int:
        self.buf += b"\0" * (-len(self.buf) % 8)
        address = len(self.buf)
        self.buf += data
        return address


def message(kind: int, payload: bytes) -> bytes:
    payload = pad8(payload)
    return struct.pack("<HHB3x", kind, len(payload), 0) + payload


def object_header(w: Writer, messages: list[tuple[int, bytes]], split: int | None = None) -> int:
    if split is None:
        body = b"".join(message(k, p) for k, p in messages)
        return w.add(struct.pack("<BBHII4x", 1, 0, len(messages), 1, len(body)) + body)
    tail = b"".join(message(k, p) for k, p in messages[split:])
    tail_address = w.add(tail)
    head = b"".join(message(k, p) for k, p in messages[:split])
    head += message(H.MSG_CONTINUATION, struct.pack("<QQ", tail_address, len(tail)))
    return w.add(struct.pack("<BBHII4x", 1, 0, len(messages) + 1, 1, len(head)) + head)


def group_btree(w: Writer, entries: list[tuple[str, int]]) -> tuple[int, int]:
    entries = sorted(entries)
    data = bytearray(8)
    offsets = {}
    for name, _ in entries:
        offsets[name] = len(data)
        data += pad8(name.encode() + b"\0")
    data_address = w.add(bytes(data))
    heap = w.add(b"HEAP" + bytes(4) + struct.pack("<QQQ", len(data), UNDEF, data_address))
    body = bytearray(b"SNOD" + bytes([1, 0]) + struct.pack("<H", len(entries)))
    for name, address in entries:
        body += struct.pack("<QQII16s", offsets[name], address, 0, 0, b"\0" * 16)
    child = w.add(bytes(body))
    node = b"TREE" + bytes([0, 0]) + struct.pack("<HQQ", 1, UNDEF, UNDEF)
    return w.add(node + struct.pack("<QQQ", 0, child, offsets[entries[-1][0]])), heap


def group_header(w: Writer, entries: list[tuple[str, int]], attrs: list[bytes] = ()) -> int:
    btree, heap = group_btree(w, entries)
    msgs = [(H.MSG_SYMBOL_TABLE, struct.pack("<QQ", btree, heap))]
    msgs += [(H.MSG_ATTRIBUTE, attr) for attr in attrs]
    return object_header(w, msgs)


class GlobalHeap:
    def __init__(self, w: Writer, strings: list[str]) -> None:
        body = bytearray()
        self.index = {}
        for number, text in enumerate(dict.fromkeys(strings), 1):
            raw = text.encode()
            body += struct.pack("<HHIQ", number, 1, 0, len(raw)) + pad8(raw)
            self.index[text] = number
        body += struct.pack("<HHIQ", 0, 0, 0, 16)
        self.address = w.add(b"GCOL" + bytes([1, 0, 0, 0]) + struct.pack("<Q", 16 + len(body)) + bytes(body))

    def ref(self, text: str) -> bytes:
        return struct.pack("<IQI", len(text.encode()), self.address, self.index[text])


def attribute(name: str, dtype: bytes, data: bytes) -> bytes:
    raw_name = name.encode() + b"\0"
    space = bytes([1, 0, 0, 0, 0, 0, 0, 0])  # scalar
    return (struct.pack("<BBHHH", 1, 0, len(raw_name), len(dtype), len(space))
            + pad8(raw_name) + pad8(dtype) + pad8(space) + data)


def chunked_dataset(w: Writer, raw: bytes, n: int, attrs: list[bytes], chunk: int | None = None,
                    dtype: bytes = H.H5T_IEEE_F64LE, element: int = 8, shuffle: bool = False,
                    split: int | None = None) -> int:
    chunk = chunk or n
    keys = []
    for start in range(0, n, chunk):
        piece = raw[start * element: (start + chunk) * element]
        piece += b"\0" * (chunk * element - len(piece))  # HDF5 stores full edge chunks
        stored = zlib.compress(piece, 4)
        keys.append((len(stored), start, w.add(stored)))
    node = bytearray(b"TREE" + bytes([1, 0]) + struct.pack("<HQQ", len(keys), UNDEF, UNDEF))
    for size, start, address in keys:
        node += struct.pack("<IIQQ", size, 0, start, 0) + struct.pack("<Q", address)
    node += struct.pack("<IIQQ", 0, 0, n, 0)
    btree = w.add(bytes(node))
    dataspace = struct.pack("<BBBB4xQQ", 1, 1, 1, 0, n, UNDEF)
    layout = struct.pack("<BBBQII", 3, 2, 2, btree, chunk, element)
    filters = [(1, b"deflate\0", (4,))]
    if shuffle:
        filters.insert(0, (2, b"shuffle\0", (8,)))
    pipeline = struct.pack("<BB6x", 1, len(filters))
    for fid, name, values in filters:
        pipeline += struct.pack("<HHHH", fid, len(name), 1, len(values)) + name
        pipeline += struct.pack(f"<{len(values)}I", *values) + (b"\0\0\0\0" if len(values) % 2 else b"")
    msgs = [(H.MSG_DATASPACE, dataspace), (H.MSG_DATATYPE, pad8(dtype)), (H.MSG_LAYOUT, layout),
            (H.MSG_FILTER, pipeline)]
    msgs += [(H.MSG_ATTRIBUTE, a) for a in attrs]
    return object_header(w, msgs, split=split)


def channel_values(k: int, frames: int) -> list[float]:
    """Wing channels: ~36-frame strokes; body channels: slow drift. Full-mantissa doubles."""
    if k < 6:
        return [90.0 + 60.0 * math.sin(2 * math.pi * i / 36.3 + k) + 0.01 * k * math.cos(i / 7.0)
                for i in range(frames)]
    return [10.0 * (k - 7) + 0.0137 * i + 0.3 * math.sin(i / 40.0 + k) for i in range(frames)]


def make_file(mutate: str = "") -> tuple[bytes, list[bytes], bytes]:
    frames = 10 if mutate == "short" else FRAMES
    w = Writer()
    descriptions = [d for _, d in F.WING_CHANNELS + F.BODY_CHANNELS]
    heap = GlobalHeap(w, ["CompassDirection", "SpatialSeries", "OptogeneticSeries", "core", "degrees", "radians",
                          "seconds", "watts", "Wrong description", "Optogenetic stimulation series", *descriptions])
    vstr = lambda name, text: attribute(name, VLEN_STR, heap.ref(text))  # noqa: E731
    f64 = lambda name, value: attribute(name, H.H5T_IEEE_F64LE, struct.pack("<d", value))  # noqa: E731
    times = [-0.01 + i / 8000.0 for i in range(frames)]
    channel_bytes = []
    groups = {}
    order = 0
    for gname, channels in (("WingAngles", F.WING_CHANNELS), ("BodyOrientation", F.BODY_CHANNELS)):
        members = []
        for name, description in channels:
            values = channel_values(order, frames)
            raw = bytearray(struct.pack(f"<{frames}d", *values))
            if mutate == "nan_heavy" and order == 4:
                for i in range(0, 60):
                    raw[8 * i: 8 * i + 8] = struct.pack("<Q", 0x7FF8000000000000)
            if mutate == "few_nan" and order == 7:
                raw[80:88] = struct.pack("<Q", 0xFFF8000000000000)
            if mutate == "inf" and order == 2:
                raw[16:24] = struct.pack("<d", math.inf)
            if mutate == "range" and order == 3:
                raw[16:24] = struct.pack("<d", 800.0)
            raw = bytes(raw)
            channel_bytes.append(raw)
            unit = "radians" if mutate == "unit" and order == 1 else "degrees"
            attrs = [vstr("unit", unit), f64("conversion", 2.0 if mutate == "conversion" and order == 5 else 1.0),
                     f64("offset", 0.0), f64("resolution", -1.0)]
            if mutate == "f32" and order == 0:
                data = chunked_dataset(w, struct.pack(f"<{frames}f", *values), frames, attrs, dtype=F32LE,
                                       element=4)
            else:
                data = chunked_dataset(w, raw, frames, attrs, chunk=64 if order == 6 else None,
                                       shuffle=mutate == "shuffle" and order == 8, split=2 if order == 3 else None)
            ts_values = list(times)
            if mutate == "ts_differ" and order == 7:
                ts_values[50] += 1e-6
            if mutate == "ts_step":
                ts_values[50:] = [t + 1 / 8000.0 for t in ts_values[50:]]
            ts_n = frames - 1 if mutate == "ts_length" and order == 2 else frames
            ts = chunked_dataset(w, struct.pack(f"<{ts_n}d", *ts_values[:ts_n]), ts_n, [vstr("unit", "seconds")])
            text = "Wrong description" if mutate == "description" and order == 6 else description
            members.append((name, group_header(w, [("data", data), ("timestamps", ts)],
                                               [vstr("description", text), vstr("namespace", "core"),
                                                vstr("neurodata_type", "SpatialSeries")])))
            order += 1
        if mutate == "missing" and gname == "BodyOrientation":
            members = members[:2]
        if mutate == "extra" and gname == "WingAngles":
            members.append(("SpatialSeriesExtra", members[0][1]))
        groups[gname] = group_header(w, members, [vstr("namespace", "core"),
                                                  vstr("neurodata_type", "CompassDirection")])
    opto_data = chunked_dataset(w, struct.pack(f"<{frames}d", *([0.232] * frames)), frames, [vstr("unit", "watts")])
    opto = group_header(w, [("data", opto_data)], [vstr("description", "Optogenetic stimulation series"),
                                                   vstr("neurodata_type", "OptogeneticSeries")])
    acquisition = group_header(w, [("WingAngles", groups["WingAngles"]),
                                   ("BodyOrientation", groups["BodyOrientation"]), ("OptogeneticSeries", opto)])
    root_btree, root_heap = group_btree(w, [("acquisition", acquisition), ("processing", opto)])
    root = object_header(w, [(H.MSG_SYMBOL_TABLE, struct.pack("<QQ", root_btree, root_heap))])
    w.buf += b"\0" * (-len(w.buf) % 8)
    superblock = (H.HDF5_SIGNATURE + bytes([0, 0, 0, 0, 0, 8, 8, 0]) + struct.pack("<HHI", 4, 16, 0)
                  + struct.pack("<QQQQ", 0, UNDEF, len(w.buf), UNDEF)
                  + struct.pack("<QQII", 0, root, 1, 0) + struct.pack("<QQ", root_btree, root_heap))
    assert len(superblock) == 96
    w.buf[0:96] = superblock
    return bytes(w.buf), channel_bytes, struct.pack(f"<{frames}d", *times)


def both(payload: bytes) -> tuple[str, str]:
    trial = F.decode_trial(payload, len(payload))
    reason, _ = F.trial_policy(trial)
    frames, chans, ts = V.rederive(payload)
    V.check_timestamps(ts)
    vreason = V.exclusion(frames, {sid: [V.classify(c) for c in chans[sid]] for sid in chans})
    return reason, vreason


def main() -> int:
    payload, channels, times = make_file()
    trial = F.decode_trial(payload, len(payload))
    if trial["frames"] != FRAMES or trial["wing"] != channels[:6] or trial["body"] != channels[6:] \
            or trial["timestamps"] != times:
        raise SystemExit("selftest FAILED: fly.decode_trial did not return the synthetic channels in order")
    frames, chans, ts = V.rederive(payload)
    if frames != FRAMES or chans[F.WING_SERIES] != channels[:6] or chans[F.BODY_SERIES] != channels[6:] \
            or ts != times:
        raise SystemExit("selftest FAILED: verify_fly.rederive disagrees")
    reason, stats = F.trial_policy(trial)
    if reason or stats["series"][F.WING_SERIES]["value_count"] != 6 * FRAMES \
            or stats["timestamps"]["t_first_s"] != -0.01:
        raise SystemExit(f"selftest FAILED: clean trial policy {reason!r} {stats['timestamps']}")
    print(f"selftest decode_ok frames={FRAMES} wing={6 * FRAMES} body={3 * FRAMES} values")
    for case, want in (("few_nan", ""), ("nan_heavy", "nan"), ("short", "short")):
        bad, _, _ = make_file(case)
        r, vr = both(bad)
        if bool(r) != bool(want) or bool(vr) != bool(want):
            raise SystemExit(f"selftest FAILED: policy case {case}: fly={r!r} verify={vr!r}")
        print(f"selftest policy_ok case={case} fly={r or 'kept'} verify={vr or 'kept'}")
    few, _, _ = make_file("few_nan")
    if F.trial_policy(F.decode_trial(few))[1]["series"][F.BODY_SERIES]["nan_count"] != 1:
        raise SystemExit("selftest FAILED: NaN count")
    for case in ("unit", "conversion", "description", "missing", "extra", "shuffle", "f32", "ts_differ",
                 "ts_step", "ts_length", "inf", "range"):
        bad, _, _ = make_file(case)
        for label, func in (("fly", lambda p: F.trial_policy(F.decode_trial(p, len(p)))),
                            ("verify", both_verify)):
            try:
                func(bad)
            except (ValueError, KeyError) as exc:
                print(f"selftest reject_ok case={case} side={label} reason={str(exc)[:70]!r}")
                continue
            raise SystemExit(f"selftest FAILED: corrupted case {case!r} accepted by {label}")
    try:
        F.decode_trial(payload + b"\0" * 8, len(payload) + 8)
    except ValueError:
        print("selftest reject_ok case=bad_eof")
    else:
        raise SystemExit("selftest FAILED: bad EOF accepted")
    print("selftest ok")
    return 0


def both_verify(payload: bytes) -> None:
    frames, chans, ts = V.rederive(payload)
    V.check_timestamps(ts)
    for sid in chans:
        for c in chans[sid]:
            V.classify(c)


if __name__ == "__main__":
    raise SystemExit(main())
