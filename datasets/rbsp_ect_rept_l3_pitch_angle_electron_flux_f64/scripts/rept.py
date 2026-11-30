#!/usr/bin/env python3
"""Van Allen Probes RBSP-A ECT/REPT L3 FEDU: range planning, validation, build.

Subcommands (all local-only; download.sh does the curl I/O):

  check-license FILE   NASA Science Data license page must state CC0 for
                       NASA-led mission data
  plan                 walk each pinned file's CDF records over cached 16 KiB
                       blocks; write block_requests.tsv and exit 3 while blocks
                       are missing, exit 0 once every day is fully cached
  inventory            decode every day, run all identity/layout checks,
                       cross-check the whole control file, write
                       download_inventory.json
  build                emit samples, index and ingest stats

One sample = one UTC day's FEDU records (17 pitch bins x 12 energies per spin)
that contain no FILLVAL, in stored record order, native little-endian float64.
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import math
import re
import struct
import sys
from array import array
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

from cdfrange import (  # noqa: E402
    CDF,
    CPR_GZIP,
    BytesSource,
    CDFError,
    MissingRange,
    SparseSource,
    coalesce,
)

DATASET_ID = "rbsp_ect_rept_l3_pitch_angle_electron_flux_f64"
SERIES_ID = "rept_a_l3_fedu_f64"
BASE_URL = "https://gov-nasa-hdrl-data1.s3.amazonaws.com/"
KEY_PREFIX = "spdf/cdaweb/data/rbsp/rbspa/l3/ect/rept/sectors/rel03/"
SOURCES_SHA256 = "837338beccf53277dcd4188b492be33992cd7bc0216a3ab046cb1e5c6c42cc30"
SOURCES_COUNT = 50
CONTROL_DATE = "20140726"
BLOCK = 16384
VAR = "FEDU"
N_PITCH, N_ENERGY = 17, 12
REC_VALUES = N_PITCH * N_ENERGY
FILL = -1e31
FILL_BITS = struct.pack("<d", FILL)
MIN_SAMPLE_VALUES = 1000
MAX_RECORDS = 10000
EXPECTED_ENERGY = [1.8, 2.1, 2.6, 3.4, 4.2, 5.2, 6.3, 7.7, 9.9, 12.3, 15.2, 20.0]
EXPECTED_ALPHA = [
    5.294117647058823, 15.882352941176471, 26.470588235294116, 37.05882352941176,
    47.64705882352941, 58.23529411764706, 68.82352941176471, 79.41176470588235, 90.0,
    100.58823529411764, 111.17647058823529, 121.76470588235294, 132.35294117647058,
    142.94117647058823, 153.52941176470588, 164.11764705882354, 174.70588235294116,
]
FEDU_UNITS = "cm!e-2!ns!e-1!nsr!e-1!nMeV!e-1!n"
LICENSE_SENTENCE = (
    "Unless the data file is marked with a restrictive notice or license, data that is "
    "provided from a NASA-led mission including observations, engineering, calibration, "
    "and auxiliary data are licensed as Creative Commons Zero"
)

if sys.byteorder != "little":
    raise SystemExit("this recipe assumes a little-endian host for array('d') I/O")


# --------------------------------------------------------------------- sources
def load_sources(recipe_dir: Path) -> list[dict]:
    path = recipe_dir / "sources.tsv"
    raw = path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if digest != SOURCES_SHA256:
        raise SystemExit(f"sources.tsv SHA-256 {digest} != pinned {SOURCES_SHA256}")
    lines = raw.decode("ascii").splitlines()
    if lines[0].split("\t") != ["date", "version", "key", "size_bytes", "s3_etag", "last_modified"]:
        raise SystemExit("sources.tsv header changed")
    rows = []
    for line in lines[1:]:
        date, version, key, size, etag, lm = line.split("\t")
        if key != f"{KEY_PREFIX}{date[:4]}/rbspa_rel03_ect-rept-sci-l3_{date}_{version}.cdf":
            raise SystemExit(f"unexpected key {key}")
        if not re.fullmatch(r"v5\.\d+\.\d+", version) or not re.fullmatch(r"[0-9a-f]{32}", etag):
            raise SystemExit(f"bad version/etag in sources.tsv: {line}")
        rows.append({"date": date, "version": version, "key": key, "size": int(size),
                     "etag": etag, "last_modified": lm})
    if len(rows) != SOURCES_COUNT or len({r["date"] for r in rows}) != SOURCES_COUNT:
        raise SystemExit(f"sources.tsv must list {SOURCES_COUNT} distinct days")
    if sorted(r["date"] for r in rows) != [r["date"] for r in rows]:
        raise SystemExit("sources.tsv not sorted by date")
    return rows


def day_dir(downloads: Path, row: dict) -> Path:
    return downloads / "days" / row["date"]


def control_path(downloads: Path, row: dict) -> Path:
    return downloads / "control" / Path(row["key"]).name


# --------------------------------------------------------------------- checks
def _one(attrs: dict, name: str):
    v = attrs.get(name)
    if not isinstance(v, list) or len(v) != 1:
        raise CDFError(f"global attribute {name} missing or multi-valued: {v!r}")
    return v[0]


def open_day(src, size: int, date: str) -> CDF:
    """Parse the file and apply every identity and layout check (no FEDU decode)."""
    c = CDF(src, size)
    if c.version[0] != 3 or c.encoding != 6 or not c.row_major:
        raise CDFError(f"{date}: CDF v{c.version} encoding {c.encoding} row_major {c.row_major}")
    g = c.global_attrs
    checks = {
        "Source_name": lambda s: s.startswith("rbspa>"),
        "Logical_source": lambda s: s == "rbspa_relXX_ect-rept-sci-L3",
        "Descriptor": lambda s: s.startswith("ect-rept-sci-L3>"),
        "Data_version": lambda s: s == "03",
        "Mission_group": lambda s: s == "Van Allen Probes (RBSP)",
        "Project": lambda s: s == "LWS>Living With a Star",
        "Command_line": lambda s: ("REPT_L2_to_L3_v4" in s and "-b rbspa" in s
                                   and f"-S {date} -E {date}" in s),
        "Acknowledgement": lambda s: "NASA's Prime Contract" in s,
    }
    for name, ok in checks.items():
        val = _one(g, name)
        if not isinstance(val, str) or not ok(val):
            raise CDFError(f"{date}: global attribute {name} = {val!r} fails the identity check")
    if VAR not in c.zvars:
        raise CDFError(f"{date}: no zVariable {VAR}")
    v = c.zvars[VAR]
    if v.data_type != 45 or v.dims != [N_PITCH, N_ENERGY] or v.dim_varys != [True, True] \
            or v.num_elems != 1 or not (v.flags & 1):
        raise CDFError(f"{date}: FEDU type {v.data_type} dims {v.dims} varys {v.dim_varys} "
                       f"elems {v.num_elems} flags {v.flags}")
    if not 1 <= v.max_rec + 1 <= MAX_RECORDS:
        raise CDFError(f"{date}: FEDU has {v.max_rec + 1} records")
    if not v.compressed or c.compression(VAR)[0] != CPR_GZIP:
        raise CDFError(f"{date}: FEDU not GZIP-compressed")
    a = c.var_attrs[VAR]
    want = {"FILLVAL": [FILL], "UNITS": FEDU_UNITS, "DEPEND_0": "Epoch", "DEPEND_1": "FEDU_Alpha",
            "DEPEND_2": "FEDU_Energy", "VAR_TYPE": "data", "VALIDMIN": [1e-20]}
    for k, val in want.items():
        if a.get(k) != val:
            raise CDFError(f"{date}: FEDU attribute {k} = {a.get(k)!r}, expected {val!r}")
    for name, expect in (("FEDU_Energy", EXPECTED_ENERGY), ("FEDU_Alpha", EXPECTED_ALPHA)):
        sv = c.zvars.get(name)
        if sv is None or sv.data_type != 45 or sv.dims != [len(expect)]:
            raise CDFError(f"{date}: support variable {name} missing or reshaped")
        got = list(struct.unpack(f"<{len(expect)}d", c.read_raw(name)[:8 * len(expect)]))
        if got != expect:
            raise CDFError(f"{date}: {name} = {got}, expected {expect}")
    return c


def plan_day(src, size: int, date: str) -> list[int]:
    """Return the missing block indexes for this day (empty when complete)."""
    try:
        c = open_day(src, size, date)
        v = c.zvars[VAR]
        leaves = [lf for lf in c.leaves(VAR) if lf[0] <= v.max_rec]
        return src.missing([(lf[2], lf[3]) for lf in leaves])
    except MissingRange as m:
        return m.blocks


def decode_day(src, size: int, date: str) -> tuple[CDF, bytes]:
    c = open_day(src, size, date)
    raw = c.read_raw(VAR)
    if len(raw) != (c.zvars[VAR].max_rec + 1) * REC_VALUES * 8:
        raise CDFError(f"{date}: decoded FEDU length {len(raw)}")
    return c, raw


def split_records(raw: bytes) -> tuple[bytes, dict]:
    """Missing-value policy: keep whole spin records with no FILLVAL, drop the
    rest. NaN/inf, negative non-fill values and any other sentinel are fatal."""
    vals = array("d")
    vals.frombytes(raw)
    nrec = len(vals) // REC_VALUES
    keep = bytearray()
    kept = dropped = fill_values = dropped_real = 0
    for r in range(nrec):
        rec = vals[r * REC_VALUES:(r + 1) * REC_VALUES]
        nfill = 0
        for x in rec:
            if x == FILL:
                nfill += 1
            elif not math.isfinite(x) or x < 0.0:
                raise CDFError(f"record {r}: invalid FEDU value {x!r}")
        if nfill:
            dropped += 1
            fill_values += nfill
            dropped_real += REC_VALUES - nfill
        else:
            kept += 1
            keep += raw[r * REC_VALUES * 8:(r + 1) * REC_VALUES * 8]
    return bytes(keep), {"source_records": nrec, "kept_records": kept,
                         "dropped_fill_records": dropped, "fill_values_dropped": fill_values,
                         "real_values_in_dropped_records": dropped_real}


def sample_stats(data: bytes) -> dict:
    vals = array("d")
    vals.frombytes(data)
    zeros = sum(1 for x in vals if x == 0.0)
    nz = [x for x in vals if x != 0.0]
    return {"min": min(vals), "max": max(vals), "zero_fraction": round(zeros / len(vals), 6),
            "distinct_values": len(set(vals)), "nonzero_values": len(nz)}


# --------------------------------------------------------------------- commands
def cmd_check_license(path: Path) -> None:
    text = path.read_text(encoding="utf-8", errors="replace")
    text = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", text)))
    if LICENSE_SENTENCE not in text or "There are no restrictions on the usage of these data" not in text:
        raise SystemExit("NASA Science Data license page no longer states CC0 for NASA-led mission data")
    print("license: NASA Science Data license page states CC0 for NASA-led mission data")


def cmd_plan(downloads: Path, recipe_dir: Path) -> int:
    rows = load_sources(recipe_dir)
    reqs = []
    pending = 0
    for row in rows:
        root = day_dir(downloads, row)
        root.mkdir(parents=True, exist_ok=True)
        src = SparseSource(root, row["size"], BLOCK)
        miss = plan_day(src, row["size"], row["date"])
        if miss:
            pending += 1
        for first, count in coalesce(miss):
            start = first * BLOCK
            end = min((first + count) * BLOCK, row["size"]) - 1
            reqs.append([BASE_URL + row["key"], str(start), str(end),
                         str(root / f"{first}_{count}.bin"), str(row["size"]), row["etag"]])
    out = downloads / "block_requests.tsv"
    out.write_text("".join("\t".join(r) + "\n" for r in reqs))
    print(f"plan: {pending} of {len(rows)} days need {len(reqs)} block runs")
    return 3 if reqs else 0


def cmd_inventory(downloads: Path, recipe_dir: Path) -> None:
    rows = load_sources(recipe_dir)
    inv = []
    for row in rows:
        src = SparseSource(day_dir(downloads, row), row["size"], BLOCK)
        try:
            c, raw = decode_day(src, row["size"], row["date"])
        except MissingRange as m:
            raise SystemExit(f"{row['date']}: {len(m.blocks)} blocks still missing; re-run download.sh")
        kept, st = split_records(raw)
        cached = sum(p.stat().st_size for p in day_dir(downloads, row).glob("*.bin"))
        inv.append({"date": row["date"], "version": row["version"], "key": row["key"],
                    "size_bytes": row["size"], "cached_bytes": cached,
                    "software_version": c.global_attrs.get("Software_version", [None])[0],
                    "generation_date": c.global_attrs.get("Generation_date", [None])[0],
                    "rules_of_use": c.global_attrs.get("Rules_of_use", [None])[0],
                    "fedu_sha256": hashlib.sha256(raw).hexdigest(), "kept_values": len(kept) // 8, **st})
        print(f"inventory {row['date']} {row['version']} records={st['source_records']} "
              f"kept={st['kept_records']} dropped={st['dropped_fill_records']} cached={cached}")
    ctrl = next(r for r in rows if r["date"] == CONTROL_DATE)
    cp = control_path(downloads, ctrl)
    whole = cp.read_bytes()
    if len(whole) != ctrl["size"] or hashlib.md5(whole).hexdigest() != ctrl["etag"]:
        raise SystemExit("control file size or MD5 (= single-part S3 ETag) mismatch")
    _, wraw = decode_day(BytesSource(whole), len(whole), CONTROL_DATE)
    entry = next(e for e in inv if e["date"] == CONTROL_DATE)
    if hashlib.sha256(wraw).hexdigest() != entry["fedu_sha256"]:
        raise SystemExit("control day: range decode differs from whole-file decode")
    sparse_root = day_dir(downloads, ctrl)
    for p in sparse_root.glob("*.bin"):
        first, _count = (int(x) for x in p.stem.split("_"))
        if p.read_bytes() != whole[first * BLOCK:first * BLOCK + p.stat().st_size]:
            raise SystemExit(f"control day: cached run {p.name} differs from the whole file")
    print("control: cached runs equal the whole file; range decode == whole-file decode; MD5 == ETag")
    (downloads / "download_inventory.json").write_text(json.dumps(inv, indent=1) + "\n")


def cmd_build(downloads: Path, recipe_dir: Path, data_root: Path) -> None:
    rows = load_sources(recipe_dir)
    out_root = data_root / "samples" / DATASET_ID / SERIES_ID
    index_dir = data_root / "index" / DATASET_ID
    filtered = data_root / "filtered" / DATASET_ID
    for d in (out_root, index_dir, filtered):
        d.mkdir(parents=True, exist_ok=True)
    for old in out_root.rglob("*.bin"):
        old.unlink()
    index_rows, skipped, totals = [], [], {"values": 0, "bytes": 0}
    for row in rows:
        src = SparseSource(day_dir(downloads, row), row["size"], BLOCK)
        _c, raw = decode_day(src, row["size"], row["date"])
        kept, st = split_records(raw)
        if len(kept) // 8 < MIN_SAMPLE_VALUES:
            skipped.append({"date": row["date"], "reason": f"only {len(kept) // 8} values", **st})
            continue
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{row['date'][:4]}/rbspa_rept_l3_fedu_{row['date']}_{row['version']}.bin"
        path = data_root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(kept)
        n = len(kept) // 8
        index_rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "float", "bit_width": 64, "float_format": "ieee754",
            "endianness": "little", "element_size_bytes": 8, "sample_size_bytes": len(kept),
            "value_count": n, "sample_shape": [st["kept_records"], N_PITCH, N_ENERGY],
            "date": row["date"], "source_key": row["key"], "source_version": row["version"],
            "source_variable": VAR, **st, **sample_stats(kept),
            "sha256": hashlib.sha256(kept).hexdigest(),
        })
        totals["values"] += n
        totals["bytes"] += len(kept)
        print(f"sample {row['date']} kept_records={st['kept_records']}/{st['source_records']} "
              f"values={n} zero_fraction={index_rows[-1]['zero_fraction']}")
    with open(index_dir / "samples.jsonl", "w") as f:
        for r in index_rows:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    (filtered / "ingest_stats.json").write_text(json.dumps(
        {"samples": len(index_rows), "skipped_days": skipped, **totals}, indent=1) + "\n")
    print(f"build: samples={len(index_rows)} values={totals['values']} bytes={totals['bytes']} "
          f"skipped={len(skipped)}")


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    lic = sub.add_parser("check-license")
    lic.add_argument("path", type=Path)
    for name in ("plan", "inventory", "build"):
        p = sub.add_parser(name)
        p.add_argument("--downloads", type=Path, required=True)
        p.add_argument("--recipe-dir", type=Path, required=True)
        if name == "build":
            p.add_argument("--data-root", type=Path, required=True)
    a = ap.parse_args()
    if a.cmd == "check-license":
        cmd_check_license(a.path)
        return 0
    if a.cmd == "plan":
        return cmd_plan(a.downloads, a.recipe_dir)
    if a.cmd == "inventory":
        cmd_inventory(a.downloads, a.recipe_dir)
        return 0
    cmd_build(a.downloads, a.recipe_dir, a.data_root)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except CDFError as exc:
        raise SystemExit(f"CDF validation failed: {exc}")
