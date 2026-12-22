#!/usr/bin/env python3
"""Resolve files.tsv (authoring-time only; not run by the pipeline).

Input: --listings DIR holding <yyyymm>.txt files, one *.fits name per line,
scraped from the Apache listing
  l1a/disk/<yyyy>/<mm>/?F=0&P=*-muv_*.fits
Per month:
  * keep apoapse MUV files mvn_iuv_l1a_apoapse-orbitNNNNN-muv_<time>_v13_r01.fits
    whose observation has no later revision (_r02/_r03) in the listing;
  * split the time-ordered list into SEGMENTS equal parts; in each part probe
    candidates from the middle outward: range-GET the 2880-byte primary
    header and accept the first file whose cards match iuvs_l1a.REGIME
    (binning table, geometry, INT_TIME, MCP_VOLT, N_FILL=0, NAXIS3>=20) and
    whose orbit is not already taken this month;
  * fetch its PDS4 label (<stem>.xml) and require it to describe the same
    primary array (file_name, SignedMSB4, axes, offsets).
Network I/O uses the curl binary.
"""
import argparse
import concurrent.futures
import hashlib
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import iuvs_l1a as L  # noqa: E402

NAME_RE = re.compile(r"^(mvn_iuv_l1a_apoapse-orbit(\d{5})-muv_\d{8}T\d{6})_(v\d\d_r\d\d)\.fits$")


def curl(url, rng=None):
    cmd = ["curl", "-fsS", "--retry", "4", "--retry-delay", "3", "--retry-all-errors",
           "--max-time", "120", "--user-agent", "openzl-public-datasets-maven-iuvs/1.0"]
    if rng:
        cmd += ["--range", rng]
    cmd.append(url)
    r = subprocess.run(cmd, capture_output=True)
    if r.returncode != 0:
        raise RuntimeError("curl failed %s: %s" % (url, r.stderr.decode()[:200]))
    return r.stdout


def probe_header(url):
    for nblk in (1, 2, 4):
        b = curl(url, "0-%d" % (nblk * L.BLOCK - 1))
        if len(b) != nblk * L.BLOCK:
            raise RuntimeError("short range response %d for %s" % (len(b), url))
        try:
            cards, hbytes, _ = L.parse_header(b)
            return cards, hbytes, b[:hbytes]
        except ValueError as e:
            if "END card not found" not in str(e):
                raise
    raise RuntimeError("header longer than 4 blocks: %s" % url)


def month_pick(ym, names, segments, max_probe):
    month_dir = "%s/%s" % (ym[:4], ym[4:])
    versions = {}
    for n in names:
        m = NAME_RE.match(n)
        if m:
            versions.setdefault(m.group(1), set()).add(m.group(3))
    stems = sorted(s for s, v in versions.items() if "v13_r01" in v and v == {"v13_r01"})
    stems.sort(key=lambda s: s.split("_")[-1])  # time order
    picked, taken, log = [], set(), []
    n = len(stems)
    for k in range(segments):
        lo, hi = k * n // segments, (k + 1) * n // segments
        if hi <= lo:
            continue
        mid = (lo + hi) // 2
        order = sorted(range(lo, hi), key=lambda i: (abs(i - mid), i))[:max_probe]
        for i in order:
            stem = stems[i]
            orbit = NAME_RE.match(stem + "_v13_r01.fits").group(2)
            if orbit in taken:
                continue
            url = "%s/%s/%s_v13_r01.fits" % (L.BASE_URL, month_dir, stem)
            try:
                cards, hbytes, hdr = probe_header(url)
            except (RuntimeError, ValueError) as e:
                log.append("%s probe error %s" % (stem, e))
                continue
            errs = L.regime_errors(cards, stem)
            if errs:
                continue
            row = {
                "month_dir": month_dir, "stem": stem, "version": "v13_r01",
                "orbit": orbit, "capture": cards.get("CAPTURE", "").replace("\t", " "),
                "naxis3": int(cards["NAXIS3"]), "header_bytes": hbytes,
                "header_sha256": hashlib.sha256(hdr).hexdigest(),
                "mir_deg": cards.get("MIR_DEG", ""),
            }
            row["slice_bytes"] = hbytes + 4 * L.value_count(row["naxis3"])
            try:
                lab = curl("%s/%s/%s.xml" % (L.BASE_URL, month_dir, stem))
            except RuntimeError as e:
                log.append("%s label error %s" % (stem, e))
                continue
            lerr = L.label_errors(lab.decode("utf-8"), row)
            if lerr:
                log.append("%s label mismatch %s" % (stem, lerr))
                continue
            row["label_bytes"] = len(lab)
            row["label_sha256"] = hashlib.sha256(lab).hexdigest()
            picked.append(row)
            taken.add(orbit)
            break
    return ym, picked, log


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--listings", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--first-month", default="202006")
    ap.add_argument("--last-month", default="202512")
    ap.add_argument("--segments", type=int, default=3)
    ap.add_argument("--max-probe", type=int, default=60)
    ap.add_argument("--jobs", type=int, default=6)
    a = ap.parse_args()
    months = []
    for f in sorted(os.listdir(a.listings)):
        m = re.match(r"^(\d{6})\.txt$", f)
        if m and a.first_month <= m.group(1) <= a.last_month:
            names = [l.strip() for l in open(os.path.join(a.listings, f)) if l.strip()]
            months.append((m.group(1), names))
    results = {}
    with concurrent.futures.ThreadPoolExecutor(a.jobs) as ex:
        futs = [ex.submit(month_pick, ym, names, a.segments, a.max_probe) for ym, names in months]
        for fu in concurrent.futures.as_completed(futs):
            ym, picked, log = fu.result()
            results[ym] = picked
            print("%s picked %d %s" % (ym, len(picked), " | ".join(log[:3])), flush=True)
    with open(a.out, "w") as f:
        f.write("\t".join(L.TSV_FIELDS) + "\n")
        for ym in sorted(results):
            for r in results[ym]:
                f.write("\t".join(str(r[k]) for k in L.TSV_FIELDS) + "\n")
    print("total picked %d" % sum(len(v) for v in results.values()))


if __name__ == "__main__":
    main()
