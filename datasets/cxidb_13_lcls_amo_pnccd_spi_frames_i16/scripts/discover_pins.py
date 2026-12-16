#!/usr/bin/env python3
"""Documented resolution of scripts/sources.tsv (run once by the author; not
part of download/build).

1. Read the CXIDB ID 13 page (saved by curl) and list every
   data/13/cxidb-13-amo15010-rNNNN.tar link (amo10510, a separate beamtime,
   is excluded; see README).
2. HEAD each tar for Content-Length.
3. Walk the GNU tar headers with 512-byte range GETs (curl) from offset 0 and
   record the first MEMBERS regular .cxi members (name, header offset, size).
   The prefix length is the end of the last kept member's data.
4. Fetch each prefix once (exact 206 range), record its SHA-256 and, per kept
   member, the row count of the back-pnCCD halves.
5. Keep only tars whose kept members all have 512x1024 halves. The deposited
   amo15010 files switch permanently from 512-row to 511-row halves between
   the 1st (11:59:29) and 2nd (11:59:31) shot of r0133 on 2010-06-20, so
   r0068-r0131 (23 tars) are kept and r0133-r0188 (28 tars, 511 rows, like
   amo10510) are dropped; the two geometries are not mixed.
Tars with no member (the 10,240-byte empty r0070) are dropped.

Usage: discover_pins.py ID13_HTML OUT_TSV [SAVE_DIR]
(SAVE_DIR keeps the fetched prefixes and reuses them on re-runs.)
"""
from __future__ import annotations

import hashlib
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cxi_h5 import H5File  # noqa: E402

BASE = "https://cxidb.org/"
MEMBERS = 3
UA = "openzl-public-datasets-acquisition/1.0"


def curl(args: list[str]) -> bytes:
    for attempt in range(6):
        r = subprocess.run(["curl", "-sS", "-L", "--max-time", "60", "-A", UA, *args],
                           capture_output=True)
        if r.returncode == 0:
            return r.stdout
    raise SystemExit(f"curl failed: {args}: {r.stderr.decode()}")


def size_of(url: str) -> int:
    hdr = curl(["-I", url]).decode("latin-1")
    m = re.findall(r"(?im)^content-length:\s*(\d+)", hdr)
    return int(m[-1])


def range_get(url: str, start: int, n: int) -> bytes:
    for _ in range(6):
        b = curl(["--max-filesize", str(n + 1), "-r", f"{start}-{start + n - 1}", url])
        if len(b) == n:
            return b
    raise SystemExit(f"range {start}+{n} of {url} not served as 206")


def tar_header(h: bytes) -> tuple[str, int, bytes]:
    chk = int(h[148:156].split(b"\0")[0].strip() or b"0", 8)
    calc = sum(h[:148]) + 8 * 32 + sum(h[156:])
    if chk != calc:
        raise SystemExit("tar header checksum mismatch")
    name = h[:100].split(b"\0")[0].decode()
    size = int(h[124:136].split(b"\0")[0].strip() or b"0", 8)
    return name, size, h[156:157]


def main() -> None:
    html = open(sys.argv[1], encoding="utf-8").read()
    tars = sorted(set(re.findall(r'href="(data/13/cxidb-13-amo15010-r\d{4}\.tar)"', html)))
    rows = []
    for rel in tars:
        url = BASE + rel
        total = size_of(url)
        off, kept = 0, []
        while len(kept) < MEMBERS and off + 512 <= total:
            h = range_get(url, off, 512)
            if h == b"\0" * 512:
                break
            name, size, typ = tar_header(h)
            if typ in (b"0", b"\0") and name.endswith(".cxi"):
                kept.append((name, off, size))
            off += 512 + size + (-size) % 512
        if not kept:
            print(f"skip {rel}: no member", file=sys.stderr)
            continue
        prefix = kept[-1][1] + 512 + kept[-1][2]
        saved = f"{sys.argv[3]}/{rel.split('/')[-1]}.prefix" if len(sys.argv) > 3 else ""
        if saved and os.path.exists(saved) and os.path.getsize(saved) == prefix:
            blob = open(saved, "rb").read()
        else:
            blob = range_get(url, 0, prefix)
            if saved:
                with open(saved, "wb") as out:
                    out.write(blob)
        sha = hashlib.sha256(blob).hexdigest()
        rows_per_member = []
        for _n, o, sz in kept:
            f = H5File(blob[o + 512:o + 512 + sz])
            dims = [tuple(f.dataset_info(f.resolve(f"entry_1/instrument_1/detector_{k}/data"))["dims"])
                    for k in (3, 4)]
            if dims[0] != dims[1] or dims[0][1] != 1024 or dims[0][0] not in (511, 512):
                raise SystemExit(f"{rel}: unexpected back-pnCCD dims {dims}")
            rows_per_member.append(str(dims[0][0]))
        rows.append([rel.split("/")[-1], url, str(total), str(prefix), str(len(kept)),
                     ";".join(f"{n.split('/')[-1]}:{o}:{s}" for n, o, s in kept),
                     ",".join(rows_per_member), sha])
        print("\t".join(rows[-1][:5]), file=sys.stderr)
    dropped = [r[0] for r in rows if r[6] != "512,512,512"]
    print(f"dropped (511-row halves): {' '.join(dropped)}", file=sys.stderr)
    rows = [r for r in rows if r[6] == "512,512,512"]
    with open(sys.argv[2], "w", encoding="utf-8") as fh:
        fh.write("tar\turl\ttar_size\tprefix_bytes\tmembers\tmember_list\thalf_rows\tprefix_sha256\n")
        for r in rows:
            fh.write("\t".join(r) + "\n")


if __name__ == "__main__":
    main()
