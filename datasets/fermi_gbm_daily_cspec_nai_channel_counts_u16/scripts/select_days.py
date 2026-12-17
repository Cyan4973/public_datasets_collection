#!/usr/bin/env python3
"""Deterministic day selection for the GBM daily CSPEC n0 recipe (discovery only).

Targets: N_DAYS evenly spaced dates over [SPAN_START, SPAN_END),
t_k = SPAN_START + floor((k + 0.5) * span_days / N_DAYS) days.
For each target, candidate dates are tried in the order 0, -1, +1, -2, +2, ...
up to MAX_SHIFT days. For a candidate date, the anonymous nasa-heasarc S3
ListObjectsV2 API is queried (with curl) for the prefix
  fermi/data/gbm/daily/YYYY/MM/DD/current/glg_cspec_n0_
and the highest vNN key is taken (some days are v01, never assume v00). The
first 64 KiB of that key is range-fetched and its PRIMARY / EBOUNDS / SPECTRUM
headers validated (DETNAM NAI_00, DATATYPE CSPEC, DETCHANS 128, NAXIS1 278,
TFORM1 128I, TZERO1 32768, column layout). The first candidate with a single-
part MD5 ETag and NAXIS2 >= ROW_FLOOR is pinned. Partial days are skipped,
never padded or merged.
"""
from __future__ import annotations

import argparse
import datetime as dt
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from gbm_cspec import KEY_RE, ROW_FLOOR, Truncated, spectrum_header_from_prefix  # noqa: E402

N_DAYS = 72
SPAN_START = dt.date(2008, 8, 1)
SPAN_END = dt.date(2026, 12, 1)
MAX_SHIFT = 15
BASE = "https://nasa-heasarc.s3.amazonaws.com/"
NS = {"s3": "http://s3.amazonaws.com/doc/2006-03-01/"}
PROBE_BYTES = 65_536


def curl(args: list[str]) -> None:
    subprocess.run(["curl", "-fsS", "--retry", "5", "--retry-delay", "3", "--max-time", "120", *args], check=True)


def list_day(day: dt.date, cache_dir: Path) -> list[dict[str, object]]:
    prefix = f"fermi/data/gbm/daily/{day:%Y/%m/%d}/current/glg_cspec_n0_"
    cache = cache_dir / f"list_{day:%Y%m%d}.xml"
    if not cache.is_file():
        curl(["-o", str(cache), "--get", "--data-urlencode", "list-type=2",
              "--data-urlencode", f"prefix={prefix}", BASE])
    root = ET.parse(cache).getroot()
    if root.findtext("s3:IsTruncated", default="false", namespaces=NS) == "true":
        raise SystemExit(f"unexpected truncated listing for {prefix}")
    out = []
    for item in root.findall("s3:Contents", NS):
        key = item.findtext("s3:Key", namespaces=NS)
        if KEY_RE.fullmatch(key):
            out.append({
                "key": key,
                "bytes": int(item.findtext("s3:Size", namespaces=NS)),
                "etag": item.findtext("s3:ETag", namespaces=NS).strip('"'),
                "last_modified": item.findtext("s3:LastModified", namespaces=NS),
            })
    return out


def probe(key: str, day: dt.date, heads_dir: Path) -> dict[str, object]:
    size = PROBE_BYTES
    while True:
        cache = heads_dir / f"{day:%Y%m%d}_{size}.bin"
        if not (cache.is_file() and cache.stat().st_size == size):
            curl(["-r", f"0-{size - 1}", "-o", str(cache), BASE + key])
        data = cache.read_bytes()
        try:
            return spectrum_header_from_prefix(data, Path(key).name)
        except Truncated:
            if size >= 1 << 20:
                raise
            size *= 4


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--work-dir", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    lists = args.work_dir / "lists"
    heads = args.work_dir / "heads"
    lists.mkdir(parents=True, exist_ok=True)
    heads.mkdir(parents=True, exist_ok=True)
    span = (SPAN_END - SPAN_START).days
    chosen: dict[dt.date, dict[str, object]] = {}
    skipped: list[str] = []
    for k in range(N_DAYS):
        target = SPAN_START + dt.timedelta(days=int((k + 0.5) * span / N_DAYS))
        shifts = [0] + [s for i in range(1, MAX_SHIFT + 1) for s in (-i, i)]
        for shift in shifts:
            day = target + dt.timedelta(days=shift)
            if day in chosen or not (SPAN_START <= day < SPAN_END):
                continue
            keys = list_day(day, lists)
            if not keys:
                skipped.append(f"{day}:missing")
                continue
            best = max(keys, key=lambda item: int(KEY_RE.fullmatch(item["key"]).group(5)))
            if not re.fullmatch(r"[0-9a-f]{32}", str(best["etag"])):
                skipped.append(f"{day}:multipart_etag={best['etag']}")
                continue
            info = probe(str(best["key"]), day, heads)
            if int(info["rows"]) < ROW_FLOOR:
                skipped.append(f"{day}:rows={info['rows']}")
                continue
            if int(best["bytes"]) < int(info["data_start"]) + int(info["rows"]) * 278:
                raise SystemExit(f"{best['key']}: listed size smaller than SPECTRUM extent")
            chosen[day] = {**best, "rows": info["rows"], "target": str(target), "shift": shift,
                           "versions": len(keys)}
            break
        else:
            raise SystemExit(f"no eligible day near target {target}")
    with args.out.open("w", encoding="utf-8") as handle:
        handle.write("date\tkey\tbytes\ts3_etag\trows\tlast_modified\ttarget\tsha256\n")
        for day in sorted(chosen):
            row = chosen[day]
            handle.write(f"{day}\t{row['key']}\t{row['bytes']}\t{row['etag']}\t{row['rows']}\t"
                         f"{row['last_modified']}\t{row['target']}\t\n")
    total_rows = sum(int(row["rows"]) for row in chosen.values())
    versions = sorted({KEY_RE.fullmatch(str(r["key"])).group(5) for r in chosen.values()})
    print(f"selected={len(chosen)} bytes={sum(int(r['bytes']) for r in chosen.values())} rows={total_rows} "
          f"output_bytes={total_rows * 256} versions={versions} "
          f"shifted={[(str(d), r['shift']) for d, r in sorted(chosen.items()) if r['shift']]} skipped={skipped}")


if __name__ == "__main__":
    main()
