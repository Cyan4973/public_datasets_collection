#!/usr/bin/env python3
"""MMS1 HPCA burst L2 ion H+ flux recipe tool (pure stdlib).

  check-license <nasa_license.html> <datacite.json>
  etag-check <file> <etag>          S3 ETag (MD5, or multipart MD5 over 8 MiB)
  validate <file> <start> <flux_records>
                                    semantic check of one downloaded CDF
  build --downloads D --recipe-dir R --data-root ROOT
"""

from __future__ import annotations

import argparse
import array
import datetime
import hashlib
import json
import math
import re
import struct
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import cdfread  # noqa: E402

DATASET_ID = "cdaweb_mms1_hpca_brst_hplus_flux_f64"
SERIES_ID = "hpca_hplus_flux_f64"
VERSION = "4.1.0"
VAR = "mms1_hpca_hplus_flux"
QUALITY_VAR = "mms1_hpca_hplus_data_quality"
MODE_VAR = "mms1_hpca_science_mode"
SWEEP_VAR = "mms1_hpca_sweep_table_number"
DECIM_VARS = ("mms1_hpca_energy_decimation_factor", "mms1_hpca_polar_decimation_factor",
              "mms1_hpca_azimuth_decimation_factor")
ENERGY_VAR = "mms1_hpca_ion_energy"
# SHA-256 of the 63 stored float32 energies (1.355 eV .. 37,593.1 eV), identical
# in every probed January 2017 v4.1.0 burst file.
ENERGY_SHA256 = "3f93609bd19caefada907e5abc18116650a1ca5698a9381479ebe46d8dc5c8b5"
DIMS = [16, 63]                      # row-major: (anode, energy), energy fastest
RECORD_VALUES = 16 * 63
RECORD_BYTES = RECORD_VALUES * 8
FILL = -1e31
FILL_BYTES = struct.pack("<d", FILL)
VALIDMIN, VALIDMAX = 0.0, 1.0e9
# Per-record configuration that defines the regime: H+ data quality 2
# ("Good, RF on, Bkgd on"), science mode 2, sweep table 3, no decimation.
KEEP_QUALITY = 2
KEEP_MODE = 2
KEEP_SWEEP = 3
MAX_ZERO_FRACTION = 0.80
MIN_DISTINCT_NONZERO = 1000
PART = 8 * 1024 * 1024
SOURCES_HEADER = ["start", "key", "size_bytes", "etag", "last_modified", "flux_records"]
KEY_RE = re.compile(r"^spdf/cdaweb/data/mms/mms1/hpca/brst/l2/ion/2017/01/"
                    r"mms1_hpca_brst_l2_ion_(201701\d{8})_v4\.1\.0\.cdf$")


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
        if not m or m.group(1) != r["start"]:
            die(f"bad sources.tsv row {ln!r}")
        r["size_bytes"] = int(r["size_bytes"])
        r["flux_records"] = int(r["flux_records"])
        rows.append(r)
    if len({r["start"] for r in rows}) != len(rows):
        die("duplicate burst start times in sources.tsv")
    if [r["start"] for r in rows] != sorted(r["start"] for r in rows):
        die("sources.tsv not in start-time order")
    return rows


def local_path(downloads: Path, row: dict) -> Path:
    return downloads / "cdf" / Path(row["key"]).name


def s3_etag(path: Path) -> tuple[str, str]:
    whole = hashlib.md5()
    parts = []
    with open(path, "rb") as f:
        while True:
            b = f.read(PART)
            if not b:
                break
            whole.update(b)
            parts.append(hashlib.md5(b).digest())
    return whole.hexdigest(), hashlib.md5(b"".join(parts)).hexdigest() + f"-{len(parts)}"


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
    if "MMS1_HPCA_BRST_L2_ION" not in titles:
        die(f"DataCite record titles {titles} do not name MMS1_HPCA_BRST_L2_ION")
    rights = [x.get("rightsIdentifier", "").lower() for x in d.get("rightsList", [])]
    if rights != ["cc0-1.0"]:
        die(f"DataCite rightsList is {rights}, expected ['cc0-1.0']")
    print("license ok: NASA CC0 sentence present; DataCite 10.48322/ek80-vc69 rights cc0-1.0")


# ----------------------------------------------------------------- validate
def first(attrs: dict, name: str):
    v = attrs.get(name)
    return v[0] if isinstance(v, list) and v else v


def _dt(stamp: str) -> datetime.datetime:
    return datetime.datetime.strptime(stamp, "%Y%m%d%H%M%S")


def open_checked(path: Path, start: str, flux_records: int) -> cdfread.CDF:
    """Parse and check identity and schema of one burst file."""
    cdf = cdfread.CDF(path.read_bytes())
    if not cdf.row_major:
        raise cdfread.CDFError("expected a row-major CDF (axis documentation depends on it)")
    g = cdf.global_attrs
    want = {
        "Logical_source": "mms1_hpca_brst_l2_ion",
        "Data_version": f"v{VERSION}",
        "Mission_group": "MMS",
        "Data_type": "brst_l2_ion",
        "Time_resolution": "0.625 seconds",
    }
    for k, v in want.items():
        if first(g, k) != v:
            raise cdfread.CDFError(f"global {k} = {first(g, k)!r}, expected {v!r}")
    lfid = str(first(g, "Logical_file_id"))
    m = re.fullmatch(r"mms1_hpca_brst_l2_ion_(\d{12}00)", lfid)
    # The file id carries the burst-segment time rounded to a whole minute
    # (usually the truncated start, e.g. 131903 -> 131900, but sometimes the
    # next minute, e.g. 105923 -> 110000); require it within 5 minutes.
    if not m or abs((_dt(m.group(1)) - _dt(start)).total_seconds()) > 300:
        raise cdfread.CDFError(f"global Logical_file_id = {lfid!r}, "
                               f"not within 5 min of start {start}")
    if not str(first(g, "Source_name")).startswith("MMS1>"):
        raise cdfread.CDFError(f"Source_name {first(g, 'Source_name')!r}")
    if not str(first(g, "Descriptor")).startswith("HPCA>"):
        raise cdfread.CDFError(f"Descriptor {first(g, 'Descriptor')!r}")
    for name in (VAR, QUALITY_VAR, MODE_VAR, SWEEP_VAR, ENERGY_VAR, "Epoch") + DECIM_VARS:
        if name not in cdf.zvars:
            raise cdfread.CDFError(f"variable {name} missing")
    v = cdf.zvars[VAR]
    if v.data_type != 22 or v.dims != DIMS or not all(v.dim_varys) \
            or v.num_elems != 1 or not v.record_varying:
        raise cdfread.CDFError(f"{VAR}: dtype {v.data_type} dims {v.dims} varys {v.dim_varys}")
    if not v.compressed or cdf.compression(VAR)[0] != cdfread.CPR_GZIP:
        raise cdfread.CDFError(f"{VAR}: not GZIP-compressed")
    if v.max_rec + 1 != flux_records:
        raise cdfread.CDFError(f"{VAR}: {v.max_rec + 1} records, pinned {flux_records}")
    for name, dt in ((QUALITY_VAR, 12), (MODE_VAR, 11), (SWEEP_VAR, 11), ("Epoch", 33)) \
            + tuple((d, 12) for d in DECIM_VARS):
        z = cdf.zvars[name]
        if z.data_type != dt or z.dims != [] or z.max_rec != v.max_rec:
            raise cdfread.CDFError(f"{name}: dtype {z.data_type} dims {z.dims} "
                                   f"records {z.max_rec + 1} (flux {v.max_rec + 1})")
    e = cdf.zvars[ENERGY_VAR]
    if e.data_type != 21 or e.dims != [63] or e.max_rec != 0:
        raise cdfread.CDFError(f"{ENERGY_VAR}: dtype {e.data_type} dims {e.dims} maxrec {e.max_rec}")
    a = cdf.var_attrs[VAR]
    for k, val in (("UNITS", "1/(cm^2 s sr eV)"), ("DEPEND_0", "Epoch"),
                   ("DEPEND_1", "mms1_hpca_polar_anode_number"), ("DEPEND_2", ENERGY_VAR)):
        if a.get(k) != val:
            raise cdfread.CDFError(f"{VAR} {k} = {a.get(k)!r}, expected {val!r}")
    for k, val in (("FILLVAL", FILL), ("VALIDMIN", VALIDMIN), ("VALIDMAX", VALIDMAX)):
        got = a.get(k)
        if not isinstance(got, list) or len(got) != 1 or got[0] != val:
            raise cdfread.CDFError(f"{VAR} {k} = {got!r}, expected [{val!r}]")
    return cdf


def energy_ok(cdf: cdfread.CDF) -> bool:
    return hashlib.sha256(cdf.read_raw(ENERGY_VAR)).hexdigest() == ENERGY_SHA256


def scalars(cdf: cdfread.CDF, name: str) -> tuple:
    z = cdf.zvars[name]
    raw = cdf.read_raw(name)
    ch = cdfread.DATA_TYPES[z.data_type][0]
    return struct.unpack(f"<{len(raw) // z.item_size}{ch}", raw)


def record_config(cdf: cdfread.CDF) -> list[bool]:
    """True for records in the kept configuration (quality, mode, sweep,
    no decimation)."""
    q, m, s = scalars(cdf, QUALITY_VAR), scalars(cdf, MODE_VAR), scalars(cdf, SWEEP_VAR)
    dec = [scalars(cdf, d) for d in DECIM_VARS]
    return [q[i] == KEEP_QUALITY and m[i] == KEEP_MODE and s[i] == KEEP_SWEEP
            and all(d[i] == 1 for d in dec) for i in range(len(q))]


def cmd_validate(path: str, start: str, flux_records: str) -> None:
    p = Path(path)
    try:
        cdf = open_checked(p, start, int(flux_records))
        raw = cdf.read_raw(VAR)
        cfg = record_config(cdf)
        eok = energy_ok(cdf)
    except cdfread.CDFError as exc:
        die(f"{p.name}: {exc}")
    st = analyse(raw, cfg)
    print(f"ok {p.name}: records={st['records']} kept={st['kept_records']} "
          f"zero_fraction={st['zero_fraction']:.4f} energy_table_ok={eok}")


# --------------------------------------------------------------------- core
def analyse(raw: bytes, config_ok: list[bool]) -> dict:
    """Apply the missing-value policy to the stored float64 bytes of one file.

    A record is dropped whole if it is outside the kept configuration, if it
    contains FILLVAL, or if any value is non-finite or outside
    [VALIDMIN, VALIDMAX]. Returns kept bytes and statistics."""
    if len(raw) % RECORD_BYTES:
        die("decoded length is not a whole number of records")
    nrec = len(raw) // RECORD_BYTES
    if len(config_ok) != nrec:
        die(f"{len(config_ok)} configuration entries for {nrec} records")
    arr = array.array("d")
    arr.frombytes(raw)
    if sys.byteorder != "little":
        arr.byteswap()
    keep = bytearray()
    kept = array.array("d")
    drop = {"config": 0, "fill": 0, "invalid": 0}
    fill_values = 0
    for r in range(nrec):
        seg = arr[r * RECORD_VALUES:(r + 1) * RECORD_VALUES]
        if not config_ok[r]:
            drop["config"] += 1
            continue
        nfill = seg.count(FILL)
        if nfill:
            drop["fill"] += 1
            fill_values += nfill
            continue
        if not math.isfinite(sum(seg)) or min(seg) < VALIDMIN or max(seg) > VALIDMAX:
            drop["invalid"] += 1
            continue
        keep += raw[r * RECORD_BYTES:(r + 1) * RECORD_BYTES]
        kept.extend(seg)
    n = len(kept)
    zeros = kept.count(0.0)
    pos = [x for x in kept if x > 0.0]
    return {
        "records": nrec,
        "kept_records": n // RECORD_VALUES,
        "dropped_config_records": drop["config"],
        "dropped_fill_records": drop["fill"],
        "dropped_invalid_records": drop["invalid"],
        "fill_values": fill_values,
        "value_count": n,
        "zero_count": zeros,
        "zero_fraction": zeros / n if n else 1.0,
        "distinct_nonzero": len(set(pos)),
        "min": min(kept) if n else None,
        "max": max(kept) if n else None,
        "min_positive": min(pos) if pos else None,
        "bytes": bytes(keep),
    }


def skip_reason(st: dict, energy_table_ok: bool) -> str | None:
    if not energy_table_ok:
        return "energy table differs from the pinned 63-step table"
    if st["kept_records"] == 0:
        return "no record survives the configuration/fill/validity policy"
    if st["zero_fraction"] > MAX_ZERO_FRACTION:
        return f"zero fraction {st['zero_fraction']:.4f} > {MAX_ZERO_FRACTION}"
    if st["distinct_nonzero"] < MIN_DISTINCT_NONZERO:
        return f"only {st['distinct_nonzero']} distinct nonzero values"
    return None


def sample_rel(row: dict) -> str:
    return f"samples/{DATASET_ID}/{SERIES_ID}/mms1_hpca_hplus_flux_{row['start']}_v{VERSION}.bin"


def cmd_build(downloads: Path, recipe_dir: Path, data_root: Path) -> None:
    rows = load_sources(recipe_dir)
    idx_dir = data_root / "index" / DATASET_ID
    filt_dir = data_root / "filtered" / DATASET_ID
    for d in (idx_dir, filt_dir):
        d.mkdir(parents=True, exist_ok=True)
    series_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    if series_dir.exists():
        for p in sorted(series_dir.rglob("*")):
            if p.is_file():
                p.unlink()
    index_rows, skipped = [], []
    keys = ("records", "kept_records", "dropped_config_records", "dropped_fill_records",
            "dropped_invalid_records", "fill_values", "value_count", "zero_count")
    tot = {k: 0 for k in keys}
    emitted = {k: 0 for k in ("value_count", "zero_count", "kept_records")}
    for row in rows:
        p = local_path(downloads, row)
        if not p.is_file() or p.stat().st_size != row["size_bytes"]:
            die(f"missing or wrong-size local file {p}; run download.sh")
        try:
            cdf = open_checked(p, row["start"], row["flux_records"])
            raw = cdf.read_raw(VAR)
            cfg = record_config(cdf)
            eok = energy_ok(cdf)
        except cdfread.CDFError as exc:
            die(f"{p.name}: {exc}")
        st = analyse(raw, cfg)
        for k in keys:
            tot[k] += st[k]
        why = skip_reason(st, eok)
        if why:
            skipped.append({"start": row["start"], "reason": why,
                            "zero_fraction": round(st["zero_fraction"], 6),
                            "kept_records": st["kept_records"]})
            print(f"skip {row['start']}: {why}")
            continue
        rel = sample_rel(row)
        out = data_root / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_suffix(".bin.part")
        tmp.write_bytes(st["bytes"])
        tmp.replace(out)
        for k in emitted:
            emitted[k] += st[k]
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "float",
            "bit_width": 64,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": len(st["bytes"]),
            "value_count": st["value_count"],
            "shape": [st["kept_records"], 16, 63],
            "axes": ["sweep_0p625s", "polar_anode_16", "energy_step_63"],
            "start": row["start"],
            "source_key": row["key"],
            "source_records": st["records"],
            "dropped_config_records": st["dropped_config_records"],
            "dropped_fill_records": st["dropped_fill_records"],
            "dropped_invalid_records": st["dropped_invalid_records"],
            "zero_count": st["zero_count"],
            "zero_fraction": round(st["zero_fraction"], 6),
            "distinct_nonzero": st["distinct_nonzero"],
            "min": st["min"],
            "max": st["max"],
            "min_positive": st["min_positive"],
        })
        print(f"wrote {rel} records={st['kept_records']}/{st['records']} "
              f"zero={st['zero_fraction']:.4f}")
    with open(idx_dir / "samples.jsonl", "w") as f:
        for r in index_rows:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    tot["files"] = len(rows)
    tot["sample_count"] = len(index_rows)
    tot["total_size_bytes"] = sum(r["sample_size_bytes"] for r in index_rows)
    tot["emitted_records"] = emitted["kept_records"]
    tot["emitted_values"] = emitted["value_count"]
    tot["emitted_zero_fraction"] = (emitted["zero_count"] / emitted["value_count"]
                                    if emitted["value_count"] else None)
    tot["skipped"] = skipped
    (filt_dir / "ingest_stats.json").write_text(json.dumps(tot, indent=2, sort_keys=True) + "\n")
    print(json.dumps({k: v for k, v in tot.items() if k != "skipped"}, sort_keys=True))
    if len(index_rows) < 5:
        die("fewer than 5 samples emitted")


def main() -> None:
    if len(sys.argv) == 4 and sys.argv[1] == "check-license":
        return cmd_check_license(sys.argv[2], sys.argv[3])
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
