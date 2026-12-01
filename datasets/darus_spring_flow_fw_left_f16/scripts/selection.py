#!/usr/bin/env python3
"""Deterministic frame selection from the central directory of train_flow_FW_left.zip.

Usage: python3 selection.py <cd.bin>  -> TSV on stdout (the sources.tsv layout)

Rule:
  * members must all match spring/train/<SSSS>/flow_FW_left/flow_FW_left_<NNNN>.flo5
    (4963 members, 37 scenes); anything else in the archive is fatal;
  * each scene's frame ids must be contiguous from 0001;
  * scenes are sorted by id and the scene at index k*37//25 is taken for
    k = 0..24 (25 scenes; the cap comes from the 1 GB output limit, one frame
    is 33,177,600 bytes);
  * the frame is the middle of the scene: element len//2 of its sorted ids.
"""
from __future__ import annotations

import collections
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import spring_zip  # noqa: E402

N_SCENES = 25
EXPECTED_MEMBERS = 4963
EXPECTED_SCENE_COUNT = 37
MEMBER_RE = re.compile(r"spring/train/(\d{4})/flow_FW_left/flow_FW_left_(\d{4})\.flo5")
HEADER = ["scene_id", "frame_id", "scene_frame_count", "member_name", "local_header_offset",
          "compressed_size", "uncompressed_size", "crc32"]


def select(cd: bytes) -> list[list[str]]:
    scenes: dict[str, list[tuple]] = collections.defaultdict(list)
    total = 0
    for name, flags, method, crc, csize, usize, off, _nlen in spring_zip.iter_cd(cd):
        total += 1
        m = MEMBER_RE.fullmatch(name)
        if not m:
            raise SystemExit(f"FATAL: unexpected archive member {name!r}")
        if method != 8 or flags & 0x0001:
            raise SystemExit(f"FATAL: member {name!r} method {method} flags {flags:#x}")
        scenes[m.group(1)].append((int(m.group(2)), name, off, csize, usize, crc))
    if total != EXPECTED_MEMBERS or len(scenes) != EXPECTED_SCENE_COUNT:
        raise SystemExit(f"FATAL: {total} members over {len(scenes)} scenes, expected "
                         f"{EXPECTED_MEMBERS} over {EXPECTED_SCENE_COUNT}")
    order = sorted(scenes)
    rows = []
    for k in range(N_SCENES):
        scene = order[k * len(order) // N_SCENES]
        frames = sorted(scenes[scene])
        ids = [f[0] for f in frames]
        if ids != list(range(1, len(ids) + 1)):
            raise SystemExit(f"FATAL: scene {scene} frame ids are not contiguous from 1")
        fid, name, off, csize, usize, crc = frames[len(frames) // 2]
        rows.append([scene, f"{fid:04d}", str(len(frames)), name, str(off), str(csize), str(usize), f"{crc:08x}"])
    return rows


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    rows = select(Path(sys.argv[1]).read_bytes())
    print("\t".join(HEADER))
    for r in rows:
        print("\t".join(r))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
