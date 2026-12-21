#!/usr/bin/env python3
"""Validate one downloaded Thesios CSV shard: exact size, GCS md5Hash,
exact header, newline termination, and every row has 17 fields with a
decimal file_offset and a 9-or-fewer-decimal disk_time.

usage: check_shard.py <file> <size_bytes> <md5_b64>
"""
import base64
import hashlib
import os
import re
import sys

HEADER = (
    "filename,file_offset,application,c_time,io_zone,redundancy_type,op_type,service_class,"
    "from_flash_cache,cache_hit,request_io_size_bytes,disk_io_size_bytes,response_io_size_bytes,"
    "start_time,disk_time,simulated_disk_start_time,simulated_latency"
)
DEC_SECONDS = re.compile(rb"^[0-9]+\.[0-9]{1,9}$")


def main() -> None:
    path, size, md5_b64 = sys.argv[1], int(sys.argv[2]), sys.argv[3]
    actual = os.path.getsize(path)
    if actual != size:
        raise SystemExit(f"size mismatch {path}: {actual} != {size}")
    h = hashlib.md5()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 22), b""):
            h.update(chunk)
    got = base64.b64encode(h.digest()).decode()
    if got != md5_b64:
        raise SystemExit(f"md5 mismatch {path}: {got} != {md5_b64}")
    rows = 0
    with open(path, "rb") as fh:
        first = fh.readline().rstrip(b"\r\n").decode("ascii")
        if first != HEADER:
            raise SystemExit(f"unexpected header in {path}: {first[:200]}")
        for line in fh:
            if not line.endswith(b"\n"):
                raise SystemExit(f"{path}: last line not newline-terminated")
            f = line.rstrip(b"\r\n").split(b",")
            if len(f) != 17:
                raise SystemExit(f"{path}: row {rows + 1} has {len(f)} fields")
            if not f[1].isdigit():
                raise SystemExit(f"{path}: row {rows + 1} non-decimal file_offset {f[1][:40]!r}")
            if not DEC_SECONDS.match(f[14]):
                raise SystemExit(f"{path}: row {rows + 1} malformed disk_time {f[14][:40]!r}")
            rows += 1
    if rows < 1000:
        raise SystemExit(f"{path}: only {rows} rows")
    print(f"shard_ok {os.path.basename(path)} rows={rows}")


if __name__ == "__main__":
    main()
