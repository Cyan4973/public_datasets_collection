#!/usr/bin/env python3
"""Select and pin STEREO-A SECCHI HI-1 L0 s4h1A frames (run by discover.sh, not by download.sh).

Network I/O is done by curl subprocesses (the environment proxy lives in ~/.curlrc).

Selection rule (deterministic):
  target days = the 1st of January, March, May, July, September and November,
                2007-03-01 .. 2026-11-01, excluding 2014-09-01 .. 2015-11-01
                (STEREO-A superior solar conjunction, 2014-08-20 .. 2015-11-17)
  for each target day:
    list https://stereo-ssc.nascom.nasa.gov/data/ins_data/secchi/L0/a/img/hi_1/<YYYYMMDD>/
    candidates = *_s4h1A.fts entries of that day, in file-name (= time) order
                 (n4h1A full-frame uint16 and s7h1A small products are never candidates)
    probe at most MAX_PROBES candidates in order: Range GET of the first HEAD_BYTES bytes
    (primary header, total size from Content-Range); the first candidate with no regime
    violation (hi1fits.violations) is then checked for layout with a Range GET of the bytes
    after the primary data (padding + ASCII TABLE HDU) and pinned; if none passes or the day
    directory does not exist, the day is skipped (not padded).
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import hashlib
import re
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hi1fits  # noqa: E402

BASE = "https://stereo-ssc.nascom.nasa.gov/data/ins_data/secchi/L0/a/img/hi_1/"
UA = "openzl-public-datasets-secchi-hi1/1.0"
MONTHS = (1, 3, 5, 7, 9, 11)
FIRST_DAY = "20070301"
LAST_DAY = "20261101"
GAP = ("20140901", "20151101")  # inclusive target-day exclusion (conjunction)
MAX_PROBES = 6
HEAD_BYTES = 34560
WORKERS = 6
COLUMNS = [
    "filename", "day", "url", "size_bytes", "last_modified", "date_obs", "header_bytes",
    "header_sha256", "exptime", "datamin", "datamax", "datasat", "biasmean",
]


def target_days() -> list[str]:
    out = []
    for year in range(2007, 2027):
        for month in MONTHS:
            day = f"{year}{month:02d}01"
            if FIRST_DAY <= day <= LAST_DAY and not (GAP[0] <= day <= GAP[1]):
                out.append(day)
    return out


def curl(out: Path, args: list[str], tries: int = 6) -> None:
    """curl into out.tmp and rename on success, so an interrupted probe never leaves a cache hit."""
    tmp = out.with_name(out.name + ".tmp")
    for attempt in range(tries):
        proc = subprocess.run(
            ["curl", "-fsS", "--max-time", "300", "--user-agent", UA, "-w", "%{http_code}", "-o", str(tmp), *args],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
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
    names = set(re.findall(r'href="(\d{8}_\d{6}_s4h1A\.fts)"', text))
    return sorted(n for n in names if n.startswith(day))


def probe(work: Path, name: str) -> tuple[bytes, dict]:
    url = f"{BASE}{name[:8]}/{name}"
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


def select_day(work: Path, day: str) -> tuple[dict | None, list[str]]:
    log: list[str] = []
    names = listing(work, day)
    if names is None:
        return None, [f"skip {day}: no day directory"]
    if not names:
        return None, [f"skip {day}: no s4h1A files listed"]
    for name in names[:MAX_PROBES]:
        head, meta = probe(work, name)
        try:
            cards, _, hdr_end = hi1fits.parse_header(head)
        except hi1fits.RegimeError as exc:
            log.append(f"  reject {name}: {exc}")
            continue
        bad = hi1fits.violations(cards)
        if bad:
            log.append(f"  reject {name}: {'; '.join(bad)}")
            continue
        try:
            facts = hi1fits.check_layout(head, meta["size"], tail(work, name, meta["url"], hdr_end + hi1fits.DATA_BYTES))
        except hi1fits.RegimeError as exc:
            log.append(f"  reject {name}: {exc}")
            continue
        pin = {
            "filename": name, "day": day, "url": meta["url"], "size_bytes": str(meta["size"]),
            "last_modified": meta["last_modified"], "date_obs": facts["date_obs"],
            "header_bytes": str(facts["header_bytes"]),
            "header_sha256": hashlib.sha256(head[: facts["header_bytes"]]).hexdigest(),
            "exptime": str(facts["exptime"]), "datamin": str(facts["datamin"]),
            "datamax": str(facts["datamax"]), "datasat": str(facts["datasat"]),
            "biasmean": str(facts["biasmean"]),
        }
        log.append(f"pin {name} size={meta['size']} hdr={facts['header_bytes']} exptime={facts['exptime']} "
                   f"datamin={facts['datamin']} datamax={facts['datamax']} datasat={facts['datasat']}")
        return pin, log
    log.append(f"skip {day}: none of the first {min(len(names), MAX_PROBES)} of {len(names)} candidates passed")
    return None, log


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--work", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path)
    args = ap.parse_args()
    (args.work / "listings").mkdir(parents=True, exist_ok=True)
    (args.work / "headers").mkdir(parents=True, exist_ok=True)
    days = target_days()
    with cf.ThreadPoolExecutor(max_workers=WORKERS) as pool:
        results = list(pool.map(lambda d: select_day(args.work, d), days))
    pins = []
    for day, (pin, log) in zip(days, results):
        print(f"day {day}")
        for line in log:
            print(line)
        if pin:
            pins.append(pin)
    with args.out.open("w", encoding="utf-8") as handle:
        handle.write("# STEREO-A SECCHI HI-1 L0 s4h1A pins; produced by scripts/discover.py (see README)\n")
        handle.write("\t".join(COLUMNS) + "\n")
        for row in pins:
            handle.write("\t".join(row[c] for c in COLUMNS) + "\n")
    print(f"target_days={len(days)} pinned={len(pins)} total_bytes={sum(int(r['size_bytes']) for r in pins)} out={args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
