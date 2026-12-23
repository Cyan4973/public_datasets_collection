#!/usr/bin/env python3
"""Resolve one MCS DDR product per monthly MROM_2xxx volume (metadata only).

Network I/O goes through curl subprocesses (the environment proxy lives in
~/.curlrc). For every MROM_2xxx volume in the PDS Atmospheres data root the
script reads INDEX/INDEX.TAB, sorts the products by file name, and walks them
in order, skipping partial products whose INDEX START_TIME..STOP_TIME span is
shorter than 3.5 h (outage restarts; ~0.7% of all products), until one passes
all checks:

  * detached DDR.LBL declares DATA_SET_ID "MRO-M-MCS-5-DDR-V6.2", a fixed
    ROW_BYTES table and a byte offset; expected size = (offset - 1) +
    ROWS * ROW_BYTES;
  * a range GET of exactly the comment header (bytes 0 .. offset-2) returns
    206 with Content-Range total == expected size;
  * the header contains "Level 2 pipeline v6.2.1 processed with mode = 1 in 2D"
    and "Produced <ROWS> profiles", and ends with the DDR2 column-name line
    whose third field is T.

The first passing product of each volume is written to sources.tsv.
"""
from __future__ import annotations

import argparse
import csv
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

ROOT = "https://atmos.nmsu.edu/PDS/data/"
UA = "openzl-public-datasets-mro-mcs-ddr-discover/1.0"
MIN_SPAN_S = 3.5 * 3600
PIPELINE = "Level 2 pipeline v6.2.1 processed with mode = 1 in 2D"
DDR2_NAMES = ["1", "Pres", "T", "T_err", "Dust", "Dust_err", "H2Ovap", "H2Ovap_err",
              "H2Oice", "H2Oice_err", "CO2ice", "CO2ice_err", "Alt", "Lat", "Lon"]


def curl(url: str, out: Path, rng: str | None = None, headers: Path | None = None) -> None:
    cmd = ["curl", "--globoff", "--fail", "--silent", "--show-error", "--location",
           "--retry", "10", "--retry-all-errors", "--retry-delay", "3",
           "--max-time", "120", "--user-agent", UA, "--output", str(out)]
    if rng:
        cmd += ["--range", rng]
    if headers:
        cmd += ["--dump-header", str(headers)]
    for attempt in range(4):
        if subprocess.run(cmd + [url]).returncode == 0:
            return
    raise SystemExit(f"curl failed: {url}")


def cached(url: str, path: Path) -> bytes:
    if not path.is_file() or path.stat().st_size == 0:
        curl(url, path.with_suffix(path.suffix + ".part"))
        path.with_suffix(path.suffix + ".part").rename(path)
    return path.read_bytes()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--work", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--workers", type=int, default=6)
    args = ap.parse_args()
    work: Path = args.work
    work.mkdir(parents=True, exist_ok=True)
    root_html = cached(ROOT, work / "root.html").decode("latin-1")
    vols = sorted(set(re.findall(r'href="(MROM_2\d{3})/"', root_html)))
    print(f"volumes={len(vols)} first={vols[0]} last={vols[-1]}", flush=True)
    def resolve(vol: str):
        vdir = work / vol
        vdir.mkdir(exist_ok=True)
        try:
            idx = cached(f"{ROOT}{vol}/INDEX/INDEX.TAB", vdir / "INDEX.TAB").decode("ascii")
        except SystemExit as exc:
            print(f"skip volume={vol} reason=index_unavailable {exc}", flush=True)
            return None
        recs = [r for r in csv.reader(idx.splitlines()) if r]
        recs = [[c.strip() for c in r] for r in recs]
        recs.sort(key=lambda r: r[2])
        # complete 4-hour products only: INDEX START..STOP span >= 3.5 h
        recs = [r for r in recs
                if (datetime.fromisoformat(r[5]) - datetime.fromisoformat(r[4])).total_seconds() >= MIN_SPAN_S]
        chosen = None
        for r in recs[:8]:
            volid, rel, fname, created, start, stop = r[:6]
            if volid != vol or not re.fullmatch(r"\d{10}_DDR\.TAB", fname):
                print(f"reject volume={vol} file={fname} reason=index_row", flush=True)
                continue
            base = f"{ROOT}{vol}/DATA/{rel}/{fname}"
            lbl = cached(base[:-4] + ".LBL", vdir / (fname[:-4] + ".LBL")).decode("ascii")
            def kv(key: str) -> str:
                m = re.search(rf"^\s*{key}\s*=\s*(.+?)\s*$", lbl, re.M)
                return m.group(1) if m else ""
            m = re.search(r'\^TABLE\s*=\s*\("([^"]+)",\s*(\d+)\s*<BYTES>\)', lbl)
            if (not m or m.group(1) != fname or kv("DATA_SET_ID") != '"MRO-M-MCS-5-DDR-V6.2"'
                    or kv("RECORD_TYPE") != "STREAM"):
                print(f"reject volume={vol} file={fname} reason=label", flush=True)
                continue
            offset = int(m.group(2))
            nrows = int(kv("ROWS"))
            row_bytes = int(kv("ROW_BYTES"))
            if row_bytes != 17954 or nrows <= 0:
                print(f"reject volume={vol} file={fname} reason=row_bytes {row_bytes}", flush=True)
                continue
            size = offset - 1 + nrows * row_bytes
            hpath = vdir / (fname + ".head")
            hdrs = vdir / (fname + ".head.hdr")
            if not hpath.is_file() or hpath.stat().st_size != offset - 1:
                curl(base, hpath, rng=f"0-{offset - 2}", headers=hdrs)
            hd = hdrs.read_text("latin-1")
            cr = re.findall(r"^Content-Range:\s*bytes\s+0-(\d+)/(\d+)", hd, re.I | re.M)
            if not cr or int(cr[-1][1]) != size:
                print(f"reject volume={vol} file={fname} reason=size_mismatch {cr} {size}", flush=True)
                continue
            head = hpath.read_bytes().decode("ascii")
            lines = head.rstrip("\n").split("\n")
            names = [c.strip() for c in lines[-1].split(",")]
            if (PIPELINE not in head or f"# Produced {nrows} profiles" not in head
                    or names != DDR2_NAMES or not head.endswith("\n")):
                print(f"reject volume={vol} file={fname} reason=header_regime", flush=True)
                continue
            chosen = (vol, rel, fname, size, nrows, created, start, stop, base)
            break
        if chosen is None:
            print(f"skip volume={vol} reason=no_valid_product", flush=True)
            return None
        print("select " + " ".join(map(str, chosen[:5])), flush=True)
        return chosen

    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        rows_out = [r for r in pool.map(resolve, vols) if r is not None]
    with args.out.open("w", encoding="utf-8") as fh:
        fh.write("volume\tpath\tfilename\tsize_bytes\tprofiles\tproduct_creation_time\tstart_time\tstop_time\turl\n")
        for row in rows_out:
            fh.write("\t".join(map(str, row)) + "\n")
    print(f"selected={len(rows_out)} bytes={sum(r[3] for r in rows_out)} "
          f"profiles={sum(r[4] for r in rows_out)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
