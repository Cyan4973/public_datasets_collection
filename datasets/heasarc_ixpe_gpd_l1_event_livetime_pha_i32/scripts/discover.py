#!/usr/bin/env python3
"""Resolve the pinned selection (sources.tsv) for heasarc_ixpe_gpd_l1_event_livetime_pha_i32.

Documentation tooling run by discover.sh; download.sh never re-runs it.
It makes only metadata requests: directory listings, HEAD requests and one
small header range GET per candidate file. Network I/O goes through curl
subprocesses (the environment proxy lives in ~/.curlrc).

Selection
1. List https://heasarc.gsfc.nasa.gov/FTP/ixpe/data/obs/<cycle>/ for cycles
   01..05, then every observation directory's event_l1/ listing.
2. Keep detector-unit-1 Level-1 event files ixpe<seg>_det1_evt1_vNN.fits.gz
   (encrypted *.gpg proprietary files are skipped). If a segment is listed
   in several versions, keep the highest vNN.
3. Per observation directory, take the lowest-numbered segment whose exact
   gzip size (HEAD) lies in [MIN_GZ, MAX_GZ].
4. Range-read its first bytes and parse the primary + EVENTS headers. Require
   TELESCOP=IXPE, INSTRUME=GPD, DETNAM=DU1, FILE_LVL=1, OBS_MODE=OBSERVATION,
   OBS_ID matching the file name, and an EVENTS layout with LIVETIME '1J' 'us'
   (no TZERO/TSCAL/TNULL) and TIME '1D'.
5. Keep at most one file per target (OBJECT, case/space-normalised, and no
   nominal position RA_OBJ/DEC_OBJ within 0.1 deg of a kept one), visiting
   directories in (cycle, directory) order, so the first observation of a
   target wins.
6. Visit the eligible files round-robin over cycles and keep them until --n
   files or until the estimated prefix download would exceed --budget bytes.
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
           "obs_id", "object", "ra_obj", "dec_obj", "date_obs", "ontime_s", "naxis1", "naxis2", "table_offset",
           "livetime_offset", "events_checksum", "events_datasum", "procver", "table_sha256"]
# Compressed bytes per uncompressed table byte measured on probes (0.66-0.73);
# used only for the download budget estimate.
EST_TABLE_RATIO = 0.75
# Two observations whose nominal target positions (RA_OBJ/DEC_OBJ) lie within
# this angle are the same target, whatever the OBJECT spelling.
SAME_TARGET_DEG = 0.1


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
    block = text.split("\r\n\r\n")
    block = [b for b in block if b.strip()][-1]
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


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--min-gz", type=int, default=20_000_000)
    ap.add_argument("--max-gz", type=int, default=300_000_000)
    ap.add_argument("--n", type=int, default=80)
    ap.add_argument("--budget", type=int, default=3_150_000_000)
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
            for name in set(re.findall(r'href="(ixpe(\d{8})_det1_evt1_v(\d+)\.fits\.gz)"', listing)):
                fname, seg, ver = name
                if seg not in best or int(ver) > int(best[seg][2]):
                    best[seg] = name
            gpg = len(set(re.findall(r'href="(ixpe\d{8}_det1_evt1_v\d+\.fits\.gz\.gpg)"', listing)))
            candidates.append((cyc, d, [best[s][0] for s in sorted(best)], gpg))

    rows, eligible, seen_objects, seen_pos, est_total = [], [], set(), [], 0
    stats = {"dirs": len(candidates), "no_public_det1": 0, "size_window": 0, "header_reject": 0,
             "dup_object": 0, "budget_stop": 0}
    for cyc, d, files, gpg in candidates:
        if not files:
            stats["no_public_det1"] += 1
            print(f"  {cyc}/{d}: no public det1 evt1 (gpg={gpg})", flush=True)
            continue
        pick = None
        for fname in files:
            url = f"{BASE}/{cyc}/{d}/event_l1/{fname}"
            size, lm, etag = head(url)
            if args.min_gz <= size <= args.max_gz:
                pick = (fname, url, size, lm, etag)
                break
        if pick is None:
            stats["size_window"] += 1
            continue
        fname, url, size, lm, etag = pick
        try:
            prim, ev, table_off = read_headers(url)
            for key, want in (("TELESCOP", "IXPE"), ("INSTRUME", "GPD"), ("DETNAM", "DU1"), ("FILE_LVL", "1"),
                              ("OBS_MODE", "OBSERVATION")):
                if str(prim.get(key, "")).strip() != want or str(ev.get(key, prim.get(key))).strip() != want:
                    raise F.FitsError(f"{key}={prim.get(key)!r}/{ev.get(key)!r}, want {want!r}")
            if str(ev.get("OBS_ID")).strip() != fname[4:12]:
                raise F.FitsError(f"OBS_ID {ev.get('OBS_ID')!r} does not match file name")
            lt_off, _t_off, naxis1, naxis2 = F.livetime_layout(ev)
        except (F.FitsError, KeyError) as exc:
            stats["header_reject"] += 1
            print(f"  {cyc}/{d} {fname}: header reject: {exc}", flush=True)
            continue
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
        est = int(EST_TABLE_RATIO * (table_off + naxis1 * naxis2))
        seen_objects.add(key)
        seen_pos.append((ra, dec))
        eligible.append({"_est": est,
            "cycle": cyc, "obs_dir": d, "file_name": fname, "url": url, "size_bytes": size,
            "last_modified": lm, "etag": etag, "obs_id": ev["OBS_ID"], "object": obj,
            "ra_obj": ra, "dec_obj": dec,
            "date_obs": ev.get("DATE-OBS", ""), "ontime_s": ev.get("ONTIME", ""), "naxis1": naxis1,
            "naxis2": naxis2, "table_offset": table_off, "livetime_offset": lt_off,
            "events_checksum": ev.get("CHECKSUM", ""), "events_datasum": ev.get("DATASUM", ""),
            "procver": ev.get("PROCVER", prim.get("PROCVER", "")), "table_sha256": "-",
        })
        print(f"  eligible {cyc}/{d} {fname} size={size} rows={naxis2} object={obj!r} est_prefix={est}", flush=True)

    # Budget: visit eligible files round-robin over cycles (first eligible of
    # cycle 01, of 02, ..., then the second of each, ...), so a budget stop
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
