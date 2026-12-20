#!/usr/bin/env python3
"""Authoring-only: resolve the pinned EIS level-0 selection (sources.tsv, select_report.json).

Not run by download.sh/build.sh. Network I/O goes through curl (proxy-aware);
Python only parses what curl fetched. Steps:
  1. For every month 2007-01..2023-12, list the S3 day prefixes for days 03/08/13/18/23/28
     (sdac/hinode/eis/level0/YYYY/MM/DD/), following continuation tokens.
  2. Keep eis_l0_YYYYMMDD_HHMMSS.fits.gz objects of 200 KB - 40 MB; per month take up
     to PROBES_PER_MONTH keys evenly spaced in key order and range-read their first
     16 KiB (64 KiB if the headers do not fit), gunzip the prefix and parse both headers.
  3. A file qualifies when eis_fits.describe() accepts it (pinned regime: Science,
     2" slit, COMPMOD 3 = DPCM lossless, BITC_VER 7, no on-chip binning, RESCUED not T,
     exactly one 'Fe XII 195.xxx' window, band B, 16-64 x 64-1024 px, int16 without
     TZERO/TSCAL).
  4. Per year pick up to PER_YEAR files: round robin over study acronyms in order of
     first appearance, at most PER_STUDY_YEAR per study per year, PER_STUDY_TOTAL per
     study overall, one per (study, day); stop at BYTE_BUDGET.
  5. HEAD every pick with x-amz-checksum-mode: ENABLED for size, ETag and SHA-1.
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import re
import subprocess
import urllib.parse
import sys
import zlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import eis_fits  # noqa: E402

BUCKET = "https://gov-nasa-hdrl-data1.s3.amazonaws.com"
PREFIX = "sdac/hinode/eis/level0"
YEARS = range(2007, 2024)
DAYS = ("03", "08", "13", "18", "23", "28")
MIN_SIZE, MAX_SIZE = 200_000, 40_000_000
PROBES_PER_MONTH = 24
PER_YEAR = 10
PER_STUDY_YEAR = 2
PER_STUDY_TOTAL = 6
BYTE_BUDGET = 1_500_000_000
KEY_RE = re.compile(r"^sdac/hinode/eis/level0/(\d{4})/(\d{2})/(\d{2})/eis_l0_(\1\2\3)_(\d{6})\.fits\.gz$")
UA = "openzl-public-datasets-hinode-eis/1.0"


def curl(args: list[str], out: Path | None = None) -> bytes:
    cmd = ["curl", "-sS", "-f", "-L", "--retry", "4", "--retry-delay", "3", "--max-time", "120", "-A", UA] + args
    if out is not None:
        cmd += ["-o", str(out)]
        subprocess.run(cmd, check=True)
        return b""
    return subprocess.run(cmd, check=True, capture_output=True).stdout


def list_day(work: Path, y: int, m: int, d: str) -> list[dict]:
    cache = work / "lists" / f"{y}{m:02d}{d}.json"
    if cache.exists():
        return json.loads(cache.read_text())
    items = []
    token = None
    while True:
        url = f"{BUCKET}/?list-type=2&prefix={PREFIX}/{y}/{m:02d}/{d}/"
        if token:
            url += "&continuation-token=" + urllib.parse.quote(token, safe="")
        xml = curl([url]).decode()
        for blob in re.findall(r"<Contents>(.*?)</Contents>", xml, re.S):
            key = re.search(r"<Key>([^<]*)</Key>", blob).group(1)
            if not KEY_RE.match(key):
                continue
            etag = re.search(r"<ETag>(?:&quot;|\")?([^<&\"]*)", blob).group(1)
            size = int(re.search(r"<Size>(\d+)</Size>", blob).group(1))
            items.append({"key": key, "etag": etag, "size": size})
        if "<IsTruncated>true</IsTruncated>" not in xml:
            break
        token = re.search(r"<NextContinuationToken>([^<]*)</NextContinuationToken>", xml).group(1)
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(items))
    return items


def probe_header(work: Path, key: str) -> dict:
    """Range-read the gzip prefix, cache the decompressed FITS headers, then classify."""
    cache = work / "heads" / (os.path.basename(key) + ".hdr")
    cache.parent.mkdir(parents=True, exist_ok=True)
    res: dict = {"key": key}
    if not cache.exists():
        for nbytes in (16384, 65536):
            raw_path = work / "heads" / os.path.basename(key)
            try:
                curl(["-r", f"0-{nbytes - 1}", f"{BUCKET}/{key}"], out=raw_path)
            except subprocess.CalledProcessError as exc:
                res["error"] = f"curl {exc.returncode}"
                return res
            prefix = zlib.decompressobj(47).decompress(raw_path.read_bytes())
            raw_path.unlink()
            parsed = eis_fits.headers_from_prefix(prefix)
            if parsed is not None:
                cache.write_bytes(prefix[: parsed[2]])
                break
        else:
            res["error"] = "headers truncated"
            return res
    primary, table, _ = eis_fits.headers_from_prefix(cache.read_bytes())
    res["windows"] = [str(table.get(f"TTYPE{n}", "")).strip() for n in range(1, int(table.get("TFIELDS", 0)) + 1)
                      if re.fullmatch(r"\d+I", str(table.get(f"TFORM{n}", "")).strip())
                      and int(str(table.get(f"TFORM{n}")).strip()[:-1]) > 1]
    try:
        res["info"] = eis_fits.describe(primary, table)
    except ValueError as exc:
        res["reject"] = str(exc)
    return res


def head(key: str) -> dict:
    out = curl(["-I", "-H", "x-amz-checksum-mode: ENABLED", f"{BUCKET}/{key}"]).decode("latin-1")
    hdr = {}
    for line in out.splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            hdr[k.strip().lower()] = v.strip()
    return {"size": int(hdr["content-length"]), "etag": hdr["etag"].strip('"'), "sha1": hdr["x-amz-checksum-sha1"],
            "last_modified": hdr.get("last-modified", "")}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--work", default="/tmp/autocollect/nasa_heliocloud_hinode_eis_l0_fexii195_window_dn_i16/discover")
    ap.add_argument("--recipe-dir", default=str(Path(__file__).resolve().parents[1]))
    ap.add_argument("--jobs", type=int, default=12)
    args = ap.parse_args()
    work = Path(args.work)
    work.mkdir(parents=True, exist_ok=True)
    recipe = Path(args.recipe_dir)

    months = [(y, m) for y in YEARS for m in range(1, 13)]
    with ThreadPoolExecutor(args.jobs) as ex:
        listings = list(ex.map(lambda ymd: list_day(work, *ymd), [(y, m, d) for y, m in months for d in DAYS]))
    by_month: dict = collections.defaultdict(list)
    n_listed = 0
    for (y, m, d), items in zip([(y, m, d) for y, m in months for d in DAYS], listings):
        n_listed += len(items)
        by_month[(y, m)] += [it for it in items if MIN_SIZE <= it["size"] <= MAX_SIZE]
    probe_keys = []
    for ym in months:
        cand = sorted(by_month[ym], key=lambda it: it["key"])
        n = min(PROBES_PER_MONTH, len(cand))
        probe_keys += [cand[int(i * len(cand) / n)] for i in range(n)]
    print(f"listed_objects={n_listed} probe_keys={len(probe_keys)}", flush=True)
    with ThreadPoolExecutor(args.jobs) as ex:
        probes = list(ex.map(lambda it: probe_header(work, it["key"]), probe_keys))
    meta = {it["key"]: it for it in probe_keys}

    reasons = collections.Counter()
    window_names = collections.Counter()
    qualified = []
    for p in probes:
        for w in p.get("windows", []):
            if re.match(r"(?i)^fe xii 19[45]", w):
                window_names[w] += 1
        if "info" in p:
            qualified.append({**meta[p["key"]], **p["info"]})
        else:
            first = (p.get("reject") or p.get("error") or "?").split(";")[0]
            reasons[re.sub(r"=.*", "", first)] += 1
    print(f"qualified={len(qualified)} rejects={dict(reasons.most_common())}", flush=True)

    picks = []
    study_total = collections.Counter()
    budget = 0
    for y in YEARS:
        pool = sorted([q for q in qualified if q["key"].split("/")[4] == str(y)], key=lambda q: q["key"])
        studies = list(dict.fromkeys(q["stud_acr"] for q in pool))
        queues = {s: [q for q in pool if q["stud_acr"] == s] for s in studies}
        taken_year = collections.Counter()
        days = set()
        chosen = []
        progress = True
        while len(chosen) < PER_YEAR and progress:
            progress = False
            for s in studies:
                if len(chosen) >= PER_YEAR:
                    break
                if taken_year[s] >= PER_STUDY_YEAR or study_total[s] >= PER_STUDY_TOTAL:
                    continue
                while queues[s]:
                    q = queues[s].pop(0)
                    day = os.path.basename(q["key"])[7:15]
                    if (s, day) in days:
                        continue
                    if budget + q["size"] > BYTE_BUDGET:
                        continue
                    days.add((s, day))
                    taken_year[s] += 1
                    study_total[s] += 1
                    budget += q["size"]
                    chosen.append(q)
                    progress = True
                    break
        picks += chosen
        print(f"year={y} qualified={len(pool)} studies={len(studies)} picked={len(chosen)}", flush=True)

    with ThreadPoolExecutor(args.jobs) as ex:
        heads = list(ex.map(lambda q: head(q["key"]), picks))
    rows = []
    for q, h in zip(picks, heads):
        if h["size"] != q["size"] or h["etag"] != q["etag"]:
            raise SystemExit(f"listing/HEAD mismatch for {q['key']}")
        rows.append({
            "year": q["key"].split("/")[4], "filename": os.path.basename(q["key"]), "key": q["key"],
            "size_bytes": q["size"], "etag": q["etag"], "sha1_b64": h["sha1"], "date_obs": q["date_obs"],
            "stud_acr": q["stud_acr"], "study_id": q["study_id"], "ttype": q["ttype"], "tdim": q["tdim"],
            "col_offset": q["col_offset"], "naxis1": q["naxis1"], "naxis2": q["naxis2"], "fmir_ss": q["fmir_ss"],
            "xcen": q["xcen"], "ycen": q["ycen"], "target": q["target"],
        })
    rows.sort(key=lambda r: r["key"])
    cols = list(rows[0].keys())
    with open(recipe / "sources.tsv", "w", newline="") as fh:
        fh.write("\t".join(cols) + "\n")
        for r in rows:
            fh.write("\t".join(str(r[c]).replace("\t", " ") for c in cols) + "\n")
    report = {
        "years": [YEARS.start, YEARS.stop - 1], "days": DAYS, "size_window": [MIN_SIZE, MAX_SIZE],
        "probes_per_month": PROBES_PER_MONTH, "per_year": PER_YEAR, "per_study_year": PER_STUDY_YEAR,
        "per_study_total": PER_STUDY_TOTAL, "listed_objects": n_listed, "probed": len(probes),
        "qualified": len(qualified), "reject_reasons": dict(reasons.most_common()),
        "fe_xii_window_names_seen": dict(window_names.most_common()),
        "picked": len(rows), "picked_bytes": sum(r["size_bytes"] for r in rows),
        "picked_window_values": sum(int(r["naxis2"]) * eis_fits.parse_tdim(r["tdim"])[0] * eis_fits.parse_tdim(r["tdim"])[1] for r in rows),
        "per_year": dict(collections.Counter(r["year"] for r in rows)),
        "studies": dict(collections.Counter(r["stud_acr"] for r in rows).most_common()),
        "multipart_etags": sum("-" in r["etag"] for r in rows),
    }
    (recipe / "select_report.json").write_text(json.dumps(report, indent=1) + "\n")
    print(json.dumps(report, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
