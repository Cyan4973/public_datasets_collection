#!/usr/bin/env python3
"""Payload validation for download.sh (and the inventory check in build.sh).

Modes:
  inventory <bags.tsv>                      sanity-check the pinned table
  api <bags.tsv> <api.json> <revision>      HF API listing: revision sha, cc-by-4.0, sizes, LFS sha256
  card <README.md>                          dataset card front matter carries 'license: cc-by-4.0'
  file <bags.tsv> <bag_id> <path>           exact size, SHA-256 == pinned LFS oid, ROS bag V2.0 structure,
                                            /dvs/events connection, every chunk uncompressed
  summary <bags.tsv> <download_dir>         write download_inventory.json
"""
from __future__ import annotations

import csv
import hashlib
import json
import os
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import rosbag1  # noqa: E402
from common import EVENTS_MD5, EVENTS_TOPIC, EVENTS_TYPE, load_bags  # noqa: E402


def fail(msg: str) -> None:
    print(f"FATAL: {msg}", file=sys.stderr)
    sys.exit(1)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(16 << 20)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def check_structure(bag: dict, path: Path) -> dict:
    size = path.stat().st_size
    with open(path, "rb") as f:
        hdr = rosbag1.read_bag_header(f)
        if hdr["index_pos"] != bag["index_pos"] or hdr["conn_count"] != bag["conn_count"] or hdr["chunk_count"] != bag["chunk_count"]:
            raise rosbag1.BagError(f"bag header {hdr} differs from pinned table")
        idx = rosbag1.read_index_section(f, hdr, size)
        ev = [c for c in idx["conns"].values() if c["topic"] == EVENTS_TOPIC]
        if len(ev) != 1:
            raise rosbag1.BagError(f"expected exactly one {EVENTS_TOPIC} connection, found {len(ev)}")
        ev = ev[0]
        if ev["type"] != EVENTS_TYPE or ev["md5sum"] != EVENTS_MD5:
            raise rosbag1.BagError(f"{EVENTS_TOPIC} has type {ev['type']} md5 {ev['md5sum']}")
        n_msgs = sum(c["per_conn"].get(ev["conn"], 0) for c in idx["chunks"])
        if n_msgs != bag["event_msgs"]:
            raise rosbag1.BagError(f"{n_msgs} {EVENTS_TOPIC} messages, pinned {bag['event_msgs']}")
        # Every chunk record: op 5, compression none, size == data length.
        for c in sorted(idx["chunks"], key=lambda c: c["chunk_pos"]):
            f.seek(c["chunk_pos"])
            (hlen,) = struct.unpack("<I", f.read(4))
            fields = rosbag1.parse_header(f.read(hlen))
            (dlen,) = struct.unpack("<I", f.read(4))
            if rosbag1.op_of(fields) != rosbag1.OP_CHUNK:
                raise rosbag1.BagError(f"chunk_pos {c['chunk_pos']} is not a chunk record")
            if fields.get(b"compression") != b"none":
                raise rosbag1.BagError(f"chunk at {c['chunk_pos']} compression={fields.get(b'compression')!r}")
            if rosbag1.u32(fields, b"size") != dlen or c["chunk_pos"] + 8 + hlen + dlen > hdr["index_pos"]:
                raise rosbag1.BagError(f"chunk at {c['chunk_pos']} has inconsistent size")
    return {"events_conn": ev["conn"], "event_msgs": n_msgs, "chunks": len(idx["chunks"])}


def main() -> int:
    mode = sys.argv[1]
    if mode == "inventory":
        bags = load_bags(sys.argv[2])
        if len(bags) != 3 or len({b["bag_id"] for b in bags}) != 3:
            fail("bags.tsv must pin exactly 3 distinct bags")
        for b in bags:
            if len(b["lfs_sha256"]) != 64 or b["size_bytes"] <= b["index_pos"]:
                fail(f"bad pin for {b['bag_id']}")
        print(f"inventory ok: {len(bags)} bags, {sum(b['size_bytes'] for b in bags)} bytes")
    elif mode == "api":
        bags = load_bags(sys.argv[2])
        doc = json.loads(Path(sys.argv[3]).read_text(encoding="utf-8"))
        rev = sys.argv[4]
        if doc.get("sha") != rev:
            fail(f"API revision {doc.get('sha')} != pinned {rev}")
        if (doc.get("cardData") or {}).get("license") != "cc-by-4.0":
            fail(f"API cardData.license is {(doc.get('cardData') or {}).get('license')!r}, expected 'cc-by-4.0'")
        sib = {s["rfilename"]: s for s in doc.get("siblings", [])}
        for b in bags:
            s = sib.get(b["repo_path"])
            if s is None:
                fail(f"{b['repo_path']} missing from API listing")
            if s.get("size") != b["size_bytes"] or (s.get("lfs") or {}).get("sha256") != b["lfs_sha256"]:
                fail(f"{b['repo_path']} size/sha256 in API differ from pinned table")
        print(f"api ok: revision {rev}, license cc-by-4.0, {len(bags)} bags match")
    elif mode == "card":
        text = Path(sys.argv[2]).read_text(encoding="utf-8", errors="replace")
        if not text.startswith("---") or "\nlicense: cc-by-4.0\n" not in text.split("\n---", 2)[0] + "\n":
            fail("dataset card front matter does not carry 'license: cc-by-4.0'")
        if "DAVIS346" not in text:
            fail("dataset card does not mention DAVIS346")
        print("card ok: license: cc-by-4.0")
    elif mode == "file":
        bags = {b["bag_id"]: b for b in load_bags(sys.argv[2])}
        bag = bags[sys.argv[3]]
        path = Path(sys.argv[4])
        size = path.stat().st_size
        if size != bag["size_bytes"]:
            fail(f"{path}: size {size} != pinned {bag['size_bytes']}")
        digest = sha256_file(path)
        if digest != bag["lfs_sha256"]:
            fail(f"{path}: sha256 {digest} != pinned {bag['lfs_sha256']}")
        try:
            info = check_structure(bag, path)
        except (rosbag1.BagError, KeyError, struct.error) as exc:
            fail(f"{path}: invalid ROS bag: {exc}")
        print(f"file ok: {bag['bag_id']} size={size} sha256={digest} {info}")
    elif mode == "summary":
        bags = load_bags(sys.argv[2])
        ddir = Path(sys.argv[3])
        inv = []
        for b in bags:
            p = ddir / f"{b['bag_id']}.bag"
            inv.append({"bag_id": b["bag_id"], "repo_path": b["repo_path"], "local_path": str(p.name),
                        "size_bytes": p.stat().st_size, "sha256": b["lfs_sha256"]})
        (ddir / "download_inventory.json").write_text(json.dumps(inv, indent=1) + "\n", encoding="utf-8")
        print(f"summary: {len(inv)} bags, {sum(i['size_bytes'] for i in inv)} bytes")
    else:
        fail(f"unknown mode {mode}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
