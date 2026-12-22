#!/usr/bin/env python3
"""Walk the 512-byte POSIX tar headers of IXI-MRA.tar with tiny curl range GETs.

Never downloads member payloads: each request fetches exactly one 512-byte
header. The next header lies at offset + 512 + ceil(size / 512) * 512.
Writes a TSV inventory (name, header_offset, data_offset, size, mtime) and
validates every header checksum.

Usage: discover_tar.py <url> <out.tsv> <tar_size>
"""
from __future__ import annotations

import subprocess
import sys
import time


def fetch(url: str, start: int, length: int) -> bytes:
    for attempt in range(6):
        proc = subprocess.run(
            ["curl", "-sS", "-fL", "--max-time", "60", "-r", f"{start}-{start + length - 1}", url],
            capture_output=True,
        )
        if proc.returncode == 0 and len(proc.stdout) == length:
            return proc.stdout
        time.sleep(2 + 3 * attempt)
    raise SystemExit(f"range fetch failed at {start}: rc={proc.returncode} len={len(proc.stdout)}")


def octal(field: bytes) -> int:
    text = field.split(b"\0", 1)[0].strip(b" \0")
    return int(text, 8) if text else 0


def parse_header(block: bytes) -> dict | None:
    if block == b"\0" * 512:
        return None
    stored = octal(block[148:156])
    computed = sum(block[:148]) + 8 * 32 + sum(block[156:])
    if stored != computed:
        raise SystemExit(f"tar header checksum mismatch: stored={stored} computed={computed}")
    name = block[0:100].split(b"\0", 1)[0].decode("ascii")
    prefix = block[345:500].split(b"\0", 1)[0].decode("ascii") if block[257:262] == b"ustar" else ""
    if prefix and block[257:263] == b"ustar\0":
        name = prefix + "/" + name
    return {
        "name": name,
        "size": octal(block[124:136]),
        "mtime": octal(block[136:148]),
        "typeflag": chr(block[156]) if block[156] else "0",
    }


def main() -> None:
    url, out_path, tar_size = sys.argv[1], sys.argv[2], int(sys.argv[3])
    offset = 0
    rows = []
    while offset + 512 <= tar_size:
        hdr = parse_header(fetch(url, offset, 512))
        if hdr is None:
            break
        data_offset = offset + 512
        rows.append((hdr["name"], offset, data_offset, hdr["size"], hdr["mtime"], hdr["typeflag"]))
        if len(rows) % 50 == 0:
            print(f"members={len(rows)} offset={offset}", flush=True)
        offset = data_offset + ((hdr["size"] + 511) // 512) * 512
    with open(out_path, "w", encoding="ascii") as handle:
        handle.write("name\theader_offset\tdata_offset\tsize\tmtime\ttypeflag\n")
        for row in rows:
            handle.write("\t".join(str(v) for v in row) + "\n")
    print(f"done members={len(rows)} end_offset={offset} tar_size={tar_size}")


if __name__ == "__main__":
    main()
