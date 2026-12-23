#!/usr/bin/env python3
"""Walk tar headers of FDM-gcodes shards with HTTP byte ranges (via curl).

Documentation/regeneration tool for tar_members.tsv (run by discover.sh, not by
download.sh). For every shard given, it resolves the HF redirect once, then
walks the 512-byte headers, reading a small window per header so that pax
prefix headers and tiny members are served from one request. Output: one TSV
row per regular member (shard, name, data_offset, size, header_offset).
"""
import argparse
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fdm_tar  # noqa: E402

WINDOW = 8192


def resolve(url: str) -> str:
    out = subprocess.run(
        ["curl", "-sS", "-o", "/dev/null", "-w", "%{redirect_url}", "--max-time", "60", url],
        check=True, capture_output=True, text=True).stdout.strip()
    return out or url


def range_get(url: str, start: int, end: int) -> bytes:
    for attempt in range(6):
        p = subprocess.run(
            ["curl", "-sSf", "--max-time", "60", "-r", f"{start}-{end}", url],
            capture_output=True)
        if p.returncode == 0 and len(p.stdout) == end - start + 1:
            return p.stdout
        sys.stderr.write(f"retry {attempt} range {start}-{end} rc={p.returncode} len={len(p.stdout)}\n")
    raise SystemExit(f"FATAL: range {start}-{end} failed for {url}")


class Reader:
    def __init__(self, url: str, total: int):
        self.url = url
        self.total = total
        self.buf_off = -1
        self.buf = b""
        self.requests = 0

    def __call__(self, off: int, length: int) -> bytes:
        if self.buf_off <= off and off + length <= self.buf_off + len(self.buf):
            s = off - self.buf_off
            return self.buf[s:s + length]
        end = min(self.total - 1, off + max(length, WINDOW) - 1)
        self.buf = range_get(self.url, off, end)
        self.buf_off = off
        self.requests += 1
        return self.buf[:length]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True, help="HF resolve base URL incl. pinned sha")
    ap.add_argument("--shard", action="append", required=True, help="name=size")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    with open(args.out, "w") as fo:
        fo.write("shard\tmember\tdata_offset\tsize\theader_offset\n")
        for spec in args.shard:
            name, size = spec.split("=")
            size = int(size)
            url = resolve(f"{args.base}/data/{name}")
            rd = Reader(url, size)
            n = 0
            for member, data_off, msize, hoff in fdm_tar.walk(rd, size):
                fo.write(f"{name}\t{member}\t{data_off}\t{msize}\t{hoff}\n")
                n += 1
            fo.flush()
            sys.stderr.write(f"{name}: members={n} requests={rd.requests}\n")


if __name__ == "__main__":
    main()
