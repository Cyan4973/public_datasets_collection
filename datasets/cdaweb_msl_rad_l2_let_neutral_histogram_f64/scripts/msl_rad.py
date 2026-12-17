#!/usr/bin/env python3
"""MSL Curiosity RAD Level-2 observation data: LET and neutral-D histograms.

Subcommands
  check-license HTML          NASA Science Data license page must state CC0.
  check-datacite JSON         product DOI 10.48322/20qb-4e17 must say cc0-1.0.
  md5 FILE MD5                exit 0 iff FILE's MD5 equals the (single-part) S3 ETag.
  validate --file F --day D --version vNN
                              semantic check of one downloaded daily CDF.
  build --downloads DIR --recipe-dir DIR --data-root DIR
                              emit samples + index from local files only.

Data facts relied on (checked per file): CDF v3, data encoding 6 (IBMPC,
little-endian), no whole-file compression; Logical_file_id
msl_rad_obs-l2_YYYYDDD, Data_type obs-l2, Data_version == file-name vNN;
LET_A1A2 is CDF_DOUBLE [52] and HISTOGRAM_NEUTRAL_D is CDF_DOUBLE [96], both
record-varying, GZIP-compressed, UNITS counts, FILLVAL -1e31, VALIDMIN 0,
one record per EPOCH (CDF_TIME_TT2000) record; LET_BIN_ENERGY [52] and
HISTOGRAM_BIN_ENERGY_D [96] are record-varying copies of fixed bin grids;
FLAGGED_DATA is CDF_CHAR (empty string = unflagged).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import struct
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import cdf3  # noqa: E402

DATASET_ID = "cdaweb_msl_rad_l2_let_neutral_histogram_f64"
# (CDF variable, series id, bins, grid variable, VALIDMAX)
SERIES = (
    ("LET_A1A2", "let_a1a2_f64", 52, "LET_BIN_ENERGY", 1.0e6),
    ("HISTOGRAM_NEUTRAL_D", "neutral_d_f64", 96, "HISTOGRAM_BIN_ENERGY_D", 1.0e7),
)
FILLVAL = -1.0e31
# SHA-256 of one record (little-endian float64) of each bin grid, as written
# by the 2015-274+ on-board configuration (from msl_rad_obs-l2_2020001_v03).
GRID_SHA256 = {
    "LET_BIN_ENERGY": "3a9cfaf796a32149015b3d468e0250385ff161bb081a57ef3f90abfdf6023756",
    "HISTOGRAM_BIN_ENERGY_D": "6e5404d4b76dd281fa20b4251a7858b9e9626d0c87e551512cf907dbe598058e",
}
GIT_COMMIT = "ed59381fe34c8d9fb3cb9bc0bb743cfb1bb6af98"
SOFTWARE_VERSION = "CDFwrite version:3.7.0"
MIN_KEPT_RECORDS = 20
N_SOURCES = 1236
SOURCES_SHA256 = "28fbd551c3d24a5883b2351e25a9477e6ec33b2ba426efd87ffd4445f40a6664"


class RecipeError(RuntimeError):
    pass


def fail(msg: str):
    raise RecipeError(msg)


# --------------------------------------------------------------- integrity
def md5_matches(path: Path, etag: str) -> bool:
    if not re.fullmatch(r"[0-9a-f]{32}", etag):
        fail(f"ETag {etag} is not a single-part MD5")
    h = hashlib.md5()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest() == etag


def load_sources(recipe_dir: Path) -> list[dict]:
    path = recipe_dir / "sources.tsv"
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if digest != SOURCES_SHA256:
        fail(f"sources.tsv SHA-256 {digest} != pinned {SOURCES_SHA256}")
    lines = path.read_text().splitlines()
    header = lines[0].split("\t")
    if header != ["day", "version", "key", "size_bytes", "s3_etag", "last_modified"]:
        fail(f"sources.tsv header {header}")
    rows = []
    for line in lines[1:]:
        row = dict(zip(header, line.split("\t")))
        row["size_bytes"] = int(row["size_bytes"])
        rows.append(row)
    if len(rows) != N_SOURCES or len({r["day"] for r in rows}) != N_SOURCES:
        fail(f"sources.tsv must list {N_SOURCES} distinct days")
    return rows


def local_name(row: dict) -> str:
    return row["key"].rsplit("/", 1)[1]


# --------------------------------------------------------------- semantics
def open_day(raw: bytes, day: str, version: str) -> cdf3.CDF:
    if raw[:8] != bytes.fromhex("cdf300010000ffff"):
        fail(f"{day}: not an uncompressed CDF v3 file")
    cdf = cdf3.CDF(raw)
    if cdf.encoding != 6 or cdf.byte_order != "<":
        fail(f"{day}: data encoding {cdf.encoding}, expected 6 (IBMPC)")
    ga = cdf.global_attributes
    if ga.get("Logical_file_id") != [f"msl_rad_obs-l2_{day}"]:
        fail(f"{day}: Logical_file_id {ga.get('Logical_file_id')}")
    if ga.get("Logical_source") != ["msl_rad_obs-l2"] or ga.get("Data_type") != ["obs-l2"]:
        fail(f"{day}: Logical_source/Data_type {ga.get('Logical_source')} {ga.get('Data_type')}")
    if ga.get("Instrument_id") != ["RAD"] or ga.get("Instrument_host_id") != ["MSL"]:
        fail(f"{day}: instrument {ga.get('Instrument_id')} {ga.get('Instrument_host_id')}")
    if ga.get("Data_version") != [version.lstrip("v")]:
        fail(f"{day}: Data_version {ga.get('Data_version')} != file name {version}")
    epoch = cdf.variables.get("EPOCH")
    if epoch is None or epoch.data_type != 33 or epoch.dims:
        fail(f"{day}: EPOCH is not a scalar CDF_TIME_TT2000")
    for name, _sid, nb, grid, vmax in SERIES:
        var = cdf.variables.get(name)
        if var is None:
            fail(f"{day}: variable {name} missing")
        a = var.attributes
        checks = [
            (var.data_type == 45, "data type"),
            (var.dims == [nb] and var.num_elems == 1, "dims"),
            (var.record_varies and var.compressed, "record variance / compression"),
            (var.max_rec == epoch.max_rec, "record count vs EPOCH"),
            (a.get("UNITS") == "counts", "UNITS"),
            (a.get("FILLVAL") == FILLVAL, "FILLVAL"),
            (a.get("VALIDMIN") == 0.0 and a.get("VALIDMAX") == vmax, "VALIDMIN/VALIDMAX"),
            (a.get("DEPEND_0") == "EPOCH" and a.get("DEPEND_1") == grid, "DEPEND"),
        ]
        for ok, what in checks:
            if not ok:
                fail(f"{day}: {name} {what} unexpected ({var}, {a})")
        g = cdf.variables.get(grid)
        if g is None or g.data_type != 45 or g.dims != [nb] or g.max_rec != epoch.max_rec:
            fail(f"{day}: grid variable {grid} layout")
    fl = cdf.variables.get("FLAGGED_DATA")
    if fl is None or fl.data_type != 51 or fl.dims or fl.max_rec != epoch.max_rec:
        fail(f"{day}: FLAGGED_DATA layout")
    return cdf


def flags_of(cdf: cdf3.CDF, n_rec: int) -> list[str]:
    raw, _ = cdf.read_records("FLAGGED_DATA")
    ne = cdf.variables["FLAGGED_DATA"].num_elems
    if len(raw) != n_rec * ne:
        fail("FLAGGED_DATA size")
    return [raw[i * ne:(i + 1) * ne].split(b"\x00", 1)[0].decode("ascii").strip() for i in range(n_rec)]


def decode_day(raw: bytes, day: str, version: str) -> dict:
    """Decode one daily file; return the kept LE float64 bytes per series.

    Day-level policy: the day is dropped (no sample) if Git_commit or
    Software_version differ from the pinned processing generation, if any
    record's LET or neutral-D bin grid differs from the pinned grid, or if
    fewer than MIN_KEPT_RECORDS records survive the record policy.
    Record-level policy (joint over both series, so the two series stay
    aligned): a record is dropped if FLAGGED_DATA is non-empty (upstream:
    'Flagged data should be removed for science'), or if any LET or D value
    is FILLVAL, NaN/inf, negative or above VALIDMAX. Then exact upstream
    duplicates are dropped: a surviving record is dropped when an earlier
    surviving record of the same file has the same EPOCH (TT2000 int64) and
    byte-identical LET_A1A2[52] and HISTOGRAM_NEUTRAL_D[96] rows (first
    occurrence kept; compared against all earlier kept records). Records that
    share an EPOCH but differ in data are kept. Record order is the archived
    file order (never sorted). MIN_KEPT_RECORDS applies after deduplication.
    """
    if sys.byteorder != "little":
        fail("this builder requires a little-endian host")
    cdf = open_day(raw, day, version)
    ga = cdf.global_attributes
    n_rec = cdf.variables["EPOCH"].max_rec + 1
    out = {
        "day": day,
        "version": version,
        "start_sol": (ga.get("Start_sol") or [""])[0],
        "records": n_rec,
        "flag_counts": {},
        "flagged_records": 0,
        "invalid_records": 0,
        "duplicate_records_dropped": 0,
        "nonmonotonic_epoch": False,
        "fill_values": 0,
        "other_invalid_values": 0,
        "kept_records": 0,
        "drop_reason": "",
        "series": {},
    }
    if ga.get("Git_commit") != [GIT_COMMIT] or ga.get("Software_version") != [SOFTWARE_VERSION]:
        out["drop_reason"] = f"generation {ga.get('Git_commit')} {ga.get('Software_version')}"
        return out
    for name, _sid, nb, grid, _vmax in SERIES:
        graw, _ = cdf.read_records(grid)
        if len(graw) != n_rec * nb * 8:
            fail(f"{day}: {grid} size")
        for r in range(n_rec):
            if hashlib.sha256(graw[r * nb * 8:(r + 1) * nb * 8]).hexdigest() != GRID_SHA256[grid]:
                out["drop_reason"] = f"{grid} differs from pinned grid at record {r}"
                return out
    flags = flags_of(cdf, n_rec)
    data = {}
    for name, _sid, nb, _grid, _vmax in SERIES:
        rec_raw, _ = cdf.read_records(name)
        if len(rec_raw) != n_rec * nb * 8:
            fail(f"{day}: {name} decoded {len(rec_raw)} bytes for {n_rec} records")
        data[name] = rec_raw
    epoch_raw, _ = cdf.read_records("EPOCH")
    if len(epoch_raw) != n_rec * 8:
        fail(f"{day}: EPOCH decoded {len(epoch_raw)} bytes for {n_rec} records")
    keep = []
    for r in range(n_rec):
        ok = True
        if flags[r]:
            out["flagged_records"] += 1
            out["flag_counts"][flags[r]] = out["flag_counts"].get(flags[r], 0) + 1
            ok = False
        bad = False
        for name, _sid, nb, _grid, vmax in SERIES:
            vals = struct.unpack_from(f"<{nb}d", data[name], r * nb * 8)
            for x in vals:
                if x == FILLVAL:
                    out["fill_values"] += 1
                    bad = True
                elif not (0.0 <= x <= vmax):  # also rejects NaN
                    out["other_invalid_values"] += 1
                    bad = True
        if bad:
            out["invalid_records"] += 1
            ok = False
        keep.append(ok)
    seen = set()
    for r in range(n_rec):
        if not keep[r]:
            continue
        key = (epoch_raw[r * 8:(r + 1) * 8],) + tuple(
            data[name][r * nb * 8:(r + 1) * nb * 8] for name, _sid, nb, _g, _v in SERIES)
        if key in seen:
            keep[r] = False
            out["duplicate_records_dropped"] += 1
        else:
            seen.add(key)
    kept_epochs = [struct.unpack_from("<q", epoch_raw, r * 8)[0] for r in range(n_rec) if keep[r]]
    out["nonmonotonic_epoch"] = any(b < a for a, b in zip(kept_epochs, kept_epochs[1:]))
    kept = sum(keep)
    out["kept_records"] = kept
    if kept < MIN_KEPT_RECORDS:
        out["drop_reason"] = f"only {kept} kept records (< {MIN_KEPT_RECORDS})"
        return out
    for name, sid, nb, _grid, _vmax in SERIES:
        rb = nb * 8
        src = data[name]
        out["series"][sid] = src if kept == n_rec else b"".join(
            src[r * rb:(r + 1) * rb] for r in range(n_rec) if keep[r])
    return out


def sample_stats(data: bytes) -> dict:
    n = len(data) // 8
    vals = struct.unpack(f"<{n}d", data)
    zeros = sum(1 for x in vals if x == 0.0)
    return {
        "min": min(vals),
        "max": max(vals),
        "zero_fraction": zeros / n,
        "distinct_values": len(set(vals)),
    }


# --------------------------------------------------------------- commands
def cmd_check_license(path: Path) -> None:
    text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", path.read_text(errors="replace")))
    needles = ["data that is provided from a NASA-led mission",
               "are licensed as Creative Commons Zero",
               "There are no restrictions on the usage of these data"]
    for n in needles:
        if n not in text:
            fail(f"license page lacks {n!r}")
    print("license ok: NASA Science Data license page states CC0 for NASA-led mission data")


def cmd_check_datacite(path: Path) -> None:
    attrs = json.loads(path.read_text())["data"]["attributes"]
    titles = [t.get("title", "") for t in attrs.get("titles", [])]
    rights = [r.get("rightsIdentifier") for r in attrs.get("rightsList", [])]
    if not any("Radiation Assessment Detector (RAD), Level 2 Observation" in t for t in titles):
        fail(f"DataCite titles {titles!r}")
    if "MSL_RAD_OBS-L2" not in titles:
        fail(f"DataCite alternative title missing: {titles!r}")
    if "cc0-1.0" not in rights:
        fail(f"DataCite rights {rights}")
    print(f"datacite ok: {titles[0]} rights={rights}")


def cmd_validate(path: Path, day: str, version: str) -> None:
    raw = path.read_bytes()
    cdf = open_day(raw, day, version)
    n_rec = cdf.variables["EPOCH"].max_rec + 1
    for name, _sid, nb, grid, _vmax in SERIES:
        for v, width in ((name, nb), (grid, nb)):
            rec_raw, _ = cdf.read_records(v)  # inflates every CVVR
            if len(rec_raw) != n_rec * width * 8:
                fail(f"{day}: {v} size")
    flags_of(cdf, n_rec)
    print(f"validated {day} {version}: {n_rec} records")


def cmd_build(downloads: Path, recipe_dir: Path, data_root: Path) -> None:
    rows = load_sources(recipe_dir)
    samples_root = data_root / "samples" / DATASET_ID
    index_dir = data_root / "index" / DATASET_ID
    filtered_dir = data_root / "filtered" / DATASET_ID
    for d in (index_dir, filtered_dir):
        d.mkdir(parents=True, exist_ok=True)
    for _n, sid, _nb, _g, _v in SERIES:
        sdir = samples_root / sid
        sdir.mkdir(parents=True, exist_ok=True)
        for old in sdir.glob("*.f64"):
            old.unlink()
    index_rows = []
    day_stats = []
    for i, row in enumerate(rows, 1):
        path = downloads / "days" / local_name(row)
        if not path.is_file() or path.stat().st_size != row["size_bytes"]:
            fail(f"missing or wrong-size local file {path}")
        res = decode_day(path.read_bytes(), row["day"], row["version"])
        day_stats.append({k: v for k, v in res.items() if k != "series"})
        if res["drop_reason"] or i % 100 == 0:
            print(f"[{i}/{len(rows)}] {row['day']} {row['version']}: records={res['records']} "
                  f"kept={res['kept_records']} flagged={res['flagged_records']} invalid={res['invalid_records']} dup={res['duplicate_records_dropped']}"
                  f"{' DROPPED: ' + res['drop_reason'] if res['drop_reason'] else ''}")
        if res["drop_reason"]:
            continue
        for name, sid, nb, _grid, _vmax in SERIES:
            data = res["series"][sid]
            rel = f"samples/{DATASET_ID}/{sid}/{row['day']}.f64"
            (data_root / rel).write_bytes(data)
            st = sample_stats(data)
            index_rows.append({
                "dataset_id": DATASET_ID,
                "series_id": sid,
                "sample_path": rel,
                "numeric_kind": "float",
                "bit_width": 64,
                "endianness": "little",
                "element_size_bytes": 8,
                "sample_size_bytes": len(data),
                "value_count": len(data) // 8,
                "float_format": "ieee754",
                "day": row["day"],
                "start_sol": res["start_sol"],
                "sample_shape": [len(data) // (8 * nb), nb],
                "source_key": row["key"],
                "source_version": row["version"],
                "source_variable": name,
                "units": "counts (live-time corrected)",
                "source_records": res["records"],
                "kept_records": res["kept_records"],
                "flagged_records_dropped": res["flagged_records"],
                "invalid_records_dropped": res["invalid_records"],
                "duplicate_records_dropped": res["duplicate_records_dropped"],
                "nonmonotonic_epoch": res["nonmonotonic_epoch"],
                "min": st["min"],
                "max": st["max"],
                "zero_fraction": round(st["zero_fraction"], 6),
                "distinct_values": st["distinct_values"],
                "sha256": hashlib.sha256(data).hexdigest(),
            })
    with open(index_dir / "samples.jsonl", "w") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    (filtered_dir / "ingest_stats.json").write_text(json.dumps({"days": day_stats}, indent=1) + "\n")
    per = {}
    for _n, sid, _nb, _g, _v in SERIES:
        rs = [r for r in index_rows if r["series_id"] == sid]
        per[sid] = {"samples": len(rs), "bytes": sum(r["sample_size_bytes"] for r in rs),
                    "values": sum(r["value_count"] for r in rs)}
    dropped = [(d["day"], d["drop_reason"]) for d in day_stats if d["drop_reason"]]
    print(f"built {len(index_rows)} samples; per series {json.dumps(per)}; "
          f"flagged records dropped {sum(d['flagged_records'] for d in day_stats)}, "
          f"invalid records dropped {sum(d['invalid_records'] for d in day_stats)}, "
          f"duplicate records dropped {sum(d['duplicate_records_dropped'] for d in day_stats)}; "
          f"dropped days {len(dropped)}: {dropped[:20]}")


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check-license").add_argument("html")
    sub.add_parser("check-datacite").add_argument("json")
    e = sub.add_parser("md5")
    e.add_argument("file")
    e.add_argument("etag")
    v = sub.add_parser("validate")
    v.add_argument("--file", required=True)
    v.add_argument("--day", required=True)
    v.add_argument("--version", required=True)
    b = sub.add_parser("build")
    b.add_argument("--downloads", required=True)
    b.add_argument("--recipe-dir", required=True)
    b.add_argument("--data-root", required=True)
    a = ap.parse_args()
    try:
        if a.cmd == "check-license":
            cmd_check_license(Path(a.html))
        elif a.cmd == "check-datacite":
            cmd_check_datacite(Path(a.json))
        elif a.cmd == "md5":
            return 0 if md5_matches(Path(a.file), a.etag) else 1
        elif a.cmd == "validate":
            cmd_validate(Path(a.file), a.day, a.version)
        elif a.cmd == "build":
            cmd_build(Path(a.downloads), Path(a.recipe_dir), Path(a.data_root))
    except (RecipeError, cdf3.CDFError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
