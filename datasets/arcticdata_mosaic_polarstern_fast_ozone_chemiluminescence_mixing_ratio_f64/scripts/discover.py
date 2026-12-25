#!/usr/bin/env python3
"""Discovery helper (network I/O is done by discover.sh with curl).

Subcommands:
  names <listing.html>                         -> sorted hourly file names
  candidates <names.txt> <n>                   -> n evenly spaced names
  header <head.bin> <file_name>                -> "<header_len> <o3_begin> <range-spec>"
  windows <mr.bin> <mr.hdr> <file_name> <total_size> <header_len> <o3_begin>
                                               -> one discovery TSV row
  select <discovery.tsv> <n>                   -> hours.tsv rows (n evenly spaced among fully-valid probes)
"""
import math
import os
import re
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from o3_header import FILL, NAME_RE, N_TIME, check_o3_header  # noqa: E402

N_WIN = 10
WIN_VALUES = 64
MIN_PROBE_VALID = 560


def window_starts():
    return [round(k * (N_TIME - WIN_VALUES) / (N_WIN - 1)) for k in range(N_WIN)]


def cmd_names(path):
    html = open(path, encoding="utf-8", errors="replace").read()
    names = sorted(set(re.findall(r'href="(\d{4}_\d{2}_\d{2}_\d{2}_MOSAiC_10Hz_winds_gases_ship\.nc)"', html)))
    for n in names:
        print(n)


def cmd_candidates(path, n):
    names = [l.strip() for l in open(path) if l.strip()]
    n = int(n)
    idx = sorted(set(round(i * (len(names) - 1) / (n - 1)) for i in range(n)))
    for i in idx:
        print(names[i])


def cmd_header(path, name):
    h, v = check_o3_header(open(path, "rb").read(), name)
    spec = ",".join("%d-%d" % (v["begin"] + 8 * s, v["begin"] + 8 * (s + WIN_VALUES) - 1) for s in window_starts())
    print(h["header_len"], v["begin"], spec)


def parse_multipart(body, hdr_text):
    m = re.search(r"boundary=([^\s;]+)", hdr_text, re.I)
    if not m:
        raise ValueError("no multipart boundary")
    boundary = b"--" + m.group(1).strip('"').encode()
    parts = {}
    for chunk in body.split(boundary)[1:]:
        if chunk.startswith(b"--"):
            break
        head, _, data = chunk.partition(b"\r\n\r\n")
        cr = re.search(rb"content-range:\s*bytes\s+(\d+)-(\d+)/(\d+)", head, re.I)
        if not cr:
            raise ValueError("part without content-range")
        b, e = int(cr.group(1)), int(cr.group(2))
        parts[b] = data[: e - b + 1]
        if len(parts[b]) != e - b + 1:
            raise ValueError("short part")
    return parts


def cmd_windows(mr, mrh, name, total, header_len, begin):
    begin = int(begin)
    parts = parse_multipart(open(mr, "rb").read(), open(mrh, encoding="latin-1").read())
    valid = 0
    tot = 0
    lo, hi = math.inf, -math.inf
    for s in window_starts():
        data = parts[begin + 8 * s]
        for x in struct.unpack(">%dd" % WIN_VALUES, data):
            tot += 1
            if x == FILL or x != x or math.isinf(x):
                continue
            valid += 1
            lo, hi = min(lo, x), max(hi, x)
    print("\t".join([name, str(total), str(header_len), str(begin), str(valid), str(tot),
                     "%.4f" % lo if valid else "nan", "%.4f" % hi if valid else "nan"]))


def cmd_select(path, n):
    rows = [l.rstrip("\n").split("\t") for l in open(path) if l.strip() and not l.startswith("file_name")]
    rows.sort(key=lambda r: r[0])
    # Nearly every valid hour starts with >= 64 fill values (inlet-lag time
    # shift), so the first window is usually all fill; require >= 560 of 640
    # probed values (about one window lost) as a predictor of the >= 90%
    # full-hour rule enforced by build/verify.
    good = [r for r in rows if int(r[4]) >= MIN_PROBE_VALID]
    n = int(n)
    idx = sorted(set(round(i * (len(good) - 1) / (n - 1)) for i in range(n))) if len(good) > n else range(len(good))
    print("file_name\tfile_size\theader_len\to3_begin\to3_sha256")
    for i in idx:
        r = good[i]
        assert NAME_RE.match(r[0])
        print("\t".join([r[0], r[1], r[2], r[3], "-"]))
    sys.stderr.write("probed=%d predicted_valid=%d selected=%d\n" % (len(rows), len(good), len(idx)))


if __name__ == "__main__":
    cmd, args = sys.argv[1], sys.argv[2:]
    {"names": cmd_names, "candidates": cmd_candidates, "header": cmd_header,
     "windows": cmd_windows, "select": cmd_select}[cmd](*args)
