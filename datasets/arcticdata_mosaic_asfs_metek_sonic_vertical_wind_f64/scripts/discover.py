#!/usr/bin/env python3
"""Authoring-time discovery for the MOSAiC ASFS metek_z recipe (documentation;
not used by download/build/verify).

For each of the three ASFS Level-1 packages, take the 'fast' files larger than
60 MB (full station-days), sorted by name, and pick PER_STATION evenly spaced
days.  For each picked day, read only the HDF5 metadata needed (paged curl
range GETs, cached) to resolve 'metek_z' by name through the root group's
dense link storage, check its layout, walk its v1 chunk B-tree and record the
exact byte extents (metadata reads + B-tree nodes + compressed chunks), merged
into a few byte ranges.  A day is skipped (the next-nearest unused day is tried)
when its layout differs or when more than MAX_SMALL_CHUNK_SHARE of its
compressed chunks are tiny (< SMALL_CHUNK_BYTES), which marks long constant /
-9999 runs (sonic off).

Usage: discover.py --solr-dir DIR --cache DIR --out days.tsv
"""

import argparse
import concurrent.futures
import hashlib
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import asfs_metek as am  # noqa: E402
from hdf5lite import HDF5File  # noqa: E402

BASE = "https://arcticdata.io/metacat/d1/mn/v2"
PAGE = 65536
PER_STATION = 16
MIN_FILE_BYTES = 60_000_000
SMALL_CHUNK_BYTES = 1024
MAX_SMALL_CHUNK_SHARE = 0.02
MERGE_GAP = 262_144


class CurlReader:
    def __init__(self, url, cache, size):
        self.url, self.cache, self.size = url, cache, size
        os.makedirs(cache, exist_ok=True)
        self.pages = {}
        self.reads = []

    def _page(self, i):
        if i in self.pages:
            return self.pages[i]
        fn = os.path.join(self.cache, "p%07d" % i)
        if not os.path.exists(fn):
            end = min((i + 1) * PAGE, self.size) - 1
            subprocess.run(["curl", "-fsS", "--max-time", "120", "--retry", "5", "--retry-all-errors",
                            "-r", "%d-%d" % (i * PAGE, end), "-o", fn + ".t", self.url], check=True)
            if os.path.getsize(fn + ".t") != end - i * PAGE + 1:
                raise RuntimeError("short page %d of %s" % (i, self.url))
            os.rename(fn + ".t", fn)
        d = open(fn, "rb").read()
        self.pages[i] = d
        return d

    def read(self, off, n):
        self.reads.append((off, n))
        out = b""
        while n > 0:
            i = off // PAGE
            d = self._page(i)
            s = off - i * PAGE
            take = min(n, len(d) - s)
            if take <= 0:
                raise EOFError(off)
            out += d[s:s + take]
            off += take
            n -= take
        return out


def merge(extents, gap):
    ext = sorted((o, o + n) for o, n in extents)
    out = []
    for b, e in ext:
        if out and b <= out[-1][1] + gap:
            out[-1][1] = max(out[-1][1], e)
        else:
            out.append([b, e])
    return out


def probe_day(doc, cache_root):
    oid, size = doc["identifier"], doc["size"]
    url = BASE + "/object/" + oid.replace(":", "%3A")
    r = CurlReader(url, os.path.join(cache_root, oid.split(":")[-1]), size)
    f = HDF5File(r)
    try:
        res = am.resolve_metek_z(f, size)
    except am.LayoutError as e:
        return {"ok": False, "why": str(e)}
    idx = res["chunks"]
    small = sum(1 for e in idx if e[2] < SMALL_CHUNK_BYTES)
    extents = list(r.reads) + [(a, s) for _, a, s, _ in idx]
    ranges = merge(extents, MERGE_GAP)
    return {
        "ok": small / len(idx) <= MAX_SMALL_CHUNK_SHARE,
        "why": "small_chunk_share=%.4f" % (small / len(idx)),
        "value_count": res["value_count"],
        "height": res["height"],
        "n_chunks": len(idx),
        "chunk_bytes": sum(e[2] for e in idx),
        "chunk_index_sha256": am.chunk_index_digest(idx),
        "small_chunk_share": small / len(idx),
        "ranges": ranges,
        "range_bytes": sum(e - b for b, e in ranges),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--solr-dir", required=True)
    ap.add_argument("--cache", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--jobs", type=int, default=6)
    a = ap.parse_args()
    rows = []
    for station, doi in am.PACKAGES:
        docs = json.load(open(os.path.join(a.solr_dir, "solr_%s.json" % doi.split("/")[-1])))["response"]["docs"]
        fast = sorted((d for d in docs if am.fast_name_ok(d.get("fileName", ""), station) and d["size"] > MIN_FILE_BYTES),
                      key=lambda d: d["fileName"])
        n = len(fast)
        targets = [round(i * (n - 1) / (PER_STATION - 1)) for i in range(PER_STATION)]
        used = set()
        results = {}
        with concurrent.futures.ThreadPoolExecutor(a.jobs) as ex:
            futs = {k: ex.submit(probe_day, fast[k], a.cache) for k in targets}
            for k, fu in futs.items():
                results[k] = fu.result()
        for t in targets:
            # try t, t+1, t-1, t+2, ... (nearest unused acceptable day)
            for delta in [0] + [s * d for d in range(1, n) for s in (1, -1)]:
                k = t + delta
                if k < 0 or k >= n or k in used:
                    continue
                if k not in results:
                    results[k] = probe_day(fast[k], a.cache)
                res = results[k]
                print("%s %s %s %s" % (station, fast[k]["fileName"], res["ok"], res["why"]), flush=True)
                if res["ok"]:
                    used.add(k)
                    d = fast[k]
                    rows.append([station, d["fileName"], d["identifier"], str(d["size"]), d["checksum"], res["height"],
                                 str(res["value_count"]), str(res["n_chunks"]), str(res["chunk_bytes"]),
                                 res["chunk_index_sha256"], "%.5f" % res["small_chunk_share"],
                                 str(res["range_bytes"]),
                                 ";".join("%d-%d" % (b, e) for b, e in res["ranges"])])
                    break
    with open(a.out, "w") as fh:
        fh.write("\t".join(am.DAYS_COLUMNS) + "\n")
        for row in rows:
            fh.write("\t".join(row) + "\n")
    print("wrote %d days, range bytes %d" % (len(rows), sum(int(r[11]) for r in rows)))


if __name__ == "__main__":
    main()
