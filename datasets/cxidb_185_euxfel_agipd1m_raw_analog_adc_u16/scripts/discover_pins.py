#!/usr/bin/env python3
"""Author-time resolver for scripts/pins.tsv (not run by download/build/verify).

It documents how the pinned byte ranges were found, and can re-derive them:

1. Fetch the nine run listings https://cxidb.org/data/185/raw/r<NNNN>/ and keep
   only RAW-R<run>-AGIPD<mm>-S<seq>.h5 names (DA01/DA03/MCTRL files dropped).
2. Apply the fixed selection rule (``select``): for every (run, module) one
   sequence file, one 32-frame chunk, and 8 frames of that chunk 4 apart.
3. HEAD each file for its Content-Length, then resolve the HDF5 structure
   through ``agipd_h5.locate`` over a lazily fetching RangeView (16 KiB aligned
   curl range blocks cached under --cache).  Every byte range h5lite actually
   reads is recorded; adjacent reads are merged into the 'meta' pins.
4. Write one 'meta' row per merged range (offset, length, SHA-256) and one
   'frame' row per selected analog plane (offset, 131,072 bytes, cellId,
   trainId, pulseId).  Frame SHA-256s are not pre-pinned (that would mean
   downloading the payload at author time); download.sh records them.

Usage: discover_pins.py --cache DIR --out pins.tsv [--limit N]
Network I/O uses curl only.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import re
import subprocess
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import agipd_h5  # noqa: E402

BASE = "https://cxidb.org/data/185/raw"
RUNS = ["r0079", "r0080", "r0084", "r0085", "r0095", "r0096", "r0097", "r0098", "r0099"]
MODULES = 16
FRAMES_PER_FILE = 8
FRAME_STRIDE = 4
CELL_BLOCKS = 11  # 352 storage cells / 32 frames per chunk
BLOCK = 16384
UA = "openzl-public-datasets-acquisition/1.0"


def curl(args: list[str]) -> bytes:
    for attempt in range(6):
        p = subprocess.run(["curl", "-sS", "--fail", "-L", "--retry", "5", "--retry-delay", "5",
                            "--user-agent", UA, "--max-time", "300", *args], capture_output=True)
        if p.returncode == 0:
            return p.stdout
    raise RuntimeError(f"curl failed: {args} {p.stderr.decode(errors='replace')}")


def content_length(url: str) -> int:
    head = curl(["-I", url]).decode()
    sizes = re.findall(r"(?im)^content-length:\s*(\d+)", head)
    if not sizes:
        raise RuntimeError(f"no content-length for {url}")
    return int(sizes[-1])


def fetch_range(url: str, a: int, b: int, total: int) -> bytes:
    data = curl(["--max-filesize", str(b - a + 1), "-r", f"{a}-{b - 1}", url])
    if len(data) != b - a:
        raise RuntimeError(f"short range {a}-{b} of {url}: {len(data)}")
    return data


class LazyView(agipd_h5.RangeView):
    def __init__(self, url: str, size: int, cache: str, recorder: list):
        super().__init__(size, recorder=recorder)
        self.url, self.cache = url, cache
        os.makedirs(cache, exist_ok=True)

    def _fetch_missing(self, a: int, b: int) -> None:
        start = (a // BLOCK) * BLOCK
        end = min(self.size, -(-b // BLOCK) * BLOCK)
        # never overlap an existing piece
        nxt = [s for s in self._starts if s > a]
        if nxt and nxt[0] < end:
            end = nxt[0]
        prev = [(s, len(d)) for s, d in zip(self._starts, self._data) if s <= a]
        if prev and prev[-1][0] + prev[-1][1] > start:
            start = prev[-1][0] + prev[-1][1]
        fn = os.path.join(self.cache, f"{start}_{end}.bin")
        if os.path.exists(fn) and os.path.getsize(fn) == end - start:
            data = open(fn, "rb").read()
        else:
            data = fetch_range(self.url, start, end, self.size)
            with open(fn + ".tmp", "wb") as fh:
                fh.write(data)
            os.replace(fn + ".tmp", fn)
        self.add(start, data)


def listing(run: str) -> dict[int, list[int]]:
    html = curl([f"{BASE}/{run}/"]).decode(errors="replace")
    names = sorted(set(re.findall(r"RAW-R(\d{4})-AGIPD(\d\d)-S(\d{5})\.h5", html)))
    out: dict[int, list[int]] = {}
    for r, m, s in names:
        if f"r{r}" != run:
            raise RuntimeError(f"foreign file in {run} listing")
        out.setdefault(int(m), []).append(int(s))
    if sorted(out) != list(range(MODULES)):
        raise RuntimeError(f"{run}: modules {sorted(out)}")
    return {m: sorted(v) for m, v in out.items()}


def select(ri: int, m: int, seqs: list[int]) -> tuple[int, float, int, int]:
    """(sequence, train fraction, cell block, first frame offset) for run index ri, module m."""
    usable = seqs[:-1] if len(seqs) > 1 else seqs  # the last sequence of a run is often short
    seq = usable[(5 * m + 3 * ri) % len(usable)]
    frac = (((7 * m + 5 * ri) % 16) + 0.5) / 16.0
    block = (m + 2 * ri) % CELL_BLOCKS
    first_k = (m + ri) % FRAME_STRIDE
    return seq, frac, block, first_k


def merge(intervals: list[tuple[int, int]], gap: int = 65536) -> list[tuple[int, int]]:
    out: list[list[int]] = []
    for a, b in sorted(intervals):
        if out and a <= out[-1][1] + gap:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return [(a, b) for a, b in out]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cache", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()
    out = open(args.out + ".part", "w")
    rows = ["\t".join(["kind", "file", "content_length", "offset", "length", "sha256",
                       "chunk", "k", "frame_index", "cell_id", "train_id", "pulse_id"])]
    done = 0
    for ri, run in enumerate(RUNS):
        mods = listing(run)
        for m in range(MODULES):
            if args.limit and done >= args.limit:
                break
            seq, frac, block, first_k = select(ri, m, mods[m])
            name = f"RAW-R{run[1:]}-AGIPD{m:02d}-S{seq:05d}.h5"
            url = f"{BASE}/{run}/{name}"
            size = content_length(url)
            rec: list[tuple[int, int]] = []
            view = LazyView(url, size, os.path.join(args.cache, name), rec)
            probe = agipd_h5.locate(view, 0)
            n_chunks = probe["n_frames"] // agipd_h5.CHUNK_FRAMES  # complete chunks only
            train_slot = int(frac * (n_chunks // CELL_BLOCKS))
            chunk = min(train_slot * CELL_BLOCKS + block, n_chunks - 1)
            rec.clear()
            info = agipd_h5.locate(view, chunk)
            if info["module"] != m:
                raise RuntimeError(f"{name}: channel module {info['module']}")
            for a, b in merge(rec):
                data = view[a:b]
                rows.append("\t".join(map(str, ["meta", name, size, a, b - a, hashlib.sha256(data).hexdigest(),
                                                "-", "-", "-", "-", "-", "-"])))
            for j in range(FRAMES_PER_FILE):
                k = first_k + FRAME_STRIDE * j
                off = agipd_h5.analog_offset(info["data_addr"], k)
                rows.append("\t".join(map(str, ["frame", name, size, off, agipd_h5.ANALOG_BYTES, "-",
                                                chunk, k, chunk * agipd_h5.CHUNK_FRAMES + k,
                                                info["cellId"][k], info["trainId"][k], info["pulseId"][k]])))
            done += 1
            out.write("\n".join(rows) + "\n")
            out.flush()
            rows = []
            print(f"{name} size={size} n_frames={info['n_frames']} chunk={chunk} cells="
                  f"{[info['cellId'][first_k + FRAME_STRIDE * j] for j in range(FRAMES_PER_FILE)]} "
                  f"train={info['trainId'][first_k]} meta_ranges={len(merge(rec))}", flush=True)
    out.close()
    os.replace(args.out + ".part", args.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
