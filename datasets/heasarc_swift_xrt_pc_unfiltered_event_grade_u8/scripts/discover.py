#!/usr/bin/env python3
"""Resolve the pinned Swift XRT PC w3 unfiltered-event selection (sources.tsv).

Discovery only; download.sh never runs this.  All network I/O goes through
curl subprocesses (HEASARC TAP, directory listings, small range requests).

1. HEASARC TAP swiftmastr: every observation segment of the month with its
   processing_version (cross-check only: the header PROCVER is authoritative).
2. List obs/<month>/ and then every obsid's xrt/event/ directory.  Only the
   file sw<obsid>xpcw3po_uf.evt.gz is a candidate (PC mode, window 3,
   pointed, unfiltered).  WT files (xwtw2*, incl. _ufre), slew files,
   cleaned files and other PC windows are never considered.
3. Range-GET the first 32 KiB (more if needed) of each candidate, decode the
   gzip prefix, walk to EXTNAME=EVENTS and read the header (PROCVER, grade
   subspace DSVAL1, GRADE TLMIN/TLMAX, last xrtpcgrade parameter list, table
   layout, window, mode).
4. Keep every file passing the regime checks with NAXIS2 >= 1000.

Outputs: <recipe>/sources.tsv (pinned selection), <recipe>/discovery_outcomes.tsv
(every obsid of the month with its outcome) and <work>/ listings.
"""
from __future__ import annotations

import argparse
import collections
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
import swift_fits as sf  # noqa: E402

BASE = "https://heasarc.gsfc.nasa.gov/FTP/swift/data/obs"
TAP = "https://heasarc.gsfc.nasa.gov/xamin/vo/tap/sync"
UA = "openzl-public-datasets-swift-xrt/1.0"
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


def tap_procver(mjd0: int, mjd1: int, work: Path) -> dict:
    q = ("SELECT obsid,start_time,xrt_expo_pc,processing_version FROM swiftmastr "
         f"WHERE start_time >= {mjd0} AND start_time < {mjd1}")
    raw = run_curl(["--max-time", "600", "-G", TAP, "--data-urlencode", "REQUEST=doQuery",
                    "--data-urlencode", "LANG=ADQL", "--data-urlencode", "FORMAT=text",
                    "--data-urlencode", "MAXREC=500000", "--data-urlencode", f"QUERY={q}"])
    (work / "swiftmastr.txt").write_bytes(raw)
    out = {}
    for line in raw.decode().splitlines():
        f = [x.strip() for x in line.split("|")]
        if len(f) == 4 and re.fullmatch(r"\d{11}", f[0]):
            out[f[0]] = (f[3], f[2])
    return out


def list_event_dir(month: str, obsid: str) -> list[str] | str:
    url = f"{BASE}/{month}/{obsid}/xrt/event/"
    p = subprocess.run(CURL + ["--max-time", "120", "-w", "\n%{http_code}", url], capture_output=True)
    if p.returncode != 0:
        return "curl_error"
    body, _, code = p.stdout.decode(errors="replace").rpartition("\n")
    if code.strip() == "404":
        return "no_xrt_event_dir"
    if code.strip() != "200":
        return f"listing_http_{code.strip()}"
    return sorted(set(re.findall(r'href="(sw\d{11}x[^"/]+\.evt\.gz)"', body)))


def probe(month: str, obsid: str):
    name = f"sw{obsid}xpcw3po_uf.evt.gz"
    url = f"{BASE}/{month}/{obsid}/xrt/event/{name}"
    rec = {"month": month, "obsid": obsid, "file_name": name, "url": url}
    listing = list_event_dir(month, obsid)
    if isinstance(listing, str):
        rec["status"] = listing
        return rec
    rec["other_files"] = len(listing) - (name in listing)
    if name not in listing:
        rec["status"] = "no_pc_w3_uf_file"
        return rec
    for nbytes in (32768, 131072, 524288):
        with tempfile.NamedTemporaryFile(prefix="hdr_") as hf:
            for attempt in range(4):
                p = subprocess.run(CURL + ["--suppress-connect-headers", "--max-time", "120",
                                           "-r", f"0-{nbytes - 1}", "-D", hf.name, "-o", "-", url],
                                   capture_output=True)
                if p.returncode == 0:
                    break
                time.sleep(5 * (attempt + 1))
            else:
                rec["status"] = "curl_error"
                return rec
            hdr_text = Path(hf.name).read_bytes().decode("latin-1")
        blocks = [b for b in re.split(r"\r?\n\r?\n", hdr_text) if b.startswith("HTTP/")]
        headers = blocks[-1] if blocks else ""
        sm = re.match(r"HTTP/\S+\s+(\d{3})", headers)
        code = sm.group(1) if sm else "000"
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
            raw = zlib.decompressobj(31).decompress(p.stdout)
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
    rec.update({
        "naxis1": ev.get("NAXIS1", ""), "naxis2": ev.get("NAXIS2", ""), "events_data_offset": dpos,
        "tstart": ev.get("TSTART", ""), "tstop": ev.get("TSTOP", ""),
        "date_obs": ev.get("DATE-OBS", ""), "object": ev.get("OBJECT", "").replace("\t", " "),
        "procver": ev.get("PROCVER", ""), "caldbver": ev.get("CALDBVER", ""),
        "events_checksum": ev.get("CHECKSUM", ""), "events_datasum": ev.get("DATASUM", ""),
    })
    bad = sf.regime_problems(prim, ev, obsid)
    if bad:
        rec["status"] = "regime:" + ";".join(bad)
        return rec
    try:
        goff, naxis1, naxis2 = sf.grade_column(ev)
    except sf.FitsError as exc:
        rec["status"] = f"schema:{exc}"
        return rec
    rec["grade_offset"] = goff
    rec["status"] = "below_min_events" if naxis2 < sf.MIN_EVENTS else "selected"
    return rec


SRC_COLS = ["month", "obsid", "file_name", "url", "size_bytes", "etag", "last_modified",
            "naxis1", "naxis2", "events_data_offset", "grade_offset", "tstart", "tstop",
            "date_obs", "object", "procver", "caldbver", "events_checksum", "events_datasum"]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe", required=True)
    ap.add_argument("--work", required=True)
    ap.add_argument("--month", default="2016_06")
    ap.add_argument("--mjd-range", default="57540,57570")
    ap.add_argument("--workers", type=int, default=8)
    a = ap.parse_args()
    recipe, work = Path(a.recipe), Path(a.work)
    work.mkdir(parents=True, exist_ok=True)
    mjd0, mjd1 = map(int, a.mjd_range.split(","))
    tap = tap_procver(mjd0, mjd1, work)
    print(f"tap rows={len(tap)} processing_version={dict(collections.Counter(v[0] for v in tap.values()))}",
          flush=True)
    listing = run_curl(["--max-time", "300", f"{BASE}/{a.month}/"]).decode(errors="replace")
    (work / f"listing_{a.month}.html").write_text(listing, encoding="utf-8")
    listed = sorted(set(re.findall(r'href="(\d{11})/"', listing)))
    if not listed:
        raise RuntimeError(f"empty listing for {a.month}")
    with cf.ThreadPoolExecutor(a.workers) as pool:
        recs = list(pool.map(lambda o: probe(a.month, o), listed))
    errs = [r for r in recs if r["status"] == "curl_error" or r["status"].startswith(("http_", "listing_http_"))]
    if errs:
        raise RuntimeError(f"{len(errs)} probes failed, e.g. {errs[0]}")
    for r in recs:
        r["tap_procver"] = tap.get(r["obsid"], ("not_in_tap", ""))[0]
    stat = collections.Counter(r["status"].split(":")[0] for r in recs)
    print(f"{a.month}: listed={len(listed)} outcomes={dict(stat)}", flush=True)
    for r in recs:
        if r["status"].startswith(("regime", "schema", "fits_error", "gzip_error", "header_not")):
            print(f"skipped {r['obsid']} {r['status']}", flush=True)
    sel = sorted((r for r in recs if r["status"] == "selected"), key=lambda r: r["obsid"])
    with (recipe / "discovery_outcomes.tsv").open("w", newline="") as fh:
        w = csv.writer(fh, delimiter="\t", lineterminator="\n")
        w.writerow(["month", "obsid", "status", "tap_procver", "size_bytes", "naxis2"])
        for r in recs:
            w.writerow([r["month"], r["obsid"], r["status"], r["tap_procver"],
                        r.get("size_bytes", "") or "-", r.get("naxis2", "") or "-"])
    with (recipe / "sources.tsv").open("w", newline="") as fh:
        w = csv.writer(fh, delimiter="\t", lineterminator="\n")
        w.writerow(SRC_COLS)
        for r in sel:
            w.writerow([r[c] for c in SRC_COLS])
    cal = collections.Counter(r["caldbver"] for r in sel)
    n2 = sorted(int(r["naxis2"]) for r in sel)
    print(f"selected={len(sel)} primary_bytes={sum(n2)} download_bytes={sum(r['size_bytes'] for r in sel)} "
          f"naxis2_min={n2[0] if n2 else 0} median={n2[len(n2) // 2] if n2 else 0} max={n2[-1] if n2 else 0} "
          f"caldbver={dict(cal)}")


if __name__ == "__main__":
    main()
