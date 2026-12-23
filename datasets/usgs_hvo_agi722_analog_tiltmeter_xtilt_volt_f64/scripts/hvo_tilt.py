#!/usr/bin/env python3
"""USGS HVO AGI 722 analog borehole tiltmeter Xtilt(volt) -> float64 samples.

Pure standard library. Subcommands:

  check-file   --kind K --path P            semantic validation of one fetched file
  build        --data-root D --recipe R     emit samples + index + ingest stats
  verify       --data-root D --recipe R     independent re-derivation and checks

One natural record = one station CSV member of a pinned release zip
(yearly / half-year releases: station-year or station-segment CSVs; monthly
items: one station-month CSV per zip). Only the second column, which must be
headed exactly 'Xtilt(volt)', is emitted, in file row order.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import math
import os
import re
import struct
import sys
import tomllib
import zipfile
from decimal import Decimal, InvalidOperation
from pathlib import Path

DATASET_ID = "usgs_hvo_agi722_analog_tiltmeter_xtilt_volt_f64"
SERIES_ID = "agi722_xtilt_volt_f64"
MIN_VALUES = 1000
MISSING_TOKENS = {"", "nan", "-nan", "+nan", "null", "na", "n/a", "none"}
# Six decimals at most: the Zeno-3200 logs microvolt resolution.
TOKEN_RE = re.compile(r"^[+-]?\d+(?:\.\d{1,6})?$")
# Instrument identity required in the station readme.
README_MARKERS = (
    "Tiltmeter: Applied Geomechanics 722",
    "Tiltmeter Type: analog",
    "Zeno-3200",
)
EXPECTED_HEADER_PREFIX = ["UTCDateTime", "Xtilt(volt)", "Ytilt(volt)"]
MAX_ABS_VOLT = 20.0  # AGI 722 output is a few volts; anything larger is an unknown sentinel


# ----------------------------------------------------------------- resources
def load_resources(recipe: Path) -> list[dict]:
    rows = []
    with open(recipe / "scripts" / "resources.tsv", encoding="utf-8") as fh:
        header = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            if not line.strip():
                continue
            rows.append(dict(zip(header, line.rstrip("\n").split("\t"))))
    return rows


def local_name(row: dict) -> str:
    # File names repeat across releases (UWE_analog.zip, ...): prefix release tag.
    return f"{row['release_tag']}__{row['file_name']}"


def data_members(zf: zipfile.ZipFile) -> list[zipfile.ZipInfo]:
    out = []
    for info in zf.infolist():
        name = info.filename
        if info.is_dir() or name.startswith("__MACOSX/") or "/__MACOSX/" in name:
            continue
        if os.path.basename(name).startswith("._"):
            continue
        out.append(info)
    return sorted(out, key=lambda i: i.filename)


def csv_members(zf: zipfile.ZipFile) -> list[zipfile.ZipInfo]:
    return [i for i in data_members(zf) if i.filename.lower().endswith(".csv")]


def readme_member(zf: zipfile.ZipFile, station: str) -> zipfile.ZipInfo | None:
    for i in data_members(zf):
        if os.path.basename(i.filename) == f"{station}_Readme.txt":
            return i
    return None


def readme_ok(text: str) -> bool:
    return all(marker in text for marker in README_MARKERS)


def station_of(member: str) -> str:
    return os.path.basename(member).split("_", 1)[0]


# ---------------------------------------------------------------- check-file
def cmd_check_file(args) -> int:
    path = Path(args.path)
    kind = args.kind
    if kind == "fgdc_xml":
        text = path.read_text(encoding="utf-8", errors="replace")
        if "<metadata" not in text or "<useconst>" not in text:
            raise SystemExit(f"ERROR: {path.name}: not FGDC metadata")
        use = re.search(r"<useconst>([^<]*)", text).group(1).strip()
        if not (use.startswith("None") or use.startswith("No use constraints")):
            raise SystemExit(f"ERROR: {path.name}: unexpected useconst {use!r}")
        print(f"check ok {path.name}: useconst={use[:60]!r}")
        return 0
    if kind == "station_readme":
        text = path.read_text(encoding="utf-8", errors="replace")
        if not readme_ok(text):
            raise SystemExit(f"ERROR: {path.name}: not an AGI 722 analog / Zeno-3200 station readme")
        print(f"check ok {path.name}: AGI 722 analog")
        return 0
    if kind not in ("yearly_zip", "monthly_zip"):
        raise SystemExit(f"ERROR: unknown kind {kind}")
    try:
        zf = zipfile.ZipFile(path)
    except zipfile.BadZipFile as exc:
        raise SystemExit(f"ERROR: {path.name}: bad zip: {exc}")
    bad = zf.testzip()
    if bad is not None:
        raise SystemExit(f"ERROR: {path.name}: CRC failure in {bad}")
    members = csv_members(zf)
    if not members:
        raise SystemExit(f"ERROR: {path.name}: no CSV members")
    for info in members:
        with zf.open(info) as fh:
            first = fh.readline().decode("utf-8", errors="replace")
        cols = [c.strip() for c in first.split(",")]
        if cols[:3] != EXPECTED_HEADER_PREFIX:
            raise SystemExit(f"ERROR: {path.name}:{info.filename}: header {cols[:3]} != {EXPECTED_HEADER_PREFIX}")
    if kind == "yearly_zip":
        for station in sorted({station_of(i.filename) for i in members}):
            rm = readme_member(zf, station)
            if rm is None:
                raise SystemExit(f"ERROR: {path.name}: missing {station}_Readme.txt")
            if not readme_ok(zf.read(rm).decode("utf-8", errors="replace")):
                raise SystemExit(f"ERROR: {path.name}: {station} readme is not AGI 722 analog / Zeno-3200")
    print(f"check ok {path.name}: {len(members)} csv member(s)")
    return 0


# --------------------------------------------------------------------- build
def parse_member_build(raw: bytes) -> tuple[list[float], dict]:
    """Line/split parser. Returns kept Xtilt values (row order) and counters."""
    text = raw.decode("utf-8")
    lines = text.splitlines()
    header = [c.strip() for c in lines[0].split(",")]
    stats = {"rows": 0, "missing": 0, "malformed": 0, "first_utc": None, "last_utc": None, "header": header}
    values: list[float] = []
    if header[:3] != EXPECTED_HEADER_PREFIX:
        stats["header_mismatch"] = True
        return values, stats
    ncol = len(header)
    for line in lines[1:]:
        if not line.strip():
            continue  # blank line: not a row
        stats["rows"] += 1
        parts = line.split(",")
        if len(parts) != ncol:
            stats["malformed"] += 1
            continue
        token = parts[1].strip()
        if token.lower() in MISSING_TOKENS:
            stats["missing"] += 1
            continue
        if not TOKEN_RE.match(token):
            raise SystemExit(f"ERROR: Xtilt token {token!r} is not a <=6-decimal number")
        value = float(token)
        if abs(value) > MAX_ABS_VOLT:
            raise SystemExit(f"ERROR: Xtilt value {value} outside +/-{MAX_ABS_VOLT} V (unknown sentinel?)")
        ts = parts[0].strip()
        if stats["first_utc"] is None:
            stats["first_utc"] = ts
        stats["last_utc"] = ts
        values.append(value)
    return values, stats


def iter_records(data_root: Path, recipe: Path):
    """Yield (row, member_name, raw_bytes) for every CSV member of every pinned zip."""
    dl = data_root / "downloads" / DATASET_ID
    resources = load_resources(recipe)
    readmes = {}
    for row in resources:
        if row["kind"] == "station_readme":
            station = row["file_name"].split("_", 1)[0]
            readmes[station] = (dl / local_name(row)).read_text(encoding="utf-8", errors="replace")
    for row in resources:
        if row["kind"] not in ("yearly_zip", "monthly_zip"):
            continue
        with zipfile.ZipFile(dl / local_name(row)) as zf:
            for info in csv_members(zf):
                station = station_of(info.filename)
                if row["kind"] == "yearly_zip":
                    rm = readme_member(zf, station)
                    readme = zf.read(rm).decode("utf-8", errors="replace") if rm else ""
                else:
                    readme = readmes.get(station, "")
                yield row, info.filename, station, readme, zf.read(info)


def sample_rel(row: dict, member: str) -> str:
    base = os.path.basename(member)[:-4]
    return f"samples/{DATASET_ID}/{SERIES_ID}/{row['release_tag']}__{base}.f64"


def stored_minmax(values: list[float]) -> tuple[float, float]:
    return min(values), max(values)


def cmd_build(args) -> int:
    data_root = Path(args.data_root)
    recipe = Path(args.recipe)
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    idx_dir = data_root / "index" / DATASET_ID
    flt_dir = data_root / "filtered" / DATASET_ID
    for d in (out_dir, idx_dir, flt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.f64"):
        old.unlink()
    index_rows = []
    excluded = []
    totals = {"csv_members": 0, "kept_records": 0, "rows": 0, "missing": 0, "malformed": 0, "kept_values": 0}
    seen_hash: dict[str, str] = {}
    for row, member, station, readme, raw in iter_records(data_root, recipe):
        totals["csv_members"] += 1
        tag = f"{row['release_tag']}/{row['file_name']}:{member}"
        if not readme_ok(readme):
            excluded.append({"record": tag, "reason": "station readme is not AGI 722 analog / Zeno-3200"})
            continue
        values, st = parse_member_build(raw)
        if st.get("header_mismatch"):
            excluded.append({"record": tag, "reason": f"header {st['header'][:3]}"})
            continue
        totals["rows"] += st["rows"]
        totals["missing"] += st["missing"]
        totals["malformed"] += st["malformed"]
        if len(values) < MIN_VALUES:
            excluded.append({"record": tag, "reason": f"only {len(values)} Xtilt values (< {MIN_VALUES})",
                             "rows": st["rows"], "missing": st["missing"]})
            continue
        if len(set(values)) < 2:
            raise SystemExit(f"ERROR: {tag}: constant Xtilt series")
        payload = struct.pack(f"<{len(values)}d", *values)
        digest = hashlib.sha256(payload).hexdigest()
        if digest in seen_hash:
            raise SystemExit(f"ERROR: {tag}: byte-identical to {seen_hash[digest]}")
        seen_hash[digest] = tag
        rel = sample_rel(row, member)
        (data_root / rel).write_bytes(payload)
        lo, hi = stored_minmax(values)
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "float",
            "bit_width": 64,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": len(payload),
            "value_count": len(values),
            "min": lo,
            "max": hi,
            "distinct_values": len(set(values)),
            "sha256": digest,
            "station": station,
            "release_tag": row["release_tag"],
            "source_item_id": row["item_id"],
            "source_file": row["file_name"],
            "source_member": member,
            "source_rows": st["rows"],
            "dropped_missing_rows": st["missing"],
            "dropped_malformed_rows": st["malformed"],
            "first_utc": st["first_utc"],
            "last_utc": st["last_utc"],
        })
        totals["kept_records"] += 1
        totals["kept_values"] += len(values)
        print(f"sample {rel} values={len(values)} missing={st['missing']} malformed={st['malformed']} "
              f"range=[{lo},{hi}]", flush=True)
    index_rows.sort(key=lambda r: r["sample_path"])
    with open(idx_dir / "samples.jsonl", "w", encoding="utf-8") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    total_bytes = sum(r["sample_size_bytes"] for r in index_rows)
    counts = sorted(r["value_count"] for r in index_rows)
    stats = {
        "totals": totals,
        "excluded_records": excluded,
        "sample_count": len(index_rows),
        "total_size_bytes": total_bytes,
        "median_value_count": counts[len(counts) // 2] if counts else 0,
        "stations": sorted({r["station"] for r in index_rows}),
    }
    (flt_dir / "ingest_stats.json").write_text(json.dumps(stats, indent=1), encoding="utf-8")
    print(json.dumps({k: v for k, v in stats.items() if k != "excluded_records"}, indent=1))
    print(f"excluded records: {len(excluded)}")
    for e in excluded:
        print(f"  excluded {e['record']}: {e['reason']}")
    if not index_rows:
        raise SystemExit("ERROR: no samples emitted")
    return 0


# -------------------------------------------------------------------- verify
def parse_member_verify(raw: bytes) -> tuple[list[float], int, int, int]:
    """csv-module + Decimal parser, independent of the build path."""
    reader = csv.reader(io.StringIO(raw.decode("utf-8"), newline=""))
    header = [c.strip() for c in next(reader)]
    if header[:3] != EXPECTED_HEADER_PREFIX:
        return [], 0, 0, -1
    vals: list[float] = []
    rows = missing = malformed = 0
    for rec in reader:
        if not rec or all(not c.strip() for c in rec):
            continue
        rows += 1
        if len(rec) != len(header):
            malformed += 1
            continue
        tok = rec[1].strip()
        if tok.lower() in MISSING_TOKENS:
            missing += 1
            continue
        try:
            dec = Decimal(tok)
        except InvalidOperation:
            raise SystemExit(f"VERIFY FAIL: unparsable Xtilt token {tok!r}")
        if not dec.is_finite():
            missing += 1
            continue
        micro = dec * 1000000
        if micro != micro.to_integral_value():
            raise SystemExit(f"VERIFY FAIL: Xtilt {tok} not on the 1e-6 V lattice")
        vals.append(float(dec))
    return vals, rows, missing, malformed


def cmd_verify(args) -> int:
    data_root = Path(args.data_root)
    recipe = Path(args.recipe)
    dl = data_root / "downloads" / DATASET_ID
    # 1. pinned downloads: size + md5 (+ sha256 where pinned)
    for row in load_resources(recipe):
        p = dl / local_name(row)
        if not p.is_file() or p.stat().st_size != int(row["size_bytes"]):
            raise SystemExit(f"VERIFY FAIL: {p.name} missing or wrong size")
        blob = p.read_bytes()
        if hashlib.md5(blob).hexdigest() != row["md5"]:
            raise SystemExit(f"VERIFY FAIL: {p.name} md5 mismatch")
        if row["sha256"] not in ("", "-") and hashlib.sha256(blob).hexdigest() != row["sha256"]:
            raise SystemExit(f"VERIFY FAIL: {p.name} sha256 mismatch")
    print("downloads ok: sizes and checksums match resources.tsv")

    # 2. index
    idx_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    index = [json.loads(l) for l in idx_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    by_path = {r["sample_path"]: r for r in index}
    if len(by_path) != len(index):
        raise SystemExit("VERIFY FAIL: duplicate sample_path in index")
    required = {"dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
                "element_size_bytes", "sample_size_bytes", "value_count"}
    for r in index:
        missing = required - r.keys()
        if missing:
            raise SystemExit(f"VERIFY FAIL: index row lacks {missing}")
        if (r["dataset_id"], r["series_id"], r["numeric_kind"], r["bit_width"], r["endianness"],
                r["element_size_bytes"]) != (DATASET_ID, SERIES_ID, "float", 64, "little", 8):
            raise SystemExit(f"VERIFY FAIL: bad index typing in {r['sample_path']}")

    # 3. independent re-derivation from the zips
    expected_paths = set()
    hashes = set()
    for row, member, station, readme, raw in iter_records(data_root, recipe):
        if not readme_ok(readme):
            continue
        vals, rows, missing, malformed = parse_member_verify(raw)
        if malformed == -1 or len(vals) < MIN_VALUES:
            continue
        rel = sample_rel(row, member)
        expected_paths.add(rel)
        if rel not in by_path:
            raise SystemExit(f"VERIFY FAIL: expected sample {rel} not indexed")
        r = by_path[rel]
        blob = (data_root / rel).read_bytes()
        if len(blob) != 8 * len(vals) or len(blob) != r["sample_size_bytes"] or r["value_count"] != len(vals):
            raise SystemExit(f"VERIFY FAIL: {rel}: size/count mismatch")
        stored = struct.unpack(f"<{len(vals)}d", blob)
        if any(a != b for a, b in zip(stored, vals)):
            raise SystemExit(f"VERIFY FAIL: {rel}: stored values differ from re-derived Xtilt")
        if r["dropped_missing_rows"] != missing or r["dropped_malformed_rows"] != malformed or r["source_rows"] != rows:
            raise SystemExit(f"VERIFY FAIL: {rel}: dropped-row counters differ (missing {missing}, malformed {malformed})")
        if any(not math.isfinite(v) for v in stored):
            raise SystemExit(f"VERIFY FAIL: {rel}: non-finite stored value")
        distinct = len(set(stored))
        if distinct < 100:
            raise SystemExit(f"VERIFY FAIL: {rel}: degenerate ({distinct} distinct values)")
        lo, hi = min(stored), max(stored)
        if (lo, hi) != (r["min"], r["max"]):
            raise SystemExit(f"VERIFY FAIL: {rel}: min/max mismatch")
        if hi - lo < 1e-4:
            raise SystemExit(f"VERIFY FAIL: {rel}: near-constant series (span {hi - lo})")
        h = hashlib.sha256(blob).hexdigest()
        if h in hashes or h != r["sha256"]:
            raise SystemExit(f"VERIFY FAIL: {rel}: duplicate or hash mismatch")
        hashes.add(h)
    if expected_paths != set(by_path):
        raise SystemExit(f"VERIFY FAIL: index has unexpected samples {sorted(set(by_path) - expected_paths)[:5]}")
    on_disk = {f"samples/{DATASET_ID}/{SERIES_ID}/{p.name}" for p in (data_root / "samples" / DATASET_ID / SERIES_ID).glob("*")}
    if on_disk != expected_paths:
        raise SystemExit("VERIFY FAIL: stray or missing files in sample directory")

    # 4. floors and manifest agreement
    counts = sorted(r["value_count"] for r in index)
    total_values = sum(counts)
    total_bytes = sum(r["sample_size_bytes"] for r in index)
    median = counts[len(counts) // 2]
    if total_values < 10000 or median < MIN_VALUES:
        raise SystemExit(f"VERIFY FAIL: below floor (values {total_values}, median {median})")
    manifest = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID][0]
    if series["sample_count"] != len(index) or series["total_size_bytes"] != total_bytes:
        raise SystemExit(f"VERIFY FAIL: manifest declares {series['sample_count']} samples / "
                         f"{series['total_size_bytes']} B, realized {len(index)} / {total_bytes}")
    if total_bytes > 1_000_000_000:
        raise SystemExit("VERIFY FAIL: primary output above 1 GB")
    stations = sorted({r["station"] for r in index})
    print(f"verify ok: {len(index)} samples, {total_values} values, {total_bytes} bytes, "
          f"median {median} values, stations {stations}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check-file")
    c.add_argument("--kind", required=True)
    c.add_argument("--path", required=True)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--data-root", required=True)
        p.add_argument("--recipe", required=True)
    args = ap.parse_args()
    return {"check-file": cmd_check_file, "build": cmd_build, "verify": cmd_verify}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
