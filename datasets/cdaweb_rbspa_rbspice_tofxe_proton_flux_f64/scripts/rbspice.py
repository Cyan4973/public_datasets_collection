#!/usr/bin/env python3
"""RBSP-A RBSPICE L2 TOFxEH FPDU recipe tool (pure stdlib).

  check-license <nasa_license.html> <datacite.json>
  etag-check <file> <etag>          S3 ETag (MD5, or multipart MD5 over 8 MiB)
  validate <file> <date> <fpdu_records>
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

DATASET_ID = "cdaweb_rbspa_rbspice_tofxe_proton_flux_f64"
SERIES_ID = "rbspice_tofxeh_fpdu_f64"
VAR = "FPDU"
DIMS = [6, 14]                      # row-major: (telescope, energy channel), channel fastest
RECORD_VALUES = 6 * 14
RECORD_BYTES = RECORD_VALUES * 8
CDF_DOUBLE, CDF_FLOAT, CDF_INT2, CDF_UINT4, CDF_TT2000 = 45, 21, 2, 14, 33
FILL = -1e31
VALIDMIN, VALIDMAX = 0.0, 6.0e6      # VALIDMAX is checked as an attribute only (see README)
UNITS = "Counts/(MeV-cm^2-s-sr)"
# Instrument configuration of the selected window (2014-11 .. 2015-08):
# 12 of the 36 spin sectors (every third), accumulation 0.430-0.460 s, and the
# 6 x 14 FPDU_Energy table 0.0447 .. 0.5976 MeV (same for all telescopes).
SECTORS = frozenset(range(0, 36, 3))
DUR_MIN, DUR_MAX = 0.430, 0.460
ENERGY_SHA256 = "a097daba1dd0679f1e55bd7abf258a1a5af19344d4c9ef15729a4877c6657e77"
TEXT_PREFIX = ("RBSP RBSPICE TOF x Energy Hydrogen Rates converted into units of physical "
               "intensity")
MAX_ZERO_FRACTION = 0.80
MAX_ALLZERO_RECORD_FRACTION = 0.20
MIN_DISTINCT_NONZERO = 1000
EPOCH_SLACK_S = 300
PART = 8 * 1024 * 1024
SOURCES_HEADER = ["date", "key", "size_bytes", "etag", "last_modified", "fpdu_records"]
KEY_RE = re.compile(r"^spdf/cdaweb/data/rbsp/rbspa/l2/rbspice/tofxeh/(\d{4})/"
                    r"rbsp-a-rbspice_lev-2_tofxeh_(\d{8})_v(1\.2\.9-\d\d)\.cdf$")
J2000_UTC = datetime.datetime(2000, 1, 1, 11, 58, 55, 816000)  # TT2000 zero, as UTC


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
        if not m or m.group(2) != r["date"] or m.group(1) != r["date"][:4]:
            die(f"bad sources.tsv row {ln!r}")
        r["version"] = m.group(3)
        r["size_bytes"] = int(r["size_bytes"])
        r["fpdu_records"] = int(r["fpdu_records"])
        rows.append(r)
    if len({r["date"] for r in rows}) != len(rows):
        die("duplicate dates in sources.tsv")
    if [r["date"] for r in rows] != sorted(r["date"] for r in rows):
        die("sources.tsv not in date order")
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
    want = "Van Allen Probe A RBSPICE TOF x Energy Hydrogen Rates converted Level-2 data"
    if want not in titles:
        die(f"DataCite record titles {titles} do not name {want!r}")
    ids = [x.get("identifier", "") for x in d.get("identifiers", [])]
    if "spase://NASA/NumericalData/RBSP/A/RBSPICE/L2/TOFXEH" not in ids:
        die(f"DataCite identifiers {ids} lack the RBSP-A RBSPICE L2 TOFXEH SPASE id")
    rights = [x.get("rightsIdentifier", "").lower() for x in d.get("rightsList", [])]
    if rights != ["cc0-1.0"]:
        die(f"DataCite rightsList is {rights}, expected ['cc0-1.0']")
    print("license ok: NASA CC0 sentence present; DataCite 10.48322/ydv2-ch72 rights cc0-1.0")


# ----------------------------------------------------------------- validate
def first(attrs: dict, name: str):
    v = attrs.get(name)
    return v[0] if isinstance(v, list) and v else v


def native(cdf: cdfread.CDF, name: str, code: str) -> array.array:
    """Decoded values of a zVariable as a native-order array."""
    a = array.array(code)
    if a.itemsize != cdfread.DATA_TYPES[cdf.zvars[name].data_type][1]:
        raise cdfread.CDFError(f"{name}: array code {code} has wrong item size")
    a.frombytes(cdf.read_raw(name))
    if cdf.endian != (">" if sys.byteorder == "big" else "<"):
        a.byteswap()
    return a


def open_checked(path: Path, date: str, fpdu_records: int) -> cdfread.CDF:
    """Parse one daily file and check identity, schema and the instrument
    configuration (sectors, accumulation time, energy table, epoch range)."""
    cdf = cdfread.CDF(path.read_bytes())
    if not cdf.row_major:
        raise cdfread.CDFError("expected a row-major CDF (axis documentation depends on it)")
    if cdf.encoding != cdfread.NETWORK or not cdf.has_md5:
        raise cdfread.CDFError(f"expected NETWORK encoding with MD5 trailer "
                               f"(encoding {cdf.encoding}, md5 {cdf.has_md5})")
    g = cdf.global_attrs
    if not str(first(g, "TEXT")).startswith(TEXT_PREFIX):
        raise cdfread.CDFError(f"global TEXT {str(first(g, 'TEXT'))[:80]!r}")
    for k, v in (("Logical_source_description", "RBSP_H0_RBSPICE_TOFxE_H"),
                 ("Mission_group", "RBSP")):
        if first(g, k) != v:
            raise cdfread.CDFError(f"global {k} = {first(g, k)!r}, expected {v!r}")
    if not str(first(g, "Descriptor")).startswith("RBSPICE>"):
        raise cdfread.CDFError(f"Descriptor {first(g, 'Descriptor')!r}")
    for name in (VAR, "Epoch", "Duration", "Sector", "FPDU_Quality", "FPDU_Energy"):
        if name not in cdf.zvars:
            raise cdfread.CDFError(f"variable {name} missing")
    v = cdf.zvars[VAR]
    if v.data_type != CDF_DOUBLE or v.dims != DIMS or not all(v.dim_varys) \
            or v.num_elems != 1 or not v.record_varying:
        raise cdfread.CDFError(f"{VAR}: dtype {v.data_type} dims {v.dims} varys {v.dim_varys}")
    if not v.compressed or cdf.compression(VAR)[0] != cdfread.CPR_GZIP:
        raise cdfread.CDFError(f"{VAR}: not GZIP-compressed")
    if v.max_rec + 1 != fpdu_records:
        raise cdfread.CDFError(f"{VAR}: {v.max_rec + 1} records, pinned {fpdu_records}")
    for name, dt, dims in (("Epoch", CDF_TT2000, []), ("Duration", CDF_DOUBLE, []),
                           ("Sector", CDF_UINT4, []), ("FPDU_Quality", CDF_INT2, DIMS)):
        z = cdf.zvars[name]
        if z.data_type != dt or z.dims != dims or z.max_rec != v.max_rec:
            raise cdfread.CDFError(f"{name}: dtype {z.data_type} dims {z.dims} "
                                   f"records {z.max_rec + 1} (FPDU {v.max_rec + 1})")
    e = cdf.zvars["FPDU_Energy"]
    if e.data_type != CDF_FLOAT or e.dims != DIMS or e.max_rec != 0:
        raise cdfread.CDFError(f"FPDU_Energy: dtype {e.data_type} dims {e.dims} maxrec {e.max_rec}")
    a = cdf.var_attrs[VAR]
    for k, val in (("UNITS", UNITS), ("DEPEND_0", "Epoch"), ("DEPEND_1", "Telescope"),
                   ("DEPEND_2", "Channel")):
        if a.get(k) != val:
            raise cdfread.CDFError(f"{VAR} {k} = {a.get(k)!r}, expected {val!r}")
    for k, val in (("FILLVAL", FILL), ("VALIDMIN", VALIDMIN), ("VALIDMAX", VALIDMAX)):
        got = a.get(k)
        if not isinstance(got, list) or len(got) != 1 or got[0] != val:
            raise cdfread.CDFError(f"{VAR} {k} = {got!r}, expected [{val!r}]")
    # Instrument configuration: every record.
    if hashlib.sha256(cdf.read_raw("FPDU_Energy")).hexdigest() != ENERGY_SHA256:
        raise cdfread.CDFError("FPDU_Energy differs from the pinned 6 x 14 table")
    sec = native(cdf, "Sector", "I")
    if set(sec) != SECTORS:
        raise cdfread.CDFError(f"Sector values {sorted(set(sec))} are not the 12-sector set")
    dur = native(cdf, "Duration", "d")
    if not (min(dur) >= DUR_MIN and max(dur) <= DUR_MAX):
        raise cdfread.CDFError(f"Duration {min(dur)}..{max(dur)} outside [{DUR_MIN}, {DUR_MAX}]")
    ep = native(cdf, "Epoch", "q")
    day0 = datetime.datetime.strptime(date, "%Y%m%d")
    lo = (day0 - J2000_UTC).total_seconds() - EPOCH_SLACK_S
    hi = lo + 86400 + 2 * EPOCH_SLACK_S
    if not (lo <= ep[0] / 1e9 <= hi and lo <= ep[-1] / 1e9 <= hi):
        raise cdfread.CDFError(f"Epoch range {ep[0]}..{ep[-1]} not on {date}")
    return cdf


def read_inputs(cdf: cdfread.CDF) -> tuple[bytes, array.array]:
    """(FPDU stored big-endian bytes, FPDU_Quality native int16 array)."""
    return cdf.read_raw(VAR), native(cdf, "FPDU_Quality", "h")


def cmd_validate(path: str, date: str, fpdu_records: str) -> None:
    p = Path(path)
    try:
        cdf = open_checked(p, date, int(fpdu_records))
        raw, qual = read_inputs(cdf)
    except cdfread.CDFError as exc:
        die(f"{p.name}: {exc}")
    st = analyse(raw, qual)
    print(f"ok {p.name}: records={st['records']} kept={st['kept_records']} "
          f"zero_fraction={st['zero_fraction']:.4f} "
          f"allzero_records={st['allzero_record_fraction']:.4f}")


# --------------------------------------------------------------------- core
def finite_nonneg(vals) -> bool:
    """True if every value is finite and >= 0 (VALIDMIN); NaN fails every
    comparison, -0.0 passes as zero."""
    return all(VALIDMIN <= x < math.inf for x in vals)


def analyse(raw_be: bytes, quality: array.array) -> dict:
    """Apply the missing-value policy to the stored big-endian float64 FPDU
    bytes of one day.

    A record (6 x 14 block) is dropped whole if it contains FILLVAL, a NaN,
    an infinity or a negative value (-0.0 counts as zero and is kept), or if
    any of its 84 FPDU_Quality flags is non-zero. Kept records are emitted
    little-endian with unchanged IEEE-754 bit patterns."""
    if len(raw_be) % RECORD_BYTES:
        die("decoded length is not a whole number of records")
    nrec = len(raw_be) // RECORD_BYTES
    if len(quality) != nrec * RECORD_VALUES:
        die(f"{len(quality)} quality flags for {nrec} records")
    arr = array.array("d")
    arr.frombytes(raw_be)
    if sys.byteorder == "little":
        arr.byteswap()                       # big-endian stored -> native
    drop = {"fill": 0, "invalid": 0, "quality": 0}
    fill_values = 0
    keep_idx: list[int] = []
    clean = (arr.count(FILL) == 0 and quality.count(0) == len(quality)
             and finite_nonneg(arr))
    if clean:
        keep_idx = list(range(nrec))
    else:
        for r in range(nrec):
            seg = arr[r * RECORD_VALUES:(r + 1) * RECORD_VALUES]
            nfill = seg.count(FILL)
            if nfill:
                drop["fill"] += 1
                fill_values += nfill
                continue
            if not finite_nonneg(seg):
                drop["invalid"] += 1
                continue
            q = quality[r * RECORD_VALUES:(r + 1) * RECORD_VALUES]
            if q.count(0) != RECORD_VALUES:
                drop["quality"] += 1
                continue
            keep_idx.append(r)
    if len(keep_idx) == nrec:
        kept = arr
    else:
        kept = array.array("d")
        for r in keep_idx:
            kept.extend(arr[r * RECORD_VALUES:(r + 1) * RECORD_VALUES])
    n = len(kept)
    zeros = kept.count(0.0)
    allzero = sum(1 for r in range(n // RECORD_VALUES)
                  if kept[r * RECORD_VALUES:(r + 1) * RECORD_VALUES].count(0.0) == RECORD_VALUES)
    pos = set(x for x in kept if x > 0.0)
    posl = [x for x in pos if x < 3.0e38]
    f32 = array.array("f", posl)
    f32_exact = sum(1 for x, y in zip(posl, f32) if x == y)
    out = array.array("d", kept)
    if sys.byteorder == "big":
        out.byteswap()
    return {
        "records": nrec,
        "kept_records": n // RECORD_VALUES,
        "dropped_fill_records": drop["fill"],
        "dropped_invalid_records": drop["invalid"],
        "dropped_quality_records": drop["quality"],
        "fill_values": fill_values,
        "value_count": n,
        "zero_count": zeros,
        "zero_fraction": zeros / n if n else 1.0,
        "allzero_records": allzero,
        "allzero_record_fraction": allzero / (n // RECORD_VALUES) if n else 1.0,
        "distinct_nonzero": len(pos),
        "f32_exact_distinct_nonzero": f32_exact,
        "min": min(kept) if n else None,
        "max": max(kept) if n else None,
        "min_positive": min(pos) if pos else None,
        "bytes": out.tobytes(),
    }


def skip_reason(st: dict) -> str | None:
    if st["kept_records"] == 0:
        return "no record survives the fill/validity/quality policy"
    if st["allzero_record_fraction"] > MAX_ALLZERO_RECORD_FRACTION:
        return (f"all-zero record fraction {st['allzero_record_fraction']:.4f} > "
                f"{MAX_ALLZERO_RECORD_FRACTION}")
    if st["zero_fraction"] > MAX_ZERO_FRACTION:
        return f"zero fraction {st['zero_fraction']:.4f} > {MAX_ZERO_FRACTION}"
    if st["distinct_nonzero"] < MIN_DISTINCT_NONZERO:
        return f"only {st['distinct_nonzero']} distinct nonzero values"
    return None


def sample_rel(row: dict) -> str:
    return (f"samples/{DATASET_ID}/{SERIES_ID}/"
            f"rbspa_rbspice_tofxeh_fpdu_{row['date']}_v{row['version']}.bin")


INDEX_STATS = ("dropped_fill_records", "dropped_invalid_records", "dropped_quality_records",
               "zero_count", "allzero_records", "distinct_nonzero",
               "f32_exact_distinct_nonzero", "min", "max", "min_positive")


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
    keys = ("records", "kept_records", "dropped_fill_records", "dropped_invalid_records",
            "dropped_quality_records", "fill_values", "value_count", "zero_count")
    tot = {k: 0 for k in keys}
    emitted = {k: 0 for k in ("value_count", "zero_count", "kept_records")}
    for row in rows:
        p = local_path(downloads, row)
        if not p.is_file() or p.stat().st_size != row["size_bytes"]:
            die(f"missing or wrong-size local file {p}; run download.sh")
        try:
            cdf = open_checked(p, row["date"], row["fpdu_records"])
            raw, qual = read_inputs(cdf)
        except cdfread.CDFError as exc:
            die(f"{p.name}: {exc}")
        del cdf
        st = analyse(raw, qual)
        for k in keys:
            tot[k] += st[k]
        why = skip_reason(st)
        if why:
            skipped.append({"date": row["date"], "reason": why,
                            "zero_fraction": round(st["zero_fraction"], 6),
                            "allzero_record_fraction": round(st["allzero_record_fraction"], 6),
                            "kept_records": st["kept_records"]})
            print(f"skip {row['date']}: {why}")
            continue
        rel = sample_rel(row)
        out = data_root / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_suffix(".bin.part")
        tmp.write_bytes(st["bytes"])
        tmp.replace(out)
        for k in emitted:
            emitted[k] += st[k]
        r = {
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
            "shape": [st["kept_records"], 6, 14],
            "axes": ["record_sector_accumulation", "telescope_6", "energy_channel_14"],
            "date": row["date"],
            "source_key": row["key"],
            "source_records": st["records"],
            "zero_fraction": round(st["zero_fraction"], 6),
        }
        for k in INDEX_STATS:
            r[k] = st[k]
        index_rows.append(r)
        print(f"wrote {rel} records={st['kept_records']}/{st['records']} "
              f"zero={st['zero_fraction']:.4f} allzero_rec={st['allzero_record_fraction']:.4f} "
              f"f32_exact={st['f32_exact_distinct_nonzero']}/{st['distinct_nonzero']}")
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
