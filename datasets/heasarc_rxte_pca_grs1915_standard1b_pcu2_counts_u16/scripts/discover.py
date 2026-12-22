#!/usr/bin/env python3
"""Resolve the pinned RXTE PCA Standard-1b GRS 1915+105 selection (sources.tsv).

Discovery only; download.sh never runs this.  All network I/O goes through
curl subprocesses (HEASARC TAP, directory listings, small range requests).

1. HEASARC TAP xtemaster: every ARCHIVED observation whose target_name
   matches 'GRS%1915%' (obsid, prnb, cycle).
2. List AO<cycle>/P<prnb>/<obsid>/pca/ for every such obsid; only files named
   FS46_<hexstart>-<hexstop>.gz are candidates (FS46 = the Standard-1 data
   product file prefix; other prefixes are other science modes).
3. Range-GET the first 12 KiB (more if needed) of each candidate, decode the
   gzip prefix, walk to EXTNAME=XTE_SA and check the pinned Standard-1b
   regime (DATAMODE, 41-column layout, XeCntPcu2 1024I TZERO 32768, TDDES
   T[0.0;0.125;1024], OBJECT GRS1915*, OBS_ID).  The Content-Range total
   gives the exact gzip size; ETag/Last-Modified are pinned too.
4. Dedupe: a candidate whose [TSTART, TSTOP) overlaps an already kept file
   (scan in TSTART order, ties by obsid/file name) by more than one 128 s
   row is dropped as a duplicate/reprocessed copy; an overlap of at most
   one row (obsid hand-off inside a row) is logged and kept.  build.py
   additionally drops content-identical samples.

Outputs: <recipe>/sources.tsv, <recipe>/discovery_outcomes.tsv and raw
listings/TAP text under --work.
"""
from __future__ import annotations

import argparse
import collections
import concurrent.futures as cf
import csv
import json
import re
import subprocess
import sys
import tempfile
import threading
import time
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import xte_fits as xf  # noqa: E402

BASE = "https://heasarc.gsfc.nasa.gov/FTP/xte/data/archive"
TAP = "https://heasarc.gsfc.nasa.gov/xamin/vo/tap/sync"
UA = "openzl-public-datasets-rxte-pca/1.0"
CURL = ["curl", "--silent", "--show-error", "--location", "--user-agent", UA,
        "--retry", "6", "--retry-delay", "5", "--retry-all-errors",
        "--connect-timeout", "30", "--speed-limit", "512", "--speed-time", "60"]
FS46_RE = re.compile(r'href="(FS46_([0-9a-f]+)-([0-9a-f]+)\.gz)"')
PACE = 0.15
# Files of consecutive obsids may share the 128 s row straddling the obsid
# hand-off; only an overlap longer than one row marks a duplicate copy.
MAX_BOUNDARY_OVERLAP = 128.0
_lock = threading.Lock()


def run_curl(args: list[str], tries: int = 4) -> subprocess.CompletedProcess:
    last = None
    for attempt in range(tries):
        time.sleep(PACE)
        p = subprocess.run(CURL + args, capture_output=True)
        if p.returncode == 0:
            return p
        last = p.stderr.decode(errors="replace").strip()
        time.sleep(5 * (attempt + 1))
    raise RuntimeError(f"curl failed {args[-1]}: {last}")


def tap_obsids(work: Path) -> list[tuple[str, str, str, str]]:
    q = ("SELECT obsid, prnb, cycle, target_name, time, status FROM xtemaster "
         "WHERE target_name LIKE 'GRS%1915%' ORDER BY obsid")
    p = run_curl(["--max-time", "600", "-G", TAP, "--data-urlencode", "REQUEST=doQuery",
                  "--data-urlencode", "LANG=ADQL", "--data-urlencode", "FORMAT=text",
                  "--data-urlencode", "MAXREC=100000", "--data-urlencode", f"QUERY={q}"])
    (work / "xtemaster_grs1915.txt").write_bytes(p.stdout)
    out = []
    for line in p.stdout.decode().splitlines():
        f = [x.strip() for x in line.split("|")]
        if len(f) == 6 and f[5] == "archived" and re.fullmatch(r"\d{5}-\d{2}-\d{2}-\d{2}[A-Z]?", f[0]):
            out.append((f[0], f[1], f[2], f[4]))
    return sorted(set(out))


def list_pca(obsid: str, prnb: str, cycle: str, work: Path):
    url = f"{BASE}/AO{cycle}/P{prnb}/{obsid}/pca/"
    cache = work / "listings" / f"{obsid}.html"
    if cache.exists() and cache.stat().st_size > 0:
        body = cache.read_text(errors="replace")
    else:
        p = run_curl(["--max-time", "120", "-w", "\n%{http_code}", url])
        body, _, code = p.stdout.decode(errors="replace").rpartition("\n")
        if code.strip() == "404":
            return url, "no_pca_dir"
        if code.strip() != "200":
            return url, f"http_{code.strip()}"
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(body)
    names = sorted({m.group(1) for m in FS46_RE.finditer(body)})
    return url, names


def probe_header(url: str, work: Path | None = None) -> dict:
    cache = None
    if work is not None:
        cache = work / "probes" / (url.split("/archive/", 1)[1].replace("/", "__") + ".json")
        if cache.exists():
            return json.loads(cache.read_text())
    info = _probe_header(url)
    if cache is not None:
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps(info))
    return info


def _probe_header(url: str) -> dict:
    for nbytes in (12288, 32768, 131072):
        with tempfile.NamedTemporaryFile() as hdr, tempfile.NamedTemporaryFile() as body:
            run_curl(["--max-time", "120", "--range", f"0-{nbytes - 1}", "-D", hdr.name,
                      "-o", body.name, url])
            headers = Path(hdr.name).read_bytes().decode("latin-1").replace("\r\n", "\n")
            prefix = Path(body.name).read_bytes()
        # Keep only the final response block (after proxy CONNECT lines).
        block = headers.strip().split("\n\n")[-1]
        h = {}
        for line in block.splitlines()[1:]:
            if ":" in line:
                k, v = line.split(":", 1)
                h[k.strip().lower()] = v.strip()
        status = block.splitlines()[0] if block else ""
        if " 206" not in status:
            raise RuntimeError(f"range not honoured ({status}) {url}")
        m = re.fullmatch(r"bytes 0-\d+/(\d+)", h.get("content-range", ""))
        if not m:
            raise RuntimeError(f"no content-range for {url}")
        total = int(m.group(1))
        if prefix[:2] != b"\x1f\x8b":
            raise RuntimeError(f"not gzip {url}")
        raw = zlib.decompressobj(31).decompress(prefix)
        try:
            pkv, pos = xf.parse_header(raw, 0)
            kv, _ = xf.parse_header(raw, pos)
        except xf.NeedMore:
            if nbytes >= total:
                raise RuntimeError(f"header incomplete in whole file {url}")
            continue
        return {"size": total, "etag": h.get("etag", "").strip('"'),
                "last_modified": h.get("last-modified", ""), "primary": pkv, "kv": kv}
    raise RuntimeError(f"header too long {url}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe", required=True)
    ap.add_argument("--work", required=True)
    ap.add_argument("--workers", type=int, default=4)
    args = ap.parse_args()
    recipe = Path(args.recipe)
    work = Path(args.work)
    work.mkdir(parents=True, exist_ok=True)

    obs = tap_obsids(work)
    print(f"tap archived GRS1915 obsids={len(obs)} proposals={len({o[1] for o in obs})}", flush=True)

    outcomes = {}
    cands = []
    with cf.ThreadPoolExecutor(args.workers) as ex:
        futs = {ex.submit(list_pca, o, p, c, work): (o, p, c, t) for o, p, c, t in obs}
        for k, fut in enumerate(cf.as_completed(futs), 1):
            o, p, c, t = futs[fut]
            url, res = fut.result()
            if isinstance(res, str):
                outcomes[o] = [o, p, c, res, 0]
            elif not res:
                outcomes[o] = [o, p, c, "no_fs46_file", 0]
            else:
                outcomes[o] = [o, p, c, "listed", len(res)]
                for name in res:
                    cands.append((o, p, c, name, url + name))
            if k % 200 == 0:
                print(f"listed {k}/{len(obs)} candidates={len(cands)}", flush=True)
    print(f"listing done candidates={len(cands)}", flush=True)

    probed = []
    rejects = collections.Counter()
    with cf.ThreadPoolExecutor(args.workers) as ex:
        futs = {ex.submit(probe_header, c[4], work): c for c in cands}
        for k, fut in enumerate(cf.as_completed(futs), 1):
            o, p, c, name, url = futs[fut]
            try:
                info = fut.result()
            except Exception as exc:  # recorded as an outcome, never silently dropped
                info = {"size": 0, "etag": "", "last_modified": "", "primary": {}, "kv": {}}
                errs = [f"probe_error: {exc}"]
            else:
                errs = xf.regime_errors(info["kv"], o)
            kv = info["kv"]
            rec = {"obsid": o, "prnb": p, "cycle": c, "file_name": name, "url": url, **info}
            rec["errors"] = errs
            probed.append(rec)
            if errs:
                rejects[errs[0]] += 1
            if k % 250 == 0:
                print(f"probed {k}/{len(cands)}", flush=True)
    for r, n in rejects.most_common():
        print(f"regime_reject {n} {r}")

    good = [r for r in probed if not r["errors"]]
    good.sort(key=lambda r: (float(r["kv"]["TSTART"]), r["obsid"], r["file_name"]))
    kept = []
    dups = []
    last_stop = -1.0
    for r in good:
        t0, t1 = float(r["kv"]["TSTART"]), float(r["kv"]["TSTOP"])
        if kept and t0 < last_stop:
            ov = min(t1, last_stop) - t0
            k = kept[-1]
            if ov > MAX_BOUNDARY_OVERLAP:
                dups.append((r, k))
                print(f"duplicate_overlap {r['obsid']}/{r['file_name']} overlaps "
                      f"{k['obsid']}/{k['file_name']} by {ov:.0f} s")
                continue
            print(f"boundary_overlap_kept {r['obsid']}/{r['file_name']} after "
                  f"{k['obsid']}/{k['file_name']} overlap {ov:.0f} s")
        kept.append(r)
        last_stop = max(last_stop, t1)

    per_obs = collections.defaultdict(lambda: collections.Counter())
    for r in probed:
        per_obs[r["obsid"]]["regime_reject" if r["errors"] else "ok"] += 1
        if r["errors"]:
            print(f"reject {r['obsid']}/{r['file_name']}: {'; '.join(r['errors'])}")
    for r, _ in dups:
        per_obs[r["obsid"]]["duplicate"] += 1
    for r in kept:
        per_obs[r["obsid"]]["selected"] += 1

    kept.sort(key=lambda r: (r["obsid"], r["file_name"]))
    cols = ["obsid", "prnb", "cycle", "file_name", "url", "size_bytes", "etag", "last_modified",
            "naxis2", "tstart", "tstop", "date_obs", "time_obs", "obs_mode", "object",
            "xte_sa_checksum", "xte_sa_datasum", "gain_epoch"]
    with open(recipe / "sources.tsv", "w", newline="") as fh:
        w = csv.writer(fh, delimiter="\t", lineterminator="\n")
        w.writerow(cols)
        for r in kept:
            kv = r["kv"]
            mjd = xf.mjd_tt(kv, float(kv["TSTART"]))
            w.writerow([r["obsid"], r["prnb"], r["cycle"], r["file_name"], r["url"], r["size"],
                        r["etag"], r["last_modified"], kv["NAXIS2"], kv["TSTART"], kv["TSTOP"],
                        kv.get("DATE-OBS", ""), kv.get("TIME-OBS", ""), kv.get("OBS_MODE", ""),
                        kv.get("OBJECT", ""), kv.get("CHECKSUM", ""), kv.get("DATASUM", ""),
                        xf.gain_epoch(mjd)])
    with open(recipe / "discovery_outcomes.tsv", "w", newline="") as fh:
        w = csv.writer(fh, delimiter="\t", lineterminator="\n")
        w.writerow(["obsid", "prnb", "cycle", "listing_status", "fs46_files", "selected",
                    "duplicate", "regime_reject"])
        for o in sorted(outcomes):
            c = per_obs[o]
            w.writerow(outcomes[o] + [c["selected"], c["duplicate"], c["regime_reject"]])
    st = collections.Counter(v[3] for v in outcomes.values())
    print(f"listing_status {dict(st)}")
    print(f"selected files={len(kept)} bytes={sum(r['size'] for r in kept)} "
          f"rows={sum(int(r['kv']['NAXIS2']) for r in kept)} obsids={len({r['obsid'] for r in kept})} "
          f"regime_rejects={sum(rejects.values())} duplicates={len(dups)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
