"""Independent verification of aemo_nem_dispatchis_generic_constraint_rhs_lhs_mw_f64.

Re-derives every sample through a separate decode path (zipfile testzip +
csv.reader, generic I-row header map, intervals ordered by the parsed
SETTLEMENTDATE of the rows rather than by member name) and byte-compares it
with the built sample. Also checks index fields, the missing-value policy
(empty / non-decimal / non-finite RHS or LHS is fatal), per-interval
CONSTRAINTID uniqueness, degeneracy, and manifest totals.
"""

from __future__ import annotations

import argparse
import collections
import csv
import datetime as dt
import hashlib
import io
import json
import math
import struct
import sys
import tomllib
import zipfile
from pathlib import Path

DATASET_ID = "aemo_nem_dispatchis_generic_constraint_rhs_lhs_mw_f64"
SERIES = {"rhs_mw_f64": "RHS", "lhs_mw_f64": "LHS"}
MIN_VALUES = 50_000
MIN_DISTINCT = 10_000
MAX_MODE_SHARE = 0.25


class VerifyError(Exception):
    pass


def rederive(path: Path, day: str) -> tuple[dict, int]:
    """Return {field: [values]} for RHS/LHS and the number of interval reports."""
    start = dt.datetime.strptime(day, "%Y%m%d")
    end = start + dt.timedelta(days=1)
    by_interval: dict[dt.datetime, dict[str, list]] = {}
    reports = 0
    with zipfile.ZipFile(path) as outer:
        bad = outer.testzip()
        if bad is not None:
            raise VerifyError(f"{day}: CRC failure in {bad}")
        for name in outer.namelist():
            inner = zipfile.ZipFile(io.BytesIO(outer.read(name)))
            if inner.testzip() is not None:
                raise VerifyError(f"{day}: inner CRC failure in {name}")
            csv_names = inner.namelist()
            if len(csv_names) != 1:
                raise VerifyError(f"{day}: {name} holds {csv_names}")
            reports += 1
            text = io.TextIOWrapper(io.BytesIO(inner.read(csv_names[0])), encoding="latin-1", newline="")
            header = None
            for rec in csv.reader(text):
                if len(rec) < 4 or rec[1] != "DISPATCH" or rec[2] != "CONSTRAINT":
                    continue
                if rec[0] == "I":
                    if rec[3] != "5":
                        raise VerifyError(f"{day}: {name} CONSTRAINT version {rec[3]}")
                    header = {col: i for i, col in enumerate(rec)}
                    continue
                if rec[0] != "D":
                    continue
                if header is None or len(rec) != len(header) or rec[3] != "5":
                    raise VerifyError(f"{day}: {name} malformed CONSTRAINT row")
                if rec[header["INTERVENTION"]] != "0":
                    if rec[header["INTERVENTION"]] != "1":
                        raise VerifyError(f"{day}: INTERVENTION {rec[header['INTERVENTION']]!r}")
                    continue
                when = dt.datetime.strptime(rec[header["SETTLEMENTDATE"]], "%Y/%m/%d %H:%M:%S")
                if not (start < when <= end):
                    raise VerifyError(f"{day}: SETTLEMENTDATE {when} outside trading day")
                slot = by_interval.setdefault(when, {"ids": set(), "RHS": [], "LHS": []})
                cid = rec[header["CONSTRAINTID"]]
                if cid in slot["ids"]:
                    raise VerifyError(f"{day}: ({when}, {cid}) appears twice")
                slot["ids"].add(cid)
                for field in ("RHS", "LHS"):
                    raw = rec[header[field]]
                    if raw == "" or raw.strip() != raw:
                        raise VerifyError(f"{day}: empty/padded {field} for {cid} at {when}")
                    value = float(raw)
                    if not math.isfinite(value):
                        raise VerifyError(f"{day}: non-finite {field}")
                    slot[field].append(value)
    out = {"RHS": [], "LHS": []}
    for when in sorted(by_interval):
        for field in out:
            out[field].extend(by_interval[when][field])
    return out, reports


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe-dir", required=True)
    ap.add_argument("--data-root", required=True)
    args = ap.parse_args()
    recipe_dir = Path(args.recipe_dir)
    root = Path(args.data_root)
    downloads = root / "downloads" / DATASET_ID
    manifest = tomllib.loads((recipe_dir / "manifest.toml").read_text())
    days = []
    for line in (recipe_dir / "scripts" / "days.tsv").read_text().splitlines():
        if line.strip() and not line.startswith("#"):
            d, size = line.split("\t")
            days.append((d, int(size)))

    # Download checksums.
    sums = {}
    for line in (downloads / "SHA256SUMS").read_text().splitlines():
        digest, name = line.split(maxsplit=1)
        sums[name.lstrip("*")] = digest

    index_rows = [json.loads(l) for l in (root / "index" / DATASET_ID / "samples.jsonl").read_text().splitlines() if l.strip()]
    by_key = {(r["series_id"], r["trading_day"]): r for r in index_rows}
    if len(by_key) != len(index_rows) or len(index_rows) != len(days) * len(SERIES):
        raise VerifyError(f"index has {len(index_rows)} rows, expected {len(days) * len(SERIES)} unique")

    totals = collections.Counter()
    counts = collections.Counter()
    for day, size in days:
        name = f"PUBLIC_DISPATCHIS_{day}.zip"
        path = downloads / name
        if path.stat().st_size != size:
            raise VerifyError(f"{name} size differs from pin")
        if hashlib.sha256(path.read_bytes()).hexdigest() != sums.get(name):
            raise VerifyError(f"{name} sha256 differs from SHA256SUMS")
        values, reports = rederive(path, day)
        if len(values["RHS"]) != len(values["LHS"]):
            raise VerifyError(f"{day}: RHS/LHS length mismatch")
        blobs = {}
        for series_id, field in SERIES.items():
            row = by_key[(series_id, day)]
            vals = values[field]
            expect = struct.pack(f"<{len(vals)}d", *vals)
            sample = root / row["sample_path"]
            got = sample.read_bytes()
            if got != expect:
                raise VerifyError(f"{series_id} {day}: sample bytes differ from independent re-derivation")
            blobs[series_id] = got
            checks = {
                "dataset_id": DATASET_ID, "numeric_kind": "float", "bit_width": 64, "float_format": "ieee754",
                "endianness": "little", "element_size_bytes": 8, "sample_size_bytes": len(got),
                "value_count": len(vals), "interval_reports": reports,
                "sample_path": f"samples/{DATASET_ID}/{series_id}/{day}.bin",
            }
            for key, want in checks.items():
                if row.get(key) != want:
                    raise VerifyError(f"{series_id} {day}: index {key}={row.get(key)!r} != {want!r}")
            stored = struct.unpack(f"<{len(vals)}d", got)
            mode_count = collections.Counter(stored).most_common(1)[0][1]
            distinct = len(set(stored))
            if row["min"] != min(stored) or row["max"] != max(stored) or row["distinct_values"] != distinct:
                raise VerifyError(f"{series_id} {day}: index min/max/distinct mismatch")
            if len(vals) < MIN_VALUES or distinct < MIN_DISTINCT or mode_count / len(vals) > MAX_MODE_SHARE:
                raise VerifyError(f"{series_id} {day}: degenerate (n={len(vals)} distinct={distinct} mode_share={mode_count / len(vals):.3f})")
            totals[series_id] += len(got)
            counts[series_id] += 1
        if blobs["rhs_mw_f64"] == blobs["lhs_mw_f64"]:
            raise VerifyError(f"{day}: RHS and LHS samples identical")
        print(f"ok {day} reports={reports} values={len(values['RHS'])}", flush=True)

    for series in manifest["series"]:
        sid = series["id"]
        if series["sample_count"] != counts[sid] or series["total_size_bytes"] != totals[sid]:
            raise VerifyError(f"manifest {sid}: sample_count/total_size_bytes {series['sample_count']}/{series['total_size_bytes']} "
                              f"!= realized {counts[sid]}/{totals[sid]}")
        print(f"series {sid} samples={counts[sid]} bytes={totals[sid]}")
    extra = {p.name for s in SERIES for p in (root / "samples" / DATASET_ID / s).iterdir()} - {f"{d}.bin" for d, _ in days}
    if extra:
        raise VerifyError(f"unexpected sample files: {sorted(extra)[:5]}")
    print("verify ok")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except VerifyError as exc:
        print(f"FATAL: {exc}", file=sys.stderr)
        sys.exit(1)
