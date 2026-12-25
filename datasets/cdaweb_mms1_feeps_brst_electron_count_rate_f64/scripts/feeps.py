#!/usr/bin/env python3
"""MMS1 FEEPS burst L2 electron count rates (Phase 1, v7.1.1) -> raw float64 samples.

Subcommands:
  check-license DIR       validate the NASA Science Data license page and the
                          product's DataCite record (10.48322/9h93-nj07)
  s3-etag FILE ETAG       check a local file against an S3 ETag (single-part MD5,
                          or multipart MD5-of-MD5s over 8 MiB parts "<md5>-<N>")
  validate FILE START     integrity (CDF MD5 trailer), identity and schema check
                          plus a full decode of one downloaded burst file
  build                   emit samples, index and ingest stats

One sample = one burst CDF: the 18 electron count_rate zVariables
mms1_epd_feeps_brst_l2_electron_{top,bottom}_count_rate_sensorid_{1,2,3,4,5,9,10,11,12}
(CDF_DOUBLE [16] per record, counts/s) concatenated sensor-major in stored
variable order (top 1..12, then bottom 1..12), each block holding the kept
records in stored order with the 16 energy channels fastest.  Values are the
stored IEEE-754 binary64 bit patterns, unchanged.

Record policy (identical in verify_samples.py): record r is dropped from all 18
sensors when epoch[r] equals the epoch FILLVAL (epoch_fill), else when any of
its 288 count_rate values equals FILLVAL -1e31 (count_rate_fill), else when any
is NaN, infinite or negative (count_rate_invalid).  File policy: a burst yields
no sample when fewer than MIN_RECORDS records survive (too_few_records), when
>= 80% of its kept values are exact 0.0 (zero_fraction_ge_0.80) or when it has
fewer than MIN_DISTINCT distinct values (too_few_distinct_values).  Nothing is
substituted, sorted or interpolated.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import math
import re
import struct
import sys
from collections import Counter
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import cdf3  # noqa: E402

DATASET_ID = "cdaweb_mms1_feeps_brst_electron_count_rate_f64"
SERIES_ID = "feeps_electron_count_rate_f64"
VERSION = "7.1.1"
SENSOR_IDS = (1, 2, 3, 4, 5, 9, 10, 11, 12)
PREFIX = "mms1_epd_feeps_brst_l2_electron"
RATE_VARS = tuple(f"{PREFIX}_{side}_count_rate_sensorid_{s}" for side in ("top", "bottom") for s in SENSOR_IDS)
QUAL_VARS = tuple(f"{PREFIX}_{side}_quality_indicator_sensorid_{s}" for side in ("top", "bottom") for s in SENSOR_IDS)
NCH = 16
NSENS = len(RATE_VARS)
RATE_FILL = -1e31
EPOCH_FILL = -(1 << 63)
MIN_RECORDS = 100
MIN_DISTINCT = 100
ZERO_SKIP = 0.80
MAX_EPOCH_OFFSET_S = 300.0  # identity sanity only; bytes are pinned by size+ETag+MD5 trailer (20151122011728 starts 5.5 s late)
LEAP_SECONDS_SINCE_J2000 = 4  # 2005-12-31, 2008-12-31, 2012-06-30, 2015-06-30 (valid 2015-07..2016-12)
J2000_UTC = dt.datetime(2000, 1, 1, 11, 58, 55, 816000)
DOI = "10.48322/9h93-nj07"
NASA_CC0_SENTENCE = ("Unless the data file is marked with a restrictive notice or license, data that is "
                     "provided from a NASA-led mission including observations, engineering, calibration, "
                     "and auxiliary data are licensed as")
REASONS = ("epoch_fill", "count_rate_fill", "count_rate_invalid")
CDAWEB = "https://cdaweb.gsfc.nasa.gov/pub/data/"
S3_PREFIX = "spdf/cdaweb/data/"


class RecipeError(Exception):
    pass


# ---------------------------------------------------------------- license
def check_license(lic_dir: Path) -> None:
    path = lic_dir / f"datacite_{DOI.replace('/', '_')}.json"
    try:
        attrs = json.loads(path.read_text(encoding="utf-8"))["data"]["attributes"]
    except (OSError, ValueError, KeyError) as exc:
        raise RecipeError(f"{path.name}: not a DataCite record ({exc})") from exc
    if attrs.get("doi", "").lower() != DOI:
        raise RecipeError(f"{path.name}: DOI {attrs.get('doi')} != {DOI}")
    titles = [t.get("title", "") for t in attrs.get("titles", [])]
    if "MMS1_FEEPS_BRST_L2_ELECTRON" not in titles:
        raise RecipeError(f"{path.name}: titles {titles} lack MMS1_FEEPS_BRST_L2_ELECTRON")
    rights = attrs.get("rightsList") or []
    if not rights or any((r.get("rightsIdentifier") or "").lower() != "cc0-1.0" for r in rights):
        raise RecipeError(f"{path.name}: rightsList is not exactly cc0-1.0: {rights}")
    print(f"license ok: {DOI} {titles} rights=CC0-1.0")
    page = (lic_dir / "nasa_science_data_license.html").read_text(encoding="utf-8", errors="replace")
    if NASA_CC0_SENTENCE not in re.sub(r"\s+", " ", page) or "Creative Commons Zero" not in page:
        raise RecipeError("NASA Science Data license page lost the CC0 sentence for NASA-led missions")
    print("license ok: NASA Science Data license page (CC0 for NASA-led missions)")


def s3_etag_ok(path: Path, etag: str) -> bool:
    etag = etag.strip('"')
    if "-" not in etag:
        h = hashlib.md5()
        with open(path, "rb") as fh:
            for blk in iter(lambda: fh.read(1 << 22), b""):
                h.update(blk)
        return h.hexdigest() == etag
    want, parts = etag.split("-")
    digests = b""
    n = 0
    with open(path, "rb") as fh:
        for blk in iter(lambda: fh.read(8 * 1024 * 1024), b""):
            digests += hashlib.md5(blk).digest()
            n += 1
    return n == int(parts) and hashlib.md5(digests).hexdigest() == want


# ---------------------------------------------------------------- decode
def _gattr(cdf: cdf3.CDF, name: str) -> str:
    vals = cdf.global_attributes.get(name)
    if not vals or not isinstance(vals[0], str):
        raise RecipeError(f"global attribute {name} missing")
    return vals[0]


def check_md5_trailer(raw: bytes, cdf: cdf3.CDF) -> None:
    """The CDR checksum flag (bit 2) with MD5 method (bit 3) appends md5(file[:eof])."""
    if cdf.cdr_flags & 0b1100 != 0b1100:
        raise RecipeError(f"CDR flags {cdf.cdr_flags:#x}: MD5 checksum not enabled")
    if len(raw) != cdf.eof + 16:
        raise RecipeError(f"file size {len(raw)} != GDR eof {cdf.eof} + 16-byte MD5 trailer")
    if hashlib.md5(raw[:cdf.eof]).digest() != raw[cdf.eof:]:
        raise RecipeError("CDF MD5 trailer does not match the file contents")


def tt2000_to_utc(ns: int) -> dt.datetime:
    return J2000_UTC + dt.timedelta(microseconds=ns // 1000 - LEAP_SECONDS_SINCE_J2000 * 1_000_000)


def structural_check(cdf: cdf3.CDF, start: str) -> int:
    expect = {
        "Logical_file_id": f"mms1_feeps_burst_level 2_{start[:8]}_v{VERSION}",
        "Data_version": "7.1",
        "Data_type": "Burst_Level 2",
        "Descriptor": "FEEPS",
        "Mission_group": "MMS",
        "Source_name": "mms1",
        "Data_Mode": "Burst",
    }
    for key, want in expect.items():
        got = _gattr(cdf, key)
        if got != want:
            raise RecipeError(f"global {key} = {got!r}, expected {want!r}")
    if cdf.encoding != 6:
        raise RecipeError(f"data encoding {cdf.encoding} is not IBMPC (6, little-endian)")
    e = cdf.variables.get("epoch")
    if e is None or e.data_type != 33 or e.dims or not e.record_varies or e.sparse_records:
        raise RecipeError("epoch missing or not a record-varying CDF_TIME_TT2000 scalar")
    if e.attributes.get("FILLVAL") != EPOCH_FILL:
        raise RecipeError("epoch FILLVAL changed")
    nrec = e.max_rec + 1
    if nrec < 1:
        raise RecipeError("no records")
    nums = []
    for name in RATE_VARS:
        v = cdf.variables.get(name)
        if v is None:
            raise RecipeError(f"zVariable {name} missing")
        if v.data_type != 45 or v.dims != [NCH] or v.dim_varys != [-1] or v.num_elems != 1:
            raise RecipeError(f"{name}: layout dt={v.data_type} dims={v.dims} varys={v.dim_varys}")
        if not v.record_varies or v.sparse_records or v.max_rec + 1 != nrec:
            raise RecipeError(f"{name}: flags={v.flags} sparse={v.sparse_records} records={v.max_rec + 1}/{nrec}")
        a = v.attributes
        if a.get("FILLVAL") != RATE_FILL or a.get("UNITS") != "counts/s" or a.get("DEPEND_0") != "epoch":
            raise RecipeError(f"{name}: FILLVAL/UNITS/DEPEND_0 = {a.get('FILLVAL')}/{a.get('UNITS')}/{a.get('DEPEND_0')}")
        nums.append(v.num)
    if nums != sorted(nums):
        raise RecipeError("count_rate variables are not stored in the expected sensor order")
    for name in QUAL_VARS:
        q = cdf.variables.get(name)
        if q is None or q.data_type != 4 or q.dims or q.max_rec + 1 != nrec:
            raise RecipeError(f"{name}: missing or not a CDF_INT4 scalar with {nrec} records")
    return nrec


def record_drops(epochs: tuple, blocks: list[tuple]) -> dict[int, str]:
    """Return {record index: reason}; blocks are the 18 decoded float tuples."""
    drops: dict[int, str] = {}
    for r, t in enumerate(epochs):
        if t == EPOCH_FILL:
            drops[r] = "epoch_fill"
    for vals in blocks:
        for i, x in enumerate(vals):
            if x == RATE_FILL:
                reason = "count_rate_fill"
            elif x != x or x < 0 or math.isinf(x):
                reason = "count_rate_invalid"
            else:
                continue
            r = i // NCH
            prev = drops.get(r)
            if prev is None or REASONS.index(reason) < REASONS.index(prev):
                drops[r] = reason
    return drops


def decode_file(raw: bytes, start: str) -> tuple[bytes | None, dict]:
    cdf = cdf3.CDF(raw)
    check_md5_trailer(raw, cdf)
    nrec = structural_check(cdf, start)
    epochs, _ = cdf.read_values("epoch")
    t0 = tt2000_to_utc(epochs[0]) if epochs[0] != EPOCH_FILL else None
    want0 = dt.datetime.strptime(start, "%Y%m%d%H%M%S")
    if t0 is None or abs((t0 - want0).total_seconds()) > MAX_EPOCH_OFFSET_S:
        raise RecipeError(f"first epoch {t0} is not within {MAX_EPOCH_OFFSET_S} s of the file start {want0}")
    raws, blocks = [], []
    leaf = Counter()
    for name in RATE_VARS:
        rb, st = cdf.read_records(name)
        if len(rb) != nrec * NCH * 8:
            raise RecipeError(f"{name}: decoded {len(rb)} bytes, expected {nrec * NCH * 8}")
        leaf["vvr"] += st["vvr_blocks"]
        leaf["cvvr"] += st["cvvr_blocks"]
        raws.append(rb)
        blocks.append(struct.unpack(f"<{nrec * NCH}d", rb))
    drops = record_drops(epochs, blocks)
    keep = [r for r in range(nrec) if r not in drops]
    rec_bytes = NCH * 8
    if drops:
        out = b"".join(rb[r * rec_bytes:(r + 1) * rec_bytes] for rb in raws for r in keep)
    else:
        out = b"".join(raws)
    qual = Counter()
    for name in QUAL_VARS:
        qv, _ = cdf.read_values(name)
        qual.update(qv[r] for r in keep)
    stats = {
        "records_in_file": nrec,
        "records_kept": len(keep),
        "records_dropped": {k: sum(1 for v in drops.values() if v == k) for k in REASONS},
        "vvr_blocks": leaf["vvr"],
        "cvvr_blocks": leaf["cvvr"],
        "epoch_first_tt2000_ns": epochs[0],
        "epoch_last_tt2000_ns": epochs[-1],
        "epoch_nonincreasing_steps": sum(1 for a, b in zip(epochs, epochs[1:]) if b <= a),
        "quality_indicator_kept_histogram": {str(k): qual[k] for k in sorted(qual)},
    }
    vals = struct.unpack(f"<{len(out) // 8}d", out)
    stats.update(value_stats(vals))
    reason = None
    if len(keep) < MIN_RECORDS:
        reason = "too_few_records"
    elif stats["zero_fraction"] >= ZERO_SKIP:
        reason = "zero_fraction_ge_0.80"
    elif stats["distinct_values"] < MIN_DISTINCT:
        reason = "too_few_distinct_values"
    stats["skip_reason"] = reason
    return (None if reason else out), stats


def value_stats(vals: tuple) -> dict:
    n = len(vals)
    if n == 0:
        return {"value_count": 0, "zero_fraction": 1.0, "distinct_values": 0}
    zeros = sum(1 for x in vals if x == 0.0)
    pos = [x for x in vals if x > 0.0]
    distinct = len(set(vals))
    f32_exact_nonzero = sum(1 for x in pos if struct.unpack("<f", struct.pack("<f", x))[0] == x)
    return {
        "value_count": n,
        "min": min(vals),
        "max": max(vals),
        "min_positive": min(pos) if pos else None,
        "distinct_values": distinct,
        "zero_fraction": round(zeros / n, 6),
        "float32_exact_nonzero": f32_exact_nonzero,
        "mean": round(sum(vals) / n, 6),
    }


# ---------------------------------------------------------------- build
def read_sources(recipe_dir: Path) -> list[dict]:
    lines = (recipe_dir / "sources.tsv").read_text().splitlines()
    head = lines[0].split("\t")
    rows = [dict(zip(head, ln.split("\t"))) for ln in lines[1:] if ln.strip()]
    for r in rows:
        r["size"] = int(r["size"])
        r["file"] = r["key"].rsplit("/", 1)[1]
        r["url"] = CDAWEB + r["key"][len(S3_PREFIX):]
    return rows


def sample_rel(start: str) -> str:
    return f"samples/{DATASET_ID}/{SERIES_ID}/mms1_feeps_brst_l2_electron_{start}_v{VERSION}_count_rate.f64le"


def build(downloads: Path, recipe_dir: Path, data_root: Path) -> None:
    rows = read_sources(recipe_dir)
    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    idx_dir = data_root / "index" / DATASET_ID
    flt_dir = data_root / "filtered" / DATASET_ID
    for d in (sample_dir, idx_dir, flt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for old in sample_dir.glob("*.f64le"):
        old.unlink()
    index, per_file = [], []
    for r in rows:
        path = downloads / "cdf" / r["file"]
        if path.stat().st_size != r["size"]:
            raise RecipeError(f"{r['file']}: size differs from the pinned size")
        raw = path.read_bytes()
        out, st = decode_file(raw, r["start"])
        source_md5 = hashlib.md5(raw).hexdigest()
        del raw
        st.update({"start": r["start"], "source_file": r["file"]})
        per_file.append(st)
        if out is None:
            print(f"{r['file']}: skipped ({st['skip_reason']}; zeros {st['zero_fraction']:.4f}, "
                  f"records {st['records_kept']})")
            continue
        rel = sample_rel(r["start"])
        (data_root / rel).write_bytes(out)
        row = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "float", "bit_width": 64, "float_format": "ieee754", "endianness": "little",
            "element_size_bytes": 8, "sample_size_bytes": len(out), "value_count": len(out) // 8,
            "records": st["records_kept"], "sensors": NSENS, "channels_per_record": NCH,
            "start": r["start"], "source_file": r["file"], "source_url": r["url"],
            "source_s3_etag": r["s3_etag"], "source_md5": source_md5,
            "sample_sha256": hashlib.sha256(out).hexdigest(),
        }
        for k in ("records_in_file", "records_dropped", "min", "max", "min_positive", "distinct_values",
                  "zero_fraction", "float32_exact_nonzero", "mean", "epoch_first_tt2000_ns",
                  "epoch_last_tt2000_ns", "epoch_nonincreasing_steps", "quality_indicator_kept_histogram"):
            row[k] = st[k]
        index.append(row)
        print(f"{r['file']}: {row['records']} records -> {row['value_count']} values, zeros "
              f"{st['zero_fraction']:.4f}, distinct {st['distinct_values']}, min>0 {st['min_positive']}, "
              f"max {st['max']}, drops {st['records_dropped']}")
    with open(idx_dir / "samples.jsonl", "w", encoding="utf-8") as fh:
        for row in index:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    total = sum(r["sample_size_bytes"] for r in index)
    summary = {
        "dataset_id": DATASET_ID, "files": len(rows), "samples": len(index), "total_bytes": total,
        "total_values": total // 8,
        "records_dropped": {k: sum(s["records_dropped"][k] for s in per_file) for k in REASONS},
        "skipped": {s["source_file"]: s["skip_reason"] for s in per_file if s["skip_reason"]},
        "skip_counts": dict(Counter(s["skip_reason"] for s in per_file if s["skip_reason"])),
        "per_file": per_file,
    }
    (flt_dir / "ingest_stats.json").write_text(json.dumps(summary, indent=1) + "\n")
    print(f"build: {len(index)} samples of {len(rows)} files, {total} bytes; record drops "
          f"{summary['records_dropped']}; skips {summary['skip_counts']}")
    if not index:
        raise RecipeError("no sample survived")
    if total > 1_000_000_000:
        raise RecipeError("primary output exceeds 1,000,000,000 bytes")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check-license").add_argument("dir", type=Path)
    e = sub.add_parser("s3-etag")
    e.add_argument("path", type=Path)
    e.add_argument("etag")
    v = sub.add_parser("validate")
    v.add_argument("file", type=Path)
    v.add_argument("start")
    b = sub.add_parser("build")
    for name in ("--downloads", "--recipe-dir", "--data-root"):
        b.add_argument(name, type=Path, required=True)
    a = ap.parse_args()
    try:
        if a.cmd == "check-license":
            check_license(a.dir)
        elif a.cmd == "s3-etag":
            if not s3_etag_ok(a.path, a.etag):
                print(f"ETag mismatch for {a.path}", file=sys.stderr)
                sys.exit(1)
        elif a.cmd == "validate":
            _out, st = decode_file(a.file.read_bytes(), a.start)
            print(f"valid: {a.file.name} records={st['records_in_file']} kept={st['records_kept']} "
                  f"drops={st['records_dropped']} zeros={st['zero_fraction']} skip={st['skip_reason']}")
        else:
            build(a.downloads, a.recipe_dir, a.data_root)
    except (RecipeError, cdf3.CDFError, OSError, struct.error) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
