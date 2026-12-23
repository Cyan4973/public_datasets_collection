#!/usr/bin/env python3
"""THEMIS-A SST L1 electron full distributions (tha_sef_064): range planning,
validation and build. All subcommands are local-only; download.sh does the
curl I/O.

  check-license NASA DATACITE SPASE   the three license documents must still
                       state CC0 (NASA Science Data license page, DataCite
                       record of the THEMIS-A SST DOI, its SPASE record)
  plan                 walk each pinned file's CDF records over cached 64 KiB
                       blocks; write block_requests.tsv and exit 3 while blocks
                       are missing, exit 0 once every day is fully cached
  inventory            decode every day, run all identity/layout checks,
                       cross-check the whole control file, write
                       download_inventory.json
  build                emit samples, index and ingest stats

One sample = one UTC day's tha_sef_064 records that pass the record policy
(single-spin accumulation, attenuator state 5, configuration 21761, no 255
code), in stored record order, 64 look directions x 16 energy channels per
record, native uint8 compression codes.
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import re
import struct
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

from cdfrange import (  # noqa: E402
    CDF,
    BytesSource,
    CDFError,
    MissingRange,
    SparseSource,
    coalesce,
)

DATASET_ID = "themis_ssl_sst_l1_electron_fdf_compressed_counts_u8"
SERIES_ID = "tha_sst_electron_full_dist_64x16_codes_u8"
BASE_URL = "https://themis.ssl.berkeley.edu/data/themis/tha/l1/sst/"
SOURCES_HEADER = ["date", "size_bytes", "etag", "last_modified", "sef_records",
                  "policy_records", "est_zero_fraction", "sef064_sha256"]
SOURCES_SHA256 = "5f212c845d3d952bd428e398216d16f2abf0a232f98269b7e76752c4216f1e91"
SOURCES_COUNT = 36
FIRST_DATE, LAST_DATE = "20140401", "20251231"
BLOCK = 65536
MAX_RUN_BLOCKS = 64  # at most 4 MiB per ranged GET, so a failed transfer is cheap to redo
VAR = "tha_sef_064"
SUPPORT = {  # name -> (CDF data type, struct char)
    "tha_sef_064_nspins": (12, "H"),
    "tha_sef_064_atten": (11, "B"),
    "tha_sef_064_config": (12, "H"),
    "tha_sef_064_time": (22, "d"),
}
N_ANGLE, N_ENERGY = 64, 16
REC_BYTES = N_ANGLE * N_ENERGY
KEEP_NSPINS, KEEP_ATTEN, KEEP_CONFIG = 1, 5, 21761
FILL = 255
MIN_SEF_RECORDS = 10000
MIN_SAMPLE_VALUES = 1000
MAX_ZERO_FRACTION = 0.80
NASA_SENTENCE = (
    "Unless the data file is marked with a restrictive notice or license, data that is "
    "provided from a NASA-led mission including observations, engineering, calibration, "
    "and auxiliary data are licensed as Creative Commons Zero"
)
SPASE_SENTENCE = ("CC0 1.0 Universal is the Creative Commons license applicable to all "
                  "publicly available NASA Heliophysics data products")
DATACITE_DOI = "10.48322/99yq-8g75"


# --------------------------------------------------------------------- sources
def load_sources(recipe_dir: Path, check_digest: bool = True) -> list[dict]:
    raw = (recipe_dir / "sources.tsv").read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if check_digest and digest != SOURCES_SHA256:
        raise SystemExit(f"sources.tsv SHA-256 {digest} != pinned {SOURCES_SHA256}")
    lines = raw.decode("ascii").splitlines()
    if lines[0].split("\t") != SOURCES_HEADER:
        raise SystemExit("sources.tsv header changed")
    rows = []
    for line in lines[1:]:
        f = line.split("\t")
        if len(f) != len(SOURCES_HEADER):
            raise SystemExit(f"bad sources.tsv line: {line}")
        d = dict(zip(SOURCES_HEADER, f))
        if not re.fullmatch(r"\d{8}", d["date"]) or not FIRST_DATE <= d["date"] <= LAST_DATE:
            raise SystemExit(f"bad date in sources.tsv: {line}")
        if not re.fullmatch(r"[0-9a-f]+-[0-9a-f]+", d["etag"]):
            raise SystemExit(f"bad ETag in sources.tsv: {line}")
        if d["sef064_sha256"] != "-" and not re.fullmatch(r"[0-9a-f]{64}", d["sef064_sha256"]):
            raise SystemExit(f"bad sef064_sha256 in sources.tsv: {line}")
        rows.append({
            "date": d["date"], "size": int(d["size_bytes"]), "etag": d["etag"],
            "last_modified": d["last_modified"], "sef_records": int(d["sef_records"]),
            "policy_records": int(d["policy_records"]),
            "est_zero_fraction": float(d["est_zero_fraction"]),
            "sef064_sha256": d["sef064_sha256"],
            "name": f"tha_l1_sst_{d['date']}_v01.cdf",
            "url": f"{BASE_URL}{d['date'][:4]}/tha_l1_sst_{d['date']}_v01.cdf",
        })
    if check_digest and (len(rows) != SOURCES_COUNT or len({r["date"] for r in rows}) != SOURCES_COUNT):
        raise SystemExit(f"sources.tsv must list {SOURCES_COUNT} distinct days")
    if sorted(r["date"] for r in rows) != [r["date"] for r in rows]:
        raise SystemExit("sources.tsv not sorted by date")
    return rows


def control_row(rows: list[dict]) -> dict:
    """The control day is the pinned day with the smallest file (ties: earliest)."""
    return min(rows, key=lambda r: (r["size"], r["date"]))


def day_dir(downloads: Path, row: dict) -> Path:
    return downloads / "days" / row["date"]


def control_path(downloads: Path, row: dict) -> Path:
    return downloads / "control" / row["name"]


# --------------------------------------------------------------------- checks
def _one(attrs: dict, name: str):
    v = attrs.get(name)
    if not isinstance(v, list) or len(v) != 1:
        raise CDFError(f"global attribute {name} missing or multi-valued: {v!r}")
    return v[0]


def open_day(src, size: int, date: str) -> CDF:
    """Parse the file and apply every identity and layout check (no bulk decode)."""
    c = CDF(src, size)
    if c.version[0] != 3 or c.encoding not in (1, 6) or not c.row_major:
        raise CDFError(f"{date}: CDF v{c.version} encoding {c.encoding} row_major {c.row_major}")
    g = c.global_attrs
    expect = {
        "Project": "Themis",
        "Source_name": "tha>THEMIS Probe A",
        "Data_type": "L1>L1 RAW DATA",
        "Descriptor": "sst>SST Distributions",
        "Logical_source": "tha_l1_sst",
        "Logical_file_id": f"tha_l1_sst_{date}_v01",
        "Mission_group": "Themis",
        "Generated_by": "THEMIS SOC",
    }
    for name, want in expect.items():
        val = _one(g, name)
        if val != want:
            raise CDFError(f"{date}: global attribute {name} = {val!r}, expected {want!r}")
    if not str(_one(g, "Logical_source_description")).startswith("[UNCALIBRATED RAW DATA ONLY]"):
        raise CDFError(f"{date}: Logical_source_description changed")
    if VAR not in c.zvars:
        raise CDFError(f"{date}: no zVariable {VAR}")
    v = c.zvars[VAR]
    if v.data_type != 11 or v.dims != [N_ANGLE, N_ENERGY] or v.dim_varys != [True, True] \
            or v.num_elems != 1 or not (v.flags & 1):
        raise CDFError(f"{date}: {VAR} type {v.data_type} dims {v.dims} varys {v.dim_varys} "
                       f"elems {v.num_elems} flags {v.flags}")
    if v.compressed or v.cpr_offset != -1:
        raise CDFError(f"{date}: {VAR} is compressed (flags {v.flags}, CPR {v.cpr_offset}); "
                       "this recipe expects plain VVR storage")
    if v.max_rec + 1 < MIN_SEF_RECORDS:
        raise CDFError(f"{date}: {VAR} has only {v.max_rec + 1} records")
    a = c.var_attrs[VAR]
    want = {"FILLVAL": [FILL], "UNITS": "Ccounts", "DEPEND_1": "tha_sst_064_angleno",
            "DEPEND_2": "tha_sst_energno", "VAR_TYPE": "data", "VALIDMIN": [0],
            "DEPEND_TIME": "tha_sef_064_time"}
    for k, val in want.items():
        if a.get(k) != val:
            raise CDFError(f"{date}: {VAR} attribute {k} = {a.get(k)!r}, expected {val!r}")
    if "FDF compressed counts" not in str(a.get("CATDESC")):
        raise CDFError(f"{date}: {VAR} CATDESC changed: {a.get('CATDESC')!r}")
    for name, (dtype, _ch) in SUPPORT.items():
        s = c.zvars.get(name)
        if s is None or s.data_type != dtype or s.dims != [] or s.max_rec != v.max_rec \
                or s.compressed:
            raise CDFError(f"{date}: support variable {name} missing, retyped or misaligned")
    return c


def support_values(c: CDF, name: str) -> tuple:
    dtype, ch = SUPPORT[name]
    raw = c.read_raw(name)
    n = len(raw) // struct.calcsize(ch)
    return struct.unpack(f"{c.order}{n}{ch}", raw)


def plan_day(src, size: int, date: str) -> list[int]:
    """Return the missing block indexes for this day (empty when complete)."""
    try:
        c = open_day(src, size, date)
        for name in SUPPORT:
            c.read_raw(name)
        v = c.zvars[VAR]
        leaves = [lf for lf in c.leaves(VAR) if lf[0] <= v.max_rec]
        return src.missing([(lf[2], lf[3]) for lf in leaves])
    except MissingRange as m:
        return m.blocks


def decode_day(src, size: int, date: str) -> tuple[CDF, bytes, dict]:
    c = open_day(src, size, date)
    raw = c.read_raw(VAR)
    nrec = c.zvars[VAR].max_rec + 1
    if len(raw) != nrec * REC_BYTES:
        raise CDFError(f"{date}: decoded {VAR} length {len(raw)}")
    sup = {name: support_values(c, name) for name in SUPPORT}
    for name, vals in sup.items():
        if len(vals) != nrec:
            raise CDFError(f"{date}: {name} has {len(vals)} values for {nrec} records")
    return c, raw, sup


def split_records(raw: bytes, sup: dict) -> tuple[bytes, dict]:
    """Record policy. Kept: nspins == 1 and atten == 5 and config == 21761 and
    no byte equal to FILLVAL 255. Every other record is dropped whole and
    counted by its first failing condition, in that order."""
    nrec = len(raw) // REC_BYTES
    ns, at, cf = sup["tha_sef_064_nspins"], sup["tha_sef_064_atten"], sup["tha_sef_064_config"]
    tm = sup["tha_sef_064_time"]
    keep = bytearray()
    st = {"source_records": nrec, "kept_records": 0, "dropped_nspins_records": 0,
          "dropped_atten_records": 0, "dropped_config_records": 0, "dropped_fill255_records": 0,
          "fill255_values_in_dropped_records": 0}
    t_kept = []
    for r in range(nrec):
        if ns[r] != KEEP_NSPINS:
            st["dropped_nspins_records"] += 1
        elif at[r] != KEEP_ATTEN:
            st["dropped_atten_records"] += 1
        elif cf[r] != KEEP_CONFIG:
            st["dropped_config_records"] += 1
        else:
            rec = raw[r * REC_BYTES:(r + 1) * REC_BYTES]
            nfill = rec.count(FILL)
            if nfill:
                st["dropped_fill255_records"] += 1
                st["fill255_values_in_dropped_records"] += nfill
                continue
            st["kept_records"] += 1
            keep += rec
            t_kept.append(tm[r])
    st["time_first_unix"] = round(t_kept[0], 3) if t_kept else None
    st["time_last_unix"] = round(t_kept[-1], 3) if t_kept else None
    return bytes(keep), st


def sample_stats(data: bytes) -> dict:
    counts = {b: data.count(b) for b in set(data)}
    zeros = counts.get(0, 0)
    return {"min": min(counts), "max": max(counts), "zero_fraction": round(zeros / len(data), 6),
            "distinct_values": len(counts),
            "mode_share": round(max(counts.values()) / len(data), 6)}


def check_day_times(st: dict, date: str) -> None:
    """Kept record times must fall inside the file's UTC day (1 h slack)."""
    import calendar
    import time as _time
    t0 = calendar.timegm(_time.strptime(date, "%Y%m%d"))
    for k in ("time_first_unix", "time_last_unix"):
        t = st[k]
        if t is not None and not t0 - 3600 <= t <= t0 + 90000:
            raise CDFError(f"{date}: {k} {t} outside the UTC day")


# --------------------------------------------------------------------- commands
def _text(path: Path) -> str:
    t = path.read_text(encoding="utf-8", errors="replace")
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", t)))


def cmd_check_license(nasa: Path, datacite: Path, spase: Path) -> None:
    t = _text(nasa)
    if NASA_SENTENCE not in t or "There are no restrictions on the usage of these data" not in t:
        raise SystemExit("NASA Science Data license page no longer states CC0 for NASA-led mission data")
    d = json.loads(datacite.read_text())["data"]
    attrs = d["attributes"]
    if d["id"] != DATACITE_DOI or not str(attrs["titles"][0]["title"]).startswith(
            "THEMIS-A: Solid State Telescope (SST)"):
        raise SystemExit("DataCite record is not the THEMIS-A SST DOI")
    if not any(r.get("rightsIdentifier") == "cc0-1.0" for r in attrs.get("rightsList", [])):
        raise SystemExit(f"DataCite rightsList of {DATACITE_DOI} no longer cc0-1.0")
    s = _text(spase)
    if SPASE_SENTENCE not in s or "CC0-1.0" not in s:
        raise SystemExit("SPASE record no longer states CC0 for NASA Heliophysics data products")
    print(f"license: NASA CC0 sentence present; DataCite {DATACITE_DOI} cc0-1.0; SPASE CC0 statement present")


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
            while count > 0:
                take = min(count, MAX_RUN_BLOCKS)
                start = first * BLOCK
                end = min((first + take) * BLOCK, row["size"]) - 1
                reqs.append([row["url"], str(start), str(end), str(root / f"{first}_{take}.bin"),
                             str(row["size"]), row["etag"]])
                first += take
                count -= take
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
            c, raw, sup = decode_day(src, row["size"], row["date"])
        except MissingRange as m:
            raise SystemExit(f"{row['date']}: {len(m.blocks)} blocks still missing; re-run download.sh")
        if len(raw) // REC_BYTES != row["sef_records"]:
            raise SystemExit(f"{row['date']}: {VAR} has {len(raw) // REC_BYTES} records, pinned {row['sef_records']}")
        digest = hashlib.sha256(raw).hexdigest()
        if row["sef064_sha256"] != "-" and digest != row["sef064_sha256"]:
            raise SystemExit(f"{row['date']}: {VAR} SHA-256 {digest} != pinned {row['sef064_sha256']}")
        kept, st = split_records(raw, sup)
        policy = st["kept_records"] + st["dropped_fill255_records"]
        if policy != row["policy_records"]:
            raise SystemExit(f"{row['date']}: {policy} records pass nspins/atten/config, pinned {row['policy_records']}")
        check_day_times(st, row["date"])
        cached = sum(p.stat().st_size for p in day_dir(downloads, row).glob("*.bin"))
        inv.append({"date": row["date"], "size_bytes": row["size"], "etag": row["etag"],
                    "cached_bytes": cached, "sef064_sha256": digest,
                    "rules_of_use": c.global_attrs.get("Rules_of_use", [None])[0],
                    "catdesc": c.var_attrs[VAR].get("CATDESC"),
                    "kept_values": len(kept), **st})
        print(f"inventory {row['date']} records={st['source_records']} kept={st['kept_records']} "
              f"fill255={st['dropped_fill255_records']} cached={cached}")
    ctrl = control_row(rows)
    whole = control_path(downloads, ctrl).read_bytes()
    if len(whole) != ctrl["size"]:
        raise SystemExit("control file size mismatch")
    _, wraw, _ = decode_day(BytesSource(whole), len(whole), ctrl["date"])
    entry = next(e for e in inv if e["date"] == ctrl["date"])
    if hashlib.sha256(wraw).hexdigest() != entry["sef064_sha256"]:
        raise SystemExit("control day: range decode differs from whole-file decode")
    for p in day_dir(downloads, ctrl).glob("*.bin"):
        first, _count = (int(x) for x in p.stem.split("_"))
        if p.read_bytes() != whole[first * BLOCK:first * BLOCK + p.stat().st_size]:
            raise SystemExit(f"control day: cached run {p.name} differs from the whole file")
    print(f"control {ctrl['date']}: cached runs equal the whole file; range decode == whole-file decode")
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
    index_rows, skipped = [], []
    totals = {"values": 0, "bytes": 0, "source_records": 0, "kept_records": 0,
              "dropped_nspins_records": 0, "dropped_atten_records": 0,
              "dropped_config_records": 0, "dropped_fill255_records": 0}
    for row in rows:
        src = SparseSource(day_dir(downloads, row), row["size"], BLOCK)
        _c, raw, sup = decode_day(src, row["size"], row["date"])
        kept, st = split_records(raw, sup)
        check_day_times(st, row["date"])
        zf = kept.count(0) / len(kept) if kept else 1.0
        if len(kept) < MIN_SAMPLE_VALUES or zf >= MAX_ZERO_FRACTION:
            skipped.append({"date": row["date"], "reason": f"kept_values={len(kept)} zero_fraction={zf:.4f}", **st})
            print(f"skip {row['date']} kept_values={len(kept)} zero_fraction={zf:.4f}")
            continue
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{row['date'][:4]}/tha_l1_sst_{row['date']}_sef064_codes.bin"
        path = data_root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(kept)
        index_rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
            "element_size_bytes": 1, "sample_size_bytes": len(kept), "value_count": len(kept),
            "sample_shape": [st["kept_records"], N_ANGLE, N_ENERGY],
            "date": row["date"], "source_url": row["url"], "source_variable": VAR,
            **st, **sample_stats(kept), "sha256": hashlib.sha256(kept).hexdigest(),
        })
        for k in totals:
            if k in st:
                totals[k] += st[k]
        totals["values"] += len(kept)
        totals["bytes"] += len(kept)
        print(f"sample {row['date']} kept_records={st['kept_records']}/{st['source_records']} "
              f"zero_fraction={index_rows[-1]['zero_fraction']} max={index_rows[-1]['max']}")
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
    lic.add_argument("nasa", type=Path)
    lic.add_argument("datacite", type=Path)
    lic.add_argument("spase", type=Path)
    for name in ("plan", "inventory", "build"):
        p = sub.add_parser(name)
        p.add_argument("--downloads", type=Path, required=True)
        p.add_argument("--recipe-dir", type=Path, required=True)
        if name == "build":
            p.add_argument("--data-root", type=Path, required=True)
    a = ap.parse_args()
    if a.cmd == "check-license":
        cmd_check_license(a.nasa, a.datacite, a.spase)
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
