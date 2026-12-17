#!/usr/bin/env python3
"""Independent re-derivation of the event-timestamp samples.

Does NOT import rosbag1.py / common.py / build_events.py. Instead of the
build's sequential body walk, it locates every /dvs/events message through the
trailing index section (chunk-info records) and the per-chunk index-data
records (op 4) that follow each chunk, checks each referenced record is an
op-2 message of the events connection with the indexed receive time, decodes
the EventArray with one whole-message struct.Struct, and compares the result
byte-for-byte with the emitted sample. Then checks index statistics, on-disk
inventory, manifest totals, floors and degeneracy rules.
"""
from __future__ import annotations

import argparse
import collections
import csv
import hashlib
import json
import struct
import sys
import tomllib
from pathlib import Path

DATASET_ID = "hf_edged_uslam_davis346_event_timestamps_u64"
SERIES_ID = "dvs_event_ts_ns_u64"
TOPIC = b"/dvs/events"
MSG_TYPE = b"dvs_msgs/EventArray"
MSG_MD5 = b"5e8beee5a6c107e504c2e78903c224b8"
MIN_EVENTS = 1000
EPOCH_LO = 1_700_000_000_000_000_000
EPOCH_HI = 1_800_000_000_000_000_000
MAX_PRIMARY_BYTES = 1_000_000_000
MIN_DISTINCT_PER_SAMPLE = 100


class VerifyError(Exception):
    pass


def need(cond, msg):
    if not cond:
        raise VerifyError(msg)


def fields_of(buf: bytes) -> dict:
    out, p = {}, 0
    while p < len(buf):
        n = int.from_bytes(buf[p:p + 4], "little")
        kv = buf[p + 4:p + 4 + n]
        need(n > 0 and len(kv) == n, "bad header field")
        k, sep, v = kv.partition(b"=")
        need(sep == b"=", "header field without '='")
        out[k] = v
        p += 4 + n
    return out


def rec_at(f, pos: int, want_data: bool = True):
    f.seek(pos)
    hl = int.from_bytes(f.read(4), "little")
    h = fields_of(f.read(hl))
    dl = int.from_bytes(f.read(4), "little")
    data = f.read(dl) if want_data else None
    return h, data, pos + 8 + hl + dl


def le32(b: bytes) -> int:
    need(len(b) == 4, "expected 4-byte field")
    return int.from_bytes(b, "little")


def le_time(b: bytes) -> int:
    need(len(b) == 8, "expected 8-byte time field")
    return int.from_bytes(b[:4], "little") * 1_000_000_000 + int.from_bytes(b[4:], "little")


def bag_messages(path: Path, size: int):
    """Yield (msg_index, recv_ns, chunk_pos, body bytes) for every events message, in file order."""
    with open(path, "rb") as f:
        need(f.read(13) == b"#ROSBAG V2.0\n", "magic")
        h, _, _ = rec_at(f, 13, want_data=False)
        need(h[b"op"] == b"\x03", "bag header op")
        index_pos = int.from_bytes(h[b"index_pos"], "little")
        pos = index_pos
        conns, chunks = {}, []
        while pos < size:
            h, data, pos = rec_at(f, pos)
            if h[b"op"] == b"\x07":
                ch = fields_of(data)
                conns[le32(h[b"conn"])] = (h[b"topic"], ch.get(b"type"), ch.get(b"md5sum"))
            elif h[b"op"] == b"\x06":
                n = le32(h[b"count"])
                pairs = [struct.unpack_from("<II", data, 8 * i) for i in range(n)]
                chunks.append((int.from_bytes(h[b"chunk_pos"], "little"), dict(pairs)))
            else:
                raise VerifyError(f"unexpected op in index section: {h[b'op']!r}")
        need(pos == size, "index section does not end at EOF")
        ev = [c for c, v in conns.items() if v == (TOPIC, MSG_TYPE, MSG_MD5)]
        need(len(ev) == 1, f"events connection not unique: {conns}")
        ev = ev[0]
        msg_index = 0
        for chunk_pos, per_conn in sorted(chunks):
            ch, cdata, after = rec_at(f, chunk_pos)
            need(ch[b"op"] == b"\x05" and ch[b"compression"] == b"none", f"chunk at {chunk_pos} not an uncompressed chunk")
            need(le32(ch[b"size"]) == len(cdata), "chunk size field")
            entries = []
            p = after
            for _ in range(len(per_conn)):
                ih, idata, p = rec_at(f, p)
                need(ih[b"op"] == b"\x04" and le32(ih[b"ver"]) == 1, f"index data record expected after chunk {chunk_pos}")
                conn, count = le32(ih[b"conn"]), le32(ih[b"count"])
                need(per_conn.get(conn) == count and len(idata) == 12 * count, "index data count mismatch")
                if conn == ev:
                    entries = [struct.unpack_from("<III", idata, 12 * i) for i in range(count)]
            need(len(entries) == per_conn.get(ev, 0), "events index entries missing")
            for secs, nsecs, off in sorted(entries, key=lambda e: e[2]):
                hl = int.from_bytes(cdata[off:off + 4], "little")
                mh = fields_of(cdata[off + 4:off + 4 + hl])
                need(mh[b"op"] == b"\x02" and le32(mh[b"conn"]) == ev, f"index entry at chunk {chunk_pos}+{off} is not an events message")
                recv = le_time(mh[b"time"])
                need(recv == secs * 1_000_000_000 + nsecs, "message time differs from index entry time")
                dl = int.from_bytes(cdata[off + 4 + hl:off + 8 + hl], "little")
                body = cdata[off + 8 + hl:off + 8 + hl + dl]
                need(len(body) == dl, "truncated message body")
                yield msg_index, recv, chunk_pos, body
                msg_index += 1


def decode(body: bytes):
    seq, s, ns, flen = struct.unpack_from("<IIII", body, 0)
    p = 16 + flen
    height, width, n = struct.unpack_from("<III", body, p)
    p += 12
    need(len(body) == p + 13 * n, "EventArray size")
    need((height, width) == (260, 346), "sensor geometry")
    if n == 0:
        return seq, s * 1_000_000_000 + ns, []
    flat = struct.Struct("<" + "4xIIx" * n).unpack_from(body, p)
    need(max(flat[1::2]) < 1_000_000_000, "event ts.nsecs >= 1e9")
    vals = [flat[2 * i] * 1_000_000_000 + flat[2 * i + 1] for i in range(n)]
    return seq, s * 1_000_000_000 + ns, vals


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--bags", required=True)
    ap.add_argument("--download-dir", required=True)
    ap.add_argument("--data-root", required=True)
    a = ap.parse_args()
    root = Path(a.data_root)
    with open(a.bags, newline="", encoding="utf-8") as fh:
        bags = list(csv.DictReader(fh, delimiter="\t"))
    rows = [json.loads(l) for l in (root / "index" / DATASET_ID / "samples.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    by_path = {r["sample_path"]: r for r in rows}
    need(len(by_path) == len(rows), "duplicate sample_path rows")
    seen = set()
    skipped = collections.Counter()
    hashes = set()
    for bag in bags:
        path = Path(a.download_dir) / f"{bag['bag_id']}.bag"
        size = path.stat().st_size
        need(size == int(bag["size_bytes"]), f"{path} size")
        n_msgs = 0
        for mi, recv, cpos, body in bag_messages(path, size):
            n_msgs += 1
            seq, stamp, vals = decode(body)
            if len(vals) < MIN_EVENTS:
                skipped[bag["bag_id"]] += 1
                continue
            rel = f"samples/{DATASET_ID}/{SERIES_ID}/{bag['bag_id']}/{mi:05d}_seq{seq:06d}.bin"
            r = by_path.get(rel)
            need(r is not None, f"missing index row for {rel}")
            raw = struct.pack(f"<{len(vals)}Q", *vals)
            disk = (root / rel).read_bytes()
            need(disk == raw, f"{rel}: bytes differ from re-derived timestamps")
            digest = hashlib.sha256(raw).hexdigest()
            need(digest not in hashes, f"{rel}: duplicate sample content")
            hashes.add(digest)
            diffs = [y - x for x, y in zip(vals, vals[1:])]
            back = [-d for d in diffs if d < 0]
            expect = {
                "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 64,
                "endianness": "little", "element_size_bytes": 8, "sample_size_bytes": len(raw),
                "value_count": len(vals), "bag_id": bag["bag_id"], "bag_repo_path": bag["repo_path"],
                "event_msg_index": mi, "header_seq": seq, "header_stamp_ns": stamp, "bag_receive_time_ns": recv,
                "chunk_pos": cpos, "first_ns": vals[0], "last_ns": vals[-1], "min": min(vals), "max": max(vals),
                "backsteps": len(back), "max_backstep_ns": max(back, default=0),
                "equal_steps": sum(1 for d in diffs if d == 0),
                "max_forward_gap_ns": max((d for d in diffs if d > 0), default=0),
                "distinct_values": len(set(vals)), "sha256": digest,
            }
            for k, v in expect.items():
                need(r.get(k) == v, f"{rel}: index field {k}={r.get(k)!r}, re-derived {v!r}")
            need(EPOCH_LO <= expect["min"] and expect["max"] <= EPOCH_HI, f"{rel}: outside Unix-epoch window")
            need(expect["distinct_values"] >= MIN_DISTINCT_PER_SAMPLE, f"{rel}: degenerate ({expect['distinct_values']} distinct values)")
            seen.add(rel)
        need(n_msgs == int(bag["event_msgs"]), f"{bag['bag_id']}: {n_msgs} events messages, pinned {bag['event_msgs']}")
        print(json.dumps({"bag_id": bag["bag_id"], "event_msgs": n_msgs, "skipped_small": skipped[bag["bag_id"]],
                          "samples": sum(1 for p in seen if f"/{bag['bag_id']}/" in p)}))
    need(seen == set(by_path), f"index rows without a re-derived message: {sorted(set(by_path) - seen)[:5]}")
    on_disk = {str(p.relative_to(root)) for p in (root / "samples" / DATASET_ID).rglob("*") if p.is_file()}
    need(on_disk == seen, f"unexpected files on disk: {sorted(on_disk - seen)[:5]}")

    stats_path = root / "filtered" / DATASET_ID / "ingest_stats.json"
    stats = json.loads(stats_path.read_text(encoding="utf-8"))
    for b in stats["bags"]:
        need(b.get("skipped_small_messages", 0) == skipped[b["bag_id"]], f"{b['bag_id']}: skipped count differs from build")

    total_values = sum(r["value_count"] for r in rows)
    total_bytes = sum(r["sample_size_bytes"] for r in rows)
    vc = sorted(r["value_count"] for r in rows)
    median = vc[len(vc) // 2] if len(vc) % 2 else (vc[len(vc) // 2 - 1] + vc[len(vc) // 2]) / 2
    need(total_values >= 10_000 or total_bytes >= 100_000, "aggregate floor")
    need(median >= 1000, "median sample floor")
    need(total_bytes <= MAX_PRIMARY_BYTES, "primary output above 1 GB cap")
    need(len({r["min"] for r in rows}) > 1, "series is degenerate across samples")

    manifest = tomllib.loads(Path(a.manifest).read_text(encoding="utf-8"))
    prim = [s for s in manifest["series"] if s.get("role") == "primary"]
    need(len(prim) == 1 and prim[0]["id"] == SERIES_ID, "manifest must declare exactly one primary series")
    need(prim[0]["sample_count"] == len(rows), f"manifest sample_count {prim[0]['sample_count']} != realized {len(rows)}")
    need(prim[0]["total_size_bytes"] == total_bytes, f"manifest total_size_bytes {prim[0]['total_size_bytes']} != realized {total_bytes}")
    print(json.dumps({"verified_samples": len(rows), "total_values": total_values, "total_bytes": total_bytes,
                      "median_values": median, "skipped_small_messages": dict(skipped)}))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except VerifyError as exc:
        print(f"VERIFY FAILED: {exc}", file=sys.stderr)
        sys.exit(1)
