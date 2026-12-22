#!/usr/bin/env python3
"""Pure-stdlib ROS bag v2.0 helpers for the CitrusFarm FLIR ADK thermal recipe.

Only the parts of the format the recipe needs are implemented:

* bag header record (op 0x03): index_pos, conn_count, chunk_count
* connection records (op 0x07) and chunk-info records (op 0x06) found in the
  index tail (index_pos .. EOF)
* chunk records (op 0x05, compression=none) and the message-data records
  (op 0x02) inside them
* sensor_msgs/Image deserialization

Subcommands (all local, no network):
  self-test                         build a synthetic bag and parse it back
  header   --file F                 print header JSON of a 4096-byte head range
  index    --head F --tail F --size N --index-pos P --out J
                                    parse the index tail into a JSON summary
  plan     --indexes J... --stride S --out TSV
                                    deterministic evenly spaced chunk selection
  check-chunk --file F --conn C     validate one fetched chunk range
"""
import argparse
import json
import struct
import sys

MAGIC = b"#ROSBAG V2.0\n"
THERMAL_TOPIC = "/flir/adk/image_thermal"
IMAGE_TYPE = "sensor_msgs/Image"
EXPECT_H, EXPECT_W = 512, 640
EXPECT_STEP = 640
EXPECT_ENCODING = "mono8"
FRAME_BYTES = EXPECT_H * EXPECT_W


class BagError(Exception):
    pass


def parse_header_fields(buf):
    """Parse a ROS bag record header (sequence of len-prefixed name=value)."""
    fields = {}
    pos = 0
    n = len(buf)
    while pos < n:
        if pos + 4 > n:
            raise BagError("truncated header field length")
        (flen,) = struct.unpack_from("<I", buf, pos)
        pos += 4
        if pos + flen > n:
            raise BagError("truncated header field")
        field = buf[pos:pos + flen]
        pos += flen
        eq = field.find(b"=")
        if eq < 0:
            raise BagError("header field without '='")
        fields[field[:eq].decode("ascii")] = field[eq + 1:]
    return fields


def read_record(buf, pos):
    """Return (fields, data_start, data_len, next_pos) for the record at pos."""
    n = len(buf)
    if pos + 4 > n:
        raise BagError("truncated record header length at %d" % pos)
    (hlen,) = struct.unpack_from("<I", buf, pos)
    hstart = pos + 4
    if hstart + hlen + 4 > n:
        raise BagError("truncated record header at %d" % pos)
    fields = parse_header_fields(buf[hstart:hstart + hlen])
    (dlen,) = struct.unpack_from("<I", buf, hstart + hlen)
    dstart = hstart + hlen + 4
    if dstart + dlen > n:
        raise BagError("truncated record data at %d (need %d, have %d)" % (pos, dlen, n - dstart))
    return fields, dstart, dlen, dstart + dlen


def op_of(fields):
    op = fields.get("op")
    if op is None or len(op) != 1:
        raise BagError("record without 1-byte op")
    return op[0]


def u32(b):
    return struct.unpack("<I", b)[0]


def u64(b):
    return struct.unpack("<Q", b)[0]


def rtime(b):
    sec, nsec = struct.unpack("<II", b)
    return sec, nsec


def parse_bag_head(buf):
    if not buf.startswith(MAGIC):
        raise BagError("missing '#ROSBAG V2.0' magic")
    fields, dstart, dlen, nxt = read_record(buf, len(MAGIC))
    if op_of(fields) != 0x03:
        raise BagError("first record is not a bag header (op 0x03)")
    return {
        "index_pos": u64(fields["index_pos"]),
        "conn_count": u32(fields["conn_count"]),
        "chunk_count": u32(fields["chunk_count"]),
        "header_record_end": nxt,
    }


def parse_index_tail(tail, index_pos, file_size):
    """Parse connection and chunk-info records from index_pos..EOF."""
    if len(tail) != file_size - index_pos:
        raise BagError("tail length %d != size-index_pos %d" % (len(tail), file_size - index_pos))
    conns = {}
    chunks = []
    pos = 0
    while pos < len(tail):
        fields, dstart, dlen, nxt = read_record(tail, pos)
        op = op_of(fields)
        if op == 0x07:
            cid = u32(fields["conn"])
            topic = fields["topic"].decode("utf-8")
            inner = parse_header_fields(tail[dstart:dstart + dlen])
            conns[cid] = {
                "conn": cid,
                "topic": topic,
                "type": inner.get("type", b"").decode("utf-8"),
                "md5sum": inner.get("md5sum", b"").decode("ascii"),
            }
        elif op == 0x06:
            ver = u32(fields["ver"])
            if ver != 1:
                raise BagError("unsupported chunk info version %d" % ver)
            cpos = u64(fields["chunk_pos"])
            st = rtime(fields["start_time"])
            et = rtime(fields["end_time"])
            cnt = u32(fields["count"])
            if dlen != 8 * cnt:
                raise BagError("chunk info data length mismatch")
            per = {}
            for i in range(cnt):
                c, k = struct.unpack_from("<II", tail, dstart + 8 * i)
                per[c] = k
            chunks.append({"chunk_pos": cpos, "start": st, "end": et, "conn_counts": per})
        else:
            raise BagError("unexpected op 0x%02x in index tail" % op)
        pos = nxt
    chunks.sort(key=lambda c: c["chunk_pos"])
    return conns, chunks


def iter_chunk_messages(buf):
    """Validate the op 0x05 chunk record at buf[0] and yield (conn, time, payload)."""
    fields, dstart, dlen, nxt = read_record(buf, 0)
    if op_of(fields) != 0x05:
        raise BagError("range does not start with a chunk record (op 0x05)")
    comp = fields.get("compression", b"").decode("ascii")
    if comp != "none":
        raise BagError("chunk compression %r unsupported" % comp)
    size = u32(fields["size"])
    if size != dlen:
        raise BagError("uncompressed chunk size %d != data length %d" % (size, dlen))
    pos = dstart
    end = dstart + dlen
    out = []
    while pos < end:
        f, ds, dl, nx = read_record(buf, pos)
        if nx > end:
            raise BagError("inner record crosses chunk end")
        op = op_of(f)
        if op == 0x02:
            out.append((u32(f["conn"]), rtime(f["time"]), buf[ds:ds + dl]))
        elif op == 0x07:
            pass
        else:
            raise BagError("unexpected op 0x%02x inside chunk" % op)
        pos = nx
    return out, nxt


def parse_image(payload):
    """Deserialize sensor_msgs/Image; returns dict with a memoryview 'data'."""
    p = 0

    def need(k):
        if p + k > len(payload):
            raise BagError("truncated sensor_msgs/Image")

    need(16)
    seq, sec, nsec, flen = struct.unpack_from("<IIII", payload, p)
    p += 16
    need(flen)
    frame_id = payload[p:p + flen].decode("utf-8", "replace")
    p += flen
    need(12)
    height, width, elen = struct.unpack_from("<III", payload, p)
    p += 12
    need(elen)
    encoding = payload[p:p + elen].decode("ascii", "replace")
    p += elen
    need(9)
    is_be = payload[p]
    step, dlen = struct.unpack_from("<II", payload, p + 1)
    p += 9
    need(dlen)
    data = payload[p:p + dlen]
    p += dlen
    if p != len(payload):
        raise BagError("trailing bytes after sensor_msgs/Image")
    return {
        "seq": seq, "stamp": (sec, nsec), "frame_id": frame_id,
        "height": height, "width": width, "encoding": encoding,
        "is_bigendian": is_be, "step": step, "data": data,
    }


def check_image(img):
    if img["encoding"] != EXPECT_ENCODING:
        raise BagError("encoding %r != mono8" % img["encoding"])
    if (img["height"], img["width"], img["step"]) != (EXPECT_H, EXPECT_W, EXPECT_STEP):
        raise BagError("geometry %dx%d step %d" % (img["height"], img["width"], img["step"]))
    if img["is_bigendian"] != 0:
        raise BagError("is_bigendian != 0")
    if len(img["data"]) != FRAME_BYTES:
        raise BagError("data length %d != %d" % (len(img["data"]), FRAME_BYTES))


def chunk_range_messages(buf):
    """Messages of a fetched range chunk_pos..next_chunk_pos-1: the op 0x05
    chunk record followed only by its op 0x04 index-data records, exactly
    filling the range (proves the range boundaries are right)."""
    msgs, pos = iter_chunk_messages(buf)
    n_index = 0
    while pos < len(buf):
        f, ds, dl, nx = read_record(buf, pos)
        if op_of(f) != 0x04:
            raise BagError("unexpected op 0x%02x after chunk record" % op_of(f))
        n_index += 1
        pos = nx
    if pos != len(buf) or n_index == 0:
        raise BagError("chunk range does not end exactly after its index records")
    return msgs


# Degenerate-frame rule (shared policy, re-implemented in verify_samples.py):
# a frame is degenerate (e.g. Boson flat-field-correction shutter frame) when it
# uses fewer than MIN_LEVELS distinct values, its most common value covers more
# than MAX_MODE_FRACTION of the pixels, or its value span max-min < MIN_SPAN.
MIN_LEVELS = 64
MAX_MODE_FRACTION = 0.5
MIN_SPAN = 64


def frame_stats(data):
    data = bytes(data)
    hist = [data.count(i) for i in range(256)]
    n = len(data)
    levels = sum(1 for x in hist if x)
    lo = next(i for i in range(256) if hist[i])
    hi = next(i for i in range(255, -1, -1) if hist[i])
    return {
        "distinct_levels": levels,
        "mode_fraction": max(hist) / float(n),
        "min": lo, "max": hi,
        "mean": sum(i * x for i, x in enumerate(hist)) / float(n),
        "hist": hist,
    }


def is_degenerate(st):
    return (st["distinct_levels"] < MIN_LEVELS or st["mode_fraction"] > MAX_MODE_FRACTION
            or st["max"] - st["min"] < MIN_SPAN)


def select_frame(buf, conn):
    """First non-degenerate thermal frame of the chunk, in record order.
    Returns (img, bag_time, frame_in_chunk, n_thermal, n_msgs, stats, skipped)
    or raises BagError when every thermal frame of the chunk is degenerate."""
    msgs = chunk_range_messages(buf)
    thermal = [m for m in msgs if m[0] == conn]
    if not thermal:
        raise BagError("chunk holds no message on thermal connection %d" % conn)
    skipped = []
    for k, (c, t, payload) in enumerate(thermal):
        img = parse_image(payload)
        check_image(img)
        st = frame_stats(img["data"])
        if is_degenerate(st):
            skipped.append({"frame_in_chunk": k, "seq": img["seq"], "distinct_levels": st["distinct_levels"],
                            "mode_fraction": round(st["mode_fraction"], 4)})
            continue
        return img, t, k, len(thermal), len(msgs), st, skipped
    raise BagError("all %d thermal frames of the chunk are degenerate" % len(thermal))


def first_thermal_frame(buf, conn):
    msgs = chunk_range_messages(buf)
    thermal = [m for m in msgs if m[0] == conn]
    if not thermal:
        raise BagError("chunk holds no message on thermal connection %d" % conn)
    c, t, payload = thermal[0]
    img = parse_image(payload)
    check_image(img)
    return img, t, len(thermal), len(msgs)


# ---------------------------------------------------------------- selection

def plan_chunks(indexes, stride):
    """Evenly spaced selection: per bag n = max(1, round(chunk_count/stride)),
    positions floor((k + 0.5) * chunk_count / n) for k in 0..n-1, restricted to
    chunks whose chunk-info lists the thermal connection (nearest such chunk
    at or after the target, never reusing one)."""
    rows = []
    for ix in indexes:
        chunks = ix["chunks"]
        conn = ix["thermal_conn"]
        nchunks = len(chunks)
        n = max(1, int(round(nchunks / float(stride))))
        used = set()
        for k in range(n):
            target = int((k + 0.5) * nchunks / n)
            j = target
            while j < nchunks and (j in used or chunks[j]["conn_counts"].get(str(conn), 0) == 0):
                j += 1
            if j >= nchunks:
                raise BagError("no thermal chunk at/after %d in %s" % (target, ix["bag"]))
            used.add(j)
            start = chunks[j]["chunk_pos"]
            end = chunks[j + 1]["chunk_pos"] if j + 1 < nchunks else ix["index_pos"]
            rows.append((ix["seq"], ix["bag"], j, start, end - 1, conn))
    return rows


# ---------------------------------------------------------------- self-test

def _field(name, value):
    b = name.encode() + b"=" + value
    return struct.pack("<I", len(b)) + b


def _record(fields, data):
    h = b"".join(_field(k, v) for k, v in fields)
    return struct.pack("<I", len(h)) + h + struct.pack("<I", len(data)) + data


def _image_payload(seq, h, w, enc, step, data, be=0):
    fid = b"flir_adk"
    return (struct.pack("<IIII", seq, 1689000000 + seq, 5, len(fid)) + fid
            + struct.pack("<III", h, w, len(enc)) + enc
            + struct.pack("<BII", be, step, len(data)) + data)


def self_test():
    import random
    rng = random.Random(7)
    conn_rec_img = _record(
        [("op", b"\x07"), ("conn", struct.pack("<I", 0)), ("topic", THERMAL_TOPIC.encode())],
        b"".join([_field("topic", THERMAL_TOPIC.encode()), _field("type", IMAGE_TYPE.encode()),
                  _field("md5sum", b"060021388200f6f0f447d0fcd9c64743")]))
    conn_rec_tr = _record(
        [("op", b"\x07"), ("conn", struct.pack("<I", 1)), ("topic", b"/flir/adk/time_reference")],
        b"".join([_field("topic", b"/flir/adk/time_reference"), _field("type", b"sensor_msgs/TimeReference")]))
    frames = []
    selected = []
    body = bytearray()
    head_len = 4096 + 8  # real rosbag layout: header fields + padded data = 4096, plus two u32 lengths
    chunk_infos = []
    pos = len(MAGIC) + head_len
    for ci in range(5):
        inner = bytearray()
        if ci == 0:
            inner += conn_rec_img + conn_rec_tr
        counts = {0: 0, 1: 0}
        # time reference first, then 2 images
        tr = struct.pack("<IIII", ci, 1, 2, 0) + struct.pack("<II", 3, 4) + struct.pack("<I", 0)
        inner += _record([("op", b"\x02"), ("conn", struct.pack("<I", 1)),
                          ("time", struct.pack("<II", 100 + ci, 0))], tr)
        counts[1] += 1
        for k in range(2):
            data = bytes(rng.randrange(256) for _ in range(FRAME_BYTES))
            if ci == 1 and k == 0:
                data = bytes([128]) * FRAME_BYTES  # simulated FFC shutter frame
            if k == 0:
                frames.append(data)
            if (ci != 1 and k == 0) or (ci == 1 and k == 1):
                selected.append(data)
            inner += _record([("op", b"\x02"), ("conn", struct.pack("<I", 0)),
                              ("time", struct.pack("<II", 100 + ci, k))],
                             _image_payload(ci * 2 + k, EXPECT_H, EXPECT_W, b"mono8", EXPECT_STEP, data))
            counts[0] += 1
        crec = _record([("op", b"\x05"), ("compression", b"none"), ("size", struct.pack("<I", len(inner)))],
                       bytes(inner))
        idx = _record([("op", b"\x04"), ("ver", struct.pack("<I", 1)), ("conn", struct.pack("<I", 0)),
                       ("count", struct.pack("<I", 0))], b"")
        chunk_infos.append((pos, counts))
        body += crec + idx
        pos += len(crec) + len(idx)
    index_pos = pos
    tail = bytearray(conn_rec_img + conn_rec_tr)
    for cpos, counts in chunk_infos:
        data = b"".join(struct.pack("<II", c, k) for c, k in sorted(counts.items()))
        tail += _record([("op", b"\x06"), ("ver", struct.pack("<I", 1)), ("chunk_pos", struct.pack("<Q", cpos)),
                         ("start_time", struct.pack("<II", 1, 0)), ("end_time", struct.pack("<II", 2, 0)),
                         ("count", struct.pack("<I", len(counts)))], data)
    hfields = [("op", b"\x03"), ("index_pos", struct.pack("<Q", index_pos)),
               ("conn_count", struct.pack("<I", 2)), ("chunk_count", struct.pack("<I", 5))]
    h = b"".join(_field(k, v) for k, v in hfields)
    pad = 4096 - len(h)
    head = struct.pack("<I", len(h)) + h + struct.pack("<I", pad) + b" " * pad
    assert len(head) == head_len
    bag = MAGIC + head + bytes(body) + bytes(tail)

    hd = parse_bag_head(bag[:8192])
    assert hd["index_pos"] == index_pos and hd["chunk_count"] == 5 and hd["conn_count"] == 2, hd
    conns, chunks = parse_index_tail(bag[index_pos:], index_pos, len(bag))
    assert conns[0]["topic"] == THERMAL_TOPIC and conns[0]["type"] == IMAGE_TYPE
    assert [c["chunk_pos"] for c in chunks] == [c[0] for c in chunk_infos]
    ix = {"seq": "00", "bag": "x.bag", "index_pos": index_pos, "thermal_conn": 0,
          "chunks": [{"chunk_pos": c["chunk_pos"], "conn_counts": {str(k): v for k, v in c["conn_counts"].items()}}
                     for c in chunks]}
    rows = plan_chunks([ix], 1.0)
    assert len(rows) == 5
    for r, want in zip(rows, frames):
        buf = bag[r[3]:r[4] + 1]
        img, t, nthermal, nmsg = first_thermal_frame(buf, 0)
        assert bytes(img["data"]) == want and nthermal == 2 and nmsg == 3
    for i, (r, want) in enumerate(zip(rows, selected)):
        img, t, k, nthermal, nmsg, st, skipped = select_frame(bag[r[3]:r[4] + 1], 0)
        assert bytes(img["data"]) == want and k == (1 if i == 1 else 0) and len(skipped) == k
    # Negative cases.
    try:
        first_thermal_frame(bag[rows[0][3]:rows[0][4] - 5], 0)
        raise AssertionError("range with truncated index record accepted")
    except BagError:
        pass
    try:
        first_thermal_frame(bag[rows[0][3]:rows[1][4] + 1], 0)
        raise AssertionError("range spanning two chunks accepted")
    except BagError:
        pass
    bad = bytearray(bag[rows[0][3]:rows[0][4] + 1])
    try:
        first_thermal_frame(bytes(bad[:100]), 0)
        raise AssertionError("truncated chunk accepted")
    except BagError:
        pass
    try:
        img = parse_image(_image_payload(1, EXPECT_H, EXPECT_W, b"mono16", EXPECT_STEP, b"\0" * FRAME_BYTES))
        check_image(img)
        raise AssertionError("mono16 accepted")
    except BagError:
        pass
    try:
        first_thermal_frame(bag[rows[0][3] + 1:rows[0][4] + 1], 0)
        raise AssertionError("misaligned chunk accepted")
    except BagError:
        pass
    print("self-test ok: synthetic bag with 5 chunks, %d frames round-tripped, FFC frame skipped" % len(frames))


# ---------------------------------------------------------------- CLI

def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("self-test")
    p = sub.add_parser("header")
    p.add_argument("--file", required=True)
    p = sub.add_parser("index")
    p.add_argument("--head", required=True)
    p.add_argument("--tail", required=True)
    p.add_argument("--size", type=int, required=True)
    p.add_argument("--seq", required=True)
    p.add_argument("--bag", required=True)
    p.add_argument("--out", required=True)
    p = sub.add_parser("plan")
    p.add_argument("--indexes", nargs="+", required=True)
    p.add_argument("--stride", type=float, required=True)
    p.add_argument("--out", required=True)
    p = sub.add_parser("check-chunk")
    p.add_argument("--file", required=True)
    p.add_argument("--conn", type=int, required=True)
    p.add_argument("--size", type=int, required=True)
    a = ap.parse_args()

    if a.cmd == "self-test":
        self_test()
    elif a.cmd == "header":
        with open(a.file, "rb") as f:
            print(json.dumps(parse_bag_head(f.read())))
    elif a.cmd == "index":
        with open(a.head, "rb") as f:
            hd = parse_bag_head(f.read())
        with open(a.tail, "rb") as f:
            tail = f.read()
        conns, chunks = parse_index_tail(tail, hd["index_pos"], a.size)
        if len(conns) != hd["conn_count"]:
            raise BagError("conn records %d != conn_count %d" % (len(conns), hd["conn_count"]))
        if len(chunks) != hd["chunk_count"]:
            raise BagError("chunk infos %d != chunk_count %d" % (len(chunks), hd["chunk_count"]))
        thermal = [c for c in conns.values() if c["topic"] == THERMAL_TOPIC]
        if len(thermal) != 1 or thermal[0]["type"] != IMAGE_TYPE:
            raise BagError("expected exactly one %s connection of type %s, got %r"
                           % (THERMAL_TOPIC, IMAGE_TYPE, list(conns.values())))
        prev = hd["header_record_end"] - 1
        for c in chunks:
            if c["chunk_pos"] <= prev or c["chunk_pos"] >= hd["index_pos"]:
                raise BagError("chunk_pos out of order or out of range")
            prev = c["chunk_pos"]
        tconn = thermal[0]["conn"]
        out = {
            "seq": a.seq, "bag": a.bag, "size": a.size,
            "index_pos": hd["index_pos"], "chunk_count": hd["chunk_count"],
            "connections": sorted(conns.values(), key=lambda c: c["conn"]),
            "thermal_conn": tconn,
            "thermal_messages": sum(c["conn_counts"].get(tconn, 0) for c in chunks),
            "chunks": [{"chunk_pos": c["chunk_pos"], "start": c["start"], "end": c["end"],
                        "conn_counts": {str(k): v for k, v in sorted(c["conn_counts"].items())}}
                       for c in chunks],
        }
        with open(a.out, "w") as f:
            json.dump(out, f)
        print("index ok seq=%s bag=%s chunks=%d thermal_conn=%d thermal_msgs=%d index_pos=%d"
              % (a.seq, a.bag, hd["chunk_count"], tconn, out["thermal_messages"], hd["index_pos"]))
    elif a.cmd == "plan":
        indexes = []
        for p in a.indexes:
            with open(p) as f:
                indexes.append(json.load(f))
        rows = plan_chunks(indexes, a.stride)
        with open(a.out, "w") as f:
            f.write("seq\tbag\tchunk_index\tstart\tend\tthermal_conn\n")
            for r in rows:
                f.write("%s\t%s\t%d\t%d\t%d\t%d\n" % r)
        print("plan rows=%d bytes=%d" % (len(rows), sum(r[4] - r[3] + 1 for r in rows)))
    elif a.cmd == "check-chunk":
        with open(a.file, "rb") as f:
            buf = f.read()
        if len(buf) != a.size:
            raise BagError("range length %d != expected %d" % (len(buf), a.size))
        img, t, nthermal, nmsg = first_thermal_frame(buf, a.conn)
        print("chunk ok thermal_msgs=%d msgs=%d seq=%d" % (nthermal, nmsg, img["seq"]))


if __name__ == "__main__":
    try:
        main()
    except BagError as e:
        sys.exit("FATAL: %s" % e)
