#!/usr/bin/env python3
"""Resolve the pinned Swift XRT PC w3 cleaned-event selection (sources.tsv).

Discovery only; download.sh never runs this.  All network I/O goes through
curl subprocesses (the HEASARC TAP service, monthly directory listings and
small HTTP range requests).  Steps:

1. Query the HEASARC TAP table swiftmastr for every observation segment with
   start_time in [first month, last month] (obsid, start_time, xrt_expo_pc,
   processing_version).
2. For each month directory obs/YYYY_MM/ (in calendar order, starting at
   --first-month), fetch the listing and keep obsids that are listed there,
   have xrt_expo_pc > 0 and processing_version == 3.20.02.
3. Range-GET the first 16 KiB (more if needed) of
   obs/YYYY_MM/<obsid>/xrt/event/sw<obsid>xpcw3po_cl.evt.gz; HTTP 404 means
   the segment has no standard-window (w3) PC cleaned file.  Decode the gzip
   prefix, walk to EXTNAME=EVENTS and read the header.
4. Keep files passing the regime checks (swift_fits.regime_problems) and
   NAXIS2 >= 1000.  Months are taken whole, in order, until the cumulative
   primary size (8 * NAXIS2) reaches --target-bytes.

Outputs: <recipe>/sources.tsv (pinned selection) and
<work>/candidates.tsv (every probed obsid with its outcome).
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import csv
import datetime as dt
import re
import subprocess
import sys
import tempfile
import time
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import swift_fits as sf  # noqa: E402

BASE = "https://heasarc.gsfc.nasa.gov/FTP/swift/data/obs"
TAP = "https://heasarc.gsfc.nasa.gov/xamin/vo/tap/sync"
UA = "openzl-public-datasets-swift-xrt/1.0"
MJD0 = dt.date(1858, 11, 17)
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


def month_iter(first: str, last: str):
    y, m = map(int, first.split("_"))
    ly, lm = map(int, last.split("_"))
    while (y, m) <= (ly, lm):
        yield f"{y:04d}_{m:02d}"
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)


def mjd(month: str) -> int:
    y, m = map(int, month.split("_"))
    return (dt.date(y, m, 1) - MJD0).days


def tap_rows(first: str, last: str, work: Path):
    y, m = map(int, last.split("_"))
    end = f"{y + (m == 12):04d}_{1 if m == 12 else m + 1:02d}"
    q = ("SELECT obsid,start_time,xrt_expo_pc,processing_version FROM swiftmastr "
         f"WHERE start_time >= {mjd(first)} AND start_time < {mjd(end)}")
    raw = run_curl(["--max-time", "600", "-G", TAP, "--data-urlencode", "REQUEST=doQuery",
                    "--data-urlencode", "LANG=ADQL", "--data-urlencode", "FORMAT=text",
                    "--data-urlencode", "MAXREC=500000", "--data-urlencode", f"QUERY={q}"])
    (work / "swiftmastr.txt").write_bytes(raw)
    rows = {}
    for line in raw.decode().splitlines():
        f = [x.strip() for x in line.split("|")]
        if len(f) != 4 or not re.fullmatch(r"\d{11}", f[0]):
            continue
        month = (MJD0 + dt.timedelta(days=float(f[1]))).strftime("%Y_%m")
        rows[f[0]] = (month, float(f[2] or 0.0), f[3])
    if not rows:
        raise RuntimeError("TAP query returned no rows")
    return rows


def probe(month: str, obsid: str):
    name = f"sw{obsid}xpcw3po_cl.evt.gz"
    url = f"{BASE}/{month}/{obsid}/xrt/event/{name}"
    rec = {"month": month, "obsid": obsid, "file_name": name, "url": url}
    for nbytes in (16384, 65536, 262144):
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
            rec["status"] = "no_w3_pc_cl_file"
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
            prim, ev, dpos = sf.find_events(raw)
        except sf.FitsError as exc:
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
        toff, naxis1, naxis2 = sf.time_column(ev)
    except sf.FitsError as exc:
        rec["status"] = f"schema:{exc}"
        return rec
    rec.update({
        "naxis1": naxis1, "naxis2": naxis2, "events_data_offset": dpos, "time_offset": toff,
        "tstart": ev.get("TSTART", ""), "tstop": ev.get("TSTOP", ""),
        "date_obs": ev.get("DATE-OBS", ""), "object": ev.get("OBJECT", "").replace("\t", " "),
        "procver": ev.get("PROCVER", ""), "caldbver": ev.get("CALDBVER", ""),
        "timepixr": ev.get("TIMEPIXR", ""), "events_checksum": ev.get("CHECKSUM", ""),
        "events_datasum": ev.get("DATASUM", ""),
    })
    bad = sf.regime_problems(prim, ev, obsid)
    if bad:
        rec["status"] = "regime:" + ";".join(bad)
    elif naxis2 < sf.MIN_EVENTS:
        rec["status"] = "below_min_events"
    else:
        rec["status"] = "selected"
    return rec


SRC_COLS = ["month", "obsid", "file_name", "url", "size_bytes", "etag", "last_modified",
            "naxis1", "naxis2", "events_data_offset", "time_offset", "tstart", "tstop",
            "date_obs", "object", "procver", "caldbver", "timepixr", "events_checksum",
            "events_datasum"]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe", required=True)
    ap.add_argument("--work", required=True)
    ap.add_argument("--first-month", default="2025_01")
    ap.add_argument("--last-month", default="2025_12")
    ap.add_argument("--target-bytes", type=int, default=120_000_000)
    ap.add_argument("--workers", type=int, default=6)
    a = ap.parse_args()
    recipe, work = Path(a.recipe), Path(a.work)
    work.mkdir(parents=True, exist_ok=True)
    tap = tap_rows(a.first_month, a.last_month, work)
    print(f"tap rows={len(tap)}", flush=True)
    selected, allrecs, total = [], [], 0
    for month in month_iter(a.first_month, a.last_month):
        listing = run_curl(["--max-time", "300", f"{BASE}/{month}/"]).decode(errors="replace")
        listed = sorted(set(re.findall(r'href="(\d{11})/"', listing)))
        if not listed:
            raise RuntimeError(f"empty listing for {month}")
        cands = [o for o in listed if o in tap and tap[o][0] == month and tap[o][1] > 0
                 and tap[o][2] == sf.PROCVER]
        not_in_tap = sum(1 for o in listed if o not in tap)
        with cf.ThreadPoolExecutor(a.workers) as pool:
            recs = list(pool.map(lambda o: probe(month, o), cands))
        errs = [r for r in recs if r["status"] in ("curl_error",) or r["status"].startswith("http_")]
        if errs:
            raise RuntimeError(f"{month}: {len(errs)} probes failed, e.g. {errs[0]}")
        sel = [r for r in recs if r["status"] == "selected"]
        mbytes = sum(8 * r["naxis2"] for r in sel)
        selected += sel
        allrecs += recs
        total += mbytes
        stat = {}
        for r in recs:
            k = r["status"].split(":")[0]
            stat[k] = stat.get(k, 0) + 1
        print(f"{month}: listed={len(listed)} not_in_tap={not_in_tap} probed={len(cands)} "
              f"{stat} selected={len(sel)} bytes={mbytes} cumulative={total}", flush=True)
        if total >= a.target_bytes:
            break
    with (work / "candidates.tsv").open("w", newline="") as fh:
        w = csv.writer(fh, delimiter="\t", lineterminator="\n")
        w.writerow(["month", "obsid", "status", "size_bytes", "naxis2"])
        for r in allrecs:
            w.writerow([r["month"], r["obsid"], r["status"], r.get("size_bytes", ""), r.get("naxis2", "")])
    selected.sort(key=lambda r: (r["month"], r["obsid"]))
    with (recipe / "sources.tsv").open("w", newline="") as fh:
        w = csv.writer(fh, delimiter="\t", lineterminator="\n")
        w.writerow(SRC_COLS)
        for r in selected:
            w.writerow([r[c] for c in SRC_COLS])
    print(f"selected={len(selected)} primary_bytes={total} "
          f"download_bytes={sum(r['size_bytes'] for r in selected)}")


if __name__ == "__main__":
    main()
