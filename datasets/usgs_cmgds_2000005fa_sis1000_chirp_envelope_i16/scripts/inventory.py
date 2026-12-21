#!/usr/bin/env python3
"""Turn discover.sh probes into inventory.tsv.

Usage: inventory.py <probe_dir>
<probe_dir> holds listing.html plus, per file, <name>.hdr (curl --dump-header
of a 0-3839 range GET) and <name>.bin (the 3,840 bytes). Every file must be
SEG-Y format 3 at 263 us with the Triton ISIS / SIS-1000 text header, a first
trace header whose ns equals the binary ns, and a size that is consumed
exactly by 3600 + N * (240 + 2 ns).
"""
import codecs
import re
import struct
import sys
from pathlib import Path


def main() -> None:
    probe = Path(sys.argv[1])
    names = sorted(set(re.findall(r'href="(2000_005_FA-l\d+f\d+\.segy)"', (probe / "listing.html").read_text())))
    rows = []
    for name in names:
        hdr = (probe / f"{name}.hdr").read_text(errors="replace")
        size = int(re.findall(r"content-range: bytes 0-3839/(\d+)", hdr, re.I)[-1])
        etag = re.findall(r'etag: "([^"]+)"', hdr, re.I)[-1]
        last_modified = re.findall(r"last-modified: (.*)", hdr, re.I)[-1].strip()
        b = (probe / f"{name}.bin").read_bytes()
        text = codecs.decode(b[:3200], "cp037")
        dt, ns, fmt = (struct.unpack_from(">H", b, o)[0] for o in (3216, 3220, 3224))
        tns = struct.unpack_from(">H", b, 3600 + 114)[0]
        rec = 240 + 2 * ns
        if not ("Triton" in text and "MODEL ISIS" in text and "SIS-1000" in text):
            raise SystemExit(f"{name}: text header does not name Triton ISIS / SIS-1000")
        if (dt, fmt, tns) != (263, 3, ns) or (size - 3600) % rec:
            raise SystemExit(f"{name}: dt={dt} fmt={fmt} trace_ns={tns} ns={ns} rem={(size - 3600) % rec}")
        m = re.match(r"2000_005_FA-l(\d+)f(\d+)\.segy", name)
        rows.append((int(m[1]), int(m[2]), name, size, ns, (size - 3600) // rec, etag, last_modified))
    rows.sort()
    print("file\tline\tpart\tsize_bytes\tns\ttraces\tetag\tlast_modified")
    for line, part, name, size, ns, traces, etag, lm in rows:
        print(f"{name}\t{line}\t{part}\t{size}\t{ns}\t{traces}\t{etag}\t{lm}")


if __name__ == "__main__":
    main()
