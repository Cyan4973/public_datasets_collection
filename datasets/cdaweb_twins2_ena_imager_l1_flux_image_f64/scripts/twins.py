#!/usr/bin/env python3
"""TWINS-2 L1 imager twins_image: range planning, validation, build.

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

One sample = one UTC day file's twins_image records ([9 energy, 90, 22]
CDF_DOUBLE per ~15-minute sweep image) in stored record order, converted from
the file's big-endian (NETWORK) encoding to little-endian float64.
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

DATASET_ID = "cdaweb_twins2_ena_imager_l1_flux_image_f64"
SERIES_ID = "twins2_l1_twins_image_f64"
BASE_URL = "https://gov-nasa-hdrl-data1.s3.amazonaws.com/"
KEY_PREFIX = "spdf/cdaweb/data/twins/twins2/imager/"
SOURCES_SHA256 = "dedd8f78f9d47191ca1705ef4f4f20bdda37b725fb9a8172e9ec5f70177d3e00"
SOURCES_COUNT = 50
CONTROL_DATE = "20090507"
BLOCK = 16384
VAR = "twins_image"
DIMS = [9, 90, 22]
REC_VALUES = 9 * 90 * 22
REC_BYTES = REC_VALUES * 8
FILL = -1e31
PAD = -1e30
VALIDMAX = 10000.0
UNITS_ATTR = "Flux (cm^2 sr s)^-1"
SW_VERSIONS = ("Version 3.6", "Version 3.7")
MAX_RECORDS = 200
EXPECTED_ENERGY = [1.0, 4.0, 8.0, 12.0, 16.0, 20.0, 25.0, 30.0, 50.0]
UNITS_TEXT = b"(cm^2 sr s eV)^-1"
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
    if lines[0].split("\t") != ["date", "start_hour", "version", "key", "size", "etag",
                                "last_modified"]:
        raise SystemExit("sources.tsv header changed")
    rows = []
    for line in lines[1:]:
        date, hour, version, key, size, etag, lm = line.split("\t")
        if key != f"{KEY_PREFIX}{date[:4]}/twins2_l1_imager_{date}{hour}_{version}.cdf":
            raise SystemExit(f"unexpected key {key}")
        if version != "v01" or not re.fullmatch(r"[0-9a-f]{32}", etag):
            raise SystemExit(f"bad version/etag in sources.tsv: {line}")
        rows.append({"date": date, "hour": hour, "version": version, "key": key,
                     "size": int(size), "etag": etag, "last_modified": lm,
                     "stem": Path(key).stem})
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


def open_day(src, size: int, row: dict) -> CDF:
    """Parse the file and apply every identity and layout check (no image decode)."""
    c = CDF(src, size)
    date = row["date"]
    if c.version[0] != 3 or c.encoding != 1 or not c.row_major:
        raise CDFError(f"{date}: CDF v{c.version} encoding {c.encoding} row_major {c.row_major}")
    g = c.global_attrs
    checks = {
        "Project": lambda s: s == "TWINS>Two Wide-angle Imaging Neutral-atom Spectrometers",
        "Source_name": lambda s: s == "TWINS2>Two Wide-angle Imaging Neutral-atom Spectrometers",
        "Data_type": lambda s: s == "L1>Level 1",
        "Descriptor": lambda s: s == "IMAGER>image data",
        "Logical_source": lambda s: s == "twins2_l1_imager",
        "Logical_file_id": lambda s: s == row["stem"],
        "Data_version": lambda s: s == "1",
        "PI_affiliation": lambda s: s == "Southwest Research Institute",
    }
    for name, ok in checks.items():
        val = _one(g, name)
        if not isinstance(val, str) or not ok(val):
            raise CDFError(f"{date}: global attribute {name} = {val!r} fails the identity check")
    text = " ".join(x for x in g.get("TEXT", []) if isinstance(x, str))
    if "Mission of Opportunity under NASA's Small Explorer (SMEX) program" not in text \
            or "publicly available to the scientific research community" not in text:
        raise CDFError(f"{date}: TEXT attribute lost the NASA SMEX / public-availability statement")
    for name in ("Rules_of_use", "Rules_of_Use", "Copyright", "License"):
        if name in g:
            raise CDFError(f"{date}: unexpected restrictive-notice attribute {name}: {g[name]!r}")
    if VAR not in c.zvars:
        raise CDFError(f"{date}: no zVariable {VAR}")
    v = c.zvars[VAR]
    if v.data_type != 45 or v.dims != DIMS or v.dim_varys != [True, True, True] \
            or v.num_elems != 1 or not (v.flags & 1):
        raise CDFError(f"{date}: {VAR} type {v.data_type} dims {v.dims} varys {v.dim_varys} "
                       f"elems {v.num_elems} flags {v.flags}")
    if not 1 <= v.max_rec + 1 <= MAX_RECORDS:
        raise CDFError(f"{date}: {VAR} has {v.max_rec + 1} records")
    if not v.compressed or c.compression(VAR)[0] != CPR_GZIP:
        raise CDFError(f"{date}: {VAR} not GZIP-compressed")
    if v.pad not in (None, [PAD]):
        raise CDFError(f"{date}: {VAR} pad value {v.pad!r}")
    a = c.var_attrs[VAR]
    want = {"FILLVAL": [FILL], "VALIDMIN": [0.0], "VALIDMAX": [VALIDMAX], "UNITS": UNITS_ATTR,
            "DEPEND_0": "Epoch", "DEPEND_1": "indexvar9",
            "CATDESC": "TWINS Raw Image for all energies", "FIELDNAM": "twins_raw_image"}
    for k, val in want.items():
        if a.get(k) != val:
            raise CDFError(f"{date}: {VAR} attribute {k} = {a.get(k)!r}, expected {val!r}")
    # Units and nominal energy steps (support variables, read only for checks).
    for name in ("units_of_twins_image", "energy_kev", "sw_version"):
        sv = c.zvars.get(name)
        if sv is None or sv.max_rec != v.max_rec:
            raise CDFError(f"{date}: support variable {name} missing or record count differs")
    u = c.zvars["units_of_twins_image"]
    if u.data_type not in (51, 52) or u.num_elems != len(UNITS_TEXT) or u.dims != [9]:
        raise CDFError(f"{date}: units_of_twins_image layout changed")
    units = c.read_raw("units_of_twins_image")
    if units[:9 * len(UNITS_TEXT)] != UNITS_TEXT * 9:
        raise CDFError(f"{date}: units_of_twins_image record 0 = {units[:40]!r}")
    e = c.zvars["energy_kev"]
    if e.data_type != 45 or e.dims != [9]:
        raise CDFError(f"{date}: energy_kev layout changed")
    eraw = c.read_raw("energy_kev")
    energies = struct.unpack(f">{len(eraw) // 8}d", eraw)
    for r in range(len(energies) // 9):
        if list(energies[9 * r:9 * r + 9]) != EXPECTED_ENERGY:
            raise CDFError(f"{date}: energy_kev record {r} = {energies[9 * r:9 * r + 9]}")
    s = c.zvars["sw_version"]
    if s.data_type not in (51, 52) or s.num_elems != 12 or s.dims != []:
        raise CDFError(f"{date}: sw_version layout changed")
    return c


def sw_version(c: CDF, date: str) -> str:
    """The processing software version; one value per day, from SW_VERSIONS."""
    raw = c.read_raw("sw_version")
    vals = {raw[i:i + 12].rstrip(b"\0 ").decode("ascii") for i in range(0, len(raw), 12)}
    if len(vals) != 1 or not vals <= set(SW_VERSIONS):
        raise CDFError(f"{date}: sw_version values {sorted(vals)} not one of {SW_VERSIONS}")
    return vals.pop()


def plan_day(src, size: int, row: dict) -> list[int]:
    """Return the missing block indexes for this day (empty when complete)."""
    try:
        c = open_day(src, size, row)
        sw_version(c, row["date"])  # needs the sw_version records cached too
        v = c.zvars[VAR]
        leaves = [lf for lf in c.leaves(VAR) if lf[0] <= v.max_rec]
        return src.missing([(lf[2], lf[3]) for lf in leaves])
    except MissingRange as m:
        return m.blocks


def decode_day(src, size: int, row: dict) -> tuple[CDF, bytes]:
    """Return the CDF and twins_image records as little-endian float64 bytes."""
    c = open_day(src, size, row)
    raw = c.read_raw(VAR)
    if len(raw) != (c.zvars[VAR].max_rec + 1) * REC_BYTES:
        raise CDFError(f"{row['date']}: decoded {VAR} length {len(raw)}")
    vals = array("d")
    vals.frombytes(raw)
    vals.byteswap()  # NETWORK (big-endian) -> host little-endian
    return c, vals.tobytes()


def split_records(le: bytes) -> tuple[bytes, dict]:
    """Missing-value policy: keep every record in stored order unless it holds
    FILLVAL (-1e31) or the pad value (-1e30), or any value above the file's
    VALIDMAX (1e4); either drops the whole record (fill takes precedence in the
    counters). NaN, inf and any other negative value are fatal (VALIDMIN is 0)."""
    keep = bytearray()
    nrec = len(le) // REC_BYTES
    kept = dropped = fill_values = vmax_dropped = vmax_values = 0
    for r in range(nrec):
        rec = array("d")
        rec.frombytes(le[r * REC_BYTES:(r + 1) * REC_BYTES])
        nfill = rec.count(FILL) + rec.count(PAD)
        if not math.isfinite(sum(rec)):
            raise CDFError(f"record {r}: NaN or inf in {VAR}")
        if min(rec) < 0.0 and nfill == 0:
            raise CDFError(f"record {r}: negative non-fill value {min(rec)!r}")
        if nfill:
            if any(x < 0.0 and x not in (FILL, PAD) for x in rec):
                raise CDFError(f"record {r}: negative non-fill value next to fill")
            dropped += 1
            fill_values += nfill
            continue
        if max(rec) > VALIDMAX:
            vmax_dropped += 1
            vmax_values += sum(1 for x in rec if x > VALIDMAX)
            print(f"drop record {r}: {sum(1 for x in rec if x > VALIDMAX)} value(s) above "
                  f"VALIDMAX {VALIDMAX:g}, max {max(rec)!r}", file=sys.stderr)
            continue
        kept += 1
        keep += rec.tobytes()
    return bytes(keep), {"source_records": nrec, "kept_records": kept,
                         "dropped_fill_records": dropped, "fill_values_dropped": fill_values,
                         "dropped_validmax_records": vmax_dropped,
                         "validmax_values_dropped": vmax_values}


def day_skip_reason(kept: bytes) -> str | None:
    """Day-level skip rule: a day with no kept record, or whose kept records
    are all exactly zero (no ENA counts anywhere), carries no image."""
    if not kept:
        return "no record without FILLVAL/pad or a value above VALIDMAX"
    vals = array("d")
    vals.frombytes(kept)
    if vals.count(0.0) == len(vals):
        return "every twins_image value is 0 (empty day)"
    return None


def sample_stats(data: bytes) -> dict:
    vals = array("d")
    vals.frombytes(data)
    zeros = vals.count(0.0)
    distinct = len(set(vals))
    nrec = len(vals) // REC_VALUES
    always_zero = sum(1 for p in range(REC_VALUES)
                      if all(vals[r * REC_VALUES + p] == 0.0 for r in range(nrec)))
    return {"min": min(vals), "max": max(vals), "zero_fraction": round(zeros / len(vals), 6),
            "distinct_values": distinct, "nonzero_values": len(vals) - zeros,
            "always_zero_pixels": always_zero}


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
        miss = plan_day(src, row["size"], row)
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
            c, le = decode_day(src, row["size"], row)
        except MissingRange as m:
            raise SystemExit(f"{row['date']}: {len(m.blocks)} blocks still missing; re-run download.sh")
        kept, st = split_records(le)
        cached = sum(p.stat().st_size for p in day_dir(downloads, row).glob("*.bin"))
        inv.append({"date": row["date"], "key": row["key"], "size_bytes": row["size"],
                    "cached_bytes": cached, "image_sha256": hashlib.sha256(le).hexdigest(),
                    "kept_values": len(kept) // 8, "skip_reason": day_skip_reason(kept), **st})
        print(f"inventory {row['date']} records={st['source_records']} kept={st['kept_records']} "
              f"dropped_fill={st['dropped_fill_records']} "
              f"dropped_validmax={st['dropped_validmax_records']} cached={cached}")
    ctrl = next(r for r in rows if r["date"] == CONTROL_DATE)
    whole = control_path(downloads, ctrl).read_bytes()
    if len(whole) != ctrl["size"] or hashlib.md5(whole).hexdigest() != ctrl["etag"]:
        raise SystemExit("control file size or MD5 (= single-part S3 ETag) mismatch")
    _, wle = decode_day(BytesSource(whole), len(whole), ctrl)
    entry = next(e for e in inv if e["date"] == CONTROL_DATE)
    if hashlib.sha256(wle).hexdigest() != entry["image_sha256"]:
        raise SystemExit("control day: range decode differs from whole-file decode")
    for p in day_dir(downloads, ctrl).glob("*.bin"):
        first, _count = (int(x) for x in p.stem.split("_"))
        if p.read_bytes() != whole[first * BLOCK:first * BLOCK + p.stat().st_size]:
            raise SystemExit(f"control day: cached run {p.name} differs from the whole file")
    print("control: cached runs equal the whole file; range decode == whole-file decode; MD5 == ETag")
    (downloads / "download_inventory.json").write_text(json.dumps(inv, indent=1) + "\n")


def sample_rel(row: dict) -> str:
    return f"samples/{DATASET_ID}/{SERIES_ID}/{row['date'][:4]}/{row['stem']}_twins_image.bin"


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
        c, le = decode_day(src, row["size"], row)
        swv = sw_version(c, row["date"])
        kept, st = split_records(le)
        reason = day_skip_reason(kept)
        if reason:
            skipped.append({"date": row["date"], "reason": reason, **st})
            print(f"skip {row['date']}: {reason}")
            continue
        rel = sample_rel(row)
        path = data_root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(kept)
        n = len(kept) // 8
        index_rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "float", "bit_width": 64, "float_format": "ieee754",
            "endianness": "little", "element_size_bytes": 8, "sample_size_bytes": len(kept),
            "value_count": n, "sample_shape": [st["kept_records"], *DIMS],
            "date": row["date"], "source_key": row["key"], "source_version": row["version"],
            "source_variable": VAR, "sw_version": swv, **st, **sample_stats(kept),
            "sha256": hashlib.sha256(kept).hexdigest(),
        })
        totals["values"] += n
        totals["bytes"] += len(kept)
        print(f"sample {row['date']} kept_records={st['kept_records']}/{st['source_records']} "
              f"validmax_dropped={st['dropped_validmax_records']} values={n} "
              f"zero_fraction={index_rows[-1]['zero_fraction']} {swv}")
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
