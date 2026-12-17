#!/usr/bin/env python3
"""Self-test both bag readers (build: rosbag1 + build_events; verify:
verify_events) on synthetic ROS bag V2.0 files written here from the format
spec: two uncompressed chunks with in-chunk connection records, an events
topic and a distractor topic, per-chunk index-data records, trailing
connection + chunk-info records. Also checks that a bz2 chunk is refused.
Writes only to a temporary directory.
"""
from __future__ import annotations

import io
import struct
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_events  # noqa: E402
import rosbag1  # noqa: E402
import verify_events  # noqa: E402

NS = 1_000_000_000


def hdr(**fields) -> bytes:
    out = b""
    for k, v in fields.items():
        kv = k.encode() + b"=" + v
        out += struct.pack("<I", len(kv)) + kv
    return out


def record(h: bytes, data: bytes) -> bytes:
    return struct.pack("<I", len(h)) + h + struct.pack("<I", len(data)) + data


def t64(ns: int) -> bytes:
    return struct.pack("<II", ns // NS, ns % NS)


def conn_record(conn: int, topic: str, typ: str, md5: str) -> bytes:
    data = hdr(topic=topic.encode(), type=typ.encode(), md5sum=md5.encode(), message_definition=b"# synthetic")
    return record(hdr(op=b"\x07", conn=struct.pack("<I", conn), topic=topic.encode()), data)


def event_array(seq: int, stamp: int, ts: list[int]) -> bytes:
    body = struct.pack("<III", seq, stamp // NS, stamp % NS) + struct.pack("<I", 0)
    body += struct.pack("<III", 260, 346, len(ts))
    for i, t in enumerate(ts):
        body += struct.pack("<HHIIB", i % 346, i % 260, t // NS, t % NS, i & 1)
    return body


def make_bag(chunks_spec, compression=b"none") -> tuple[bytes, dict]:
    """chunks_spec: list of chunks; each chunk = list of (conn, recv_ns, body)."""
    conns = [(0, "/dvs/imu", "sensor_msgs/Imu", "6a62c6daae103f4ff57a132d6f95cec2"),
             (1, "/dvs/events", "dvs_msgs/EventArray", "5e8beee5a6c107e504c2e78903c224b8")]
    out = bytearray(b"#ROSBAG V2.0\n")
    bag_hdr_pos = len(out)
    out += b"\0" * 4096  # placeholder for the padded bag header record
    chunk_infos = []
    for ci, msgs in enumerate(chunks_spec):
        inner = bytearray()
        offsets: dict[int, list] = {}
        if ci == 0:
            for c in conns:
                inner += conn_record(*c)
        for conn, recv, body in msgs:
            offsets.setdefault(conn, []).append((recv, len(inner)))
            inner += record(hdr(op=b"\x02", conn=struct.pack("<I", conn), time=t64(recv)), body)
        times = [m[1] for m in msgs]
        chunk_pos = len(out)
        out += record(hdr(op=b"\x05", compression=compression, size=struct.pack("<I", len(inner))), bytes(inner))
        for conn in sorted(offsets):
            ents = offsets[conn]
            data = b"".join(t64(r) + struct.pack("<I", o) for r, o in sorted(ents))
            out += record(hdr(op=b"\x04", ver=struct.pack("<I", 1), conn=struct.pack("<I", conn),
                              count=struct.pack("<I", len(ents))), data)
        chunk_infos.append((chunk_pos, min(times), max(times), {c: len(v) for c, v in offsets.items()}))
    index_pos = len(out)
    for c in conns:
        out += conn_record(*c)
    for pos, t0, t1, per in chunk_infos:
        data = b"".join(struct.pack("<II", c, n) for c, n in sorted(per.items()))
        out += record(hdr(op=b"\x06", ver=struct.pack("<I", 1), chunk_pos=struct.pack("<Q", pos),
                          start_time=t64(t0), end_time=t64(t1), count=struct.pack("<I", len(per))), data)
    bh = hdr(op=b"\x03", index_pos=struct.pack("<Q", index_pos), conn_count=struct.pack("<I", len(conns)),
             chunk_count=struct.pack("<I", len(chunk_infos)))
    pad = 4096 - 8 - len(bh)
    out[bag_hdr_pos:bag_hdr_pos + 4096] = record(bh, b" " * pad)
    return bytes(out), {"index_pos": index_pos, "chunks": len(chunk_infos)}


def check(cond, msg):
    if not cond:
        raise SystemExit(f"SELFTEST FAILED: {msg}")


def main() -> int:
    base = 1_746_177_869_977_500_328
    ts_a = [base + 1000 * (i // 3) for i in range(1500)]            # ties every 3 events
    ts_b = [base + 40_000_000 + 1000 * i for i in range(1200)]
    ts_b[600] = ts_b[599] - 3000                                     # one backward step
    ts_small = [base + 90_000_000 + i * 1000 for i in range(5)]
    imu = b"\x01" * 300
    spec = [
        [(1, base + 30_000_000, event_array(10, ts_a[-1] + 10_000_000, ts_a)), (0, base + 30_500_000, imu),
         (1, base + 95_000_000, event_array(11, ts_small[-1], ts_small))],
        [(0, base + 96_000_000, imu), (1, base + 99_000_000, event_array(12, ts_b[-1], ts_b))],
    ]
    expected = [(10, ts_a), (11, ts_small), (12, ts_b)]
    raw, meta = make_bag(spec)

    # build path
    f = io.BytesIO(raw)
    h = rosbag1.read_bag_header(f)
    check(h["index_pos"] == meta["index_pos"] and h["chunk_count"] == 2 and h["conn_count"] == 2, "bag header")
    idx = rosbag1.read_index_section(f, h, len(raw))
    ev = [c for c in idx["conns"].values() if c["topic"] == "/dvs/events"][0]
    got = []
    st: dict = {}
    for item in rosbag1.iter_chunk_messages(f, h, h["index_pos"], st):
        if item[0] == "msg" and item[1] == ev["conn"]:
            eh, off = rosbag1.parse_event_array_header(item[3])
            got.append((eh["seq"], list(build_events.decode_ts(item[3], off))))
    check(got == expected, "build decode differs from synthetic truth")
    check(st.get("chunks") == 2 and st.get("index_records") == 4, f"chunk walk stats {st}")
    s = build_events.sample_stats(build_events.decode_ts(event_array(12, 0, ts_b), 28))
    check(s["backsteps"] == 1 and s["max_backstep_ns"] == 3000, f"backstep stats {s}")
    s = build_events.sample_stats(build_events.decode_ts(event_array(10, 0, ts_a), 28))
    check(s["equal_steps"] == 1000 and s["subus_residues"] == {"328": 1500}, f"tie/residue stats {s}")

    # verify path
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "synthetic.bag"
        p.write_bytes(raw)
        vgot = []
        for mi, recv, cpos, body in verify_events.bag_messages(p, len(raw)):
            seq, _stamp, vals = verify_events.decode(body)
            vgot.append((seq, vals))
        check(vgot == expected, "verify decode differs from synthetic truth")
        badraw, _ = make_bag(spec, compression=b"bz2")
        pb = Path(td) / "bz2.bag"
        pb.write_bytes(badraw)
        try:
            list(verify_events.bag_messages(pb, len(badraw)))
            check(False, "verify accepted a bz2 chunk")
        except verify_events.VerifyError:
            pass
    fb = io.BytesIO(badraw)
    hb = rosbag1.read_bag_header(fb)
    try:
        list(rosbag1.iter_chunk_messages(fb, hb, hb["index_pos"]))
        check(False, "build accepted a bz2 chunk")
    except rosbag1.BagError:
        pass
    print("selftest ok: synthetic bag decoded identically by build and verify readers; bz2 chunk refused")
    return 0


if __name__ == "__main__":
    sys.exit(main())
