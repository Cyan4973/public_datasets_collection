#!/usr/bin/env python3
"""Walk the member headers of one remote POSIX tar shard with 512-byte range GETs.

Discovery helper only (used by discover.sh, not by download/build): it documents
how the pinned member offsets in members.tsv were resolved. Network I/O goes
through curl. Output TSV columns: shard, header_offset, data_offset, size, name.
"""
from __future__ import annotations

import subprocess
import sys

BLOCK = 512


def fetch(url: str, start: int, length: int) -> bytes:
    for attempt in range(6):
        proc = subprocess.run(
            ["curl", "-sSfL", "--retry", "5", "--retry-delay", "2", "--max-time", "60",
             "-r", f"{start}-{start + length - 1}", url],
            capture_output=True,
        )
        if proc.returncode == 0 and len(proc.stdout) == length:
            return proc.stdout
    raise SystemExit(f"range fetch failed at {start}: rc={proc.returncode} len={len(proc.stdout)}")


def parse_header(block: bytes) -> tuple[str, int, bytes]:
    stored = int(block[148:156].strip(b"\0 ").decode() or "0", 8)
    computed = sum(block[:148]) + 8 * 32 + sum(block[156:])
    if stored != computed:
        raise SystemExit(f"tar header checksum mismatch stored={stored} computed={computed}")
    name = block[:100].split(b"\0", 1)[0].decode("utf-8")
    raw = block[124:136]
    if raw[0] & 0x80:
        raise SystemExit("base-256 size field not expected")
    size = int(raw.strip(b"\0 ").decode(), 8)
    return name, size, block[156:157]


def main() -> None:
    shard, url, total = sys.argv[1], sys.argv[2], int(sys.argv[3])
    off = 0
    while off + BLOCK <= total:
        block = fetch(url, off, BLOCK)
        if block == b"\0" * BLOCK:
            break
        name, size, typeflag = parse_header(block)
        if typeflag == b"L":
            raise SystemExit("GNU long-name entries not expected")
        print(f"{shard}\t{off}\t{off + BLOCK}\t{size}\t{name}", flush=True)
        off += BLOCK + ((size + BLOCK - 1) // BLOCK) * BLOCK


if __name__ == "__main__":
    main()
