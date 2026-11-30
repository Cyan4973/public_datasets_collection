#!/usr/bin/env python3
"""Select and pin STEREO-A SECCHI COR2 L0 d4 frames (run by discover.sh, not by download.sh).

Network I/O is done by curl subprocesses (the environment proxy lives in ~/.curlrc).

Selection rule (deterministic):
  target days = the 15th of January, May and September of every year 2008..2026
  for each target day:
    list https://stereo-ssc.nascom.nasa.gov/data/ins_data/secchi/L0/a/img/cor2/<YYYYMMDD>/
    candidates = *_d4c2A.fts entries listed at size '8.0M', in file-name (= time) order
    probe at most MAX_PROBES candidates in order: Range GET of the first 28,800 bytes
    (primary header) and of the bytes after the primary data (padding + ASCII TABLE HDU)
    pin the first candidate that passes sccfits.check_layout (regime + layout); if none
    passes or the day directory does not exist (STEREO-A conjunction gap), skip the day.
"""
from __future__ import annotations

import argparse
import hashlib
import re
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sccfits  # noqa: E402

BASE = "https://stereo-ssc.nascom.nasa.gov/data/ins_data/secchi/L0/a/img/cor2/"
UA = "openzl-public-datasets-secchi-cor2/1.0"
MONTHS = (1, 5, 9)
YEARS = range(2008, 2027)
MAX_PROBES = 8
HEAD_BYTES = 28800
COLUMNS = [
    "filename", "day", "url", "size_bytes", "last_modified", "date_obs", "header_bytes",
    "header_sha256", "exptime", "datamin", "datamax", "idecomp_status1_warning",
]


def curl(out: Path, args: list[str], tries: int = 6) -> None:
    """curl into out.tmp and rename on success, so an interrupted probe never leaves a cache hit."""
    tmp = out.with_name(out.name + ".tmp")
    for attempt in range(tries):
        proc = subprocess.run(
            ["curl", "-fsS", "--max-time", "300", "--user-agent", UA, "-w", "%{http_code}", "-o", str(tmp), *args],
            stdout=subprocess.PIPE, text=True,
        )
        if proc.returncode == 0:
            tmp.replace(out)
            return
        if proc.stdout.strip() == "404":  # missing day directory: no point retrying
            raise FileNotFoundError(args[-1])
        time.sleep(15 * (attempt + 1))
    raise RuntimeError(f"curl failed repeatedly: {args[-1]}")


def listing(work: Path, day: str) -> list[str] | None:
    path = work / "listings" / f"{day}.html"
    if not path.exists():
        try:
            curl(path, [f"{BASE}{day}/"])
        except FileNotFoundError:
            path.write_text("MISSING\n")
    text = path.read_text(encoding="utf-8", errors="replace")
    if text.startswith("MISSING"):
        return None
    names = re.findall(r'href="(\d{8}_\d{6}_d4c2A\.fts)">[^<]*</a>\s+\S+\s+\S+\s+(\S+)', text)
    return sorted(n for n, size in names if size == "8.0M" and n.startswith(day))


def probe(work: Path, name: str) -> tuple[bytes, dict]:
    day = name[:8]
    url = f"{BASE}{day}/{name}"
    hpath = work / "headers" / f"{name}.head"
    meta = work / "headers" / f"{name}.http"
    if not hpath.exists():
        curl(hpath, ["-r", f"0-{HEAD_BYTES - 1}", "-D", str(meta), url])
    http = meta.read_text(encoding="iso-8859-1")
    cr = re.search(r"^Content-Range:\s*bytes\s+0-\d+/(\d+)", http, re.I | re.M)
    lm = re.search(r"^Last-Modified:\s*(.+?)\s*$", http, re.I | re.M)
    if not cr or hpath.stat().st_size != HEAD_BYTES:
        raise RuntimeError(f"{name}: no Content-Range in range response or short header probe")
    return hpath.read_bytes(), {"url": url, "size": int(cr.group(1)), "last_modified": lm.group(1) if lm else ""}


def tail(work: Path, name: str, url: str, start: int) -> bytes:
    tpath = work / "headers" / f"{name}.tail{start}"
    if not tpath.exists():
        curl(tpath, ["-r", f"{start}-", url])
    return tpath.read_bytes()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--work", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path)
    args = ap.parse_args()
    (args.work / "listings").mkdir(parents=True, exist_ok=True)
    (args.work / "headers").mkdir(parents=True, exist_ok=True)
    pins = []
    for year in YEARS:
        for month in MONTHS:
            day = f"{year}{month:02d}15"
            names = listing(args.work, day)
            if names is None:
                print(f"skip {day}: no day directory")
                continue
            if not names:
                print(f"skip {day}: no 8.0M d4c2A files listed")
                continue
            chosen = None
            for name in names[:MAX_PROBES]:
                head, meta = probe(args.work, name)
                try:
                    cards, comments, hdr_end = sccfits.parse_header(head)
                    sccfits.check_primary(cards, comments)
                    data_end = hdr_end + sccfits.DATA_BYTES
                    facts = sccfits.check_layout(head, meta["size"], tail(args.work, name, meta["url"], data_end))
                except sccfits.RegimeError as exc:
                    print(f"  reject {name}: {exc}")
                    continue
                chosen = (name, meta, facts, hashlib.sha256(head[: facts["header_bytes"]]).hexdigest())
                break
            if chosen is None:
                print(f"skip {day}: none of the first {min(len(names), MAX_PROBES)} of {len(names)} candidates passed")
                continue
            name, meta, facts, hsha = chosen
            pins.append({
                "filename": name, "day": day, "url": meta["url"], "size_bytes": str(meta["size"]),
                "last_modified": meta["last_modified"], "date_obs": facts["date_obs"],
                "header_bytes": str(facts["header_bytes"]), "header_sha256": hsha,
                "exptime": str(facts["exptime"]), "datamin": str(facts["datamin"]),
                "datamax": str(facts["datamax"]),
                "idecomp_status1_warning": "1" if facts["idecomp_status1_warning"] else "0",
            })
            print(f"pin {name} size={meta['size']} hdr={facts['header_bytes']} rows={facts['table_rows']} "
                  f"exptime={facts['exptime']} datamax={facts['datamax']} status1={facts['idecomp_status1_warning']}")
    with args.out.open("w", encoding="utf-8") as handle:
        handle.write("# STEREO-A SECCHI COR2 L0 d4c2A pins; produced by scripts/discover.py (see README)\n")
        handle.write("\t".join(COLUMNS) + "\n")
        for row in pins:
            handle.write("\t".join(row[c] for c in COLUMNS) + "\n")
    print(f"pinned={len(pins)} total_bytes={sum(int(r['size_bytes']) for r in pins)} out={args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
