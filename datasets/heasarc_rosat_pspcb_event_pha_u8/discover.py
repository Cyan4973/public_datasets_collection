#!/usr/bin/env python3
"""Resolve the pinned ROSAT PSPC-B observation selection (writes sources.tsv).

Documentation of how sources.tsv was produced; not run by download.sh.
Network I/O uses the curl CLI. Steps:

1. List the eight science target-class group directories 200000..900000 under
   https://heasarc.gsfc.nasa.gov/FTP/rosat/data/pspc/processed_data/ (000000
   mispoints, 100000 calibration, rass/ and tmp/ are skipped) and keep the
   rp<ROR><suffix> sequence directories.
2. One directory per ROR number: prefer the n00 sequence, then a00, a01, ...
   (lowest number). Merged (mNN) and suffix-less pre-RDF directories are
   never used, so the same photons cannot appear twice.
3. Sort the RORs, cut them into --strata equal strata and, in each stratum,
   walk forward to the first ROR whose <seq>_bas.fits.Z passes a header probe:
   a range GET of the first 64 KiB (256 KiB / 1 MiB if needed), decoded with
   the pure-Python LZW decoder, must show the selection rules in
   scripts/rosat_fits.py (ROSAT, PSPCB, POINTING, FILTER NONE, SETUPID NOMINAL, DATE-OBS after
   the 1991-10-14 PSPC-B gain change, STDEVT with PHA 1I and TLMIN/TLMAX
   1/256 and no scaling, at least 1,000 events).
"""

import argparse
import concurrent.futures as cf
import hashlib
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "scripts"))
import rosat_fits as R  # noqa: E402
from unlzw import unlzw, LZWError  # noqa: E402

UA = "openzl-public-datasets-rosat-pspc/1.0"
SUFFIX_RE = re.compile(r"^rp(\d{6})([na])(\d\d)$")


def curl(url, out, rng=None, headers=None):
    cmd = ["curl", "--silent", "--show-error", "--location", "--retry", "5",
           "--retry-delay", "3", "--retry-all-errors", "--max-time", "120",
           "--user-agent", UA, "--output", out, "--write-out", "%{http_code}"]
    if rng:
        cmd += ["--range", rng]
    if headers:
        cmd += ["--dump-header", headers]
    cmd.append(url)
    r = subprocess.run(cmd, capture_output=True, text=True)
    return r.stdout.strip()


def list_dirs(cache):
    seqs = []
    for g in R.GROUPS:
        path = os.path.join(cache, "list_%s.html" % g)
        if not os.path.exists(path):
            code = curl(R.BASE_URL + g + "/", path)
            if code != "200":
                raise SystemExit("listing %s failed: HTTP %s" % (g, code))
        html = open(path, encoding="latin-1").read()
        for name in re.findall(r'href="(rp[0-9a-z]+)/"', html):
            seqs.append((g, name))
    return seqs


def choose_per_ror(seqs):
    best = {}
    for g, name in seqs:
        m = SUFFIX_RE.match(name)
        if not m:
            continue
        ror, letter, num = m.group(1), m.group(2), int(m.group(3))
        key = (0 if letter == "n" else 1, num)
        if ror not in best or key < best[ror][0]:
            best[ror] = (key, g, name)
    return [(ror, best[ror][1], best[ror][2]) for ror in sorted(best)]


def probe(ror, group, seq, cache):
    fname = "%s_bas.fits.Z" % seq
    url = "%s%s/%s/%s" % (R.BASE_URL, group, seq, fname)
    for limit in (65536, 262144, 1048576):
        path = os.path.join(cache, "%s.%d.Z" % (seq, limit))
        hdr = path + ".hdr"
        if not (os.path.exists(path) and os.path.exists(hdr)):
            code = curl(url, path + ".part", "0-%d" % (limit - 1), hdr)
            if code == "404":
                return None, "no bas file"
            if code not in ("206", "200"):
                return None, "HTTP %s" % code
            os.replace(path + ".part", path)
        headers = open(hdr, encoding="latin-1").read()
        m = re.findall(r"(?im)^content-range:\s*bytes\s+\d+-\d+/(\d+)", headers)
        lm = re.findall(r"(?im)^last-modified:\s*(.+?)\s*$", headers)
        et = re.findall(r"(?im)^etag:\s*(.+?)\s*$", headers)
        raw = open(path, "rb").read()
        total = int(m[-1]) if m else len(raw)
        if raw[:2] != b"\x1f\x9d":
            return None, "not compress magic"
        try:
            buf = unlzw(raw, allow_truncated=True)
            hdus = list(R.walk_hdus(buf, complete=False))
        except (LZWError, R.FitsError) as exc:
            return None, "decode error %s" % exc
        if not hdus:
            continue
        ok, why, date = R.check_primary(hdus[0]["cards"])
        if not ok:
            return None, why
        pc = hdus[0]["cards"]
        if pc.get("ROR_NUM") != str(int(ror)):
            return None, "ROR_NUM %r" % pc.get("ROR_NUM")
        evt = [h for h in hdus if h["cards"].get("EXTNAME") == R.EVENT_EXT]
        if not evt:
            if total <= len(raw):
                return None, "no STDEVT"
            continue
        ok, why, info = R.check_events_header(evt[0]["cards"])
        if not ok:
            return None, why
        row = {
            "ror": ror, "seq": seq, "group": group, "filename": fname, "url": url,
            "size_bytes": total, "nevents": info["naxis2"],
            "stdevt_checksum": info["checksum"], "stdevt_datasum": info["datasum"],
            "date_obs": date.isoformat(), "time_obs": pc.get("TIME-OBS", ""),
            "livetime_s": pc.get("LIVETIME", ""), "object": pc.get("OBJECT", "").replace("\t", " "),
            "obs_id": pc.get("OBS_ID", ""), "proc_sys": pc.get("PROC_SYS", ""),
            "rdf_vers": pc.get("RDF_VERS", ""), "revision": pc.get("REVISION", ""),
            "columns": info["columns"],
            "last_modified": lm[-1] if lm else "", "etag": et[-1] if et else "",
        }
        return row, ""
    return None, "STDEVT header beyond 1 MiB"


def run_stratum(idx, members, cache, log):
    walked = 0
    for ror, group, seq in members:
        walked += 1
        row, why = probe(ror, group, seq, cache)
        if row:
            row["stratum"] = idx
            row["dirs_walked"] = walked
            return row
        log.append("%d\t%s\t%s" % (idx, seq, why))
    return None


COLS = ["ror", "seq", "filename", "url", "size_bytes", "nevents", "stdevt_checksum",
        "stdevt_datasum", "date_obs", "time_obs", "livetime_s", "object", "obs_id",
        "proc_sys", "rdf_vers", "revision", "columns", "last_modified", "etag",
        "stratum", "dirs_walked"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--strata", type=int, default=400)
    ap.add_argument("--cache-dir", default="/tmp/autocollect/%s/cache" % R.DATASET_ID)
    ap.add_argument("--out", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "sources.tsv"))
    ap.add_argument("--workers", type=int, default=12)
    args = ap.parse_args()
    os.makedirs(args.cache_dir, exist_ok=True)
    seqs = list_dirs(args.cache_dir)
    rors = choose_per_ror(seqs)
    n = len(rors)
    print("rp directories %d, RORs with n/a sequence %d" % (len(seqs), n), file=sys.stderr)
    strata = [rors[i * n // args.strata:(i + 1) * n // args.strata] for i in range(args.strata)]
    logs = [[] for _ in strata]
    rows = [None] * len(strata)
    with cf.ThreadPoolExecutor(args.workers) as ex:
        futs = {ex.submit(run_stratum, i, s, args.cache_dir, logs[i]): i for i, s in enumerate(strata)}
        done = 0
        for f in cf.as_completed(futs):
            rows[futs[f]] = f.result()
            done += 1
            if done % 50 == 0:
                print("strata done %d/%d" % (done, len(strata)), file=sys.stderr)
    picked = [r for r in rows if r]
    picked.sort(key=lambda r: r["seq"])
    with open(args.out, "w") as fh:
        fh.write("\t".join(COLS) + "\n")
        for r in picked:
            fh.write("\t".join(str(r[c]) for c in COLS) + "\n")
    skip_path = os.path.join(args.cache_dir, "skipped.tsv")
    with open(skip_path, "w") as fh:
        for lg in logs:
            for line in lg:
                fh.write(line + "\n")
    reasons = {}
    for lg in logs:
        for line in lg:
            why = line.split("\t")[2]
            why = re.sub(r"\d{4}-\d\d-\d\d", "<date>", why)
            why = re.sub(r"only \d+ events", "only <n> events", why)
            reasons[why] = reasons.get(why, 0) + 1
    print("picked %d of %d strata, bytes %d, events %d" % (
        len(picked), len(strata), sum(r["size_bytes"] for r in picked),
        sum(r["nevents"] for r in picked)), file=sys.stderr)
    for k, v in sorted(reasons.items(), key=lambda kv: -kv[1]):
        print("  skipped %5d  %s" % (v, k), file=sys.stderr)
    print("sha256(sources.tsv) %s" % hashlib.sha256(open(args.out, "rb").read()).hexdigest(), file=sys.stderr)


if __name__ == "__main__":
    main()
