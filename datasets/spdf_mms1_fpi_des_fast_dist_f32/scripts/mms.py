#!/usr/bin/env python3
"""MMS1 FPI DES fast-survey L2 distribution recipe tool (pure stdlib).

  check-license <nasa_license.html> <datacite.json>
  etag <file>                       print the S3 ETag of a local file
                                    (MD5, or multipart MD5 with 8 MiB parts)
  validate <file> <segment> <dist_records>
                                    semantic check of one downloaded CDF
  build --downloads D --recipe-dir R --data-root ROOT
"""

from __future__ import annotations

import argparse
import array
import hashlib
import json
import math
import re
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cdfread  # noqa: E402

DATASET_ID = "spdf_mms1_fpi_des_fast_dist_f32"
SERIES_ID = "des_dist_fast_f32"
VAR = "mms1_des_dist_fast"
FLAGS_VAR = "mms1_des_errorflags_fast"
ENERGY_VAR = "mms1_des_energy_fast"
# Standard-range FPI DES fast-survey energy tables only. energies_des_12-14.txt
# (low-energy table, 4.4-868 eV) is a separate regime; correction tables with
# a mask (e.g. *_e10mask_*) fill whole energy steps.
ALLOWED_ENERGY_TABLES = ("energies_des_0-2.txt", "energies_des_3-5.txt", "energies_des_15-17.txt")
MIN_ENERGY_MAX_EV = 20000.0
DIMS = [32, 16, 32]                    # CDF dims (phi, theta, energy), column-major
RECORD_VALUES = 32 * 16 * 32
FILL_BITS = 0xF2FC6F7C                 # float32(-1e31) as stored
FILL_F32 = struct.unpack("<f", struct.pack("<I", FILL_BITS))[0]
PART = 8 * 1024 * 1024
MAX_ZERO_FRACTION = 0.5
MIN_DISTINCT_NONZERO = 1000
SOURCES_HEADER = ["segment", "year", "key", "size_bytes", "etag", "last_modified", "dist_records"]
KEY_RE = re.compile(r"^spdf/cdaweb/data/mms/mms1/fpi/fast/l2/des-dist/(\d{4})/(\d{2})/"
                    r"mms1_fpi_fast_l2_des-dist_(\d{14})_v3\.4\.0\.cdf$")


def die(msg: str) -> None:
    raise SystemExit(f"ERROR: {msg}")


def load_sources(recipe_dir: Path) -> list[dict]:
    lines = (recipe_dir / "sources.tsv").read_text().splitlines()
    if lines[0].split("\t") != SOURCES_HEADER:
        die("sources.tsv header mismatch")
    rows = []
    for ln in lines[1:]:
        r = dict(zip(SOURCES_HEADER, ln.split("\t")))
        m = KEY_RE.match(r["key"])
        if not m or m.group(3) != r["segment"] or m.group(1) != r["year"]:
            die(f"bad sources.tsv row {ln!r}")
        r["size_bytes"] = int(r["size_bytes"])
        r["dist_records"] = int(r["dist_records"])
        rows.append(r)
    if len({r["segment"] for r in rows}) != len(rows):
        die("duplicate segments in sources.tsv")
    return rows


def local_path(downloads: Path, row: dict) -> Path:
    return downloads / "cdf" / row["year"] / Path(row["key"]).name


def s3_etag(path: Path) -> tuple[str, str]:
    """(single-part MD5, multipart ETag with 8 MiB parts)."""
    whole = hashlib.md5()
    parts = []
    with open(path, "rb") as f:
        while True:
            b = f.read(PART)
            if not b:
                break
            whole.update(b)
            parts.append(hashlib.md5(b).digest())
    multi = hashlib.md5(b"".join(parts)).hexdigest() + f"-{len(parts)}"
    return whole.hexdigest(), multi


def etag_matches(path: Path, etag: str) -> bool:
    single, multi = s3_etag(path)
    return etag == (multi if "-" in etag else single)


# ------------------------------------------------------------------ license
def cmd_check_license(html: str, datacite: str) -> None:
    t = Path(html).read_text(errors="replace")
    t = re.sub(r"<[^>]+>", " ", t)
    t = re.sub(r"\s+", " ", t.replace("&nbsp;", " "))
    need = ("data that is provided from a NASA-led mission including observations, "
            "engineering, calibration, and auxiliary data are licensed as Creative Commons Zero")
    if need not in t or "There are no restrictions on the usage of these data" not in t:
        die("NASA science data license page no longer carries the CC0 sentence")
    d = json.loads(Path(datacite).read_text())["data"]["attributes"]
    titles = [x.get("title", "") for x in d.get("titles", [])]
    if "MMS1_FPI_FAST_L2_DES-DIST" not in titles:
        die(f"DataCite record titles {titles} do not name MMS1_FPI_FAST_L2_DES-DIST")
    rights = [x.get("rightsIdentifier", "").lower() for x in d.get("rightsList", [])]
    if rights != ["cc0-1.0"]:
        die(f"DataCite rightsList is {rights}, expected ['cc0-1.0']")
    print("license ok: NASA CC0 sentence present; DataCite 10.48322/cygs-gx59 rights cc0-1.0")


# ----------------------------------------------------------------- validate
def first(attrs: dict, name: str):
    v = attrs.get(name)
    return v[0] if isinstance(v, list) and v else v


def open_checked(path: Path, segment: str, dist_records: int) -> cdfread.CDF:
    """Parse (MD5 trailer verified) and check identity and schema."""
    cdf = cdfread.CDF(path.read_bytes())
    if not cdf.has_md5:
        raise cdfread.CDFError("CDF checksum flag not set")
    if cdf.row_major:
        raise cdfread.CDFError("expected a column-major CDF (axis documentation depends on it)")
    g = cdf.global_attrs
    want = {
        "Logical_source": "mms1_fpi_fast_l2_des-dist",
        "Logical_file_id": f"mms1_fpi_fast_l2_des-dist_{segment}_v3.4.0",
        "Data_version": "3.4.0",
        "Mission_group": "MMS",
        "Data_type": "fast_l2_des-dist",
        "Time_resolution": "4.5 seconds",
    }
    for k, v in want.items():
        if first(g, k) != v:
            raise cdfread.CDFError(f"global {k} = {first(g, k)!r}, expected {v!r}")
    if not str(first(g, "Source_name")).startswith("MMS1>"):
        raise cdfread.CDFError(f"Source_name {first(g, 'Source_name')!r}")
    if not str(first(g, "Descriptor")).startswith("DES>"):
        raise cdfread.CDFError(f"Descriptor {first(g, 'Descriptor')!r}")
    et, ct = g.get("Energy_table_name"), g.get("Correction_table_name")
    if not et or len(et) != 1 or et[0] not in ALLOWED_ENERGY_TABLES:
        raise cdfread.CDFError(f"Energy_table_name {et!r} not in {ALLOWED_ENERGY_TABLES}")
    if not ct or len(ct) != 1 or not isinstance(ct[0], str) or "mask" in ct[0]:
        raise cdfread.CDFError(f"Correction_table_name {ct!r} is missing or a masked table")
    if VAR not in cdf.zvars or FLAGS_VAR not in cdf.zvars or ENERGY_VAR not in cdf.zvars:
        raise cdfread.CDFError("distribution, errorflags or energy variable missing")
    e = cdf.zvars[ENERGY_VAR]
    if e.data_type not in (21, 44) or e.dims != [32] or not all(e.dim_varys) \
            or e.num_elems != 1 or not e.record_varying or e.max_rec < 0:
        raise cdfread.CDFError(f"{ENERGY_VAR}: dtype {e.data_type} dims {e.dims}")
    v = cdf.zvars[VAR]
    if v.data_type not in (21, 44) or v.dims != DIMS or not all(v.dim_varys) \
            or v.num_elems != 1 or not v.record_varying:
        raise cdfread.CDFError(f"{VAR}: dtype {v.data_type} dims {v.dims} varys {v.dim_varys}")
    if not v.compressed or cdf.compression(VAR)[0] != cdfread.CPR_GZIP:
        raise cdfread.CDFError(f"{VAR}: not GZIP-compressed")
    if v.max_rec + 1 != dist_records:
        raise cdfread.CDFError(f"{VAR}: {v.max_rec + 1} records, pinned {dist_records}")
    if cdf.zvars["Epoch"].max_rec != v.max_rec or cdf.zvars[FLAGS_VAR].max_rec != v.max_rec:
        raise cdfread.CDFError("Epoch/errorflags record count differs from dist")
    a = cdf.var_attrs[VAR]
    for k, val in (("UNITS", "s^3/cm^6"), ("DEPEND_0", "Epoch"), ("DEPEND_1", "mms1_des_phi_fast"),
                   ("DEPEND_2", "mms1_des_theta_fast"), ("DEPEND_3", "mms1_des_energy_fast")):
        if a.get(k) != val:
            raise cdfread.CDFError(f"{VAR} {k} = {a.get(k)!r}, expected {val!r}")
    fill = a.get("FILLVAL")
    if not fill or struct.pack("<f", fill[0]) != struct.pack("<I", FILL_BITS):
        raise cdfread.CDFError(f"{VAR} FILLVAL {fill!r} is not float32(-1e31)")
    return cdf


def cmd_validate(path: str, segment: str, dist_records: str) -> None:
    p = Path(path)
    try:
        cdf = open_checked(p, segment, int(dist_records))
        raw = cdf.read_raw(VAR)
    except cdfread.CDFError as exc:
        die(f"{p.name}: {exc}")
    st = analyse(raw)
    print(f"ok {p.name}: records={st['records']} zero_fraction={st['zero_fraction']:.4f} "
          f"fill_records={st['fill_records']}")


# --------------------------------------------------------------------- core
def analyse(raw: bytes) -> dict:
    """Apply the missing-value policy to the stored float32 bytes of one file.

    Records containing FILLVAL are dropped whole; NaN, +-inf or negative
    non-fill values are fatal. Returns kept bytes and statistics."""
    if len(raw) % (RECORD_VALUES * 4):
        die("decoded length is not a whole number of records")
    nrec = len(raw) // (RECORD_VALUES * 4)
    arr = array.array("f")
    arr.frombytes(raw)
    if sys.byteorder != "little":
        arr.byteswap()
    keep = bytearray()
    fill_records = 0
    fill_values = 0
    kept = array.array("f")
    for r in range(nrec):
        seg = arr[r * RECORD_VALUES:(r + 1) * RECORD_VALUES]
        nfill = seg.count(FILL_F32)
        if nfill:
            fill_records += 1
            fill_values += nfill
            continue
        s = sum(seg)
        if not math.isfinite(s):
            die(f"record {r}: NaN or infinite value")
        if min(seg) < 0.0:
            die(f"record {r}: negative non-fill value {min(seg)}")
        keep += raw[r * RECORD_VALUES * 4:(r + 1) * RECORD_VALUES * 4]
        kept.extend(seg)
    n = len(kept)
    zeros = kept.count(0.0)
    distinct_nonzero = len(set(kept)) - (1 if zeros else 0)
    out = {
        "records": nrec,
        "kept_records": n // RECORD_VALUES,
        "fill_records": fill_records,
        "fill_values": fill_values,
        "value_count": n,
        "zero_count": zeros,
        "zero_fraction": zeros / n if n else 1.0,
        "distinct_nonzero": distinct_nonzero,
        "min": min(kept) if n else None,
        "max": max(kept) if n else None,
        "bytes": bytes(keep),
    }
    pos = [x for x in kept if x > 0.0]
    out["min_positive"] = min(pos) if pos else None
    return out


def skip_reason(st: dict) -> str | None:
    if st["kept_records"] == 0:
        return "no records without FILLVAL"
    if st["zero_fraction"] > MAX_ZERO_FRACTION:
        return f"zero fraction {st['zero_fraction']:.4f} > {MAX_ZERO_FRACTION}"
    if st["distinct_nonzero"] < MIN_DISTINCT_NONZERO:
        return f"only {st['distinct_nonzero']} distinct nonzero values"
    return None


def errorflag_counts(cdf: cdfread.CDF) -> dict:
    v = cdf.zvars[FLAGS_VAR]
    if v.data_type != 14:
        die(f"{FLAGS_VAR} has dtype {v.data_type}, expected CDF_UINT4")
    n = v.max_rec + 1
    flags = struct.unpack(f"<{n}I", cdf.read_raw(FLAGS_VAR))
    return {
        "errorflags_nonzero_records": sum(1 for x in flags if x),
        "errorflags_bit0_manual_records": sum(1 for x in flags if x & 1),
        "errorflags_bit1_saturation_records": sum(1 for x in flags if x & 2),
        "errorflags_bit2_compression_records": sum(1 for x in flags if x & 4),
    }


def energy_info(cdf: cdfread.CDF) -> dict:
    """Energy table names and min/max (eV) of the stored float32 energies."""
    raw = cdf.read_raw(ENERGY_VAR)
    vals = array.array("f")
    vals.frombytes(raw)
    if sys.byteorder != "little":
        vals.byteswap()
    if not all(math.isfinite(x) and x > 0.0 for x in vals):
        die(f"{ENERGY_VAR}: non-finite or non-positive energy")
    g = cdf.global_attrs
    return {
        "energy_table_name": g["Energy_table_name"][0],
        "correction_table_name": g["Correction_table_name"][0],
        "energy_min_ev": min(vals),
        "energy_max_ev": max(vals),
    }


def sample_rel(row: dict) -> str:
    return (f"samples/{DATASET_ID}/{SERIES_ID}/{row['year']}/"
            f"mms1_des_dist_fast_{row['segment']}_v3.4.0.bin")


def cmd_build(downloads: Path, recipe_dir: Path, data_root: Path) -> None:
    rows = load_sources(recipe_dir)
    out_root = data_root / "samples" / DATASET_ID
    idx_dir = data_root / "index" / DATASET_ID
    filt_dir = data_root / "filtered" / DATASET_ID
    for d in (idx_dir, filt_dir):
        d.mkdir(parents=True, exist_ok=True)
    series_dir = out_root / SERIES_ID
    if series_dir.exists():
        for p in sorted(series_dir.rglob("*.bin")):
            p.unlink()
    index_rows, skipped = [], []
    tables: dict[str, int] = {}
    tot = {"records": 0, "kept_records": 0, "fill_records": 0, "fill_values": 0,
           "value_count": 0, "zero_count": 0, "errorflags_nonzero_records": 0}
    for row in rows:
        p = local_path(downloads, row)
        if not p.is_file() or p.stat().st_size != row["size_bytes"]:
            die(f"missing or wrong-size local file {p}; run download.sh")
        try:
            cdf = open_checked(p, row["segment"], row["dist_records"])
            raw = cdf.read_raw(VAR)
        except cdfread.CDFError as exc:
            die(f"{p.name}: {exc}")
        st = analyse(raw)
        ef = errorflag_counts(cdf)
        en = energy_info(cdf)
        if en["energy_max_ev"] < MIN_ENERGY_MAX_EV:
            die(f"{p.name}: energy_max_ev {en['energy_max_ev']} < {MIN_ENERGY_MAX_EV}")
        for k in ("records", "kept_records", "fill_records", "fill_values", "value_count", "zero_count"):
            tot[k] += st[k]
        tot["errorflags_nonzero_records"] += ef["errorflags_nonzero_records"]
        why = skip_reason(st)
        if why:
            skipped.append({"segment": row["segment"], "reason": why})
            print(f"skip {row['segment']}: {why}")
            continue
        rel = sample_rel(row)
        out = data_root / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_suffix(".bin.part")
        tmp.write_bytes(st["bytes"])
        tmp.replace(out)
        rec = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "float",
            "bit_width": 32,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(st["bytes"]),
            "value_count": st["value_count"],
            "shape": [st["kept_records"], 32, 16, 32],
            "axes": ["record_4p5s", "energy_32", "theta_16", "phi_32"],
            "segment": row["segment"],
            "source_key": row["key"],
            "source_records": st["records"],
            "fill_records_dropped": st["fill_records"],
            "zero_count": st["zero_count"],
            "zero_fraction": round(st["zero_fraction"], 6),
            "distinct_nonzero": st["distinct_nonzero"],
            "min": st["min"],
            "max": st["max"],
            "min_positive": st["min_positive"],
            **ef,
            **en,
        }
        index_rows.append(rec)
        tables[en["energy_table_name"]] = tables.get(en["energy_table_name"], 0) + 1
        print(f"wrote {rel} records={st['kept_records']} zero={st['zero_fraction']:.4f} "
              f"flagged={ef['errorflags_nonzero_records']}")
    with open(idx_dir / "samples.jsonl", "w") as f:
        for r in index_rows:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    tot["sample_count"] = len(index_rows)
    tot["total_size_bytes"] = sum(r["sample_size_bytes"] for r in index_rows)
    tot["zero_fraction"] = tot["zero_count"] / tot["value_count"] if tot["value_count"] else None
    tot["fill_fraction_of_source_values"] = (tot["fill_values"] / (tot["records"] * RECORD_VALUES)
                                             if tot["records"] else None)
    tot["skipped"] = skipped
    tot["samples_per_energy_table"] = dict(sorted(tables.items()))
    (filt_dir / "ingest_stats.json").write_text(json.dumps(tot, indent=2, sort_keys=True) + "\n")
    print(json.dumps({k: v for k, v in tot.items() if k != "skipped"}, sort_keys=True))
    if len(index_rows) < 5:
        die("fewer than 5 samples emitted")


def main() -> None:
    if len(sys.argv) >= 2 and sys.argv[1] == "check-license" and len(sys.argv) == 4:
        return cmd_check_license(sys.argv[2], sys.argv[3])
    if len(sys.argv) == 3 and sys.argv[1] == "etag":
        single, multi = s3_etag(Path(sys.argv[2]))
        print(single, multi)
        return None
    if len(sys.argv) == 4 and sys.argv[1] == "etag-check":
        if not etag_matches(Path(sys.argv[2]), sys.argv[3]):
            die(f"{sys.argv[2]}: S3 ETag mismatch (pinned {sys.argv[3]})")
        return None
    if len(sys.argv) == 5 and sys.argv[1] == "validate":
        return cmd_validate(sys.argv[2], sys.argv[3], sys.argv[4])
    if len(sys.argv) >= 2 and sys.argv[1] == "build":
        ap = argparse.ArgumentParser()
        ap.add_argument("cmd")
        ap.add_argument("--downloads", type=Path, required=True)
        ap.add_argument("--recipe-dir", type=Path, required=True)
        ap.add_argument("--data-root", type=Path, required=True)
        a = ap.parse_args()
        return cmd_build(a.downloads, a.recipe_dir, a.data_root)
    raise SystemExit(__doc__)


if __name__ == "__main__":
    main()
