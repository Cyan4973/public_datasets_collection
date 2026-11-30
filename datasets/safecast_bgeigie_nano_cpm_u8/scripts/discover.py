#!/usr/bin/env python3
"""Resolve the pinned bGeigie Nano import selection (documentation of sources.tsv).

Run once at authoring time; download.sh does NOT run this.  All network I/O
goes through curl (subprocess) so the proxy configuration of ~/.curlrc
applies.

Steps
1. List approved, fully processed imports from the Safecast API with a stable
   sort: https://api.safecast.org/bgeigie_imports.json?order=id+asc&
   by_status=done&status=approved&page=N  (25 rows per page, fixed by the
   server).  Every PAGE_STRIDE-th page is fetched (1, 1+stride, ...), which
   samples the id-ordered population evenly without listing all ~2,000 pages.
   A few pages answer HTTP 500 reproducibly (server-side serialization
   error); such a base page is replaced by the next page.
2. Eligibility from metadata only: status == done, approved, not rejected,
   subtype in {Drive, None} (Cosmic = airborne flights and other subtypes are
   excluded), lines_count >= MIN_LINES, source URL on the public S3 import
   bucket ending in .log (case-insensitive), md5sum unique (first id wins).
3. From the eligible list (id order), PROBE_TARGET candidates are chosen at
   evenly spaced ranks.  For each, a 4 KiB range GET reads the log head and
   the object size (Content-Range).  A candidate is kept only when the head
   holds >= 5 complete data sentences, every data sentence starts with
   "$BNRDD," and carries a valid NMEA XOR checksum (bGeigie Nano).
   Objects answering 403/404 (over-encoded non-ASCII keys) are skipped.
   $BMRDD (bGeigie Mini) and any other device sentence disqualify the log.
4. Write sources.tsv: import_id, md5, lines_count, size_bytes, created_at
   (date only), firmware format string, url.  No coordinates, names,
   descriptions, credits or user ids are recorded.
"""
from __future__ import annotations

import argparse
import functools
import json
import re
import subprocess
import sys
import time
from pathlib import Path

API = ("https://api.safecast.org/bgeigie_imports.json?order=id+asc"
       "&by_status=done&status=approved&page={page}")
S3_PREFIX = "https://safecastapi-imports-production-us-west-2.s3.amazonaws.com/uploads/bgeigie_import/source/"
UA = "openzl-public-datasets-safecast-discover/1.0"
PAGE_STRIDE = 4
LAST_PAGE_HINT = 2031  # last non-empty page observed 2026-11-30
MIN_LINES = 1000
PROBE_TARGET = 2000
SUBTYPES = {"Drive", "None"}


def curl(args: list[str]) -> bytes:
    for attempt in range(6):
        p = subprocess.run(["curl", "-sS", "--fail", "--max-time", "60",
                            "--user-agent", UA, *args], capture_output=True)
        if p.returncode == 0:
            return p.stdout
        time.sleep(2 + 3 * attempt)
    raise RuntimeError(f"curl failed: {args} {p.stderr.decode(errors='replace')}")


def checksum_ok(line: str) -> bool:
    if not line.startswith("$") or "*" not in line:
        return False
    body, ck = line[1:].rsplit("*", 1)
    x = functools.reduce(lambda a, b: a ^ b, body.encode("ascii", "replace"), 0)
    return ck.strip().upper() == f"{x:02X}"


def fetch_page(cache: Path, page: int) -> list | None:
    """Return the page rows, or None when the server answers HTTP 500."""
    f = cache / f"page_{page:05d}.json"
    bad = cache / f"page_{page:05d}.http500"
    if not f.exists() and not bad.exists():
        try:
            data = curl([API.format(page=page)])
            json.loads(data)
            f.write_bytes(data)
        except RuntimeError as e:
            # a few pages fail server-side (HTTP 500, reproducible)
            if "error: 500" not in str(e):
                raise
            bad.write_text(str(e))
        time.sleep(0.4)
    if bad.exists():
        return None
    return json.loads(f.read_bytes())


def list_pages(cache: Path) -> list[dict]:
    """Fetch base pages 1, 1+stride, ...; a base page answering HTTP 500 is
    replaced by the next page (base+1, base+2) so the lattice is unchanged."""
    rows: list[dict] = []
    used, failed = [], []
    base = 1
    while True:
        d = None
        for page in (base, base + 1, base + 2):
            d = fetch_page(cache, page)
            if d is None:
                failed.append(page)
                continue
            used.append(page)
            break
        if d is None:
            raise RuntimeError(f"pages {base}..{base + 2} all failed")
        if not d:
            if base <= LAST_PAGE_HINT - PAGE_STRIDE:
                raise RuntimeError(f"unexpected empty page {base}")
            break
        rows.extend(d)
        base += PAGE_STRIDE
    print(f"listed pages={len(used)} http500_pages={failed} rows={len(rows)}", file=sys.stderr)
    return rows


def probe(row: dict, cache: Path) -> dict | None:
    iid = row["id"]
    hf = cache / f"head_{iid}.bin"
    hh = cache / f"head_{iid}.hdr"
    miss = cache / f"head_{iid}.unreachable"
    if miss.exists():
        return None
    if not hf.exists():
        hdr_tmp = cache / f"head_{iid}.hdr.tmp"
        try:
            body = curl(["-L", "-r", "0-4095", "-D", str(hdr_tmp), row["source"]["url"]])
        except RuntimeError as e:
            # e.g. over-encoded non-ASCII object keys answer 403/404
            if "error: 403" not in str(e) and "error: 404" not in str(e):
                raise
            miss.write_text(str(e))
            return None
        hf.write_bytes(body)
        hdr_tmp.rename(hh)
    hdr = hh.read_text(errors="replace")
    m = re.search(r"content-range:\s*bytes\s+\d+-\d+/(\d+)", hdr, re.I)
    if m:
        size = int(m.group(1))
    else:
        size = len(hf.read_bytes())  # whole object returned (< 4 KiB)
    text = hf.read_bytes().decode("ascii", "replace")
    lines = text.split("\n")
    if size > len(hf.read_bytes()):
        lines = lines[:-1]  # drop partial last line
    lines = [l.rstrip("\r") for l in lines if l.strip()]
    data = [l for l in lines if l.startswith("$")]
    fmt = ""
    for l in lines:
        if l.startswith("# format="):
            fmt = l.split("=", 1)[1].strip()
            break
    kinds = {l.split(",", 1)[0] for l in data}
    nano = (len(data) >= 5 and kinds == {"$BNRDD"}
            and all(checksum_ok(l) for l in data))
    return {"size": size, "fmt": fmt, "kinds": sorted(kinds), "nano": nano}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cache", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    cache = Path(a.cache)
    cache.mkdir(parents=True, exist_ok=True)
    rows = list_pages(cache)
    seen_md5: set[str] = set()
    elig = []
    for r in sorted(rows, key=lambda r: r["id"]):
        url = (r.get("source") or {}).get("url") or ""
        if not (r.get("status") == "done" and r.get("approved") is True
                and r.get("rejected") is False and r.get("subtype") in SUBTYPES
                and (r.get("lines_count") or 0) >= MIN_LINES
                and url.startswith(S3_PREFIX) and url.lower().endswith(".log")
                and r.get("md5sum")):
            continue
        if r["md5sum"] in seen_md5:
            continue
        seen_md5.add(r["md5sum"])
        elig.append(r)
    n = len(elig)
    k = min(PROBE_TARGET, n)
    picks = [elig[(i * n) // k] for i in range(k)]
    print(f"eligible={n} probe={k}", file=sys.stderr)
    kept = []
    kinds_count: dict[str, int] = {}
    for i, r in enumerate(picks):
        res = probe(r, cache)
        if res is None:
            kinds_count["<unreachable>"] = kinds_count.get("<unreachable>", 0) + 1
            continue
        key = ",".join(res["kinds"]) or "<none>"
        kinds_count[key] = kinds_count.get(key, 0) + 1
        if res["nano"]:
            kept.append((r, res))
        if i % 100 == 0:
            print(f"probe {i}/{k} kept={len(kept)}", file=sys.stderr)
    with open(a.out, "w") as f:
        f.write("import_id\tmd5\tlines_count\tsize_bytes\tcreated_date\tfirmware_format\turl\n")
        for r, res in kept:
            fmt = re.sub(r"[^0-9A-Za-z._-]", "", res["fmt"])[:32] or "-"  # never empty: bash read collapses empty TSV fields
            f.write(f"{r['id']}\t{r['md5sum']}\t{r['lines_count']}\t{res['size']}\t"
                    f"{r['created_at'][:10]}\t{fmt}\t{r['source']['url']}\n")
    tot = sum(res["size"] for _, res in kept)
    print(json.dumps({"listed_rows": len(rows), "eligible": n, "probed": k,
                      "kept": len(kept), "kept_bytes": tot,
                      "head_sentence_kinds": kinds_count}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
