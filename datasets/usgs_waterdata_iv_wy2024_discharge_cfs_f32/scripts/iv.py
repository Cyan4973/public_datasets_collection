#!/usr/bin/env python3
"""Fetch and build helpers for usgs_waterdata_iv_wy2024_discharge_cfs_f32.

fetch:    one keyless, paced curl request per pinned site for the water-year-2024
          15-minute discharge (00060) series from the USGS Water Data OGC API
          `continuous` collection; stores the gzip-encoded CSV response as-is
          and validates it semantically.
validate: re-checks every stored payload against download_inventory.json.
build:    decodes the local gzip CSVs, keeps Approved rows, applies the site
          acceptance rules and writes one float32 little-endian sample per site.
"""
from __future__ import annotations

import argparse
import collections
import csv
import datetime as dt
import decimal
import gzip
import hashlib
import io
import json
import math
from pathlib import Path
import struct
import subprocess
import sys
import time
import urllib.parse

DATASET_ID = "usgs_waterdata_iv_wy2024_discharge_cfs_f32"
SERIES_ID = "discharge_cfs_f32"
BASE = "https://api.waterdata.usgs.gov/ogcapi/v1/collections/continuous/items"
PARAMETER = "00060"
WY_LABEL = "wy2024"
WATER_YEAR = 2024
TIME_WINDOW = "2023-10-01T00:00:00Z/2024-09-30T23:59:59Z"
WY_START = dt.datetime(2023, 10, 1, tzinfo=dt.timezone.utc)
WY_END = dt.datetime(2024, 10, 1, tzinfo=dt.timezone.utc)
SLOTS = 35136  # 366 days (leap year) x 96 fifteen-minute slots
LIMIT = 50000  # > SLOTS, so a 15-minute site-year always fits in one response
HEADER = ["x", "y", "time", "value", "approval_status", "qualifier"]
MIN_APPROVED = 1000
MIN_EXACT_15MIN_FRACTION = 0.95  # consecutive Approved steps of exactly 900 s
MAX_OFF_GRID_FRACTION = 0.01  # steps that are not positive whole multiples of 900 s
MAX_FILL_FRACTION = 0.80  # one value at >= 80% of points -> degenerate (dry ephemeral gage)
MIN_DISTINCT = 20
MAX_SIG_DIGITS = 6  # every decimal with <= 6 significant digits round-trips through binary32
MIN_START_INTERVAL_S = 5.0
UA = "openzl-public-datasets-usgs-iv-discharge-f32/1.0"
MAX_RESPONSE_BYTES = 20_000_000


def read_sites(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle, delimiter="\t"))
    if not rows:
        raise SystemExit(f"empty site list {path}")
    ids = [r["monitoring_location_id"] for r in rows]
    if len(set(ids)) != len(ids):
        raise SystemExit("duplicate monitoring_location_id in site list")
    return rows


def site_url(site: dict[str, str]) -> str:
    params = {
        "monitoring_location_id": site["monitoring_location_id"],
        "time_series_id": site["time_series_id"],
        "parameter_code": PARAMETER,
        "time": TIME_WINDOW,
        "f": "csv",
        "properties": "time,value,approval_status,qualifier",
        "skipGeometry": "true",
        "limit": str(LIMIT),
    }
    return BASE + "?" + urllib.parse.urlencode(params, safe=",:/")


def local_name(site: dict[str, str]) -> str:
    return f"{site['monitoring_location_id']}_{WY_LABEL}.csv.gz"


def parse_payload(raw_gz: bytes) -> list[tuple[dt.datetime, str, str, str]]:
    """Return (time, value_text, approval_status, qualifier) rows; raise on invalid payload."""
    if raw_gz[:2] != b"\x1f\x8b":
        raise ValueError("stored payload is not gzip")
    text = gzip.decompress(raw_gz).decode("utf-8")
    if text.lstrip().startswith(("<", "{")):
        raise ValueError("payload is HTML/JSON, not CSV")
    reader = csv.reader(io.StringIO(text))
    header = next(reader, None)
    if header != HEADER:
        raise ValueError(f"unexpected CSV header {header}")
    rows = []
    for record in reader:
        if not record:
            continue
        if len(record) != 6:
            raise ValueError(f"bad column count {record}")
        stamp = dt.datetime.fromisoformat(record[2])
        if stamp.tzinfo is None:
            raise ValueError(f"naive timestamp {record[2]}")
        stamp = stamp.astimezone(dt.timezone.utc)
        if not (WY_START <= stamp < WY_END):
            raise ValueError(f"timestamp outside water year {record[2]}")
        value = record[3].strip()
        if value:
            x = float(value)  # must be numeric
            if not math.isfinite(x):
                raise ValueError(f"non-finite value {value!r}")
        status = record[4].strip()
        if status not in ("Approved", "Provisional", ""):
            raise ValueError(f"unexpected approval_status {status!r}")
        rows.append((stamp, value, status, record[5].strip()))
    stamps = [r[0] for r in rows]
    if len(set(stamps)) != len(stamps):
        raise ValueError("duplicate timestamps (more than one time series in response?)")
    return rows


def payload_is_empty(raw: bytes) -> bool:
    """True when the (possibly gzip-encoded) body decodes to nothing but whitespace."""
    try:
        text = gzip.decompress(raw) if raw[:2] == b"\x1f\x8b" else raw
    except (EOFError, OSError):
        return False
    return not text.strip()


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def run_curl(url: str, out: Path) -> tuple[int, str, str]:
    """Return (curl_rc, http_code, content_encoding)."""
    hdr = out.with_suffix(out.suffix + ".hdr")
    proc = subprocess.run(
        ["curl", "-sS", "-H", "Accept-Encoding: gzip", "-A", UA,
         "--max-time", "900", "--speed-limit", "512", "--speed-time", "120",
         "--max-filesize", str(MAX_RESPONSE_BYTES),
         "-D", str(hdr), "-o", str(out), "-w", "%{http_code}", url],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
    code = proc.stdout.decode().strip()
    encoding = ""
    if hdr.exists():
        for line in hdr.read_text(errors="replace").splitlines():
            if line.lower().startswith("content-encoding:"):
                encoding = line.split(":", 1)[1].strip().lower()
        hdr.unlink()
    if proc.returncode:
        sys.stderr.write(proc.stderr.decode(errors="replace")[-400:] + "\n")
    return proc.returncode, code, encoding


def command_fetch(args: argparse.Namespace) -> None:
    sites = read_sites(Path(args.sites))
    ddir = Path(args.download_dir)
    ddir.mkdir(parents=True, exist_ok=True)
    status_path = ddir / "fetch_status.jsonl"
    statuses: dict[str, dict] = {}
    if status_path.exists():
        for line in status_path.read_text().splitlines():
            if line.strip():
                rec = json.loads(line)
                statuses[rec["monitoring_location_id"]] = rec
    last_start = 0.0
    consecutive_failures = 0
    started = time.time()
    for number, site in enumerate(sites, 1):
        sid = site["monitoring_location_id"]
        path = ddir / local_name(site)
        prev = statuses.get(sid)
        if path.exists() and prev and prev.get("status") == "ok" and prev.get("sha256") == sha256(path.read_bytes()):
            continue
        if prev and prev.get("status") in ("no_data_404", "no_data_empty") and not args.retry_missing:
            continue
        url = site_url(site)
        part = path.with_suffix(".part")
        record = None
        for attempt in range(9):
            wait = last_start + MIN_START_INTERVAL_S - time.time()
            if wait > 0:
                time.sleep(wait)
            last_start = time.time()
            rc, code, encoding = run_curl(url, part)
            if rc == 0 and code == "200":
                raw = part.read_bytes()
                if encoding != "gzip":
                    raw = gzip.compress(raw, mtime=0)
                if payload_is_empty(raw):
                    # HTTP 200 with a zero-length CSV body: the API has no rows for this
                    # series in the window. Deterministic, so confirm once, then record.
                    print(f"[{number}/{len(sites)}] {sid} empty CSV body attempt={attempt}", flush=True)
                    if attempt >= 1:
                        record = {"monitoring_location_id": sid, "time_series_id": site["time_series_id"],
                                  "status": "no_data_empty", "url": url}
                        break
                    time.sleep(10)
                    continue
                try:
                    rows = parse_payload(raw)
                except (ValueError, UnicodeDecodeError, EOFError, OSError) as exc:
                    print(f"[{number}/{len(sites)}] {sid} invalid payload attempt={attempt}: {exc}", flush=True)
                    if attempt >= 3:
                        break
                    time.sleep(min(120, 20 * 2 ** attempt))
                    continue
                path.write_bytes(raw)
                part.unlink(missing_ok=True)
                approved = sum(1 for r in rows if r[2] == "Approved" and r[1])
                record = {
                    "monitoring_location_id": sid,
                    "time_series_id": site["time_series_id"],
                    "status": "ok",
                    "url": url,
                    "local_path": f"downloads/{DATASET_ID}/{path.name}",
                    "stored_bytes": len(raw),
                    "sha256": sha256(raw),
                    "rows": len(rows),
                    "approved_rows": approved,
                    "truncated_at_limit": len(rows) >= LIMIT,
                }
                break
            if code == "404":
                record = {"monitoring_location_id": sid, "time_series_id": site["time_series_id"],
                          "status": "no_data_404", "url": url}
                break
            backoff = min(900, 30 * 2 ** attempt)
            print(f"[{number}/{len(sites)}] {sid} rc={rc} http={code} attempt={attempt} backoff={backoff}s", flush=True)
            time.sleep(backoff)
        part.unlink(missing_ok=True)
        if record is None:
            record = {"monitoring_location_id": sid, "time_series_id": site["time_series_id"],
                      "status": "failed", "url": url}
            consecutive_failures += 1
        else:
            consecutive_failures = 0
        statuses[sid] = record
        with status_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, sort_keys=True) + "\n")
        if number % 25 == 0 or record["status"] != "ok":
            elapsed = time.time() - started
            print(f"[{number}/{len(sites)}] {sid} status={record['status']} rows={record.get('rows')} "
                  f"approved={record.get('approved_rows')} elapsed={elapsed:.0f}s", flush=True)
        if consecutive_failures >= 15:
            raise SystemExit("15 consecutive site failures after retries (rate limit or outage); re-run to resume")

    inventory = []
    for site in sites:
        rec = statuses.get(site["monitoring_location_id"])
        inventory.append(rec or {"monitoring_location_id": site["monitoring_location_id"], "status": "missing"})
    (ddir / "download_inventory.json").write_text(json.dumps(inventory, indent=1, sort_keys=True) + "\n")
    counts: dict[str, int] = {}
    for rec in inventory:
        counts[rec["status"]] = counts.get(rec["status"], 0) + 1
    print(f"inventory statuses={counts}", flush=True)
    bad = counts.get("failed", 0) + counts.get("missing", 0)
    if bad > 0.02 * len(sites):
        raise SystemExit(f"{bad} of {len(sites)} pinned sites failed; re-run download.sh to resume")


def command_validate(args: argparse.Namespace) -> None:
    sites = read_sites(Path(args.sites))
    ddir = Path(args.download_dir)
    inventory = json.loads((ddir / "download_inventory.json").read_text())
    by_site = {r["monitoring_location_id"]: r for r in inventory}
    ok = 0
    for site in sites:
        rec = by_site.get(site["monitoring_location_id"])
        if not rec or rec["status"] != "ok":
            continue
        raw = (ddir / local_name(site)).read_bytes()
        if sha256(raw) != rec["sha256"]:
            raise SystemExit(f"sha256 mismatch {site['monitoring_location_id']}")
        rows = parse_payload(raw)
        if len(rows) != rec["rows"]:
            raise SystemExit(f"row count mismatch {site['monitoring_location_id']}")
        ok += 1
    if ok < 0.5 * len(sites):
        raise SystemExit(f"only {ok} of {len(sites)} sites have valid payloads")
    print(f"download_validation=ok valid_payloads={ok} pinned_sites={len(sites)}", flush=True)


def to_f32(text: str) -> float:
    """Decimal text -> nearest binary32 value (returned as the exact Python float)."""
    return struct.unpack("<f", struct.pack("<f", float(text)))[0]


def f32_roundtrips(text: str, stored: float) -> bool:
    """The binary32 value must give back the published decimal exactly.

    Integers below 2**24 must be stored exactly; any other decimal with at
    most MAX_SIG_DIGITS significant digits must be recovered by rounding the
    stored binary32 value to that many significant digits.
    """
    d = decimal.Decimal(text)
    if d == d.to_integral_value() and abs(d) < 2 ** 24:
        return decimal.Decimal(stored) == d
    digits = d.normalize().as_tuple().digits
    sig = len(digits)
    if sig > MAX_SIG_DIGITS:
        return False
    return decimal.Decimal(format(stored, f".{sig}g")) == d


def tidal_signature(values: list[float]) -> bool:
    """Semidiurnal signature: lag-50 (12.5 h ~ M2) step autocorrelation > 0.3, lag-25 < 0.

    math.fsum gives correctly rounded, order-independent sums, so build and
    verify agree exactly.
    """
    d = [values[i + 1] - values[i] for i in range(len(values) - 1)]
    den = math.fsum(x * x for x in d)
    n50 = math.fsum(d[i] * d[i + 50] for i in range(len(d) - 50))
    n25 = math.fsum(d[i] * d[i + 25] for i in range(len(d) - 25))
    return den > 0 and n50 > 0.3 * den and n25 < 0


def decide(rows: list[tuple[dt.datetime, str, str, str]]) -> tuple[str, list[float], dict[str, int]]:
    rows = sorted(rows, key=lambda r: r[0])
    if len(rows) >= LIMIT or len(rows) > SLOTS:
        return "finer_than_15min", [], {}
    kept = [(t, v, q) for t, v, s, q in rows if s == "Approved" and v]
    if len(kept) < MIN_APPROVED:
        return "too_few_approved", [], {}
    exact = 0
    off_grid = 0
    for (t0, _, _), (t1, _, _) in zip(kept, kept[1:]):
        step = int((t1 - t0).total_seconds())
        if step == 900:
            exact += 1
        if step <= 0 or step % 900:
            off_grid += 1
    steps = len(kept) - 1
    if exact < MIN_EXACT_15MIN_FRACTION * steps or off_grid > MAX_OFF_GRID_FRACTION * steps:
        return "not_uniform_15min", [], {}
    for _, text, _ in kept:
        if decimal.Decimal(text) < 0:
            return "negative_value", [], {}
    values = []
    for _, text, _ in kept:
        stored = to_f32(text)
        if not f32_roundtrips(text, stored):
            return "f32_roundtrip_failure", [], {}
        values.append(stored)
    counts = collections.Counter(values)
    if len(counts) < MIN_DISTINCT:
        return "degenerate", [], {}
    if counts.most_common(1)[0][1] >= MAX_FILL_FRACTION * len(values):
        return "dominant_fill_value", [], {}
    if tidal_signature(values):
        return "tidal_signature", [], {}
    qualifiers = collections.Counter(q if q else "(none)" for _, _, q in kept)
    return "accepted", values, dict(sorted(qualifiers.items()))


def command_build(args: argparse.Namespace) -> None:
    data_dir = Path(args.data_dir)
    sites = read_sites(Path(args.sites))
    ddir = data_dir / "downloads" / DATASET_ID
    inventory = {r["monitoring_location_id"]: r for r in json.loads((ddir / "download_inventory.json").read_text())}
    out_dir = data_dir / "samples" / DATASET_ID / SERIES_ID
    index_dir = data_dir / "index" / DATASET_ID
    filt_dir = data_dir / "filtered" / DATASET_ID
    for d in (out_dir, index_dir, filt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.bin"):
        old.unlink()
    index_rows = []
    decisions = []
    qualifier_totals: collections.Counter = collections.Counter()
    for site in sites:
        sid = site["monitoring_location_id"]
        rec = inventory.get(sid)
        if not rec or rec["status"] != "ok":
            decisions.append((sid, rec["status"] if rec else "missing", 0, 0, "", "", ""))
            continue
        raw = (ddir / local_name(site)).read_bytes()
        if sha256(raw) != rec["sha256"]:
            raise SystemExit(f"sha256 mismatch for {sid}")
        rows = parse_payload(raw)
        verdict, values, qualifiers = decide(rows)
        approved = sum(1 for r in rows if r[2] == "Approved" and r[1])
        if verdict != "accepted":
            decisions.append((sid, verdict, len(rows), approved, "", "", ""))
            continue
        name = f"{sid}_{WY_LABEL}.bin"
        payload = struct.pack(f"<{len(values)}f", *values)
        (out_dir / name).write_bytes(payload)
        qualifier_totals.update(qualifiers)
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
            "numeric_kind": "float",
            "float_format": "ieee754",
            "bit_width": 32,
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(payload),
            "value_count": len(values),
            "monitoring_location_id": sid,
            "time_series_id": site["time_series_id"],
            "state_name": site["state_name"],
            "water_year": WATER_YEAR,
            "unit": "ft^3/s",
            "min": min(values),
            "max": max(values),
            "distinct_values": len(set(values)),
            "qualifier_counts": qualifiers,
            "sha256": sha256(payload),
            "source_sha256": rec["sha256"],
        })
        decisions.append((sid, verdict, len(rows), approved, repr(min(values)), repr(max(values)),
                          ";".join(f"{k}={v}" for k, v in qualifiers.items())))
    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as handle:
        for row in index_rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
    with (filt_dir / "site_decisions.tsv").open("w", encoding="utf-8") as handle:
        handle.write("monitoring_location_id\tdecision\trows\tapproved_rows\tmin_cfs\tmax_cfs\tkept_qualifiers\n")
        for d in decisions:
            handle.write("\t".join(str(x) for x in d) + "\n")
    counts: dict[str, int] = {}
    for d in decisions:
        counts[d[1]] = counts.get(d[1], 0) + 1
    total_bytes = sum(r["sample_size_bytes"] for r in index_rows)
    total_values = sum(r["value_count"] for r in index_rows)
    summary = {"decisions": counts, "samples": len(index_rows), "total_size_bytes": total_bytes,
               "total_values": total_values, "kept_qualifier_counts": dict(sorted(qualifier_totals.items()))}
    (filt_dir / "build_summary.json").write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n")
    print(json.dumps(summary, sort_keys=True), flush=True)
    if len(index_rows) < 50:
        raise SystemExit(f"only {len(index_rows)} accepted site-water-years")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="command", required=True)
    f = sub.add_parser("fetch")
    f.add_argument("--sites", required=True)
    f.add_argument("--download-dir", required=True)
    f.add_argument("--retry-missing", action="store_true")
    v = sub.add_parser("validate")
    v.add_argument("--sites", required=True)
    v.add_argument("--download-dir", required=True)
    b = sub.add_parser("build")
    b.add_argument("--sites", required=True)
    b.add_argument("--data-dir", required=True)
    args = ap.parse_args()
    {"fetch": command_fetch, "validate": command_validate, "build": command_build}[args.command](args)


if __name__ == "__main__":
    main()
