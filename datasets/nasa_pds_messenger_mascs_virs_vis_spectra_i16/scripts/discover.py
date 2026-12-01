#!/usr/bin/env python3
"""Metadata-only discovery for MESSENGER MASCS VIRS VIS EDRs -> sources.tsv.

Not run by the driver; documents how sources.tsv was produced. All network
I/O goes through curl (subprocess), so the user's curl proxy settings apply.

Steps (all small requests):
  1. Fetch the five Mercury-orbit phase listings data/{orb,ob2,ob3,ob4,ob5}/
     and sort the mascsYYYYMMDD day directories chronologically (1509 days).
  2. Select every DAY_STRIDE-th day (index % DAY_STRIDE == DAY_OFFSET).
  3. Fetch each selected day's virs/ listing; keep virsve_*.dat products whose
     listed size is a multiple of 1102 bytes and holds >= MIN_ROWS rows.
  4. Fetch the 78-byte header of every row of those products with HTTP
     multi-range requests (<= 200 ranges per request) and keep a product only
     if every row has BINNING=1, START_PIXEL=0, END_PIXEL=361, both lamps off,
     consecutive SPECTRUM_NUMBER from 0, and one INT_TIME/PERIOD/DARK_FREQ.
  5. Fetch the detached label of each kept product (TARGET_NAME, FILE_RECORDS,
     STANDARD_DATA_PRODUCT_ID) and look up both MD5s in index/md5.tab by
     binary search over its fixed 91-byte rows (HTTP range requests).
"""
import argparse
import csv
import os
import re
import struct
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import virs  # noqa: E402

HOST = "https://pds-geosciences.wustl.edu"
PHASES = ["orb", "ob2", "ob3", "ob4", "ob5"]
DAY_STRIDE = 30
DAY_OFFSET = 15
MIN_ROWS = 50
MD5_ROW = 91
MD5_ROWS = 308865


def curl(args, binary=True):
    cmd = ["curl", "-fsS", "--http1.1", "--retry", "5", "--retry-delay", "5", "--max-time", "300"] + args
    out = subprocess.run(cmd, check=True, stdout=subprocess.PIPE).stdout
    return out if binary else out.decode("latin-1")


def listing(url):
    html = curl([url], binary=False)
    return [(int(s), href) for s, href in re.findall(r"(\d+) <A HREF=\"([^\"]+)\"", html)], html


def multirange(url, ranges):
    """Return {start: bytes} for a list of (start, end) inclusive ranges."""
    spec = ",".join(f"{a}-{b}" for a, b in ranges)
    if len(ranges) == 1:
        return {ranges[0][0]: curl(["-r", spec, url])}
    # -D - may also carry a proxy CONNECT response block before the real one.
    raw = curl(["-D", "-", "-r", spec, url])
    m = re.search(rb"[Cc]ontent-[Tt]ype: multipart/byteranges; boundary=([^\s;]+)", raw)
    body = raw[m.end():] if m else b""
    if not m:
        raise SystemExit(f"no multipart boundary for {url}")
    boundary = b"--" + m.group(1).strip(b'"')
    out = {}
    for part in body.split(boundary):
        if b"Content-Range" not in part:
            continue
        ph, _, pdata = part.partition(b"\r\n\r\n")
        cr = re.search(rb"bytes (\d+)-(\d+)/", ph)
        a, b = int(cr.group(1)), int(cr.group(2))
        out[a] = pdata[: b - a + 1]
    if len(out) != len(ranges):
        raise SystemExit(f"multipart parse mismatch for {url}: {len(out)} != {len(ranges)}")
    return out


def md5_row(i):
    return curl(["-r", f"{i * MD5_ROW}-{i * MD5_ROW + MD5_ROW - 1}", virs.MD5_TAB_URL], binary=False)


def md5_lookup_block(prefix):
    """Binary-search md5.tab for the first row >= prefix, then read the block."""
    lo, hi = 0, MD5_ROWS
    key = prefix.lower()
    while lo < hi:
        mid = (lo + hi) // 2
        name = md5_row(mid)[34:].strip().lower()
        if name < key:
            lo = mid + 1
        else:
            hi = mid
    out = {}
    start = lo
    while True:
        n = 400
        txt = curl(["-r", f"{start * MD5_ROW}-{(start + n) * MD5_ROW - 1}", virs.MD5_TAB_URL], binary=False)
        rows = [txt[k:k + MD5_ROW] for k in range(0, len(txt), MD5_ROW)]
        done = False
        for r in rows:
            name = r[34:].strip().lower()
            if not name.startswith(key):
                done = True
                break
            out[name.replace("\\", "/")] = r[:32]
        if done or len(rows) < n:
            return out
        start += n


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--report", required=True)
    args = ap.parse_args()

    days = []
    for p in PHASES:
        _, html = listing(f"{virs.VOLUME_URL}data/{p}/")
        for d in sorted(set(re.findall(r"mascs(\d{8})/", html))):
            days.append((d, p))
    days.sort()
    print(f"days_total={len(days)}", file=sys.stderr)
    sel = [days[i] for i in range(len(days)) if i % DAY_STRIDE == DAY_OFFSET]
    print(f"days_selected={len(sel)}", file=sys.stderr)

    def day_files(dp):
        d, p = dp
        _, day_html = listing(f"{virs.VOLUME_URL}data/{p}/mascs{d}/")
        if f"mascs{d}/virs/" not in day_html:
            return []  # some days hold only uvvs/ and hk/ products
        items, _ = listing(f"{virs.VOLUME_URL}data/{p}/mascs{d}/virs/")
        sizes = {href.rsplit("/", 1)[1].lower(): (s, href) for s, href in items}
        res = []
        for name, (s, href) in sorted(sizes.items()):
            if not re.fullmatch(r"virsve_%s_\d{5}_\d{6}\.dat" % p, name):
                continue
            lbl = name[:-4] + ".lbl"
            if lbl not in sizes:
                raise SystemExit(f"missing label for {name}")
            res.append(dict(day=d, phase=p, name=name, dat_url=HOST + href, dat_bytes=s,
                            lbl_url=HOST + sizes[lbl][1], lbl_bytes=sizes[lbl][0]))
        return res

    with ThreadPoolExecutor(8) as ex:
        per_day = list(ex.map(day_files, sel))
    allfiles = [f for fl in per_day for f in fl]
    cand = [f for f in allfiles if f["dat_bytes"] % virs.ROW_BYTES == 0 and f["dat_bytes"] // virs.ROW_BYTES >= MIN_ROWS]
    print(f"vis_products={len(allfiles)} candidates_ge_{MIN_ROWS}_rows={len(cand)}", file=sys.stderr)

    def probe(f):
        n = f["dat_bytes"] // virs.ROW_BYTES
        hdrs = {}
        for a in range(0, n, 200):
            rng = [(i * virs.ROW_BYTES, i * virs.ROW_BYTES + virs.HEADER_BYTES - 1) for i in range(a, min(n, a + 200))]
            hdrs.update(multirange(f["dat_url"], rng))
        rows = [virs.parse_header(hdrs[i * virs.ROW_BYTES]) for i in range(n)]
        ok, reason = virs.config_ok(rows)
        f.update(rows=n, ok=ok, reason=reason, int_time=rows[0]["int_time"], period=rows[0]["period"],
                 dark_freq=rows[0]["dark_freq"], dark_rows=virs.count_dark(rows))
        return f

    with ThreadPoolExecutor(8) as ex:
        probed = list(ex.map(probe, cand))
    kept = [f for f in probed if f["ok"]]

    def label(f):
        txt = curl([f["lbl_url"]], binary=False)
        lab = virs.parse_label(txt)
        f["target"] = lab.get("TARGET_NAME", "")
        f["mission_phase"] = lab.get("MISSION_PHASE_NAME", "")
        f["start_time"] = lab.get("START_TIME", "")
        good, why = virs.label_ok(lab, f["name"], f["rows"])
        if not good:
            f["ok"], f["reason"] = False, "label:" + why
        return f

    with ThreadPoolExecutor(8) as ex:
        kept = [f for f in ex.map(label, kept) if f["ok"]]

    md5 = {}
    for d, p in sorted({(f["day"], f["phase"]) for f in kept}):
        md5.update(md5_lookup_block(f"data\\{p}\\mascs{d}\\virs\\virsve_"))
    for f in kept:
        rel = f"data/{f['phase']}/mascs{f['day']}/virs/"
        f["dat_md5"] = md5[rel + f["name"]]
        f["lbl_md5"] = md5[rel + f["name"][:-4] + ".lbl"]

    with open(args.report, "w") as fh:
        w = csv.writer(fh, delimiter="\t")
        w.writerow(["day", "phase", "name", "rows", "ok", "reason", "int_time", "period", "dark_freq"])
        for f in probed:
            w.writerow([f["day"], f["phase"], f["name"], f["rows"], int(f["ok"]), f["reason"], f["int_time"], f["period"], f["dark_freq"]])

    kept.sort(key=lambda f: (f["day"], f["name"]))
    with open(args.out, "w", newline="") as fh:
        w = csv.writer(fh, delimiter="\t", lineterminator="\n")
        w.writerow(virs.SOURCES_FIELDS)
        for k, f in enumerate(kept, 1):
            w.writerow([k, f["day"], f["phase"], f["mission_phase"], f["start_time"], f["dat_url"], f["dat_bytes"],
                        f["dat_md5"], f["lbl_url"], f["lbl_bytes"], f["lbl_md5"], f["rows"], f["int_time"],
                        f["period"], f["dark_freq"], f["dark_rows"]])
    tot = sum(f["dat_bytes"] + f["lbl_bytes"] for f in kept)
    print(f"kept_products={len(kept)} download_bytes={tot} rows={sum(f['rows'] for f in kept)}", file=sys.stderr)


if __name__ == "__main__":
    main()
