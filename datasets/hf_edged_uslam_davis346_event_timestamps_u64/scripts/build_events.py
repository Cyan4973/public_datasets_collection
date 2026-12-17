#!/usr/bin/env python3
"""Decode /dvs/events dvs_msgs/EventArray messages of the pinned bags into one
raw little-endian uint64 sample per message (event timestamps in ns, ROS
Time.to_nsec() = secs * 1e9 + nsecs), in stored event order.

Sequential walk of the bag body (rosbag1.iter_chunk_messages): every chunk must
be uncompressed; messages of other topics are skipped unread.
"""
from __future__ import annotations

import argparse
import array
import collections
import hashlib
import json
import shutil
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import rosbag1  # noqa: E402
from common import (  # noqa: E402
    DATASET_ID, EPOCH_NS_MAX, EPOCH_NS_MIN, EVENTS_MD5, EVENTS_TOPIC, EVENTS_TYPE,
    MIN_EVENTS, SENSOR_HEIGHT, SENSOR_WIDTH, SERIES_ID, load_bags,
)

NS = 1_000_000_000


def decode_ts(data, offset: int) -> array.array:
    pairs = list(struct.iter_unpack("<4xII1x", data[offset:]))
    if pairs and max(ns for _s, ns in pairs) >= NS:
        raise ValueError("event ts.nsecs >= 1e9 (not a normalized ROS time)")
    vals = array.array("Q")
    vals.extend(s * NS + ns for s, ns in pairs)
    return vals


def sample_stats(vals: array.array) -> dict:
    back = ties = 0
    max_back = 0
    max_gap = 0
    prev = vals[0]
    for v in vals[1:] if len(vals) > 1 else ():
        if v < prev:
            back += 1
            max_back = max(max_back, prev - v)
        elif v == prev:
            ties += 1
        else:
            max_gap = max(max_gap, v - prev)
        prev = v
    residues = collections.Counter(v % 1000 for v in vals)
    return {
        "first_ns": vals[0], "last_ns": vals[-1], "min": min(vals), "max": max(vals),
        "backsteps": back, "max_backstep_ns": max_back, "equal_steps": ties,
        "max_forward_gap_ns": max_gap, "distinct_values": len(set(vals)),
        "subus_residues": {str(k): c for k, c in sorted(residues.items())},
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--bags", required=True)
    ap.add_argument("--download-dir", required=True)
    ap.add_argument("--data-root", required=True)
    args = ap.parse_args()

    data_root = Path(args.data_root)
    ddir = Path(args.download_dir)
    out_root = data_root / "samples" / DATASET_ID
    series_dir = out_root / SERIES_ID
    index_dir = data_root / "index" / DATASET_ID
    filt_dir = data_root / "filtered" / DATASET_ID
    if out_root.exists():
        shutil.rmtree(out_root)
    series_dir.mkdir(parents=True)
    index_dir.mkdir(parents=True, exist_ok=True)
    filt_dir.mkdir(parents=True, exist_ok=True)

    rows = []
    bag_stats = []
    for bag in load_bags(args.bags):
        path = ddir / f"{bag['bag_id']}.bag"
        size = path.stat().st_size
        if size != bag["size_bytes"]:
            raise SystemExit(f"FATAL: {path} size {size} != pinned {bag['size_bytes']}")
        bdir = series_dir / bag["bag_id"]
        bdir.mkdir()
        st = collections.Counter()
        residues_bag = collections.Counter()
        seqs = set()
        with open(path, "rb") as f:
            hdr = rosbag1.read_bag_header(f)
            idx = rosbag1.read_index_section(f, hdr, size)
            ev = [c for c in idx["conns"].values() if c["topic"] == EVENTS_TOPIC]
            if len(ev) != 1 or ev[0]["type"] != EVENTS_TYPE or ev[0]["md5sum"] != EVENTS_MD5:
                raise SystemExit(f"FATAL: {path}: bad {EVENTS_TOPIC} connection {ev}")
            ev_conn = ev[0]["conn"]
            chunk_stats: dict = {}
            msg_index = -1
            for item in rosbag1.iter_chunk_messages(f, hdr, hdr["index_pos"], chunk_stats):
                if item[0] == "conn":
                    c = item[1]
                    if c["conn"] == ev_conn and (c["topic"] != EVENTS_TOPIC or c["md5sum"] != EVENTS_MD5):
                        raise SystemExit(f"FATAL: {path}: in-chunk connection {ev_conn} disagrees with index")
                    continue
                _, conn, recv_ns, data, chunk_pos = item
                if conn != ev_conn:
                    continue
                msg_index += 1
                h, off = rosbag1.parse_event_array_header(data)
                if h["height"] != SENSOR_HEIGHT or h["width"] != SENSOR_WIDTH:
                    raise SystemExit(f"FATAL: {path} msg {msg_index}: sensor {h['width']}x{h['height']}")
                if h["seq"] in seqs:
                    raise SystemExit(f"FATAL: {path}: duplicate header seq {h['seq']}")
                seqs.add(h["seq"])
                st["messages"] += 1
                st["events_all"] += h["n"]
                if h["n"] < MIN_EVENTS:
                    st["skipped_small_messages"] += 1
                    st["skipped_small_events"] += h["n"]
                    continue
                vals = decode_ts(data, off)
                s = sample_stats(vals)
                if s["min"] < EPOCH_NS_MIN or s["max"] > EPOCH_NS_MAX:
                    raise SystemExit(f"FATAL: {path} msg {msg_index}: timestamp outside Unix-epoch 2023-2027 window")
                raw = vals.tobytes()  # host order; checked little-endian below
                name = f"{msg_index:05d}_seq{h['seq']:06d}.bin"
                (bdir / name).write_bytes(raw)
                residues_bag.update({int(k): v for k, v in s["subus_residues"].items()})
                st["samples"] += 1
                st["events_kept"] += len(vals)
                st["backsteps"] += s["backsteps"]
                st["equal_steps"] += s["equal_steps"]
                rows.append({
                    "dataset_id": DATASET_ID,
                    "series_id": SERIES_ID,
                    "sample_path": str((bdir / name).relative_to(data_root)),
                    "numeric_kind": "uint",
                    "bit_width": 64,
                    "endianness": "little",
                    "element_size_bytes": 8,
                    "sample_size_bytes": len(raw),
                    "value_count": len(vals),
                    "bag_id": bag["bag_id"],
                    "bag_repo_path": bag["repo_path"],
                    "condition": bag["condition"],
                    "event_msg_index": msg_index,
                    "header_seq": h["seq"],
                    "header_stamp_ns": h["stamp_ns"],
                    "bag_receive_time_ns": recv_ns,
                    "chunk_pos": chunk_pos,
                    **s,
                    "sha256": hashlib.sha256(raw).hexdigest(),
                })
        if st["messages"] != bag["event_msgs"]:
            raise SystemExit(f"FATAL: {path}: walked {st['messages']} event messages, pinned {bag['event_msgs']}")
        if chunk_stats.get("chunks") != bag["chunk_count"]:
            raise SystemExit(f"FATAL: {path}: walked {chunk_stats.get('chunks')} chunks, pinned {bag['chunk_count']}")
        bs = {"bag_id": bag["bag_id"], **dict(st), "chunks": chunk_stats.get("chunks"),
              "subus_residues": {str(k): v for k, v in sorted(residues_bag.items())}}
        bag_stats.append(bs)
        print(json.dumps(bs))

    if sys.byteorder != "little":
        raise SystemExit("FATAL: build must run on a little-endian host (array.tobytes is host order)")
    with open(index_dir / "samples.jsonl", "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    total_values = sum(r["value_count"] for r in rows)
    total_bytes = sum(r["sample_size_bytes"] for r in rows)
    vc = sorted(r["value_count"] for r in rows)
    summary = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "samples": len(rows),
               "total_values": total_values, "total_bytes": total_bytes,
               "median_values": vc[len(vc) // 2] if vc else 0, "min_values": vc[0] if vc else 0,
               "max_values": vc[-1] if vc else 0, "bags": bag_stats}
    (filt_dir / "ingest_stats.json").write_text(json.dumps(summary, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "bags"}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
