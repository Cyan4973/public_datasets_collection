"""Documentation of how scripts/runs.tsv was resolved (not run by the recipe).

Usage: python3 -I discover_runs.py files.json > runs.tsv
  files.json = https://www.ebi.ac.uk/pride/ws/archive/v3/projects/PXD073787/files?pageSize=100&page=0

For every RAW .d.zip in the PRIDE file list it fetches (curl, plain http
byte ranges) the last 64 KiB to find the end-of-central-directory record,
then the central directory, and locates the `<run>.d/analysis.tdf` and
`<run>.d/analysis.tdf_bin` members (DEFLATE, no ZIP64 needed).  A 30-byte
local-header read gives each member's data offset.  Output columns match
scripts/runs.tsv.
"""

from __future__ import annotations

import json
import struct
import subprocess
import sys

BASE = "http://ftp.pride.ebi.ac.uk/pride/data/archive/2026/06/PXD073787/"
COLS = ["run_zip", "tdf_member", "bin_member", "zip_bytes", "tdf_lho", "tdf_data_off", "tdf_csize",
        "tdf_usize", "tdf_crc32", "bin_lho", "bin_data_off", "bin_csize", "bin_usize", "bin_crc32"]


def rng(url: str, a: int, b: int) -> bytes:
    p = subprocess.run(["curl", "-sS", "-fL", "--max-time", "60", "-r", f"{a}-{b}", url], capture_output=True)
    if p.returncode != 0 or len(p.stdout) != b - a + 1:
        raise SystemExit(f"range {a}-{b} of {url} failed: {p.stderr!r}")
    return p.stdout


def main() -> None:
    files = json.load(open(sys.argv[1], encoding="utf-8"))
    raws = sorted((f["fileName"], int(f["fileSizeBytes"])) for f in files if f["fileName"].endswith(".d.zip"))
    print("\t".join(COLS))
    for name, size in raws:
        url = BASE + name
        tail = rng(url, size - 65536, size - 1)
        i = tail.rfind(b"PK\x05\x06")
        _, _, _, _, n, cdsize, cdoff, _ = struct.unpack_from("<4s4H2IH", tail, i)
        if cdoff == 0xFFFFFFFF or n == 0xFFFF:
            raise SystemExit(f"{name}: ZIP64 central directory not handled")
        cd = rng(url, cdoff, cdoff + cdsize - 1)
        mem = {}
        p = 0
        while p < len(cd):
            (_, _, _, _, meth, _, _, crc, cs, us, nl, el, cl, _, _, _, lho) = struct.unpack_from("<4s6H3I5H2I", cd, p)
            mem[cd[p + 46 : p + 46 + nl].decode()] = (meth, crc, cs, us, lho)
            p += 46 + nl + el + cl
        row = {"run_zip": name, "zip_bytes": size}
        for key, base in (("tdf", "analysis.tdf"), ("bin", "analysis.tdf_bin")):
            cands = [k for k in mem if k.endswith("/" + base)]
            if len(cands) != 1:
                raise SystemExit(f"{name}: {base} members {cands}")
            meth, crc, cs, us, lho = mem[cands[0]]
            if meth != 8:
                raise SystemExit(f"{name}: {base} method {meth}")
            nl, el = struct.unpack_from("<2H", rng(url, lho, lho + 29), 26)
            row.update({f"{key}_member": cands[0], f"{key}_lho": lho, f"{key}_data_off": lho + 30 + nl + el,
                        f"{key}_csize": cs, f"{key}_usize": us, f"{key}_crc32": f"{crc:08x}"})
        print("\t".join(str(row[c]) for c in COLS), flush=True)


if __name__ == "__main__":
    main()
