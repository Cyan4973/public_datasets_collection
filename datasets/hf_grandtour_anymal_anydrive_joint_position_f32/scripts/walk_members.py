#!/usr/bin/env python3
"""Range-only header walk of one GrandTour `anymal_state_actuator.tar`.

Usage: walk_members.py <mission> <tar_url> <tar_size> <out_dir>

Network I/O goes through curl (subprocess, -L each time: the HF resolve URL
redirects to a signed, expiring CDN URL that must never be cached). The tar is
walked header by header with windowed HTTP range GETs; member payloads larger
than the window are skipped, never downloaded.

Writes (atomically) <out_dir>/<mission>.members.tsv (every member: name,
header_start, data_offset, size, typeflag) and <out_dir>/<mission>.targets.json
(for each actuator NN=00..11 the decoded `.zarray` of
anymal_state_actuator/NN_state_joint_position and the byte range of its single
chunk member `0`). A mission whose layout differs from the contract is written
as <mission>.skip.json with the reason instead.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gt_zarr as gz  # noqa: E402

WINDOW = 65536
PREFIX = "anymal_state_actuator/"
UA = "openzl-public-datasets-grandtour-joint-position/1.0"
ACTUATORS = [f"{i:02d}" for i in range(12)]


class RangeReader:
    def __init__(self, url: str, total: int):
        self.url = url
        self.total = total
        self.buf_start = -1
        self.buf = b""
        self.requests = 0

    def read(self, off: int, n: int) -> bytes:
        if off + n > self.total:
            raise gz.DecodeError(f"read past archive end: {off}+{n} > {self.total}")
        if not (self.buf_start >= 0 and off >= self.buf_start and off + n <= self.buf_start + len(self.buf)):
            end = min(self.total, off + max(n, WINDOW)) - 1
            want = end - off + 1
            for attempt in range(6):
                proc = subprocess.run(
                    ["curl", "-fsSL", "--retry", "8", "--retry-delay", "3", "--retry-all-errors",
                     "--connect-timeout", "30", "--max-time", "180", "--user-agent", UA,
                     "-r", f"{off}-{end}", self.url],
                    capture_output=True,
                )
                if proc.returncode == 0 and len(proc.stdout) == want:
                    break
                print(f"range retry {attempt + 1} off={off} rc={proc.returncode} got={len(proc.stdout)} "
                      f"{proc.stderr.decode(errors='replace').strip()[:200]}", file=sys.stderr, flush=True)
                time.sleep(5 * (attempt + 1))
            else:
                raise SystemExit(f"FATAL: range read failed at {off}-{end} of {self.url}")
            self.requests += 1
            self.buf_start, self.buf = off, proc.stdout
        s = off - self.buf_start
        return self.buf[s:s + n]


def atomic_write(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + ".part")
    tmp.write_text(text)
    os.replace(tmp, path)


def main() -> None:
    mission, url, total, out_dir = sys.argv[1], sys.argv[2], int(sys.argv[3]), Path(sys.argv[4])
    out_dir.mkdir(parents=True, exist_ok=True)
    reader = RangeReader(url, total)
    t0 = time.time()
    members = {}
    lines = ["name\theader_start\tdata_offset\tsize\ttypeflag"]
    small = {}
    for m in gz.walk_tar(reader.read, total):
        if m["name"] in members:
            raise SystemExit(f"FATAL: {mission}: duplicate member {m['name']}")
        members[m["name"]] = m
        lines.append(f"{m['name']}\t{m['header_start']}\t{m['data_offset']}\t{m['size']}\t{m['typeflag']}")
        if m["name"].endswith("_state_joint_position/.zarray"):
            small[m["name"]] = reader.read(m["data_offset"], m["size"])
    atomic_write(out_dir / f"{mission}.members.tsv", "\n".join(lines) + "\n")
    targets = []
    try:
        for nn in ACTUATORS:
            arr = f"{PREFIX}{nn}_state_joint_position"
            za, ch = members.get(arr + "/.zarray"), members.get(arr + "/0")
            if za is None or ch is None:
                raise gz.DecodeError(f"missing {arr}/.zarray or {arr}/0")
            meta = json.loads(small[arr + "/.zarray"])
            n, chunk, fill = gz.check_zarray(meta)
            targets.append({
                "mission": mission, "actuator": nn, "array": arr,
                "zarray": meta, "n": n, "chunk": chunk,
                "chunk_member": arr + "/0",
                "chunk_header_start": ch["header_start"],
                "chunk_data_offset": ch["data_offset"],
                "chunk_size": ch["size"],
            })
    except gz.DecodeError as exc:
        atomic_write(out_dir / f"{mission}.skip.json", json.dumps({"mission": mission, "reason": str(exc)}) + "\n")
        print(f"SKIP {mission}: {exc}", flush=True)
        return
    atomic_write(out_dir / f"{mission}.targets.json", json.dumps(targets, indent=1, sort_keys=True) + "\n")
    print(f"walked {mission} members={len(members)} requests={reader.requests} "
          f"seconds={time.time() - t0:.0f}", flush=True)


if __name__ == "__main__":
    main()
