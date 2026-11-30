#!/usr/bin/env python3
"""Resolve the pinned FUSE segment-1A raw TTAG selection (sources.tsv).

Documentation of how sources.tsv was produced; download.sh does not run this.
All network I/O goes through curl (subprocess) so the environment's curl proxy
configuration applies; Python only parses what curl fetched.

Steps
1. Fetch the Apache listing of https://archive.stsci.edu/missions/fuse/data/
   (one directory per observation, named <program 4><target 2><obs 2>).
2. Drop program prefixes M (calibration / maintenance / detector
   characterisation) and S (sky-background and science-verification programs),
   following the FUSE Data Handbook, Tables 4.2-4.4. Kept prefixes: A-I
   (guest-investigator cycles), P/Q (PI-team time), U (re-observations),
   X (early-release observations), Z (project-scientist / observatory programs).
3. Sort the kept directories and split them into N equal strata. In each
   stratum, walk forward from its first directory; for each directory list it,
   take the segment-1A raw TTAG files (<obs><exp 3>1attagfraw.fit.gz) in
   exposure order, and keep the first one that passes a header probe:
   a 32 KiB range GET of the gzip stream (inflated to the complete primary and
   EVENTS headers; the response's Content-Range gives the file size, plus ETag
   and Last-Modified) and an 8-byte suffix GET of the gzip trailer (CRC32,
   ISIZE). Header requirements are fuse_ttag.PRIMARY_REQUIREMENTS /
   EVENTS_REQUIREMENTS, EXP_STAT = 0, MIN_DET1_HV <= DET1HVAL <= DET1HVAH <= MAX_DET1_HV
   (segment 1A at operating high voltage for the whole exposure; exposures
   with the HV off, at the reduced 70 level or ramping hold mostly electronic
   stim pulses at PHA 15/16), NAXIS2 = NEVENTS >= MIN_EVENTS.
   At most one file per observation directory; directories with only
   histogram-mode data or no qualifying exposure are skipped.
4. Write sources.tsv with the pinned URL, compressed size, gzip CRC32/ISIZE,
   ETag, Last-Modified and auxiliary header metadata (no PI names).
"""
from __future__ import annotations

import argparse
import csv
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "scripts"))
import fuse_ttag as F  # noqa: E402

ROOT = "https://archive.stsci.edu/missions/fuse/data/"
UA = "openzl-public-datasets-fuse-ttag-discover/1.0"
EXCLUDED_PREFIXES = ("m", "s")
DIR_RE = re.compile(r'href="([a-z][a-z0-9]{7})/"')
FILE_RE = re.compile(r'href="([a-z][a-z0-9]{7}[0-9]{3}1attagfraw\.fit\.gz)"')
PROBE_BYTES = 32768
COLUMNS = [
    "obs_dir", "filename", "url", "size_bytes", "gzip_crc32", "gzip_isize", "nevents",
    "etag", "last_modified", "prgrm_id", "dateobs", "timeobs", "exptime_s", "aperture",
    "objclass", "targname", "stratum", "dirs_walked",
]


def curl(args: list[str], timeout: int = 120) -> bytes:
    cmd = ["curl", "--fail", "--silent", "--show-error", "--location", "--retry", "5",
           "--retry-delay", "3", "--retry-all-errors", "--max-time", str(timeout),
           "--user-agent", UA] + args
    return subprocess.run(cmd, check=True, capture_output=True).stdout


def list_dirs() -> list[str]:
    html = curl([ROOT]).decode("utf-8", "replace")
    dirs = sorted(set(DIR_RE.findall(html)))
    return dirs


def probe_file(obs: str, name: str) -> dict | None:
    url = f"{ROOT}{obs}/{name}"
    out = curl(["--include", "--range", f"0-{PROBE_BYTES - 1}", url])
    # Split the (last) HTTP response header block from the body.
    head, body = out.split(b"\r\n\r\n", 1)
    while body.startswith(b"HTTP/"):
        head, body = body.split(b"\r\n\r\n", 1)
    hdr = {}
    for line in head.decode("latin-1").split("\r\n")[1:]:
        if ":" in line:
            k, v = line.split(":", 1)
            hdr[k.strip().lower()] = v.strip()
    m = re.match(r"bytes 0-\d+/(\d+)", hdr.get("content-range", ""))
    if not m:
        raise RuntimeError(f"{url}: no Content-Range in probe response")
    size = int(m.group(1))
    try:
        prim, ev, _ = F.parse_headers(F.probe_prefix(body))
    except F.TtagError as exc:
        print(f"  skip {name}: {exc}", file=sys.stderr)
        return None
    trailer = curl(["--range", f"{size - 8}-{size - 1}", url])
    if len(trailer) != 8:
        raise RuntimeError(f"{url}: bad trailer length {len(trailer)}")
    crc = int.from_bytes(trailer[:4], "little")
    isize = int.from_bytes(trailer[4:], "little")
    return {
        "obs_dir": obs, "filename": name, "url": url, "size_bytes": size,
        "gzip_crc32": f"{crc:08x}", "gzip_isize": isize, "nevents": int(ev["NAXIS2"]),
        "etag": hdr.get("etag", "").strip('"'), "last_modified": hdr.get("last-modified", ""),
        "prgrm_id": prim.get("PRGRM_ID", ""), "dateobs": prim.get("DATEOBS", ""),
        "timeobs": prim.get("TIMEOBS", ""), "exptime_s": prim.get("EXPTIME", ""),
        "aperture": prim.get("APERTURE", ""), "objclass": prim.get("OBJCLASS", ""),
        "targname": prim.get("TARGNAME", "").replace("\t", " "),
    }


def resolve_stratum(args: tuple[int, list[str], int]) -> dict | None:
    stratum, dirs, min_events = args
    for walked, obs in enumerate(dirs, 1):
        html = curl([f"{ROOT}{obs}/"]).decode("utf-8", "replace")
        for name in sorted(set(FILE_RE.findall(html))):
            if not name.startswith(obs):
                continue
            row = probe_file(obs, name)
            if row is None:
                continue
            if row["nevents"] < min_events:
                print(f"  skip {name}: nevents={row['nevents']} < {min_events}", file=sys.stderr)
                continue
            row["stratum"] = stratum
            row["dirs_walked"] = walked
            print(f"stratum {stratum}: {name} nevents={row['nevents']} size={row['size_bytes']}",
                  file=sys.stderr)
            return row
    print(f"stratum {stratum}: no qualifying file", file=sys.stderr)
    return None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--strata", type=int, required=True)
    ap.add_argument("--min-events", type=int, default=5000)
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()

    dirs = [d for d in list_dirs() if not d.startswith(EXCLUDED_PREFIXES)]
    print(f"eligible observation dirs: {len(dirs)}", file=sys.stderr)
    n = a.strata
    bounds = [len(dirs) * i // n for i in range(n + 1)]
    jobs = [(i, dirs[bounds[i]:bounds[i + 1]], a.min_events) for i in range(n)]
    with ThreadPoolExecutor(a.workers) as pool:
        rows = [r for r in pool.map(resolve_stratum, jobs) if r is not None]
    rows.sort(key=lambda r: r["filename"])
    with a.out.open("w", newline="") as fh:
        w = csv.DictWriter(fh, COLUMNS, delimiter="\t", lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    tot_b = sum(r["size_bytes"] for r in rows)
    tot_e = sum(r["nevents"] for r in rows)
    print(f"selected files={len(rows)} gz_bytes={tot_b} events={tot_e}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
