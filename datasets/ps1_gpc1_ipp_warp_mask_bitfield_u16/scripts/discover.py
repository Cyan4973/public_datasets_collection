#!/usr/bin/env python3
"""Discovery used once at authoring time to pin sources.tsv (not run by build).

For each fixed sky position it queries the MAST ps1filenames.py service for
r-band ``warp.mask`` files, then screens up to ``--per-cell`` warps (spread
over the MJD list) by decoding ~196 evenly spaced rows obtained with one
HTTP multi-range GET per file. The warp kept per skycell is the one with the
highest estimated good-pixel (0) fraction whose estimated 0 and CONV.BAD
(8192) fractions are both below ``--max-fill``. Selected files are then fully
fetched into the work directory so that size, sha256, ZNAXIS, MJD-OBS and the
exact fill fractions can be pinned.

Network I/O is delegated to curl (the repository's proxy setup lives in
~/.curlrc). Usage:

    python3 discover.py <workdir>   # writes <workdir>/sources.tsv
"""
from __future__ import annotations

import collections
import hashlib
import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ps1mask  # noqa: E402

BASE = "https://ps1images.stsci.edu"
LIST = BASE + "/cgi-bin/ps1filenames.py?ra={ra}&dec={dec}&filters=r&type=warp.mask"

# (label, ra, dec): spread in declination and Galactic latitude.
POSITIONS = [
    ("ngp_180p30", 180.0, 30.0),
    ("plane_l28_280m05", 280.0, -5.0),
    ("plane_l131_030p60", 30.0, 60.0),
    ("cosmos_150p02", 150.0, 2.2),
    ("sgp_010m20", 10.0, -20.0),
    ("draco_240p60", 240.0, 60.0),
    ("aqr_330p10", 330.0, 10.0),
    ("anticenter_090p25", 90.0, 25.0),
    ("hya_210m25", 210.0, -25.0),
    ("uma_120p70", 120.0, 70.0),
    ("cygnus_300p40", 300.0, 40.0),
    ("cet_045p15", 45.0, 15.0),
    ("dra_270p66", 270.0, 66.0),
    ("and_000p40", 0.0, 40.0),
    ("mon_110m15", 110.0, -15.0),
    ("vir_200p10", 200.0, 10.0),
]


def curl(args: list[str]) -> bytes:
    cmd = ["curl", "-sS", "-fL", "--retry", "5", "--retry-delay", "3", "--max-time", "300"] + args
    return subprocess.run(cmd, check=True, stdout=subprocess.PIPE).stdout


def list_warps(ra: float, dec: float) -> list[dict]:
    text = curl([LIST.format(ra=ra, dec=dec)]).decode()
    lines = text.strip().splitlines()
    head = lines[0].split()
    rows = [dict(zip(head, ln.split())) for ln in lines[1:] if ln.strip()]
    return [r for r in rows if r.get("filter") == "r" and r.get("type") == "warp.mask"
            and r.get("badflag") == "0"]


def fetch_range(url: str, start: int, end: int) -> bytes:
    return curl(["-r", f"{start}-{end}", url])


def multi_range(url: str, ranges: list[tuple[int, int]]) -> dict[int, bytes]:
    """Return {start: bytes} for each requested range (multipart/byteranges)."""
    spec = ",".join(f"{a}-{b}" for a, b in ranges)
    out = subprocess.run(
        ["curl", "-sS", "-fL", "--retry", "5", "--max-time", "300", "-D", "-", "-r", spec, url],
        check=True, stdout=subprocess.PIPE).stdout
    head_end = out.index(b"\r\n\r\n")
    # skip proxy CONNECT preamble responses
    while out[:head_end].startswith(b"HTTP/1.1 200 Connection established") or \
            out[:head_end].startswith(b"HTTP/1.0 200 Connection established"):
        out = out[head_end + 4:]
        head_end = out.index(b"\r\n\r\n")
    headers = out[:head_end].decode("latin-1")
    body = out[head_end + 4:]
    m = re.search(r"boundary=([^\s;]+)", headers)
    if not m:
        raise SystemExit(f"no multipart response for {url}")
    boundary = b"--" + m.group(1).strip('"').encode()
    parts: dict[int, bytes] = {}
    for part in body.split(boundary)[1:]:
        if part.startswith(b"--"):
            break
        h_end = part.index(b"\r\n\r\n")
        ph = part[:h_end].decode("latin-1")
        cr = re.search(r"Content-Range:\s*bytes (\d+)-(\d+)/", ph, re.I)
        a, b = int(cr.group(1)), int(cr.group(2))
        data = part[h_end + 4:h_end + 4 + (b - a + 1)]
        parts[a] = data
    resolved = {}
    for a, b in ranges:
        for pa, pdata in parts.items():
            if pa <= a and pa + len(pdata) >= b + 1:
                resolved[a] = pdata[a - pa:b - pa + 1]
                break
        else:
            raise SystemExit(f"range {a}-{b} missing from multipart reply")
    return resolved


def estimate(url: str, stride: int = 32) -> dict:
    head = fetch_range(url, 0, 65535)
    primary, ext_off = ps1mask.read_header(head, 0)
    ext, data_off = ps1mask.read_header(head, ext_off)
    height = ext["ZNAXIS2"]
    width = ext["ZNAXIS1"]
    table = fetch_range(url, data_off, data_off + 8 * height - 1)
    heap = data_off + ext.get("THEAP", 8 * height)
    import struct
    rows = list(range(stride // 2, height, stride))
    ranges = []
    for r in rows:
        n, o = struct.unpack_from(">ii", table, 8 * r)
        ranges.append((heap + o, heap + o + n - 1))
    got = multi_range(url, ranges)
    c = collections.Counter()
    total = 0
    for (a, _b) in ranges:
        raw = __import__("zlib").decompress(got[a], 31)
        vals = memoryview(bytes(x ^ 0x80 if i % 2 == 0 else x for i, x in enumerate(raw)))
        be = vals.cast("H")
        for v in be:
            c[((v & 0xFF) << 8) | (v >> 8)] += 1
        total += width
    return {"width": width, "height": height, "f0": c[0] / total, "f8192": c[8192] / total,
            "mjd": ext.get("MJD-OBS"), "distinct": len(c)}


def full_stats(path: Path) -> dict:
    buf = path.read_bytes()
    info = ps1mask.parse_file(buf)
    out = bytearray()
    for r in ps1mask.decode_rows_fast(buf, info):
        out += r
    c = collections.Counter(memoryview(out).cast("H"))
    n = info["width"] * info["height"]
    return {"sha256": hashlib.sha256(buf).hexdigest(), "size": len(buf),
            "width": info["width"], "height": info["height"],
            "mjd": info["cards"].get("MJD-OBS"), "exptime": info["cards"].get("EXPTIME"),
            "comment": info["cards"].get("HIERARCH FPA.COMMENT", ""),
            "f0": c[0] / n, "f8192": c[8192] / n, "distinct": len(c),
            "decoded_sha256": hashlib.sha256(out).hexdigest()}


def main() -> None:
    work = Path(sys.argv[1])
    per_cell = int(os.environ.get("PER_CELL", "6"))
    max_fill = float(os.environ.get("MAX_FILL", "0.70"))
    work.mkdir(parents=True, exist_ok=True)
    log = open(work / "discover.log", "a")
    chosen = []
    for label, ra, dec in POSITIONS:
        warps = list_warps(ra, dec)
        if not warps:
            print(f"{label}: no warps", file=log, flush=True)
            continue
        cells = sorted({(w["projcell"], w["subcell"]) for w in warps})
        cell = cells[0]
        warps = sorted((w for w in warps if (w["projcell"], w["subcell"]) == cell),
                       key=lambda w: float(w["mjd"]))
        step = max(1, len(warps) // per_cell)
        best = None
        for w in warps[::step][:per_cell]:
            url = BASE + w["filename"]
            try:
                est = estimate(url)
            except Exception as exc:  # noqa: BLE001
                print(f"{label} {w['shortname']} estimate failed: {exc}", file=log, flush=True)
                continue
            print(f"{label} {w['shortname']} est f0={est['f0']:.3f} f8192={est['f8192']:.3f} "
                  f"distinct={est['distinct']} {est['width']}x{est['height']}", file=log, flush=True)
            if est["f0"] < max_fill and est["f8192"] < max_fill:
                if best is None or est["f0"] > best[1]["f0"]:
                    best = (w, est)
        if best is None:
            print(f"{label}: no candidate under fill threshold", file=log, flush=True)
            continue
        chosen.append((label, ra, dec, best[0], best[1]))
        print(f"{label}: chose {best[0]['shortname']}", file=log, flush=True)
    with open(work / "estimates.tsv", "w") as fh:
        for label, ra, dec, w, est in chosen:
            fh.write(f"{label}\t{ra}\t{dec}\t{w['filename']}\t{est['f0']:.4f}\t{est['f8192']:.4f}\t"
                     f"{est['width']}\t{est['height']}\n")


if __name__ == "__main__":
    main()
