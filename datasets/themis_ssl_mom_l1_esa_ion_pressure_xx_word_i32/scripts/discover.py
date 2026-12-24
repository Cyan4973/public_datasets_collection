#!/usr/bin/env python3
"""Authoring-time day selection for the THEMIS L1 mom ESA-ion pres1 recipe
(metadata and CDF descriptor ranges only; download.sh does NOT run this).

  discover.py --work DIR --out sources.tsv

1. Targets are fixed by rule before any data value is read (themis_mom.target_dates):
   target k = 2008-01-01 + 50*k days for k = 0.. while <= 2026-11-30 (139
   targets), probe = (tha, thd, the)[k % 3].
2. For each target, candidate days are tried at offsets 0, +1, -1, +2, -2, ...
   up to +/-MAX_SHIFT for the same probe; the first candidate that (a) answers
   HEAD with 200 (file thX_l1_mom_<date>_v01.cdf exists), (b) parses with every
   identity/layout check of themis_mom.open_day (descriptor records only,
   fetched as 64 KiB ranges), (c) holds thX_mom in exactly one plain VVR and
   (d) has at least 10,000 thX_mom records, is taken. No moment value is read.
3. Write sources.tsv (k, probe, target date, chosen date, size, Apache ETag and
   Last-Modified from HEAD, thX_mom record count).

Network I/O is curl via subprocess (this helper is never part of download.sh).
"""
from __future__ import annotations

import argparse
import concurrent.futures
import subprocess
import sys
import datetime as dt
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

import themis_mom as T  # noqa: E402
from cdfrange import CDFError, MissingRange, SparseSource, coalesce  # noqa: E402

MAX_SHIFT = 10
PARALLEL = 6
UA = "openzl-public-datasets-themis-mom/1.0"


def curl(args: list[str], check: bool = True) -> subprocess.CompletedProcess:
    r = subprocess.run(["curl", "--silent", "--show-error", "--location", "--retry", "5",
                        "--retry-delay", "3", "--max-time", "300", "--user-agent", UA, *args],
                       capture_output=True, text=True)
    if check and r.returncode:
        raise RuntimeError(f"curl {' '.join(args)} failed: {r.stderr.strip()}")
    return r


def head(url: str) -> dict | None:
    r = curl(["--head", url])
    status, h = None, {}
    for line in r.stdout.splitlines():
        if line.startswith("HTTP/"):
            parts = line.split()
            status = parts[1] if len(parts) > 1 else None
            h = {}
        elif ":" in line:
            k, v = line.split(":", 1)
            h[k.strip().lower()] = v.strip()
    if status != "200":
        return None
    return {"size": int(h["content-length"]), "etag": h["etag"].strip('"'),
            "last_modified": h["last-modified"]}


def fetch_blocks(blocks: list[int], root: Path, url: str, size: int) -> None:
    for first, cnt in coalesce(blocks):
        s, e = first * T.BLOCK, min((first + cnt) * T.BLOCK, size) - 1
        curl(["--fail", "--range", f"{s}-{e}", "--output", str(root / f"{first}_{cnt}.bin"), url])


def log(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


def screen(probe: str, date: str, work: Path) -> dict | None:
    url = T.file_url(probe, date)
    h = head(url)
    if h is None:
        log(f"  {probe} {date}: not available")
        return None
    root = work / f"{probe}_{date}"
    root.mkdir(parents=True, exist_ok=True)
    size = h["size"]
    for _ in range(20):
        try:
            src = SparseSource(root, size, T.BLOCK)
            c = T.open_day(src, size, probe, date)
            T.mom_leaf(c, probe, date)
            break
        except MissingRange as m:
            fetch_blocks(m.blocks, root, url, size)
        except CDFError as exc:
            log(f"  {probe} {date}: rejected ({exc})")
            return None
    else:
        raise RuntimeError(f"{url}: descriptor fetch did not converge")
    return {**h, "mom_records": c.zvars[f"{probe}_mom"].max_rec + 1}


def resolve(target: tuple[int, str, str], work: Path) -> dict:
    k, probe, tdate = target
    t = dt.datetime.strptime(tdate, "%Y%m%d").date()
    for shift in [0] + [s for i in range(1, MAX_SHIFT + 1) for s in (i, -i)]:
        date = (t + dt.timedelta(days=shift)).strftime("%Y%m%d")
        info = screen(probe, date, work)
        if info:
            log(f"k={k} {probe} target {tdate} -> {date} records={info['mom_records']}")
            return {"k": k, "probe": probe, "target_date": tdate, "date": date, **info}
    raise RuntimeError(f"k={k} {probe} {tdate}: no usable day within +/-{MAX_SHIFT}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--work", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    a.work.mkdir(parents=True, exist_ok=True)
    targets = T.target_dates()
    with concurrent.futures.ThreadPoolExecutor(PARALLEL) as pool:
        rows = list(pool.map(lambda t: resolve(t, a.work), targets))
    with open(a.out, "w", newline="\n") as f:
        f.write("\t".join(T.SOURCES_HEADER) + "\n")
        for r in rows:
            f.write("\t".join(str(r[c]) if c != "size_bytes" else str(r["size"])
                              for c in T.SOURCES_HEADER) + "\n")
    log(f"wrote {len(rows)} rows to {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
