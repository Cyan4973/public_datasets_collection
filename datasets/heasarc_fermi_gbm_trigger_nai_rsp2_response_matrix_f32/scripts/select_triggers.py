#!/usr/bin/env python3
"""Deterministic trigger selection for the GBM trigger rsp2 recipe (discovery only).

1. List every trigger directory fermi/data/gbm/triggers/YYYY/bnYYMMDDFFF/ for
   2008..2026 through the anonymous nasa-heasarc S3 ListObjectsV2 API (curl,
   delimiter '/', continuation-token paging). Keep triggers dated before
   SPAN_END_ID (bn261201000) so recent, still-reprocessed triggers are out.
2. List every trigger's current/glg_cspec_n0_ prefix (parallel curl, cached)
   and keep the triggers holding glg_cspec_n0_<trigger>_vNN.rsp2 (highest vNN
   taken; CTIME rsp2, plain .rsp and other detectors are never considered).
   Older triggers carry rsp2 only for the geometry-selected detectors, so most
   triggers have none for n0; they are counted, never substituted.
3. Targets: N_TARGETS evenly spaced positions in that eligible population
   (sorted by trigger id), t_k = floor((k + 0.5) * E / N_TARGETS). A target
   qualifies when its ETag is a single-part MD5 and the first 64 KiB (range
   GET) validates: PRIMARY GLAST/GBM/NAI_00/'GBM DRM'/DRM_TYPE CSPEC/FILENAME,
   EBOUNDS 128 channels, first SPECRESP MATRIX NAXIS2 = NUMEBINS = 140,
   DETCHANS 128, standard OGIP column layout. Otherwise the nearest eligible
   neighbour (0, +1, -1, ... up to MAX_SHIFT) is tried and the rejection is
   recorded. No other detector is ever substituted for n0.
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from gbm_rsp2 import KEY_RE, Invalid, Truncated, headers_from_prefix  # noqa: E402

N_TARGETS = 300
MAX_SHIFT = 10
YEARS = range(2008, 2027)
SPAN_END_ID = "bn261201000"
BASE = "https://nasa-heasarc.s3.amazonaws.com/"
NS = {"s3": "http://s3.amazonaws.com/doc/2006-03-01/"}
PROBE_BYTES = 65_536
TRIGGER_RE = re.compile(r"fermi/data/gbm/triggers/(\d{4})/(bn\d{9})/")


def curl(args: list[str]) -> None:
    subprocess.run(["curl", "-fsS", "--retry", "5", "--retry-delay", "3", "--max-time", "120", *args], check=True)


def list_xml(cache: Path, params: list[str]) -> ET.Element:
    if not cache.is_file():
        tmp = cache.with_suffix(".part")
        query = []
        for p in params:
            query += ["--data-urlencode", p]
        curl(["-o", str(tmp), "--get", *query, BASE])
        tmp.rename(cache)
    return ET.parse(cache).getroot()


def list_triggers(cache_dir: Path) -> list[tuple[str, str]]:
    out = []
    for year in YEARS:
        token = None
        page = 0
        while True:
            params = ["list-type=2", "delimiter=/", f"prefix=fermi/data/gbm/triggers/{year}/"]
            if token:
                params.append(f"continuation-token={token}")
            root = list_xml(cache_dir / f"triggers_{year}_{page}.xml", params)
            for cp in root.findall("s3:CommonPrefixes", NS):
                m = TRIGGER_RE.fullmatch(cp.findtext("s3:Prefix", namespaces=NS))
                if m:
                    out.append((m.group(1), m.group(2)))
            if root.findtext("s3:IsTruncated", default="false", namespaces=NS) != "true":
                break
            token = root.findtext("s3:NextContinuationToken", namespaces=NS)
            page += 1
    out = sorted(set(out), key=lambda item: item[1])
    return [item for item in out if item[1] < SPAN_END_ID]


def list_n0(year: str, trigger: str, cache_dir: Path) -> list[dict[str, object]]:
    prefix = f"fermi/data/gbm/triggers/{year}/{trigger}/current/glg_cspec_n0_"
    root = list_xml(cache_dir / f"n0_{trigger}.xml", ["list-type=2", f"prefix={prefix}"])
    if root.findtext("s3:IsTruncated", default="false", namespaces=NS) == "true":
        raise SystemExit(f"unexpected truncated listing for {prefix}")
    out = []
    for item in root.findall("s3:Contents", NS):
        key = item.findtext("s3:Key", namespaces=NS)
        m = KEY_RE.fullmatch(key)
        if m and m.group(2) == trigger and m.group(3) == trigger and m.group(1) == year:
            out.append({"key": key, "bytes": int(item.findtext("s3:Size", namespaces=NS)),
                        "etag": item.findtext("s3:ETag", namespaces=NS).strip('"'),
                        "last_modified": item.findtext("s3:LastModified", namespaces=NS),
                        "version": int(m.group(4))})
    return out


def probe(key: str, heads_dir: Path) -> dict[str, object]:
    name = Path(key).name
    cache = heads_dir / f"{name}.head"
    if not cache.is_file():
        tmp = heads_dir / f"{name}.part"
        curl(["-r", f"0-{PROBE_BYTES - 1}", "-o", str(tmp), BASE + key])
        tmp.rename(cache)
    return headers_from_prefix(cache.read_bytes(), name)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--work-dir", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--skips", type=Path, required=True)
    parser.add_argument("--population", type=Path, required=True)
    parser.add_argument("--jobs", type=int, default=12)
    args = parser.parse_args()
    lists = args.work_dir / "lists"
    heads = args.work_dir / "heads"
    lists.mkdir(parents=True, exist_ok=True)
    heads.mkdir(parents=True, exist_ok=True)
    triggers = list_triggers(lists)
    print(f"triggers_listed={len(triggers)} first={triggers[0][1]} last={triggers[-1][1]}", flush=True)
    # Phase 2: n0 CSPEC rsp2 availability of every trigger (small per-trigger listings).
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        listings = list(pool.map(lambda yt: list_n0(yt[0], yt[1], lists), triggers))
    eligible: list[dict[str, object]] = []
    without = 0
    for (year, trigger), keys in zip(triggers, listings):
        if not keys:
            without += 1
            continue
        best = max(keys, key=lambda item: int(item["version"]))
        eligible.append({**best, "year": year, "trigger": trigger,
                         "versions": ",".join(f"v{int(x['version']):02d}" for x in sorted(keys, key=lambda x: x["version"]))})
    with args.population.open("w", encoding="utf-8") as handle:
        handle.write("trigger\tkey\tbytes\ts3_etag\tversions\n")
        for r in eligible:
            handle.write(f"{r['trigger']}\t{r['key']}\t{r['bytes']}\t{r['etag']}\t{r['versions']}\n")
    total = len(eligible)
    print(f"eligible_n0_rsp2={total} triggers_without_n0_rsp2={without} "
          f"eligible_bytes={sum(int(r['bytes']) for r in eligible)}", flush=True)
    # Phase 3: N_TARGETS evenly spaced positions in the eligible population; on a
    # schema/ETag failure step to the nearest eligible neighbour (0, +1, -1, ...).
    chosen: dict[str, dict[str, object]] = {}
    skipped: list[tuple[str, str, str]] = []
    shifts = [0] + [s for i in range(1, MAX_SHIFT + 1) for s in (i, -i)]
    for k in range(N_TARGETS):
        t = int((k + 0.5) * total / N_TARGETS)
        target = str(eligible[t]["trigger"])
        for shift in shifts:
            idx = t + shift
            if not 0 <= idx < total:
                continue
            cand = eligible[idx]
            trigger = str(cand["trigger"])
            if trigger in chosen:
                continue
            if not re.fullmatch(r"[0-9a-f]{32}", str(cand["etag"])):
                skipped.append((target, trigger, f"multipart_etag={cand['etag']}"))
                continue
            try:
                info = probe(str(cand["key"]), heads)
            except (Invalid, Truncated) as exc:
                skipped.append((target, trigger, f"schema:{exc}"))
                continue
            chosen[trigger] = {**cand, **info, "target": target, "shift": shift}
            break
        else:
            raise SystemExit(f"no eligible trigger near target {target}")
    with args.out.open("w", encoding="utf-8") as handle:
        handle.write("trigger\tkey\tbytes\ts3_etag\tdrm_num\tcreator\tlast_modified\ttarget\tshift\n")
        for trigger in sorted(chosen):
            r = chosen[trigger]
            handle.write(f"{trigger}\t{r['key']}\t{r['bytes']}\t{r['etag']}\t{r['drm_num']}\t{r['creator']}\t"
                         f"{r['last_modified']}\t{r['target']}\t{r['shift']}\n")
    with args.skips.open("w", encoding="utf-8") as handle:
        handle.write("target\tcandidate\treason\n")
        for row in skipped:
            handle.write("\t".join(row) + "\n")
    years: dict[str, int] = {}
    for r in chosen.values():
        years[str(r["year"])] = years.get(str(r["year"]), 0) + 1
    print(f"selected={len(chosen)} bytes={sum(int(r['bytes']) for r in chosen.values())} "
          f"matrices={sum(int(r['drm_num']) for r in chosen.values())} skipped={len(skipped)} "
          f"shifted={sum(1 for r in chosen.values() if r['shift'])} "
          f"versions={sorted({Path(str(r['key'])).name[-9:-5] for r in chosen.values()})} "
          f"creators={sorted({str(r['creator']) for r in chosen.values()})} years={dict(sorted(years.items()))}")


if __name__ == "__main__":
    main()
