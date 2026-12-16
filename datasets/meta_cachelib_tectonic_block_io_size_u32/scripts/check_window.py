#!/usr/bin/env python3
"""Semantic check of one downloaded 30-minute window (download.sh, build.sh).

A window file holds the source bytes [start_byte - 512, end_byte + 11) of a
CacheLib storage/202312 block_traces_<k>.csv, where [start_byte, end_byte)
are exactly the rows with t_start <= op_time < t_end:

  * 512 leading guard bytes: they must end with '\n' and contain at least one
    full earlier row whose op_time is < t_start (so no row of the window is
    missing at the front);
  * the window body: rows of 11 comma-separated fields, every op_time inside
    [t_start, t_end), io_size a decimal integer < 2**32;
  * 11 trailing guard bytes: the 10-digit op_time of the next row plus ',',
    which must be >= t_end (so no row is missing at the back).

Exit status 0 and a one-line summary on success; non-zero otherwise.
Usage: check_window.py PATH T_START T_END START_BYTE END_BYTE MAX_DROP_FRACTION
"""
import sys

HEAD_GUARD = 512
TAIL_GUARD = 11
MIN_ROWS = 100000


def fail(msg):
    raise SystemExit(f"FATAL window check: {msg}")


def main():
    path, t_start, t_end = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
    start, end, max_drop = int(sys.argv[4]), int(sys.argv[5]), float(sys.argv[6])
    with open(path, "rb") as fh:
        data = fh.read()
    if len(data) != end - start + HEAD_GUARD + TAIL_GUARD:
        fail(f"{path}: size {len(data)} != {end - start + HEAD_GUARD + TAIL_GUARD}")
    head = data[:HEAD_GUARD]
    if head[-1:] != b"\n":
        fail(f"{path}: byte before the window is not a newline")
    prev_start = head.rfind(b"\n", 0, HEAD_GUARD - 1)
    if prev_start < 0:
        fail(f"{path}: no full earlier row in the head guard")
    prev_tok = head[prev_start + 1:].split(b",", 1)[0]
    if not prev_tok.isdigit() or int(prev_tok) >= t_start:
        fail(f"{path}: earlier row op_time {prev_tok!r} not < {t_start}")
    tail = data[-TAIL_GUARD:]
    if not tail[:10].isdigit() or tail[10:] != b"," or int(tail[:10]) < t_end:
        fail(f"{path}: next-row guard {tail!r} not an op_time >= {t_end}")
    body = data[HEAD_GUARD:-TAIL_GUARD]
    if not body.endswith(b"\n"):
        fail(f"{path}: window body does not end with a newline")
    rows = dropped = decreases = 0
    last_t = t_start
    for line in body[:-1].split(b"\n"):
        rows += 1
        f = line.split(b",")
        if len(f) != 11 or not f[0].isdigit() or not f[3].isdigit():
            dropped += 1
            continue
        t = int(f[0])
        if not t_start <= t < t_end:
            fail(f"{path}: op_time {t} outside window [{t_start}, {t_end})")
        if t < last_t:
            decreases += 1
        last_t = t
        if int(f[3]) >= 1 << 32:
            dropped += 1
    if rows < MIN_ROWS:
        fail(f"{path}: only {rows} rows in the window")
    if dropped > max_drop * rows:
        fail(f"{path}: {dropped} malformed rows of {rows}")
    print(f"window_ok {path.rsplit('/', 1)[-1]} rows={rows} dropped={dropped} op_time_decreases={decreases}")


if __name__ == "__main__":
    main()
