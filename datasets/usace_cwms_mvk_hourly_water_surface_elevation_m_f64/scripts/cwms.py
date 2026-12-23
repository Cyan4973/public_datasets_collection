#!/usr/bin/env python3
"""USACE CWMS Data API, MVK DCP-rev hourly water-surface elevation (m, f64).

Subcommands
  fetch     one curl request per pinned location (locations.tsv) for the fixed
            2016-01-01T00:00:00Z .. 2025-12-31T23:59:59Z window, unit=SI,
            page-size=100000 (a single page). Each response is validated
            before it is kept; invalid payloads are retried. Resumable.
  validate  re-validate every stored response and write download_inventory.json
  build     decode the stored responses into one float64 sample per accepted
            location for 2017-08-01T00Z .. 2025-12-31T23Z (local files only;
            the 2016 - 2017-07 rows are fetched but not emitted, see BUILD_BEGIN)

Network I/O is done by curl only; Python parses what curl fetched.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import math
import os
import re
import struct
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urlencode

DATASET_ID = "usace_cwms_mvk_hourly_water_surface_elevation_m_f64"
SERIES_ID = "water_surface_elevation_m_f64"
API = "https://cwms-data.usace.army.mil/cwms-data/timeseries"
OFFICE = "MVK"
BEGIN = "2016-01-01T00:00:00Z"
END = "2025-12-31T23:59:59Z"
BEGIN_MS = 1451606400000          # 2016-01-01T00:00:00Z
END_MS = 1767225599000            # 2025-12-31T23:59:59Z
HOUR_MS = 3600000
WINDOW_SLOTS = 87672              # hourly slots 2016-01-01T00Z .. 2025-12-31T23Z (download window)
# Build window: 2016 is fetched but not emitted. In 2016 the district's DCP-rev
# records at many sites are in another, off-lattice representation (e.g. Belzoni
# 8,736/8,736 values off the 0.01 ft lattice in 2016, 0-39/yr afterwards) and
# nine sites carry a 5.479368675060338e+307 fill value there. January-July 2017
# still carries the tail of that datum processing: Sardis/Grenada Lake-Tailwater
# hold the datum twice (+204.00 ft / +160.01 ft) until 2017-07-25T15Z, 11 sites
# carry ~18 h of stage without datum on 2017-03-16/17, and the 2017-01-01T00Z row
# at 23 sites is double-converted (ft x 0.3048^2). The build starts 2017-08-01.
BUILD_BEGIN = "2017-08-01T00:00:00Z"
BUILD_BEGIN_MS = 1501545600000    # 2017-08-01T00:00:00Z
BUILD_SLOTS = 73800               # hourly slots 2017-08-01T00Z .. 2025-12-31T23Z
PAGE_SIZE = 100000
UA = "openzl-public-datasets-usace-cwms-mvk-elev/1.0"

# Acceptance rules (shared with verify.py, which re-implements them).
LATTICE_M = 0.003048              # 0.01 ft in metres
LATTICE_TOL = 1e-4                # |x/0.003048 - round(x/0.003048)| < 1e-4
MIN_LATTICE_SHARE = 0.97
MIN_VALUES = BUILD_SLOTS // 2     # 36,900 kept values (50% of build-window slots)
MIN_DISTINCT = 50
MAX_MODE_SHARE = 0.5
VALUE_MIN_M = -50.0
VALUE_MAX_M = 1000.0
QC_DROP_MASK = 0x14               # CWMS quality validity bits: MISSING (0x4) | REJECTED (0x10)


def log(msg: str) -> None:
    print(f"[{time.strftime('%Y-%m-%dT%H:%M:%S')}] {msg}", flush=True)


def safe_name(location: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "_", location).strip("_")


def read_locations(path: Path) -> list[dict]:
    lines = path.read_text(encoding="utf-8").splitlines()
    header = lines[0].split("\t")
    rows = [dict(zip(header, line.split("\t"))) for line in lines[1:] if line.strip()]
    names = [safe_name(r["location"]) for r in rows]
    if len(set(names)) != len(names):
        raise SystemExit("safe file names are not unique")
    for r in rows:
        if r["ts_name"] != f"{r['location']}.Elev.Inst.1Hour.0.DCP-rev":
            raise SystemExit(f"unexpected ts_name {r['ts_name']!r}")
    return rows


def request_url(ts_name: str) -> str:
    query = urlencode({
        "office": OFFICE, "name": ts_name, "begin": BEGIN, "end": END,
        "unit": "SI", "page-size": str(PAGE_SIZE),
    })
    return f"{API}?{query}"


def validate_payload(path: Path, ts_name: str) -> dict:
    """Semantic validation of one stored CDA response; raises ValueError."""
    raw = path.read_bytes()
    try:
        doc = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"not JSON: {exc}") from None
    if not isinstance(doc, dict):
        raise ValueError("top level is not an object")
    if doc.get("name") != ts_name:
        raise ValueError(f"name mismatch {doc.get('name')!r}")
    if doc.get("office-id") != OFFICE:
        raise ValueError(f"office mismatch {doc.get('office-id')!r}")
    if doc.get("units") != "m":
        raise ValueError(f"units {doc.get('units')!r} != 'm'")
    if doc.get("interval") != "PT1H":
        raise ValueError(f"interval {doc.get('interval')!r}")
    cols = [c.get("name") for c in doc.get("value-columns") or []]
    if cols != ["date-time", "value", "quality-code"]:
        raise ValueError(f"value-columns {cols!r}")
    values = doc.get("values")
    if not isinstance(values, list):
        raise ValueError("values is not a list")
    if doc.get("total") != len(values):
        raise ValueError(f"total {doc.get('total')} != len(values) {len(values)} (paging)")
    if "next-page" in doc:
        raise ValueError("next-page present: response is not a single page")
    if len(values) > WINDOW_SLOTS:
        raise ValueError(f"{len(values)} rows exceed {WINDOW_SLOTS} hourly slots")
    prev = None
    nonnull = 0
    for row in values:
        if not (isinstance(row, list) and len(row) == 3):
            raise ValueError(f"bad row {row!r}")
        t, x, q = row
        if not isinstance(t, int) or not isinstance(q, int):
            raise ValueError(f"bad row types {row!r}")
        if t < BEGIN_MS or t > END_MS or t % HOUR_MS:
            raise ValueError(f"timestamp {t} outside window or off the hour")
        if prev is not None and t <= prev:
            raise ValueError("timestamps not strictly increasing")
        prev = t
        if x is not None:
            if not isinstance(x, (int, float)) or isinstance(x, bool):
                raise ValueError(f"bad value {x!r}")
            nonnull += 1
    vdi = doc.get("vertical-datum-info") or {}
    return {
        "bytes": len(raw),
        "sha256": hashlib.sha256(raw).hexdigest(),
        "rows": len(values),
        "nonnull": nonnull,
        "native_datum": vdi.get("native-datum", ""),
    }


def run_curl(url: str, out: Path) -> tuple[int, str]:
    proc = subprocess.run(
        ["curl", "-sS", "-A", UA, "-H", "Accept: application/json;version=2",
         "--connect-timeout", "60", "--speed-limit", "1024", "--speed-time", "120",
         "--max-time", "900", "-o", str(out), "-w", "%{http_code}", url],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False, text=True)
    if proc.returncode:
        log(f"curl rc={proc.returncode} {proc.stderr.strip()[:300]}")
    return proc.returncode, proc.stdout.strip()


def cmd_fetch(args) -> int:
    rows = read_locations(Path(args.locations))
    ts_dir = Path(args.download_dir) / "timeseries"
    ts_dir.mkdir(parents=True, exist_ok=True)
    failures = []
    for i, r in enumerate(rows, 1):
        dest = ts_dir / f"{safe_name(r['location'])}.json"
        if dest.is_file():
            try:
                validate_payload(dest, r["ts_name"])
                continue
            except ValueError as exc:
                log(f"stored payload invalid, refetching {dest.name}: {exc}")
        part = dest.with_suffix(".json.part")
        url = request_url(r["ts_name"])
        ok = False
        for attempt in range(1, args.attempts + 1):
            start = time.time()
            rc, code = run_curl(url, part)
            if rc == 0 and code == "200":
                try:
                    info = validate_payload(part, r["ts_name"])
                    part.replace(dest)
                    log(f"[{i}/{len(rows)}] {r['location']}: rows={info['rows']} nonnull={info['nonnull']} "
                        f"bytes={info['bytes']} {time.time() - start:.1f}s")
                    ok = True
                    break
                except ValueError as exc:
                    log(f"[{i}/{len(rows)}] {r['location']}: invalid payload (attempt {attempt}): {exc}")
            else:
                log(f"[{i}/{len(rows)}] {r['location']}: rc={rc} http={code} (attempt {attempt})")
            part.unlink(missing_ok=True)
            time.sleep(min(30 * 2 ** (attempt - 1), 600))
        if not ok:
            failures.append(r["location"])
        time.sleep(args.delay)
    log(f"fetch done: {len(rows) - len(failures)}/{len(rows)} ok, failures={failures}")
    if len(failures) > max(2, len(rows) // 50):
        log("too many failed locations (> 2%)")
        return 1
    return 0


def cmd_validate(args) -> int:
    rows = read_locations(Path(args.locations))
    ddir = Path(args.download_dir)
    inventory = {"window": [BEGIN, END], "api": API, "locations": []}
    bad = 0
    for r in rows:
        dest = ddir / "timeseries" / f"{safe_name(r['location'])}.json"
        entry = {"location": r["location"], "ts_name": r["ts_name"], "file": dest.name,
                 "url": request_url(r["ts_name"])}
        if not dest.is_file():
            entry["status"] = "missing"
            bad += 1
        else:
            try:
                entry.update(validate_payload(dest, r["ts_name"]))
                entry["status"] = "ok"
            except ValueError as exc:
                entry["status"] = f"invalid: {exc}"
                bad += 1
        inventory["locations"].append(entry)
    (ddir / "download_inventory.json").write_text(json.dumps(inventory, indent=1) + "\n", encoding="utf-8")
    total = sum(e.get("bytes", 0) for e in inventory["locations"])
    log(f"validate: {len(rows) - bad}/{len(rows)} ok, {total} bytes")
    if bad > max(2, len(rows) // 50):
        return 1
    return 0


def on_lattice(x: float) -> bool:
    k = x / LATTICE_M
    return math.isfinite(k) and abs(k - round(k)) < LATTICE_TOL


def decide(values: list) -> tuple[str, list[float], dict]:
    """Apply the missing-value policy and acceptance rules to one response."""
    kept = []
    for t, x, q in values:
        if t < BUILD_BEGIN_MS:
            continue
        if x is None or (q & 0xFFFFFFFF) & QC_DROP_MASK:
            continue
        x = float(x)
        if not math.isfinite(x):
            continue
        kept.append(x)
    stats = {"rows": sum(1 for v in values if v[0] >= BUILD_BEGIN_MS), "kept": len(kept)}
    if not kept:
        return "no_values", kept, stats
    lattice = sum(1 for x in kept if on_lattice(x))
    counts = collections.Counter(kept)
    stats.update({
        "lattice_share": lattice / len(kept),
        "distinct": len(counts),
        "mode_share": counts.most_common(1)[0][1] / len(kept),
        "min": min(kept), "max": max(kept),
    })
    if len(kept) < MIN_VALUES:
        return "incomplete", kept, stats
    if stats["min"] < VALUE_MIN_M or stats["max"] > VALUE_MAX_M:
        return "out_of_range", kept, stats
    if stats["lattice_share"] < MIN_LATTICE_SHARE:
        return "off_lattice", kept, stats
    if stats["distinct"] < MIN_DISTINCT or stats["mode_share"] > MAX_MODE_SHARE:
        return "degenerate", kept, stats
    return "accepted", kept, stats


def cmd_build(args) -> int:
    data_dir = Path(args.data_dir)
    rows = read_locations(Path(args.locations))
    ts_dir = data_dir / "downloads" / DATASET_ID / "timeseries"
    out_dir = data_dir / "samples" / DATASET_ID / SERIES_ID
    idx_dir = data_dir / "index" / DATASET_ID
    flt_dir = data_dir / "filtered" / DATASET_ID
    for d in (out_dir, idx_dir, flt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.bin"):
        old.unlink()
    index_rows, decisions = [], []
    for r in rows:
        src = ts_dir / f"{safe_name(r['location'])}.json"
        if not src.is_file():
            decisions.append([r["location"], "missing_download", "", "", "", "", "", ""])
            continue
        doc = json.loads(src.read_bytes())
        status, kept, st = decide(doc["values"])
        datum = (doc.get("vertical-datum-info") or {}).get("native-datum", "")
        decisions.append([r["location"], status, str(st["rows"]), str(st["kept"]),
                          f"{st.get('lattice_share', 0):.6f}", str(st.get("distinct", 0)),
                          f"{st.get('mode_share', 0):.6f}", datum])
        if status != "accepted":
            log(f"{r['location']}: {status} {st}")
            continue
        payload = struct.pack(f"<{len(kept)}d", *kept)
        name = f"{safe_name(r['location'])}.bin"
        (out_dir / name).write_bytes(payload)
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
            "numeric_kind": "float",
            "bit_width": 64,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": len(payload),
            "value_count": len(kept),
            "sha256": hashlib.sha256(payload).hexdigest(),
            "min": min(kept),
            "max": max(kept),
            "location": r["location"],
            "ts_name": r["ts_name"],
            "native_datum": datum,
            "window": [BUILD_BEGIN, END],
        })
    with open(idx_dir / "samples.jsonl", "w", encoding="utf-8") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    with open(flt_dir / "location_decisions.tsv", "w", encoding="utf-8") as fh:
        fh.write("location\tdecision\trows\tkept\tlattice_share\tdistinct\tmode_share\tnative_datum\n")
        for d in decisions:
            fh.write("\t".join(d) + "\n")
    tally = collections.Counter(d[1] for d in decisions)
    total_bytes = sum(r["sample_size_bytes"] for r in index_rows)
    total_values = sum(r["value_count"] for r in index_rows)
    log(f"build: samples={len(index_rows)} values={total_values} bytes={total_bytes} decisions={dict(tally)}")
    if len(index_rows) < 50:
        log("fewer than 50 accepted samples")
        return 1
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("fetch")
    f.add_argument("--locations", required=True)
    f.add_argument("--download-dir", required=True)
    f.add_argument("--attempts", type=int, default=4)
    f.add_argument("--delay", type=float, default=1.0)
    v = sub.add_parser("validate")
    v.add_argument("--locations", required=True)
    v.add_argument("--download-dir", required=True)
    b = sub.add_parser("build")
    b.add_argument("--locations", required=True)
    b.add_argument("--data-dir", required=True)
    args = ap.parse_args()
    return {"fetch": cmd_fetch, "validate": cmd_validate, "build": cmd_build}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
