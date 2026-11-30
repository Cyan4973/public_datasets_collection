#!/usr/bin/env python3
"""Resolve the pinned product list (sources.tsv) for the Cassini CIRS FP1 recipe.

Documents how the products were chosen; download.sh only reads sources.tsv.
Run once by the author (2026-11-30) with network access via curl:

    cd /tmp/autocollect/<id> && python3 -I <recipe>/discover.py <cache_dir> <recipe>/sources.tsv

Selection, per Saturn-tour volume cocirs_0407 .. cocirs_1709 (159 volumes):
  1. Parse the Apache listing of DATA/TSDR/UNCALIBR/ (rounded sizes only).
  2. Shortlist IFGM products whose listed VAR bytes per DAT row exceed 3800
     (only 0.5 cm-1 full-resolution scans give ~4300 B/row; 15.5 cm-1 and
     mid-resolution products give < 1500 B/row) and with >= 1100 DAT rows.
  3. Sort the shortlist by product id and try candidates in order of distance
     from the median rank (median, median+1, median-1, ...), at most 8 tries.
  4. Accept the first candidate whose detached label (DATA_SET_ID TSDR-V4.0,
     ^STRUCTURE IFGM.FMT, ROWS) and DAT (MD5 equal to the label's
     "MD5 checksum of table", VAX record chain contiguous: ptr[i+1] = ptr[i] +
     4 + 2*NPTS[i], ptr[0] = 0) are consistent, whose VAR HTTP Content-Length
     equals the end of the chain, and which has >= 100 FP1 rows (DET == 0) with
     2700 <= NPTS <= 3000.
Volumes without an acceptable product are skipped (logged).
"""
import hashlib
import os
import re
import struct
import subprocess
import sys

BASE = "https://atmos.nmsu.edu/PDS/data"
NPTS_MIN, NPTS_MAX = 2700, 3000
MIN_KEPT_ROWS = 100
UA = "openzl-public-datasets-cassini-cirs/1.0"


def curl(url, out=None, head=False):
    cmd = ["curl", "--fail", "--silent", "--show-error", "--location", "--retry", "5",
           "--retry-delay", "5", "--max-time", "180", "--user-agent", UA]
    if head:
        cmd += ["--head"]
    if out:
        cmd += ["--output", out]
    cmd.append(url)
    res = subprocess.run(cmd, capture_output=True, check=True)
    return res.stdout


def cached(cache, name, url):
    path = os.path.join(cache, name)
    if not os.path.exists(path) or os.path.getsize(path) == 0:
        curl(url, path + ".part")
        os.replace(path + ".part", path)
    with open(path, "rb") as fh:
        return fh.read()


def human(s):
    if s[-1] in "KMG":
        return float(s[:-1]) * 1024 ** (" KMG".index(s[-1]))
    return float(s)


def label_field(text, key):
    m = re.search(r"^\s*" + key + r"\s*=\s*(.+?)\s*$", text, re.M)
    return m.group(1).strip().strip('"') if m else None


def check_product(cache, vol, prod):
    base = f"{BASE}/cocirs_{vol}/DATA/TSDR/UNCALIBR/{prod}"
    lbl = cached(cache, f"{vol}_{prod}.LBL", base + ".LBL")
    text = lbl.decode("ascii", "replace")
    if label_field(text, "DATA_SET_ID") != "CO-S-CIRS-2/3/4-TSDR-V4.0":
        return None, "dataset_id"
    if '"IFGM.FMT"' not in text:
        return None, "structure"
    md5 = re.search(r"MD5 checksum of table\s*=\s*([0-9a-f]{32})", text)
    rows = label_field(text, "ROWS")
    if not md5 or not rows:
        return None, "label_md5_rows"
    dat = cached(cache, f"{vol}_{prod}.DAT", base + ".DAT")
    if hashlib.md5(dat).hexdigest() != md5.group(1) or len(dat) != 11 * int(rows):
        return None, "dat_md5_size"
    recs = [struct.unpack_from("<IbhI", dat, i) for i in range(0, len(dat), 11)]
    pos = 0
    for scet, det, npts, ptr in recs:
        if ptr != pos or npts <= 0:
            return None, "chain"
        pos = ptr + 4 + 2 * npts
    hdr = curl(base + ".VAR", head=True).decode("latin-1")
    blocks = [b for b in re.split(r"\r?\n\r?\n", hdr) if b.strip()]
    last = blocks[-1]
    clen = re.search(r"^content-length:\s*(\d+)", last, re.I | re.M)
    etag = re.search(r'^etag:\s*"?([^"\r\n]+)"?', last, re.I | re.M)
    if not clen or int(clen.group(1)) != pos:
        return None, "var_size"
    kept = [r for r in recs if r[1] == 0 and NPTS_MIN <= r[2] <= NPTS_MAX]
    if len(kept) < MIN_KEPT_ROWS:
        return None, f"kept_rows={len(kept)}"
    fp1_all = sum(1 for r in recs if r[1] == 0)
    return {
        "volume": f"cocirs_{vol}",
        "product": prod,
        "start_time": label_field(text, "START_TIME"),
        "target": (label_field(text, "TARGET_NAME") or "").strip("{} ").replace('"', ""),
        "phase": label_field(text, "MISSION_PHASE_NAME"),
        "dat_size": len(dat),
        "dat_md5": md5.group(1),
        "lbl_size": len(lbl),
        "lbl_md5": hashlib.md5(lbl).hexdigest(),
        "var_size": pos,
        "var_etag": etag.group(1) if etag else "",
        "fp1_rows": fp1_all,
        "kept_rows": len(kept),
        "kept_values": sum(r[2] for r in kept),
    }, "ok"


def main():
    cache, out = sys.argv[1], sys.argv[2]
    os.makedirs(cache, exist_ok=True)
    root = cached(cache, "root.html", BASE + "/").decode("latin-1")
    vols = sorted({v for v in re.findall(r"cocirs_(\d{4})/", root) if "0407" <= v <= "1709"})
    print(f"volumes={len(vols)}", file=sys.stderr)
    picked = []
    for vol in vols:
        listing = cached(cache, f"list_{vol}.html", f"{BASE}/cocirs_{vol}/DATA/TSDR/UNCALIBR/").decode("latin-1")
        flat = re.sub(r"<[^>]*>", " ", listing)
        var = {m.group(1): human(m.group(2)) for m in re.finditer(r"(IFGM\d{8})\.VAR\s+\S+\s+\S+\s+([\d.]+[KMG]?)", flat)}
        dat = {m.group(1): human(m.group(2)) for m in re.finditer(r"(IFGM\d{8})\.DAT\s+\S+\s+\S+\s+([\d.]+[KMG]?)", flat)}
        short = sorted(p for p in var if p in dat and dat[p] / 11 >= 1100 and var[p] / (dat[p] / 11) > 3800)
        if not short:
            print(f"{vol}: no shortlisted product", file=sys.stderr)
            continue
        mid = len(short) // 2
        order = [mid]
        for k in range(1, len(short)):
            for j in (mid + k, mid - k):
                if 0 <= j < len(short):
                    order.append(j)
        for tries, j in enumerate(order[:8]):
            info, why = check_product(cache, vol, short[j])
            if info:
                picked.append(info)
                print(f"{vol}: {short[j]} kept_rows={info['kept_rows']} try={tries}", file=sys.stderr)
                break
            print(f"{vol}: reject {short[j]} ({why})", file=sys.stderr)
        else:
            print(f"{vol}: no acceptable product", file=sys.stderr)
    cols = ["volume", "product", "start_time", "target", "phase", "dat_size", "dat_md5", "lbl_size",
            "lbl_md5", "var_size", "var_etag", "fp1_rows", "kept_rows", "kept_values"]
    with open(out, "w") as fh:
        fh.write("\t".join(cols) + "\n")
        for p in picked:
            fh.write("\t".join(str(p[c]) for c in cols) + "\n")
    print(f"products={len(picked)} kept_values={sum(p['kept_values'] for p in picked)}", file=sys.stderr)


if __name__ == "__main__":
    main()
