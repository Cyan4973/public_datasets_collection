#!/usr/bin/env python3
"""Resolve the pinned selection (sources.tsv) for heasarc_ixpe_gpd_l1_du2_pix_phas_track_adc_i16.

Documentation tooling run by discover.sh; download.sh never re-runs it.
It makes only metadata requests: directory listings, HEAD requests and one
small header range GET per candidate file. Network I/O goes through curl
subprocesses (the environment proxy lives in ~/.curlrc).

Selection
1. List https://heasarc.gsfc.nasa.gov/FTP/ixpe/data/obs/<cycle>/ for cycles
   01..05, then every observation directory's event_l1/ listing.
2. Keep detector-unit-2 Level-1 event files ixpe<seg>_det2_evt1_vNN.fits.gz
   only (det1/det3 never; encrypted *.gpg proprietary files and uncompressed
   .fits are skipped). If a segment is listed in several versions, keep the
   highest vNN.
3. Per observation directory, order the segments by listed size (smallest
   first, ties by segment number) and skip those listed below MIN_GZ. The
   download cost is dominated by the fixed table, which grows with file size.
   Try up to 3 segments: HEAD for the exact size/ETag/Last-Modified, then a
   128 KB range read of the headers. Require TELESCOP=IXPE, INSTRUME=GPD,
   DETNAM=DU2, FILE_LVL=1, OBS_MODE=OBSERVATION, OBS_ID matching the file
   name, a PIX_PHAS 'QI(n)' column without TZERO/TSCAL/TNULL, the
   ROI_SIZE/NUM_PIX/ROI-bound columns, and NAXIS2 >= N_EVENTS.
4. Keep at most one file per target (OBJECT, case/space-normalised, and no
   nominal position RA_OBJ/DEC_OBJ within 0.1 deg of a kept one), visiting
   directories in (cycle, directory) order, so the first observation of a
   target wins.
5. Skip files whose estimated prefix cost (0.70 x uncompressed headers+table
   + 2 MB heap allowance) exceeds --max-est (90 MB), so that a few very long
   segments do not consume the download budget. A skipped file does not
   claim its target.
6. Visit the eligible files round-robin over cycles and keep them until --n
   files, or until the estimated prefix download would exceed --budget bytes.
"""
from __future__ import annotations

import argparse
import math
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ixpe_fits as F  # noqa: E402

BASE = "https://heasarc.gsfc.nasa.gov/FTP/ixpe/data/obs"
CYCLES = ["01", "02", "03", "04", "05"]
COLUMNS = ["cycle", "obs_dir", "file_name", "url", "size_bytes", "last_modified", "etag",
           "obs_id", "object", "ra_obj", "dec_obj", "date_obs", "ontime_s", "zsupthr", "naxis1", "naxis2", "pcount",
           "table_offset", "heap_start", "pix_offset", "events_checksum", "events_datasum", "procver",
           "table_sha256", "pix_sha256"]
# Compressed bytes per uncompressed table byte (probe: 0.63) plus a heap
# allowance for N_EVENTS events (~1.1 MB gzip per 3,000 events on the probe);
# used only for the download budget estimate.
EST_TABLE_RATIO = 0.70
EST_HEAP_BYTES = 2_000_000
SAME_TARGET_DEG = 0.1
LISTING_RE = re.compile(r'href="(ixpe(\d{8})_det2_evt1_v(\d+)\.fits\.gz)">[^<]*</a>\s+\S+\s+\S+\s+([\d.]+)([KMG]?)')
UNIT = {"": 1, "K": 1024, "M": 1024 ** 2, "G": 1024 ** 3}


def separation_deg(ra1, dec1, ra2, dec2):
    r1, d1, r2, d2 = map(math.radians, (ra1, dec1, ra2, dec2))
    c = math.sin(d1) * math.sin(d2) + math.cos(d1) * math.cos(d2) * math.cos(r1 - r2)
    return math.degrees(math.acos(max(-1.0, min(1.0, c))))


def curl(*args: str, binary: bool = False):
    out = subprocess.run(["curl", "-sS", "-L", "--fail", "--connect-timeout", "30", "--max-time", "180", *args],
                         check=True, capture_output=True)
    return out.stdout if binary else out.stdout.decode("utf-8", "replace")


def head(url: str):
    text = curl("-I", url)
    block = [b for b in text.split("\r\n\r\n") if b.strip()][-1]
    hdr = {}
    for line in block.splitlines()[1:]:
        if ":" in line:
            k, v = line.split(":", 1)
            hdr[k.strip().lower()] = v.strip()
    return int(hdr["content-length"]), hdr.get("last-modified", ""), hdr.get("etag", "").strip('"')


def read_headers(url: str):
    for nbytes in (131072, 524288, 2097152):
        raw = F.decompress_prefix(curl("-r", f"0-{nbytes - 1}", url, binary=True))
        try:
            return F.locate_events(raw)
        except F.FitsError as exc:
            if "truncated" not in str(exc):
                raise
    raise F.FitsError("headers not found in first 2 MB")


def check(prim, ev, fname):
    for key, want in (("TELESCOP", "IXPE"), ("INSTRUME", "GPD"), ("DETNAM", "DU2"), ("FILE_LVL", "1"),
                      ("OBS_MODE", "OBSERVATION")):
        if str(prim.get(key, "")).strip() != want or str(ev.get(key, prim.get(key))).strip() != want:
            raise F.FitsError(f"{key}={prim.get(key)!r}/{ev.get(key)!r}, want {want!r}")
    if str(ev.get("OBS_ID")).strip() != fname[4:12]:
        raise F.FitsError(f"OBS_ID {ev.get('OBS_ID')!r} does not match file name")
    F.check_native_regime(ev)
    lay = F.pix_layout(ev)
    if lay["naxis2"] < F.N_EVENTS:
        raise F.FitsError(f"only {lay['naxis2']} rows")
    return lay


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--min-gz", type=int, default=8_000_000)
    ap.add_argument("--n", type=int, default=80)
    ap.add_argument("--budget", type=int, default=3_000_000_000)
    ap.add_argument("--max-est", type=int, default=90_000_000,
                    help="skip files whose estimated prefix (table + kept heap) exceeds this")
    args = ap.parse_args()

    candidates = []
    for cyc in CYCLES:
        dirs = sorted(set(re.findall(r'href="(\d{8})/"', curl(f"{BASE}/{cyc}/"))))
        print(f"cycle {cyc}: {len(dirs)} observation dirs", flush=True)
        for d in dirs:
            try:
                listing = curl(f"{BASE}/{cyc}/{d}/event_l1/")
            except subprocess.CalledProcessError:
                print(f"  {cyc}/{d}: no event_l1 listing", flush=True)
                continue
            best = {}
            for fname, seg, ver, num, unit in LISTING_RE.findall(listing):
                approx = int(float(num) * UNIT[unit])
                if seg not in best or int(ver) > int(best[seg][1]):
                    best[seg] = (fname, ver, approx)
            gpg = len(set(re.findall(r'href="(ixpe\d{8}_det2_evt1_v\d+\.fits\.gz\.gpg)"', listing)))
            files = sorted(((v[2], seg, v[0]) for seg, v in best.items()))
            candidates.append((cyc, d, files, gpg))

    rows, eligible, seen_objects, seen_pos, est_total = [], [], set(), [], 0
    stats = {"dirs": len(candidates), "no_public_det2": 0, "none_usable": 0, "header_reject": 0,
             "dup_object": 0, "too_costly": 0, "budget_stop": 0}
    for cyc, d, files, gpg in candidates:
        if not files:
            stats["no_public_det2"] += 1
            print(f"  {cyc}/{d}: no public det2 evt1 gzip (gpg={gpg})", flush=True)
            continue
        pick = None
        tries = 0
        for approx, _seg, fname in files:
            if approx < args.min_gz:
                continue
            if tries >= 3:
                break
            tries += 1
            url = f"{BASE}/{cyc}/{d}/event_l1/{fname}"
            try:
                size, lm, etag = head(url)
                prim, ev, table_off = read_headers(url)
                lay = check(prim, ev, fname)
            except (F.FitsError, KeyError, subprocess.CalledProcessError) as exc:
                stats["header_reject"] += 1
                print(f"  {cyc}/{d} {fname}: reject: {exc}", flush=True)
                continue
            pick = (fname, url, size, lm, etag, prim, ev, table_off, lay)
            break
        if pick is None:
            stats["none_usable"] += 1
            print(f"  {cyc}/{d}: no usable det2 segment", flush=True)
            continue
        fname, url, size, lm, etag, prim, ev, table_off, lay = pick
        obj = str(ev.get("OBJECT", prim.get("OBJECT", ""))).strip()
        key = re.sub(r"[^A-Z0-9+\-.]", "", obj.upper())
        try:
            ra, dec = float(ev.get("RA_OBJ", prim.get("RA_OBJ"))), float(ev.get("DEC_OBJ", prim.get("DEC_OBJ")))
        except (TypeError, ValueError):
            ra = dec = None
        near = ra is not None and any(separation_deg(ra, dec, r2, d2) < SAME_TARGET_DEG for r2, d2 in seen_pos)
        if not key or ra is None or key in seen_objects or near:
            stats["dup_object"] += 1
            print(f"  {cyc}/{d} {fname}: target {obj!r} already selected", flush=True)
            continue
        est = min(size, int(EST_TABLE_RATIO * F.table_end(table_off, lay)) + EST_HEAP_BYTES)
        if est > args.max_est:
            stats["too_costly"] += 1
            print(f"  {cyc}/{d} {fname}: est_prefix={est} above --max-est (rows={lay['naxis2']}); skipped", flush=True)
            continue
        seen_objects.add(key)
        seen_pos.append((ra, dec))
        eligible.append({"_est": est,
            "cycle": cyc, "obs_dir": d, "file_name": fname, "url": url, "size_bytes": size,
            "last_modified": lm, "etag": etag, "obs_id": ev["OBS_ID"], "object": obj,
            "ra_obj": ra, "dec_obj": dec, "date_obs": ev.get("DATE-OBS", ""), "ontime_s": ev.get("ONTIME", ""),
            "zsupthr": ev.get("ZSUPTHR", "-"), "naxis1": lay["naxis1"], "naxis2": lay["naxis2"],
            "pcount": lay["pcount"], "table_offset": table_off, "heap_start": lay["heap_start"],
            "pix_offset": lay["pix_off"], "events_checksum": ev.get("CHECKSUM", ""),
            "events_datasum": ev.get("DATASUM", ""), "procver": ev.get("PROCVER", prim.get("PROCVER", "")),
            "table_sha256": "-", "pix_sha256": "-",
        })
        print(f"  eligible {cyc}/{d} {fname} size={size} rows={lay['naxis2']} object={obj!r} est_prefix={est}",
              flush=True)

    # Budget: visit eligible files round-robin over cycles, so a budget stop
    # thins every cycle instead of dropping the late ones.
    per_cycle = {}
    for r in eligible:
        per_cycle.setdefault(r["cycle"], []).append(r)
    order = []
    for k in range(max((len(v) for v in per_cycle.values()), default=0)):
        for cyc in sorted(per_cycle):
            if k < len(per_cycle[cyc]):
                order.append(per_cycle[cyc][k])
    for r in order:
        if est_total + r["_est"] > args.budget or len(rows) >= args.n:
            stats["budget_stop"] += 1
            print(f"  budget/n: skip {r['cycle']}/{r['obs_dir']} {r['file_name']} est_prefix={r['_est']}", flush=True)
            continue
        est_total += r["_est"]
        rows.append(r)
    rows.sort(key=lambda r: (r["cycle"], r["obs_dir"]))
    for r in rows:
        print(f"  keep {r['cycle']}/{r['obs_dir']} {r['file_name']} size={r['size_bytes']} rows={r['naxis2']} "
              f"object={r['object']!r} est_prefix={r['_est']}", flush=True)

    with open(args.out, "w", encoding="utf-8") as fh:
        fh.write("\t".join(COLUMNS) + "\n")
        for r in rows:
            fh.write("\t".join(str(r[c]).replace("\t", " ") for c in COLUMNS) + "\n")
    print(f"stats {stats}")
    print(f"kept {len(rows)} files, gzip total {sum(r['size_bytes'] for r in rows)}, "
          f"rows {sum(r['naxis2'] for r in rows)}, est prefix bytes {est_total}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
