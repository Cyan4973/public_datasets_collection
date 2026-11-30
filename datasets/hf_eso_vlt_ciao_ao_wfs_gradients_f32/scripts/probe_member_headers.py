#!/usr/bin/env python3
"""Discovery helper: read the leading FITS headers of one remote .fits.gz tar member.

Fetches only the first 160 KiB of the gzip member (curl range GET), inflates the
prefix with stdlib zlib, walks HDUs up to the GRADIENTS header and prints one TSV
row: name, telescope, HO loop status, TT loop status, HO frame rate, GRADIENTS
axes. Used to pin members.tsv; build.sh re-checks everything from full files.
Usage: probe_member_headers.py URL DATA_OFFSET SIZE NAME
"""
from __future__ import annotations

import subprocess
import sys
import zlib

sys.path.insert(0, __file__.rsplit("/", 1)[0])
from ciao_fits import parse_header_block_stream, loops_rows  # noqa: E402

PREFIX = 160 * 1024


def main() -> None:
    url, data_off, size, name = sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), sys.argv[4]
    n = min(PREFIX, size)
    proc = subprocess.run(["curl", "-sSfL", "--retry", "5", "--max-time", "120",
                           "-r", f"{data_off}-{data_off + n - 1}", url], capture_output=True)
    if proc.returncode or len(proc.stdout) != n:
        print(f"{name}\tFETCH_FAIL"); return
    raw = zlib.decompressobj(31).decompress(proc.stdout)
    hdus = parse_header_block_stream(raw, stop_extname="GRADIENTS")
    prim = hdus[0]["cards"]
    loops = next((h for h in hdus if h["extname"] == "AOT_LOOPS"), None)
    grad = next((h for h in hdus if h["extname"] == "GRADIENTS"), None)
    rows = loops_rows(raw, loops) if loops else []
    st = {r["UID"]: r for r in rows}
    ho, tt = st.get("HO Loop", {}), st.get("TT Loop", {})
    print("\t".join(map(str, [
        name, prim.get("TELESCOP"), ho.get("STATUS"), tt.get("STATUS"),
        ho.get("FRAMERATE"), grad["axes"] if grad else None,
    ])))


if __name__ == "__main__":
    main()
