#!/usr/bin/env python3
"""Resolve the pinned Swift BAT survey DPH selection (sources.tsv).

Discovery only; download.sh never runs this.  All network I/O goes through
curl subprocesses (directory listings and small range requests).

1. Month buckets: N_MONTHS archive months evenly spaced over 2005_01..2025_12
   (obs/<YYYY_MM>/ = month of observation start), index round(i*251/(N-1)).
2. In each month, sort the listed 11-digit obsid directories and take a fixed
   window of WINDOW consecutive obsids starting at the middle of the list
   (wrapping), so the pick does not depend on the obsid numbering scheme.
3. List each window obsid's bat/survey/ directory.  Only pointed survey DPH
   files sw<obsid>bsvpbo<hex>g<hex>.dph.gz are candidates (TOO-commanded
   bsvtoo*, slew and other products are never considered).
4. Rank the month's candidates by closeness of their listed size to the
   window median (ties: smaller, then name), i.e. a representative rather
   than the brightest file, and range-GET the gzip prefix of each in turn
   until one passes the BAT_DPH header regime checks (bat_fits.regime_problems:
   Survey_80, LDPEBINS 80, TDIM (80,286,173), pinned 11-column layout,
   NAXIS1 7916758, TNULL -32768, 1 <= NAXIS2 <= 8).  One file per month.

Outputs: <recipe>/sources.tsv (pinned selection), <recipe>/discovery_outcomes.tsv
(every month bucket with its window, candidate count and outcome).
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
import bat_fits as bf  # noqa: E402

BASE = "https://heasarc.gsfc.nasa.gov/FTP/swift/data/obs"
UA = "openzl-public-datasets-swift-bat/1.0"
CURL = ["curl", "--silent", "--show-error", "--location", "--user-agent", UA,
        "--retry", "6", "--retry-delay", "5", "--retry-all-errors",
        "--connect-timeout", "30", "--speed-limit", "512", "--speed-time", "60"]
FIRST, LAST = (2005, 1), (2025, 12)
MAX_LISTED_BYTES = 6 * 1024 * 1024
SIZE_RE = re.compile(r'href="(sw(\d{11})bsvpbo[0-9a-f]+g[0-9a-f]+\.dph\.gz)">[^<]*</a>\s+'
                     r'(\d{4}-\d\d-\d\d \d\d:\d\d)\s+([\d.]+[KMG]?)\s')


def run_curl(args: list[str], tries: int = 4) -> bytes:
    last = None
    for attempt in range(tries):
        p = subprocess.run(CURL + args, capture_output=True)
        if p.returncode == 0:
            return p.stdout
        last = p.stderr.decode(errors="replace").strip()
        time.sleep(5 * (attempt + 1))
    raise RuntimeError(f"curl failed {args[-1]}: {last}")


def month_buckets(n: int) -> list[str]:
    total = (LAST[0] - FIRST[0]) * 12 + (LAST[1] - FIRST[1])  # 251
    out = []
    for i in range(n):
        k = round(i * total / (n - 1))
        y, m = FIRST[0] + (FIRST[1] - 1 + k) // 12, (FIRST[1] - 1 + k) % 12 + 1
        out.append(f"{y:04d}_{m:02d}")
    return out


def listed_size(s: str) -> int:
    mult = {"K": 1024, "M": 1024 ** 2, "G": 1024 ** 3}
    return int(float(s[:-1]) * mult[s[-1]]) if s[-1] in mult else int(s)


def list_survey(month: str, obsid: str):
    url = f"{BASE}/{month}/{obsid}/bat/survey/"
    p = subprocess.run(CURL + ["--max-time", "120", "-w", "\n%{http_code}", url], capture_output=True)
    if p.returncode != 0:
        return "curl_error"
    body, _, code = p.stdout.decode(errors="replace").rpartition("\n")
    if code.strip() == "404":
        return []
    if code.strip() != "200":
        return f"listing_http_{code.strip()}"
    return [(name, listed_size(sz)) for name, oid, _, sz in SIZE_RE.findall(body) if oid == obsid]


def probe_header(url: str):
    """Range-GET a growing gzip prefix until the BAT_DPH header decodes."""
    for nbytes in (65536, 262144, 1048576):
        with tempfile.NamedTemporaryFile(prefix="hdr_") as hf:
            for attempt in range(4):
                p = subprocess.run(CURL + ["--suppress-connect-headers", "--max-time", "120",
                                           "-r", f"0-{nbytes - 1}", "-D", hf.name, "-o", "-", url],
                                   capture_output=True)
                if p.returncode == 0:
                    break
                time.sleep(5 * (attempt + 1))
            else:
                return {"status": "curl_error"}
            hdr_text = Path(hf.name).read_bytes().decode("latin-1")
        blocks = [b for b in re.split(r"\r?\n\r?\n", hdr_text) if b.startswith("HTTP/")]
        headers = blocks[-1] if blocks else ""
        sm = re.match(r"HTTP/\S+\s+(\d{3})", headers)
        code = sm.group(1) if sm else "000"
        if code != "206":
            return {"status": f"http_{code}"}
        m = re.search(r"(?im)^content-range:\s*bytes\s+\d+-\d+/(\d+)", headers)
        e = re.search(r'(?im)^etag:\s*"?([^"\r\n]+)"?', headers)
        lm = re.search(r"(?im)^last-modified:\s*(.+?)\s*$", headers)
        if not m:
            return {"status": "no_content_range"}
        rec = {"size_bytes": int(m.group(1)), "etag": e.group(1) if e else "",
               "last_modified": lm.group(1) if lm else ""}
        try:
            raw = zlib.decompressobj(31).decompress(p.stdout)
            prim, dph, dpos = bf.find_hdu(raw, "BAT_DPH")
        except bf.FitsError as exc:
            if str(exc) == "truncated" and nbytes < rec["size_bytes"]:
                continue
            return {**rec, "status": f"fits_error:{exc}"}
        except zlib.error as exc:
            return {**rec, "status": f"gzip_error:{exc}"}
        rec.update({"prim": prim, "dph": dph, "dph_data_offset": dpos, "status": "ok"})
        return rec
    return {"status": "header_not_reached"}


def resolve_month(month: str, window: int, work: Path):
    listing = run_curl(["--max-time", "300", f"{BASE}/{month}/"]).decode(errors="replace")
    (work / f"listing_{month}.html").write_text(listing, encoding="utf-8")
    obsids = sorted(set(re.findall(r'href="(\d{11})/"', listing)))
    if not obsids:
        raise RuntimeError(f"empty listing for {month}")
    start = len(obsids) // 2
    win = [obsids[(start + j) % len(obsids)] for j in range(min(window, len(obsids)))]
    with cf.ThreadPoolExecutor(8) as pool:
        lists = list(pool.map(lambda o: list_survey(month, o), win))
    errs = [(o, l) for o, l in zip(win, lists) if isinstance(l, str)]
    if errs:
        raise RuntimeError(f"{month}: survey listing failures {errs[:3]}")
    cands = [(name, sz, o) for o, l in zip(win, lists) for name, sz in l if sz <= MAX_LISTED_BYTES]
    out = {"month": month, "listed_obsids": len(obsids), "window_first": win[0], "window_last": win[-1],
           "window_obsids_with_bsvpbo": sum(1 for l in lists if l), "candidates": len(cands)}
    if not cands:
        out["status"] = "no_candidates"
        return out, None
    sizes = sorted(sz for _, sz, _ in cands)
    med = sizes[(len(sizes) - 1) // 2]
    out["window_median_listed_bytes"] = med
    ranked = sorted(cands, key=lambda c: (abs(c[1] - med), c[1], c[0]))
    tried = []
    for name, sz, obsid in ranked[:12]:
        url = f"{BASE}/{month}/{obsid}/bat/survey/{name}"
        rec = probe_header(url)
        if rec["status"] != "ok":
            tried.append(f"{name}:{rec['status']}")
            continue
        prim, dph = rec["prim"], rec["dph"]
        bad = bf.regime_problems(prim, dph, obsid)
        if bad:
            tried.append(f"{name}:regime:" + ";".join(bad))
            continue
        out["status"] = "selected"
        out["skipped_before_pick"] = "|".join(tried) or "none"
        sel = {
            "month": month, "obsid": obsid, "file_name": name, "url": url,
            "size_bytes": rec["size_bytes"], "etag": rec["etag"], "last_modified": rec["last_modified"],
            "naxis2": dph["NAXIS2"], "dph_data_offset": rec["dph_data_offset"],
            "date_obs": dph.get("DATE-OBS", ""), "object": dph.get("OBJECT", "").replace("\t", " "),
            "procver": dph.get("PROCVER", ""), "ldpgain": dph.get("LDPGAIN", ""),
            "ldpoffst": dph.get("LDPOFFST", ""), "exposure": dph.get("EXPOSURE", ""),
            "dph_checksum": dph.get("CHECKSUM", ""), "dph_datasum": dph.get("DATASUM", ""),
        }
        return out, sel
    out["status"] = "no_valid_candidate"
    out["skipped_before_pick"] = "|".join(tried) or "none"
    return out, None


SRC_COLS = ["month", "obsid", "file_name", "url", "size_bytes", "etag", "last_modified",
            "naxis2", "dph_data_offset", "date_obs", "object", "procver", "ldpgain", "ldpoffst",
            "exposure", "dph_checksum", "dph_datasum"]
OUT_COLS = ["month", "status", "listed_obsids", "window_first", "window_last",
            "window_obsids_with_bsvpbo", "candidates", "window_median_listed_bytes", "skipped_before_pick"]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe", required=True)
    ap.add_argument("--work", required=True)
    ap.add_argument("--months", type=int, default=30)
    ap.add_argument("--window", type=int, default=40)
    a = ap.parse_args()
    recipe, work = Path(a.recipe), Path(a.work)
    work.mkdir(parents=True, exist_ok=True)
    outcomes, sel = [], []
    for month in month_buckets(a.months):
        o, s = resolve_month(month, a.window, work)
        outcomes.append(o)
        print(f"{month}: {o['status']} candidates={o['candidates']} "
              + (f"pick={s['file_name']} size={s['size_bytes']} rows={s['naxis2']} obj={s['object']}" if s else ""),
              flush=True)
        if s:
            sel.append(s)
    with (recipe / "discovery_outcomes.tsv").open("w", newline="") as fh:
        w = csv.DictWriter(fh, OUT_COLS, delimiter="\t", extrasaction="ignore", lineterminator="\n")
        w.writeheader()
        w.writerows(outcomes)
    with (recipe / "sources.tsv").open("w", newline="") as fh:
        w = csv.DictWriter(fh, SRC_COLS, delimiter="\t", lineterminator="\n")
        w.writeheader()
        w.writerows(sel)
    print(f"selected files={len(sel)} gz_bytes={sum(int(s['size_bytes']) for s in sel)} "
          f"rows={sum(int(s['naxis2']) for s in sel)}", flush=True)


if __name__ == "__main__":
    main()
