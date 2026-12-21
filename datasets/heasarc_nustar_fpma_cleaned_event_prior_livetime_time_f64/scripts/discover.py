#!/usr/bin/env python3
"""Resolve the pinned NuSTAR FPMA mode-01 cleaned-event selection (sources.tsv).

Discovery only; download.sh never runs this.  All network I/O goes through
curl subprocesses (the HEASARC TAP service and small HTTP range requests).
Steps:

1. Query the HEASARC TAP table numaster for every observation with
   software_version == SOFTVER (the single NuSTARDAS v2.1.5 / HEASoft 6.35
   pipeline build), status 'archived' and observation_mode 'SCIENCE'.
2. For each such obsid (sorted by start time, then obsid), range-GET the
   first 64 KiB (more if needed) of
   obs/<obsid[1:3]>/<obsid[0]>/<obsid>/event_cl/nu<obsid>A01_cl.evt.gz;
   HTTP 404 means no FPMA mode-01 cleaned file.  Decode the gzip prefix,
   walk to EXTNAME=EVENTS and read the header.
3. A file is eligible if its headers pass nustar_fits.regime_problems, the
   TIME and PRIOR columns are unique scalar 1D columns in seconds, NAXIS2 >=
   MIN_EVENTS, and the gzip size is <= MAX_GZ_BYTES (bounds single very
   bright sources; no file is ever truncated or sharded).
4. If the eligible set exceeds --target-bytes of primary output
   (16 bytes per event: PRIOR + TIME), keep m evenly spaced eligible files
   (indices floor(j*n/m), j < m, in start-time order) with the smallest m
   whose primary size reaches --target-bytes.

Outputs: <recipe>/sources.tsv (pinned selection) and
<work>/candidates.tsv (every probed obsid with its outcome).
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import csv
import re
import subprocess
import sys
import tempfile
import time
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import nustar_fits as nf  # noqa: E402

BASE = "https://heasarc.gsfc.nasa.gov/FTP/nustar/data/obs"
TAP = "https://heasarc.gsfc.nasa.gov/xamin/vo/tap/sync"
UA = "openzl-public-datasets-nustar-fpma/1.0"
CURL = ["curl", "--silent", "--show-error", "--location", "--user-agent", UA,
        "--retry", "6", "--retry-delay", "5", "--retry-all-errors",
        "--connect-timeout", "30", "--speed-limit", "512", "--speed-time", "60"]


def run_curl(args: list[str], tries: int = 4) -> bytes:
    last = None
    for attempt in range(tries):
        p = subprocess.run(CURL + args, capture_output=True)
        if p.returncode == 0:
            return p.stdout
        last = p.stderr.decode(errors="replace").strip()
        time.sleep(5 * (attempt + 1))
    raise RuntimeError(f"curl failed {args[-1]}: {last}")


def file_url(obsid: str) -> tuple[str, str]:
    name = f"nu{obsid}A01_cl.evt.gz"
    return name, f"{BASE}/{obsid[1:3]}/{obsid[0]}/{obsid}/event_cl/{name}"


def tap_rows(work: Path):
    q = ("SELECT obsid,time,exposure_a,software_version,caldb_version,status,observation_mode "
         f"FROM numaster WHERE software_version = '{nf.SOFTVER}' AND status = 'archived' "
         "AND observation_mode = 'SCIENCE'")
    raw = run_curl(["--max-time", "600", "-G", TAP, "--data-urlencode", "REQUEST=doQuery",
                    "--data-urlencode", "LANG=ADQL", "--data-urlencode", "FORMAT=text",
                    "--data-urlencode", "MAXREC=100000", "--data-urlencode", f"QUERY={q}"])
    (work / "numaster.txt").write_bytes(raw)
    rows = []
    for line in raw.decode().splitlines():
        f = [x.strip() for x in line.split("|")]
        if len(f) != 7 or not re.fullmatch(r"\d{11}", f[0]):
            continue
        if f[3] != nf.SOFTVER or f[5] != "archived" or f[6] != "SCIENCE":
            raise RuntimeError(f"TAP filter not honoured: {f}")
        rows.append((float(f[1]), f[0], float(f[2] or 0.0), f[4]))
    if not rows:
        raise RuntimeError("TAP query returned no rows")
    rows.sort()
    return rows


def probe(obsid: str):
    name, url = file_url(obsid)
    rec = {"obsid": obsid, "file_name": name, "url": url}
    for nbytes in (65536, 262144, 1048576):
        with tempfile.NamedTemporaryFile(prefix="hdr_") as hf:
            for attempt in range(4):
                p = subprocess.run(CURL + ["--suppress-connect-headers", "--max-time", "120",
                                           "-r", f"0-{nbytes - 1}", "-D", hf.name, "-o", "-",
                                           url],
                                   capture_output=True)
                if p.returncode == 0:
                    break
                time.sleep(5 * (attempt + 1))
            else:
                rec["status"] = "curl_error"
                return rec
            hdr_text = Path(hf.name).read_bytes().decode("latin-1")
        # Last response block only (after any proxy CONNECT or redirect blocks).
        blocks = [b for b in re.split(r"\r?\n\r?\n", hdr_text) if b.startswith("HTTP/")]
        headers = blocks[-1] if blocks else ""
        sm = re.match(r"HTTP/\S+\s+(\d{3})", headers)
        code = sm.group(1) if sm else "000"
        body = p.stdout
        if code == "404":
            rec["status"] = "no_a01_cl_file"
            return rec
        if code != "206":
            rec["status"] = f"http_{code}"
            return rec
        m = re.search(r"(?im)^content-range:\s*bytes\s+\d+-\d+/(\d+)", headers)
        e = re.search(r'(?im)^etag:\s*"?([^"\r\n]+)"?', headers)
        lm = re.search(r"(?im)^last-modified:\s*(.+?)\s*$", headers)
        if not m:
            rec["status"] = "no_content_range"
            return rec
        rec["size_bytes"] = int(m.group(1))
        rec["etag"] = e.group(1) if e else ""
        rec["last_modified"] = lm.group(1) if lm else ""
        try:
            raw = zlib.decompressobj(31).decompress(body)
            prim, ev, dpos = nf.find_events(raw)
        except nf.FitsError as exc:
            if str(exc) == "truncated" and nbytes < rec["size_bytes"]:
                continue
            rec["status"] = f"fits_error:{exc}"
            return rec
        except zlib.error as exc:
            rec["status"] = f"gzip_error:{exc}"
            return rec
        break
    else:
        rec["status"] = "header_not_reached"
        return rec
    try:
        offs, naxis1, naxis2 = nf.scalar_d_offsets(ev)
    except nf.FitsError as exc:
        rec["status"] = f"schema:{exc}"
        return rec
    rec.update({
        "naxis1": naxis1, "naxis2": naxis2, "events_data_offset": dpos,
        "time_offset": offs["TIME"], "prior_offset": offs["PRIOR"],
        "tstart": ev.get("TSTART", ""), "tstop": ev.get("TSTOP", ""),
        "date_obs": ev.get("DATE-OBS", ""), "object": ev.get("OBJECT", "").replace("\t", " "),
        "softver": ev.get("SOFTVER", ""), "caldbver": ev.get("CALDBVER", ""),
        "clockapp": ev.get("CLOCKAPP", ""), "exposure": ev.get("EXPOSURE", ""),
        "deadc": prim.get("DEADC", ""),
        "events_checksum": ev.get("CHECKSUM", ""), "events_datasum": ev.get("DATASUM", ""),
    })
    bad = nf.regime_problems(prim, ev, obsid)
    if bad:
        rec["status"] = "regime:" + ";".join(bad)
    elif naxis2 < nf.MIN_EVENTS:
        rec["status"] = "below_min_events"
    elif rec["size_bytes"] > nf.MAX_GZ_BYTES:
        rec["status"] = "above_max_gz"
    else:
        rec["status"] = "eligible"
    return rec


SRC_COLS = ["obsid", "file_name", "url", "size_bytes", "etag", "last_modified",
            "naxis1", "naxis2", "events_data_offset", "time_offset", "prior_offset",
            "tstart", "tstop", "date_obs", "object", "softver", "caldbver", "clockapp",
            "exposure", "deadc", "events_checksum", "events_datasum"]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe", required=True)
    ap.add_argument("--work", required=True)
    ap.add_argument("--target-bytes", type=int, default=150_000_000)
    ap.add_argument("--workers", type=int, default=6)
    a = ap.parse_args()
    recipe, work = Path(a.recipe), Path(a.work)
    work.mkdir(parents=True, exist_ok=True)
    tap = tap_rows(work)
    print(f"tap rows={len(tap)}", flush=True)
    obsids = [r[1] for r in tap]
    with cf.ThreadPoolExecutor(a.workers) as pool:
        recs = list(pool.map(probe, obsids))
    errs = [r for r in recs if r["status"] == "curl_error" or r["status"].startswith("http_")]
    if errs:
        raise RuntimeError(f"{len(errs)} probes failed, e.g. {errs[0]}")
    stat: dict[str, int] = {}
    for r in recs:
        k = r["status"].split(":")[0]
        stat[k] = stat.get(k, 0) + 1
    print(f"probed={len(recs)} {stat}", flush=True)
    with (work / "candidates.tsv").open("w", newline="") as fh:
        w = csv.writer(fh, delimiter="\t", lineterminator="\n")
        w.writerow(["obsid", "status", "size_bytes", "naxis2", "date_obs", "object"])
        for r in recs:
            w.writerow([r["obsid"], r["status"], r.get("size_bytes", ""), r.get("naxis2", ""),
                        r.get("date_obs", ""), r.get("object", "")])
    elig = [r for r in recs if r["status"] == "eligible"]  # already in start-time order
    total_all = sum(16 * r["naxis2"] for r in elig)
    n = len(elig)
    chosen = elig
    if total_all > a.target_bytes:
        for m in range(1, n + 1):
            idx = sorted({(j * n) // m for j in range(m)})
            pick = [elig[i] for i in idx]
            if sum(16 * r["naxis2"] for r in pick) >= a.target_bytes:
                chosen = pick
                break
    print(f"eligible={n} eligible_primary_bytes={total_all} eligible_download_bytes="
          f"{sum(r['size_bytes'] for r in elig)} selected={len(chosen)}", flush=True)
    with (recipe / "sources.tsv").open("w", newline="") as fh:
        w = csv.writer(fh, delimiter="\t", lineterminator="\n")
        w.writerow(SRC_COLS)
        for r in chosen:
            w.writerow([r[c] for c in SRC_COLS])
    print(f"selected={len(chosen)} primary_bytes={sum(16 * r['naxis2'] for r in chosen)} "
          f"download_bytes={sum(r['size_bytes'] for r in chosen)}")


if __name__ == "__main__":
    main()
