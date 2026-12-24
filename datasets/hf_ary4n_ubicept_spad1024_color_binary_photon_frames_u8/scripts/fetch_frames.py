#!/usr/bin/env python3
"""Select and fetch evenly spaced binary SPAD frames from the pinned
aRy4n/real-color-SPAD-indoor6 ``data.ubi.h5`` files with HTTP range requests.

Network I/O is done exclusively with the ``curl`` binary (subprocess), so the
user's curl proxy configuration applies; Python only parses what curl fetched.
The 12-16 GB files are never downloaded whole.

Per scene:
  1. HEAD the pinned ``resolve/<rev>/<scene>/data.ubi.h5`` URL; require
     X-Repo-Commit == pinned revision, X-Linked-Size == pinned size and
     X-Linked-ETag == pinned LFS sha256; follow the redirect once to the CDN.
  2. Walk superblock v0 -> /capture_integrated/raw_hdf5 (old-style group);
     read the group's local heap, collect the zero-padded chunk names and sort
     them (chunk ids have gaps where the camera stream skipped chunks).
  3. For j in 0..N-1 take sorted position floor((j + 0.5) * M / N) (centered,
     evenly spaced, content-blind). Look the name up in the v1 B-tree, read
     the object header (layout + 'metadata' JSON attribute) and require
     type_id FramesChunkUInt8, 1024x1024x1x1 uint8, contiguous, no filters,
     num_frames 1, num_integrated_binary_frames 1, cfa_pattern BGGR. If the
     chunk has frame_dropped=true, or its pixels are all zero, advance to the
     next sorted position (at most MAX_ADVANCE steps, never reaching the next
     target position).
  4. Fetch the 1,048,576-byte contiguous data block, require every byte in
     {0,1}, store it as ``<scene>/<chunk>.u8`` and append a record to
     ``<scene>/frames.jsonl`` (position, addresses, sha256, p1, metadata).
Re-runs skip frames already present with a matching sha256.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import spad_h5  # noqa: E402

REPO = "aRy4n/real-color-SPAD-indoor6"
REV = "898c3d3d4fe831eb092a4ff9ae5b327d3e0a3e62"
SCENES = {
    # scene: (size_bytes, lfs sha256)
    "christmasLights0003": (15352420352, "8ec645345441321ecb8079f9e57e8b39d20d6c75c7b674827612949f4ef39a1b"),
    "compositeScene0001": (15023998976, "972d3910c779b8fd22263527d0c7206936a0227395940d010cf647e65121b23a"),
    "dieDrop0001": (15362948208, "9beb47240167ac817371ca547f7fef9b2abe4aa1bf02a35e034a75a7e002acbe"),
    "dieDrop0002": (14937669920, "76c10ca69136d6be706ab36177dbe519bca26c6caac0bae652c011ba58d78e73"),
    "helmet0001": (15862962296, "2f228f4e174075fa6fec86246fc223bb21a1d38486ef5a13b98fd87b45338c5b"),
    "helmet0002": (12380813704, "67b57d63d4fb96ac203e42aa462bfa084b43e95c7a95015a5074051145039fd2"),
}
GROUP_PATH = "/capture_integrated/raw_hdf5"
FRAME_BYTES = 1024 * 1024
MAX_ADVANCE = 8
MIN_NAMES = 1000  # every pinned file has 11,761-15,069 chunks
CURL_BASE = ["curl", "-sS", "-f", "--retry", "10", "--retry-delay", "5", "--retry-all-errors",
             "--connect-timeout", "30", "--speed-limit", "1024", "--speed-time", "120"]


def log(msg: str) -> None:
    print(time.strftime("%H:%M:%S"), msg, flush=True)


def resolve_url(scene: str) -> str:
    return f"https://huggingface.co/datasets/{REPO}/resolve/{REV}/{scene}/data.ubi.h5"


class Remote:
    def __init__(self, scene: str):
        self.scene = scene
        self.size, self.sha = SCENES[scene]
        self.cdn = ""
        self.requests = 0
        self.bytes = 0
        self.refresh()

    def refresh(self) -> None:
        for attempt in range(6):
            p = subprocess.run(CURL_BASE + ["-I", resolve_url(self.scene)], capture_output=True, text=True)
            if p.returncode == 0:
                break
            time.sleep(10 * (attempt + 1))
        else:
            raise SystemExit(f"HEAD failed for {self.scene}: {p.stderr.strip()}")
        hdr = {}
        for line in p.stdout.splitlines():
            if ":" in line:
                k, v = line.split(":", 1)
                hdr[k.strip().lower()] = v.strip()
        commit = hdr.get("x-repo-commit", "")
        size = int(hdr.get("x-linked-size", "-1"))
        etag = hdr.get("x-linked-etag", "").strip('"')
        loc = hdr.get("location", "")
        if commit != REV or size != self.size or etag != self.sha or not loc.startswith("https://"):
            raise SystemExit(f"{self.scene}: pinned object mismatch commit={commit} size={size} etag={etag}")
        self.cdn = loc

    def fetch(self, off: int, n: int, dest: Path | None = None) -> bytes:
        rng = f"{off}-{off + n - 1}"
        for attempt in range(4):
            cmd = CURL_BASE + ["-r", rng, self.cdn]
            if dest is not None:
                cmd += ["-o", str(dest)]
            p = subprocess.run(cmd, capture_output=True)
            if p.returncode == 0:
                data = dest.read_bytes() if dest is not None else p.stdout
                if len(data) == n:
                    self.requests += 1
                    self.bytes += n
                    return data
            log(f"  range {rng} attempt {attempt} failed (rc={p.returncode}); refreshing CDN URL")
            time.sleep(5 * (attempt + 1))
            self.refresh()
        raise SystemExit(f"{self.scene}: range {rng} failed repeatedly")


def check_chunk(info: dict, md: dict, name: str) -> None:
    pm = md.get("polycam_metadata", {})
    problems = []
    if md.get("type_id") != "FramesChunkUInt8":
        problems.append(f"type_id={md.get('type_id')}")
    if (md.get("height"), md.get("width"), md.get("num_frames"), md.get("num_channels")) != (1024, 1024, 1, 1):
        problems.append("geometry")
    if md.get("cfa_pattern") != "BGGR":
        problems.append(f"cfa={md.get('cfa_pattern')}")
    if pm.get("num_integrated_binary_frames") != 1:
        problems.append(f"integrated={pm.get('num_integrated_binary_frames')}")
    if int(md.get("id", -1)) != int(name):
        problems.append(f"id={md.get('id')}")
    if info.get("dims") != [1024, 1024, 1, 1]:
        problems.append(f"dims={info.get('dims')}")
    dt = info.get("dtype", {})
    if dt.get("class") != 0 or dt.get("size") != 1 or dt.get("signed"):
        problems.append(f"dtype={dt}")
    if info.get("filters"):
        problems.append("filter pipeline present")
    if info.get("data_size") not in (FRAME_BYTES, None):
        problems.append(f"data_size={info.get('data_size')}")
    if problems:
        raise SystemExit(f"chunk {name}: unexpected structure: {', '.join(problems)}")


def load_records(path: Path) -> dict:
    recs = {}
    if path.exists():
        for line in path.read_text().splitlines():
            if line.strip():
                r = json.loads(line)
                recs[r["target_index"]] = r
    return recs


def do_scene(scene: str, out: Path, per_scene: int, remote=None) -> None:
    sdir = out / scene
    sdir.mkdir(parents=True, exist_ok=True)
    rec_path = sdir / "frames.jsonl"
    done = load_records(rec_path)
    if len(done) >= per_scene and all(
            (sdir / f"{r['chunk']}.u8").exists() for r in done.values()):
        ok = all(hashlib.sha256((sdir / f"{r['chunk']}.u8").read_bytes()).hexdigest() == r["sha256"]
                 for r in done.values())
        if ok:
            log(f"{scene}: {len(done)} frames already present")
            return
    rem = remote if remote is not None else Remote(scene)
    cache = spad_h5.BlockCache(rem.fetch, 65536, rem.size)
    f = spad_h5.H5File(cache)
    if f.eof != rem.size:
        raise SystemExit(f"{scene}: superblock EOF {f.eof} != pinned size {rem.size}")
    g = f.resolve(GROUP_PATH)
    _bt, hp = f.group_tables(g)
    heap = f.local_heap(hp)
    names = sorted(set(m.decode() for m in re.findall(rb"(?<=\x00)(\d{6})(?=\x00)", heap)))
    m = len(names)
    if m < MIN_NAMES:
        raise SystemExit(f"{scene}: only {m} chunk names in group heap")
    log(f"{scene}: {m} chunk names ({names[0]}..{names[-1]})")
    targets = [((j * 2 + 1) * m) // (2 * per_scene) for j in range(per_scene)]
    with rec_path.open("a") as rf:
        for j, pos in enumerate(targets):
            if j in done:
                fp = sdir / f"{done[j]['chunk']}.u8"
                if fp.exists() and hashlib.sha256(fp.read_bytes()).hexdigest() == done[j]["sha256"]:
                    continue
            limit = targets[j + 1] if j + 1 < per_scene else m
            skipped = []
            chosen = None
            for step in range(MAX_ADVANCE + 1):
                p = pos + step
                if p >= limit:
                    break
                name = names[p]
                obj = f.lookup(g, name)
                if obj is None:
                    skipped.append({"chunk": name, "reason": "not_in_btree"})
                    continue
                info = f.dataset_info(obj)
                md = spad_h5.parse_metadata_attr(info)
                check_chunk(info, md, name)
                pm = md["polycam_metadata"]
                if pm.get("frame_dropped"):
                    skipped.append({"chunk": name, "reason": "frame_dropped"})
                    continue
                part = sdir / f"{name}.u8.part"
                data = rem.fetch(info["data_addr"], FRAME_BYTES, part)
                if data.translate(None, b"\x00\x01"):
                    raise SystemExit(f"{scene}/{name}: byte outside {{0,1}} in binary frame")
                ones = data.count(1)
                if ones == 0:
                    part.unlink()
                    skipped.append({"chunk": name, "reason": "all_zero"})
                    continue
                part.rename(sdir / f"{name}.u8")
                chosen = {
                    "scene": scene, "target_index": j, "target_position": pos, "position": p,
                    "chunk": name, "names_in_group": m, "object_header": obj,
                    "data_addr": info["data_addr"], "data_size": FRAME_BYTES,
                    "sha256": hashlib.sha256(data).hexdigest(), "ones": ones,
                    "p1": round(ones / FRAME_BYTES, 6), "skipped": skipped,
                    "timestamp": pm.get("timestamp"), "exposure_length_ns": pm.get("exposure_length_ns"),
                    "device": pm.get("device_info"), "cfa_pattern": md.get("cfa_pattern"),
                    "type_id": md.get("type_id"), "end_of_stream": md.get("end_of_stream"),
                }
                break
            if chosen is None:
                raise SystemExit(f"{scene}: no valid frame near target {j} (position {pos}); skipped={skipped}")
            rf.write(json.dumps(chosen) + "\n")
            rf.flush()
            log(f"{scene}: target {j + 1}/{per_scene} chunk {chosen['chunk']} p1={chosen['p1']:.4f}"
                f" skipped={len(skipped)} requests={rem.requests}")
    log(f"{scene}: done, {rem.requests} range requests, {rem.bytes} bytes")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--per-scene", type=int, default=50)
    ap.add_argument("--scenes", default=",".join(SCENES))
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    for scene in a.scenes.split(","):
        if scene not in SCENES:
            raise SystemExit(f"unknown scene {scene}")
        do_scene(scene, out, a.per_scene)
    return 0


if __name__ == "__main__":
    sys.exit(main())
