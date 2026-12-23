#!/usr/bin/env python3
"""Resolve the pinned product list (sources.tsv) from the DARTS listings.

Documentation tool, not part of download/build. Network I/O is done by curl
subprocesses (the listing/label fetches are small); everything is cached in WORK.

Rule (deterministic, run 2026-12-23):
  1. parse the 257 day directories YYYYMMDD/ from the dataset root listing
  2. split them, in date order, into K = 32 contiguous buckets
     (bucket i = days[(i*n)//K : ((i+1)*n)//K])
  3. in each bucket, walk the days in order; for each day, walk that day's
     data/*.lbl names in listing (time) order, at most MAX_LABELS per day,
     fetch each label and take the first product passing
     lrs_label.selection_failures(); the first day with a pass wins the bucket
     (a bucket with no pass contributes nothing)
  4. HEAD each chosen .img for Content-Length, ETag and Last-Modified, and
     record the label sha256/size and the label-derived geometry.
"""
import hashlib
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lrs_label as L  # noqa: E402

K = 32
MAX_LABELS = 20
UA = "openzl-public-datasets-selene-lrs-discover/1.0"


def curl(url, out, head=False):
    if os.path.exists(out) and os.path.getsize(out) > 0:
        return
    cmd = ["curl", "-fsS", "--max-time", "120", "--retry", "5", "--retry-delay", "3",
           "--user-agent", UA, "-o", out + ".tmp", url]
    if head:
        cmd.insert(1, "-I")
    subprocess.run(cmd, check=True)
    os.replace(out + ".tmp", out)


def main():
    work = sys.argv[1]
    out_tsv = sys.argv[2]
    os.makedirs(os.path.join(work, "lists"), exist_ok=True)
    os.makedirs(os.path.join(work, "labels"), exist_ok=True)
    os.makedirs(os.path.join(work, "heads"), exist_ok=True)
    root = os.path.join(work, "root.html")
    curl(L.BASE + "/", root)
    days = sorted(set(re.findall(r'href="(\d{8})/"', open(root, encoding="latin-1").read())))
    n = len(days)
    print(f"day directories: {n} ({days[0]}..{days[-1]})")
    chosen = []
    log = open(os.path.join(work, "selection_log.tsv"), "w")
    log.write("bucket\tday\tproduct_id\tdecision\n")
    for b in range(K):
        bucket = days[(b * n) // K:((b + 1) * n) // K]
        pick = None
        for day in bucket:
            lst = os.path.join(work, "lists", day + ".html")
            curl(f"{L.BASE}/{day}/data/", lst)
            names = []
            for nm in re.findall(r'href="(LRS_SWH_RV20_\d{14})\.lbl"', open(lst, encoding="latin-1").read()):
                if nm not in names:
                    names.append(nm)
            for nm in names[:MAX_LABELS]:
                lp = os.path.join(work, "labels", nm + ".lbl")
                curl(f"{L.BASE}/{day}/data/{nm}.lbl", lp)
                raw = open(lp, "rb").read()
                info = L.label_info(raw.decode("latin-1"))
                bad = L.selection_failures(info)
                if info["product_id"] != nm:
                    bad.append("product_id")
                log.write(f"{b}\t{day}\t{nm}\t{'keep' if not bad else ';'.join(bad)}\n")
                if not bad:
                    pick = (day, nm, raw, info)
                    break
            if pick:
                break
        if pick:
            chosen.append(pick)
            print(f"bucket {b:2d}: {pick[0]} {pick[1]}")
        else:
            print(f"bucket {b:2d}: no product passes in {bucket[0]}..{bucket[-1]}")
    log.close()

    rows = []
    for day, nm, raw, info in chosen:
        hp = os.path.join(work, "heads", nm + ".hdr")
        curl(f"{L.BASE}/{day}/data/{nm}.img", hp, head=True)
        # last response block (a proxy may prepend a "Connection established" block)
        blocks = [x for x in open(hp, encoding="latin-1").read().replace("\r\n", "\n").split("\n\n")
                  if x.startswith("HTTP/")]
        hdr = blocks[-1]
        if not re.match(r"HTTP/\S+ 200", hdr):
            raise SystemExit(f"{nm}: HEAD status {hdr.splitlines()[0]!r}")
        h = {}
        for line in hdr.splitlines():
            if ":" in line:
                k, v = line.split(":", 1)
                h[k.strip().lower()] = v.strip()
        size = int(h["content-length"])
        expect = info["file_records"] * info["record_bytes"]
        if size != expect:
            raise SystemExit(f"{nm}: Content-Length {size} != FILE_RECORDS*RECORD_BYTES {expect}")
        rows.append([day, nm, str(len(raw)), hashlib.sha256(raw).hexdigest(), str(size),
                     h.get("etag", "").strip('"'), h.get("last-modified", ""),
                     str(info["lines"]), str(info["line_samples"]),
                     f"{info['pmax']:.3f}", f"{info['pmin']:.3f}",
                     info["start_time"], info["stop_time"],
                     f"{info['start_lat']:.3f}", f"{info['stop_lat']:.3f}"])
    cols = ["day", "product_id", "lbl_size", "lbl_sha256", "img_size", "img_etag",
            "img_last_modified", "lines", "line_samples", "pmax", "pmin",
            "start_time", "stop_time", "start_lat", "stop_lat"]
    with open(out_tsv, "w") as fh:
        fh.write("\t".join(cols) + "\n")
        for r in rows:
            fh.write("\t".join(r) + "\n")
    print(f"wrote {out_tsv}: {len(rows)} products, img bytes {sum(int(r[4]) for r in rows)}, "
          f"lbl bytes {sum(int(r[2]) for r in rows)}")


if __name__ == "__main__":
    main()
