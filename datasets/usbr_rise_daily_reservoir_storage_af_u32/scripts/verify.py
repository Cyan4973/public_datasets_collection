#!/usr/bin/env python3
"""Independently re-derive and check every sample of the recipe.

Re-parses the local RISE CSVs with a separate line/regex parser (no csv
module, no Decimal), re-applies the same row and series policy as build.py,
and checks: sample bytes identical to the re-derivation, index fields,
series_decisions.tsv agreement, series pins (items.tsv vs the stored CSVs),
non-degeneracy, width honesty (every sample max >= 65,536), and manifest
sample_count / total_size_bytes.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import struct
import sys
import tomllib
from pathlib import Path

DATASET_ID = "usbr_rise_daily_reservoir_storage_af_u32"
SERIES_ID = "reservoir_storage_af_u32"
FIELD_RE = re.compile(r'"([^"]*)"')
LINE_RE = re.compile(r'^"[^"]*"(,"[^"]*")*$')
INT_RE = re.compile(r"^(-?)([0-9]+)(?:\.([0-9]+))?$")

errors: list[str] = []


def err(msg: str) -> None:
    errors.append(msg)
    print("ERROR:", msg)


def rederive(path: Path, location: str):
    raw = path.read_bytes()
    lines = raw.split(b"\n")
    try:
        start = next(i for i, ln in enumerate(lines) if ln.startswith(b'"#SERIES DATA#"'))
    except StopIteration:
        raise SystemExit(f"{path}: no series marker")
    series_bytes = b"\n".join(lines[start + 1:])
    header = FIELD_RE.findall(lines[start + 1].decode("utf-8").rstrip("\r"))
    ncol = len(header)
    if ncol not in (7, 9) or header[2] != "Result" or header[6] != "Datetime (UTC)":
        raise SystemExit(f"{path}: header {header}")
    retained: list[tuple[str, int]] = []
    rows = empty = nonobs = 0
    fractional = False
    for ln in lines[start + 2:]:
        text = ln.decode("utf-8").rstrip("\r")
        if not text:
            continue
        if not LINE_RE.match(text):
            raise SystemExit(f"{path}: unparsable line {text[:120]!r}")
        f = FIELD_RE.findall(text)
        rows += 1
        if len(f) != ncol or f[0] != location or f[1] != "Lake/Reservoir Storage" \
                or f[3] != "af" or f[4] != "daily" or f[5] != "instant":
            raise SystemExit(f"{path}: unexpected row {f}")
        if f[2] == "":
            empty += 1
            continue
        if ncol == 9 and f[8] != "observed":
            nonobs += 1
            continue
        m = INT_RE.match(f[2])
        if not m:
            raise SystemExit(f"{path}: bad Result {f[2]!r}")
        if m.group(3) and m.group(3).strip("0"):
            fractional = True
            continue
        value = int(m.group(2))
        if m.group(1) and value != 0:
            value = -value
        retained.append((f[6], value))
    # placeholder-zero rule over the retained sequence: walk backwards and
    # forwards to the nearest non-zero value; a zero is dropped if non-zero
    # values exist on both sides, or if it is a lone zero at a series edge.
    vals = [v for _, v in retained]
    n = len(vals)
    out = []
    dropped = 0
    for i, (t, v) in enumerate(retained):
        if v == 0:
            left = any(x != 0 for x in vals[:i])
            right = any(x != 0 for x in vals[i + 1:])
            lone_edge = n > 1 and ((i == 0 and vals[1] != 0) or (i == n - 1 and vals[n - 2] != 0))
            if (left and right) or lone_edge:
                dropped += 1
                continue
        out.append((t, v))
    return {"rows": rows, "empty": empty, "nonobs": nonobs, "fractional": fractional,
            "series": out, "iso_dropped": dropped,
            "series_sha256": hashlib.sha256(series_bytes).hexdigest()}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--recipe-dir", required=True)
    args = ap.parse_args()
    data, recipe = Path(args.data_dir), Path(args.recipe_dir)
    downloads = data / "downloads" / DATASET_ID

    items = []
    lines = (recipe / "items.tsv").read_text(encoding="utf-8").splitlines()
    cols = lines[0].split("\t")
    for ln in lines[1:]:
        if ln.strip():
            items.append(dict(zip(cols, ln.split("\t"))))

    index = [json.loads(ln) for ln in (data / "index" / DATASET_ID / "samples.jsonl")
             .read_text(encoding="utf-8").splitlines() if ln.strip()]
    by_item = {str(r["rise_item_id"]): r for r in index}
    if len(by_item) != len(index):
        err("duplicate rise_item_id in index")
    decisions = {}
    dlines = (data / "filtered" / DATASET_ID / "series_decisions.tsv").read_text(encoding="utf-8").splitlines()
    dcols = dlines[0].split("\t")
    for ln in dlines[1:]:
        d = dict(zip(dcols, ln.split("\t")))
        decisions[d["item_id"]] = d

    inventory = {}
    inv_path = downloads / "download_inventory.jsonl"
    if inv_path.is_file():
        for ln in inv_path.read_text(encoding="utf-8").splitlines():
            if ln.strip():
                rec = json.loads(ln)
                inventory[str(rec["item_id"])] = rec

    expected_files = set()
    for item in items:
        iid = item["item_id"]
        r = rederive(downloads / f"rise_storage_af_{iid}.csv", item["location_name"])
        if item.get("series_sha256", "-") != "-" and item["series_sha256"] != r["series_sha256"]:
            err(f"item {iid}: series_sha256 {r['series_sha256']} != pinned {item['series_sha256']}")
        if item.get("series_rows", "-") != "-" and int(item["series_rows"]) != r["rows"]:
            err(f"item {iid}: rows {r['rows']} != pinned {item['series_rows']}")
        if iid in inventory and inventory[iid]["series_sha256"] != r["series_sha256"]:
            err(f"item {iid}: stored CSV differs from download_inventory.jsonl")
        values = [v for _, v in r["series"]]
        reason = None
        if r["fractional"]:
            reason = "fractional_af"
        elif any(v < 0 for v in values):
            reason = "negative_value"
        elif any(v >= 1 << 32 for v in values):
            reason = "value_exceeds_uint32"
        elif len(values) < 1000:
            reason = "too_few_values"
        elif len(set(values)) < 100:
            reason = "too_few_distinct"
        elif max(values) < 65536:
            reason = "within_uint16"
        dec = decisions.get(iid)
        if dec is None:
            err(f"item {iid}: missing from series_decisions.tsv")
            continue
        if reason:
            if dec["decision"] != "rejected" or reason not in dec["reason"]:
                err(f"item {iid}: verify rejects ({reason}) but build says {dec['decision']} {dec['reason']}")
            if iid in by_item:
                err(f"item {iid}: rejected series present in index")
            print(f"item {iid}: rejected ({reason}) consistently")
            continue
        if dec["decision"] != "kept" or iid not in by_item:
            err(f"item {iid}: verify keeps it but build did not")
            continue
        row = by_item[iid]
        expected_path = f"samples/{DATASET_ID}/{SERIES_ID}/{iid}_{item['location_source_code']}.bin"
        expected_files.add(expected_path)
        blob = b"".join(struct.pack("<I", v) for v in values)
        sample = data / row["sample_path"]
        if row["sample_path"] != expected_path:
            err(f"item {iid}: sample_path {row['sample_path']}")
        if not sample.is_file() or sample.read_bytes() != blob:
            err(f"item {iid}: sample bytes differ from independent re-derivation")
        checks = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint",
                  "bit_width": 32, "endianness": "little", "element_size_bytes": 4,
                  "sample_size_bytes": len(blob), "value_count": len(values),
                  "min": min(values), "max": max(values), "distinct_values": len(set(values)),
                  "first_datetime_utc": r["series"][0][0], "last_datetime_utc": r["series"][-1][0],
                  "source_rows": r["rows"], "empty_dropped": r["empty"],
                  "nonobserved_dropped": r["nonobs"], "placeholder_zeros_dropped": r["iso_dropped"]}
        for k, v in checks.items():
            if row.get(k) != v:
                err(f"item {iid}: index {k}={row.get(k)!r}, re-derived {v!r}")
        if len(set(values)) < 100 or min(values) == max(values):
            err(f"item {iid}: degenerate series")
        print(f"item {iid} {item['location_name']}: ok values={len(values)} "
              f"min={min(values)} max={max(values)} distinct={len(set(values))} "
              f"iso0_dropped={r['iso_dropped']} empty={r['empty']} nonobs={r['nonobs']}")

    on_disk = {f"samples/{DATASET_ID}/{SERIES_ID}/{p.name}"
               for p in (data / "samples" / DATASET_ID / SERIES_ID).glob("*.bin")}
    if on_disk != expected_files or {r["sample_path"] for r in index} != expected_files:
        err(f"sample set mismatch: disk={sorted(on_disk - expected_files)} "
            f"missing={sorted(expected_files - on_disk)}")

    manifest = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        err("manifest series entry missing")
    else:
        s = series[0]
        tot = sum(r["sample_size_bytes"] for r in index)
        if s["sample_count"] != len(index) or s["total_size_bytes"] != tot:
            err(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} "
                f"!= realized {len(index)}/{tot}")
    counts = sorted(r["value_count"] for r in index)
    total = sum(counts)
    median = counts[len(counts) // 2] if counts else 0
    print(f"samples={len(index)} values={total} bytes={total * 4} median_values={median}")
    if total < 10000 or median < 1000:
        err("acceptance floor not met")
    if errors:
        print(f"verify FAILED with {len(errors)} error(s)")
        return 1
    print("verify OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
