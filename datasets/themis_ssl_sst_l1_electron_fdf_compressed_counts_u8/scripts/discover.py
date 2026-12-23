#!/usr/bin/env python3
"""Authoring-time day selection for the THEMIS-A SST L1 tha_sef_064 recipe
(metadata and small sample ranges only; download.sh does NOT run this).

  discover.py --work DIR --out sources.tsv

1. Fetch the Apache listings of .../tha/l1/sst/YYYY/ for 2014..2025 (curl).
2. Targets: over the D calendar days FIRST_DATE..LAST_DATE (2014-04-01 ..
   2025-12-31, the era in which tha_sef_064_atten held the single value 5 in
   every probed file), target k = 0..N-1 is day floor((2k+1)*D/(2N)).
3. For each target, screen days at offsets 0, +1, -1, +2, -2, ... up to
   +/-MAX_SHIFT (inside the era, not already chosen), PARALLEL at a time, and
   take the first day in that order that (a) is listed as
   tha_l1_sst_<date>_v01.cdf, (b) parses with every identity/layout check of
   themis_sst.open_day, (c) has at least 10,000 tha_sef_064 records passing
   the record policy (nspins 1, atten 5, config 21761), and (d) has an
   estimated zero fraction <= EST_MAX_ZERO. The estimate reads EST_WINDOWS
   probe blocks spread evenly over the tha_sef_064 VVR payload, each holding
   15 whole records, and counts zeros in the policy records among them
   (records holding 255 are skipped). The build applies the real 0.80 cut on
   the full day; (d) keeps a margin so selected days do not drop at build.
4. Write sources.tsv (size, Apache ETag, Last-Modified from HEAD; record
   counts; estimate; sef064_sha256 '-' until pinned after the first download).

Network I/O is curl via subprocess (this helper is never part of download.sh).
"""
from __future__ import annotations

import argparse
import concurrent.futures
import datetime as dt
import re
import subprocess
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

import themis_sst as T  # noqa: E402
from cdfrange import CDFError, MissingRange, SparseSource, coalesce  # noqa: E402

N_TARGETS = T.SOURCES_COUNT
MAX_SHIFT = 75
PARALLEL = 6
PROBE_BLOCK = 16384  # discover's own cache granularity (independent of download's 64 KiB)
EST_WINDOWS, EST_WINDOW_RECORDS = 24, 15
EST_MAX_ZERO = 0.75
UA = "openzl-public-datasets-themis-sst/1.0"


def curl(args: list[str]) -> str:
    r = subprocess.run(["curl", "--fail", "--silent", "--show-error", "--location", "--retry", "5",
                        "--retry-delay", "3", "--max-time", "300", "--user-agent", UA, *args],
                       capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(f"curl {' '.join(args)} failed: {r.stderr.strip()}")
    return r.stdout


def head(url: str) -> dict:
    h = {}
    for line in curl(["--head", url]).splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            h[k.strip().lower()] = v.strip()
    return {"size": int(h["content-length"]), "etag": h["etag"].strip('"'),
            "last_modified": h["last-modified"]}


def fetch_blocks(blocks: list[int], root: Path, url: str, size: int) -> None:
    for first, cnt in coalesce(blocks):
        s, e = first * PROBE_BLOCK, min((first + cnt) * PROBE_BLOCK, size) - 1
        curl(["--range", f"{s}-{e}", "--output", str(root / f"{first}_{cnt}.bin"), url])


def fetch_until(fn, root: Path, url: str, size: int):
    for _ in range(40):
        try:
            return fn(SparseSource(root, size, PROBE_BLOCK))
        except MissingRange as m:
            fetch_blocks(m.blocks, root, url, size)
    raise RuntimeError(f"{url}: block fetch did not converge")


def log(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


def screen(date: str, work: Path) -> dict | None:
    url = f"{T.BASE_URL}{date[:4]}/tha_l1_sst_{date}_v01.cdf"
    h = head(url)
    root = work / date
    root.mkdir(parents=True, exist_ok=True)
    size = h["size"]

    def meta(src):
        c = T.open_day(src, size, date)
        sup = {n: T.support_values(c, n) for n in ("tha_sef_064_nspins", "tha_sef_064_atten",
                                                     "tha_sef_064_config")}
        leaves = [lf for lf in c.leaves(T.VAR) if lf[0] <= c.zvars[T.VAR].max_rec]
        return c, sup, leaves

    try:
        c, sup, leaves = fetch_until(meta, root, url, size)
    except CDFError as exc:
        log(f"  {date}: rejected ({exc})")
        return None
    nrec = c.zvars[T.VAR].max_rec + 1
    okset = {r for r in range(nrec) if sup["tha_sef_064_nspins"][r] == T.KEEP_NSPINS
             and sup["tha_sef_064_atten"][r] == T.KEEP_ATTEN
             and sup["tha_sef_064_config"][r] == T.KEEP_CONFIG}
    if len(okset) < T.MIN_SEF_RECORDS:
        log(f"  {date}: rejected ({len(okset)} policy records of {nrec})")
        return None

    def rec_off(r: int) -> int:
        leaf = next(lf for lf in leaves if lf[0] <= r <= lf[1])
        return leaf[2] + 12 + (r - leaf[0]) * T.REC_BYTES

    # One probe block per window: the first record starting at or after the
    # block boundary, then EST_WINDOW_RECORDS whole records inside the block.
    windows = []
    for w in range(EST_WINDOWS):
        r_guess = (2 * w + 1) * nrec // (2 * EST_WINDOWS)
        blk = rec_off(r_guess) // PROBE_BLOCK + 1
        r0 = r_guess
        while r0 < nrec and rec_off(r0) < blk * PROBE_BLOCK:
            r0 += 1
        rs = [r for r in range(r0, min(r0 + EST_WINDOW_RECORDS, nrec))]
        windows.append(rs)
    need = [(rec_off(r), T.REC_BYTES) for rs in windows for r in rs]
    fetch_blocks(SparseSource(root, size, PROBE_BLOCK).missing(need), root, url, size)

    def estimate(src):
        zeros = total = 0
        for rs in windows:
            for r in rs:
                if r not in okset:
                    continue
                rec = src.read(rec_off(r), T.REC_BYTES)
                if T.FILL in rec:
                    continue
                zeros += rec.count(0)
                total += len(rec)
        return zeros / total if total else 1.0

    zf = fetch_until(estimate, root, url, size)
    log(f"  {date}: size={size} records={nrec} policy={len(okset)} est_zero={zf:.4f}")
    if zf > EST_MAX_ZERO:
        return None
    return {"date": date, **h, "sef_records": nrec, "policy_records": len(okset),
            "est_zero_fraction": round(zf, 4)}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--work", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    a.work.mkdir(parents=True, exist_ok=True)
    listed = set()
    for y in range(int(T.FIRST_DATE[:4]), int(T.LAST_DATE[:4]) + 1):
        page = curl([f"{T.BASE_URL}{y}/"])
        names = set(re.findall(r"tha_l1_sst_(\d{8})_v(\d+)\.cdf", page))
        if any(v != "01" for _d, v in names):
            raise SystemExit(f"{y}: unexpected file versions {sorted(v for _d, v in names if v != '01')}")
        listed |= {d for d, _v in names if d[:4] == str(y)}
    d0 = dt.date(int(T.FIRST_DATE[:4]), int(T.FIRST_DATE[4:6]), int(T.FIRST_DATE[6:]))
    d1 = dt.date(int(T.LAST_DATE[:4]), int(T.LAST_DATE[4:6]), int(T.LAST_DATE[6:]))
    span = (d1 - d0).days + 1
    chosen: list[dict] = []
    offsets = [0] + [s * j for j in range(1, MAX_SHIFT + 1) for s in (1, -1)]
    with concurrent.futures.ThreadPoolExecutor(PARALLEL) as pool:
        for k in range(N_TARGETS):
            target = d0 + dt.timedelta(days=(2 * k + 1) * span // (2 * N_TARGETS))
            days = []
            for off in offsets:
                day = target + dt.timedelta(days=off)
                ds = day.strftime("%Y%m%d")
                if d0 <= day <= d1 and ds in listed and all(c["date"] != ds for c in chosen):
                    days.append(ds)
            got = None
            # Screen in offset order, PARALLEL at a time; the first acceptable
            # day in offset order wins (the result does not depend on timing).
            for i in range(0, len(days), PARALLEL):
                results = list(pool.map(lambda d: screen(d, a.work), days[i:i + PARALLEL]))
                good = [r for r in results if r]
                if good:
                    got = good[0]
                    break
            if not got:
                raise SystemExit(f"target {target}: no acceptable day within +/-{MAX_SHIFT} days")
            log(f"target {k} {target} -> {got['date']}")
            chosen.append(got)
    chosen.sort(key=lambda c: c["date"])
    with open(a.out, "w") as f:
        f.write("\t".join(T.SOURCES_HEADER) + "\n")
        for c in chosen:
            f.write("\t".join(str(x) for x in (c["date"], c["size"], c["etag"], c["last_modified"],
                                              c["sef_records"], c["policy_records"],
                                              c["est_zero_fraction"], "-")) + "\n")
    est = sum(c["policy_records"] for c in chosen) * T.REC_BYTES
    log(f"listed {len(listed)} days; selected {len(chosen)}; policy bytes ~{est}; "
        f"file bytes {sum(c['size'] for c in chosen)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
