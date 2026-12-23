#!/usr/bin/env python3
"""IMAP SWE L1A science -> per-day uint8 CEM-3 quasi-log electron count codes.

Subcommands (pure standard library):

* ``check-license FILE``   NASA Science Data license page must carry the CC0
  sentence for NASA-led mission data.
* ``check-spase FILE``     SPASE IMAP record must name IMAP and CC0-1.0.
* ``check-query FILE RECIPE_DIR``  the SDC query JSON must list every pinned
  file_path with ``released: true`` (and the same version / start_date).
* ``md5 FILE HEX``         exit 0 iff MD5(FILE) == HEX (S3 single-part ETag).
* ``validate --file F --day D --version V``  structural + day-policy check;
  exit 0 = a sample will be emitted, 2 = valid file whose day the policy
  drops, 1 = invalid file.
* ``build``                decode every pinned day, write samples, the index
  and filtered/<id>/ingest_stats.json.

Decode: zVariable ``raw_science_data`` is CDF_UINT1 [180, 7] per record
(CATDESC 'Raw Counts stored in 8bits length', DEPEND_0 epoch, DEPEND_1
spin_sector, DEPEND_2 cem_id, VALIDMIN 0, VALIDMAX 255). One record is one SWE
quarter cycle (~15 s, one spacecraft spin): 180 consecutive measurements
(energy step x spin sector, see VAR_NOTES of spin_sector) for each of the 7
channel electron multipliers (CEMs). Each byte is the onboard 8-bit
quasi-logarithmic compression code of the counts in one measurement (identity
for 0..32, then progressively coarser steps; code 255 decodes to 65535 in the
companion variable science_data). Row-major storage puts CEM fastest, so CEM 3
of record r, measurement s is byte r*1260 + s*7 + 3.

Record policy (mirrored independently in verify_samples.py), first matching
reason wins:

1. ``esa_table_not_0``      esa_table_num != 0 (non-nominal ESA voltage table);
2. ``stim_enabled``         stim_enabled != 0 (onboard stimulation pulser on);
3. ``cem_not_nominal``      cem_nominal_only != 1;
4. ``spin_invalid``         spin_period_validity != 1 or spin_phase_validity
   != 1 or spin_period_source != 0 (sun-sensor safing spin source);
5. ``config_off_nominal``   threshold_dac != 3500 or settle_duration != 3333
   or esa_acq_cfg != 0 (CEM threshold / HVPS settling / acquisition config
   differs from the nominal configuration).

Kept records (including repoint_warning = 1 and high_count = 1 records, which
are counted only) contribute raw_science_data[r, 0:180, 3] in stored order.

Day policy: no sample unless >= 500 records are kept and the kept records are
>= 50% of the file's records.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import struct
import sys
from collections import Counter
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import cdf3  # noqa: E402

DATASET_ID = "imap_swe_l1a_cem3_quasilog_electron_count_codes_u8"
SERIES_ID = "swe_cem3_quasilog_count_code_u8"
NSECT = 180
NCEM = 7
CEM = 3
MIN_RECORDS = 500
MIN_KEPT_SHARE = 0.5
DEG_MIN_DISTINCT, DEG_MAX_TOP_SHARE, DEG_MIN_MAX, DEG_MIN_MEAN = 50, 0.5, 100, 10
NOMINAL = {"threshold_dac": 3500, "settle_duration": 3333, "esa_acq_cfg": 0}
DROP_REASONS = ("esa_table_not_0", "stim_enabled", "cem_not_nominal", "spin_invalid", "config_off_nominal")
SUPPORT_VARS = {  # name -> CDF data type
    "epoch": 33,
    "esa_table_num": 11,
    "stim_enabled": 11,
    "cem_nominal_only": 11,
    "spin_period_validity": 11,
    "spin_phase_validity": 11,
    "spin_period_source": 11,
    "threshold_dac": 12,
    "settle_duration": 12,
    "esa_acq_cfg": 11,
    "repoint_warning": 11,
    "high_count": 11,
    "quarter_cycle": 11,
    "acq_duration": 14,
}
EXPECTED_GLOBALS = {
    "Logical_source": "imap_swe_l1a_sci",
    "Data_type": "L1A_SCI>Level-1A Science data",
    "Mission_group": "IMAP",
    "Project": "STP>Solar Terrestrial Probes",
    "Descriptor": "SWE>Solar Wind Electron",
}
RULES_OF_USE = ("All IMAP data products are publicly released and citable for use in publications. "
                "Please consult the IMAP team publications and personnel for further details on "
                "production, processing, and usage of these data.")
ACKNOWLEDGEMENT_SHORT = ("Please acknowledge the IMAP Mission Principal Investigator, Prof. David J. McComas of "
                         "Princeton University.")  # older ground-software versions (e.g. 1.0.6)
ACKNOWLEDGEMENT = ("Users should acknowledge the sources of data used in all publications, presentations, "
                   "and reports using an appropriate DOI. Appropriate acknowledgement to institutions, "
                   "personnel, and funding agencies should be given, including acknowledging the IMAP "
                   "Mission Principal Investigator, Prof. David J. McComas of Princeton University "
                   "(Contract #80GSFC19C0027). IMAP Rules-of-the-Road for data usage can be found in the "
                   "IMAP CMAD.")
LICENSE_SENTENCE = ("Unless the data file is marked with a restrictive notice or license, data that is "
                    "provided from a NASA-led mission including observations, engineering, calibration, "
                    "and auxiliary data are licensed as Creative Commons Zero")


class DayRejected(Exception):
    def __init__(self, reason: str, detail: str = "", stats: dict | None = None):
        super().__init__(f"{reason}: {detail}")
        self.reason = reason
        self.stats = stats or {}


def logical_file_id(day: str, version: str) -> str:
    return f"imap_swe_l1a_sci_{day}_{version}"


def structural_check(cdf: cdf3.CDF, day: str, version: str) -> int:
    """Validate the file against the pinned layout; return the record count."""
    if cdf.container.get("whole_file_compression"):
        raise cdf3.CDFError("unexpected whole-file compression")
    if cdf.byte_order != "<" or not cdf.row_major:
        raise cdf3.CDFError(f"expected little-endian row-major CDF (encoding {cdf.encoding})")
    g = cdf.global_attributes
    for key, want in EXPECTED_GLOBALS.items():
        if g.get(key) != [want]:
            raise cdf3.CDFError(f"global {key}={g.get(key)!r}, expected {want!r}")
    lfid = logical_file_id(day, version)
    if g.get("Logical_file_id") != [lfid]:
        raise cdf3.CDFError(f"Logical_file_id {g.get('Logical_file_id')!r} != {lfid}")
    if g.get("Start_date") != [day] or g.get("Data_version") != [version[1:]]:
        raise cdf3.CDFError("Start_date / Data_version do not match the pinned file")
    if g.get("Rules_of_use") != [RULES_OF_USE]:
        raise cdf3.CDFError(f"Rules_of_use changed: {g.get('Rules_of_use')!r}")
    if g.get("Acknowledgement") not in ([ACKNOWLEDGEMENT], [ACKNOWLEDGEMENT_SHORT]):
        raise cdf3.CDFError(f"Acknowledgement changed: {g.get('Acknowledgement')!r}")
    v = cdf.variables
    for name in ("raw_science_data",) + tuple(SUPPORT_VARS):
        if name not in v:
            raise cdf3.CDFError(f"variable {name} missing")
    h = v["raw_science_data"]
    if h.data_type != 11 or h.dims != [NSECT, NCEM] or h.dim_varys != [-1, -1] or not h.record_varies \
            or h.num_elems != 1:
        raise cdf3.CDFError(f"raw_science_data layout changed: type {h.data_type} dims {h.dims} "
                            f"varys {h.dim_varys}")
    att = h.attributes
    want_att = {"DEPEND_0": "epoch", "DEPEND_1": "spin_sector", "DEPEND_2": "cem_id", "VALIDMIN": 0,
                "VALIDMAX": 255}
    got = {k: att.get(k) for k in want_att}
    if got != want_att:
        raise cdf3.CDFError(f"raw_science_data attributes changed: {got}")
    for name, dtype in SUPPORT_VARS.items():
        if v[name].data_type != dtype or v[name].dims or not v[name].record_varies:
            raise cdf3.CDFError(f"{name} is not a record-varying scalar of CDF type {dtype}")
        if v[name].max_rec != h.max_rec:
            raise cdf3.CDFError(f"record count of {name} differs from raw_science_data")
    if h.max_rec < 0:
        raise cdf3.CDFError("no records")
    return h.max_rec + 1


def record_reason(sup: dict, r: int) -> str | None:
    if sup["esa_table_num"][r] != 0:
        return "esa_table_not_0"
    if sup["stim_enabled"][r] != 0:
        return "stim_enabled"
    if sup["cem_nominal_only"][r] != 1:
        return "cem_not_nominal"
    if sup["spin_period_validity"][r] != 1 or sup["spin_phase_validity"][r] != 1 \
            or sup["spin_period_source"][r] != 0:
        return "spin_invalid"
    if any(sup[k][r] != want for k, want in NOMINAL.items()):
        return "config_off_nominal"
    return None


def decode_day(raw: bytes, day: str, version: str) -> tuple[bytes, dict]:
    """Return (uint8 payload, stats) or raise DayRejected / CDFError."""
    cdf = cdf3.CDF(raw)
    nrec = structural_check(cdf, day, version)
    sup = {name: cdf.read_values(name)[0] for name in SUPPORT_VARS}
    data, dstats = cdf.read_records("raw_science_data")
    rec_bytes = NSECT * NCEM
    if len(data) != nrec * rec_bytes:
        raise cdf3.CDFError("raw_science_data size mismatch")
    drops = dict.fromkeys(DROP_REASONS, 0)
    kept = []
    for r in range(nrec):
        reason = record_reason(sup, r)
        if reason:
            drops[reason] += 1
        else:
            kept.append(r)
    out = bytearray()
    for r in kept:
        base = r * rec_bytes + CEM
        out += data[base:base + rec_bytes - CEM:NCEM]
    if len(out) != len(kept) * NSECT:
        raise cdf3.CDFError("CEM extraction length mismatch")
    st = {
        "records": nrec,
        "kept_records": len(kept),
        "dropped_records": drops,
        "kept_repoint_warning_records": sum(sup["repoint_warning"][r] for r in kept),
        "kept_high_count_records": sum(sup["high_count"][r] for r in kept),
        "kept_acq_duration_us": {str(k): c for k, c in sorted(Counter(sup["acq_duration"][r] for r in kept).items())},
        "cvvr_blocks": dstats["cvvr_blocks"],
        "vvr_blocks": dstats["vvr_blocks"],
        "ground_software_version": (cdf.global_attributes.get("ground_software_version") or [""])[0],
        "first_epoch_tt2000": sup["epoch"][0],
        "last_epoch_tt2000": sup["epoch"][-1],
    }
    if len(kept) < MIN_RECORDS:
        raise DayRejected("too_few_records", f"{len(kept)} records kept", st)
    if len(kept) < MIN_KEPT_SHARE * nrec:
        raise DayRejected("low_kept_share", f"{len(kept)}/{nrec} records kept", st)
    st.update(value_stats(bytes(out)))
    reason = degenerate_reason(bytes(out))
    if reason:
        raise DayRejected("cem3_degenerate", reason, st)
    return bytes(out), st


def degenerate_reason(payload: bytes) -> str | None:
    """Day-level CEM-3 health rule, identical to the verify.sh floor.

    In 2026-01/02 CEM 3 alone collapsed to a few percent of its sibling CEMs'
    response (mean code ~2, max < 50) under nominal recorded configuration; such
    days are a different (near-silent detector) regime and are dropped whole.
    """
    cnt = Counter(payload)
    n = len(payload)
    top = cnt.most_common(1)[0][1] / n
    mean = sum(k * v for k, v in cnt.items()) / n
    if len(cnt) < DEG_MIN_DISTINCT or top > DEG_MAX_TOP_SHARE or max(cnt) < DEG_MIN_MAX or mean < DEG_MIN_MEAN:
        return f"distinct {len(cnt)}, top share {top:.4f}, max {max(cnt)}, mean {mean:.1f}"
    return None


def value_stats(payload: bytes) -> dict:
    cnt = Counter(payload)
    return {
        "min": min(cnt),
        "max": max(cnt),
        "distinct": len(cnt),
        "zero_count": cnt.get(0, 0),
        "count_255": cnt.get(255, 0),
    }


def md5_ok(path: str, want: str) -> bool:
    h = hashlib.md5()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest() == want


def read_sources(recipe_dir: Path) -> list[dict]:
    rows = []
    with open(recipe_dir / "sources.tsv", encoding="utf-8") as fh:
        header = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            rows.append(dict(zip(header, line.rstrip("\n").split("\t"))))
    return rows


def check_query(query_json: Path, recipe_dir: Path) -> None:
    rows = json.loads(query_json.read_text(encoding="utf-8"))
    if not isinstance(rows, list) or not rows:
        raise SystemExit("query result is not a non-empty JSON list")
    listed = {r.get("file_path"): r for r in rows if isinstance(r, dict)}
    newer = 0
    for s in read_sources(recipe_dir):
        r = listed.get(s["file_path"])
        if r is None:
            raise SystemExit(f"pinned file no longer listed by the SDC: {s['file_path']}")
        if r.get("released") is not True or r.get("version") != s["version"] or r.get("start_date") != s["start_date"]:
            raise SystemExit(f"pinned file not released / metadata changed: {r}")
        for o in rows:
            if isinstance(o, dict) and o.get("start_date") == r["start_date"] and o.get("descriptor") == "sci" \
                    and o.get("major_version") == r["major_version"] \
                    and int(o.get("minor_version", 0)) > int(r["minor_version"]):
                newer += 1
                break
    print(f"query ok: all pinned files listed with released=true; {newer} day(s) have a newer minor version"
          " (pinned versions are kept)")


def build(downloads: Path, recipe_dir: Path, data_root: Path) -> None:
    rows = read_sources(recipe_dir)
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    idx_dir = data_root / "index" / DATASET_ID
    flt_dir = data_root / "filtered" / DATASET_ID
    for d in (out_dir, idx_dir, flt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.u8"):
        old.unlink()
    index, drops, per_day, total_bytes = [], [], [], 0
    for r in rows:
        day, version, path = r["start_date"], r["version"], r["file_path"]
        f = downloads / "days" / os.path.basename(path)
        raw = f.read_bytes()
        if len(raw) != int(r["size_bytes"]):
            raise SystemExit(f"{day}: local size {len(raw)} != pinned {r['size_bytes']}")
        try:
            payload, st = decode_day(raw, day, version)
        except DayRejected as exc:
            drops.append({"start_date": day, "version": version, "reason": exc.reason, "detail": str(exc),
                          "stats": exc.stats})
            print(f"{day}: dropped ({exc})")
            continue
        sample = out_dir / f"{day}.u8"
        sample.write_bytes(payload)
        rel = sample.relative_to(data_root).as_posix()
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": len(payload),
            "value_count": len(payload),
            "values_per_record": NSECT,
            "cem_index": CEM,
            "start_date": day,
            "source_file": path,
            "source_version": version,
            "sha256": hashlib.sha256(payload).hexdigest(),
        }
        row.update(st)
        index.append(row)
        per_day.append({"start_date": day, "records": st["records"], "kept_records": st["kept_records"],
                        "dropped_records": st["dropped_records"]})
        total_bytes += len(payload)
        print(f"{day} ({version}): {st['kept_records']}/{st['records']} records kept, drops "
              f"{ {k: v for k, v in st['dropped_records'].items() if v} }, min {st['min']} max {st['max']} "
              f"distinct {st['distinct']} zeros {st['zero_count']} n255 {st['count_255']}")
    with open(idx_dir / "samples.jsonl", "w", encoding="utf-8") as fh:
        for row in index:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    agg = dict.fromkeys(DROP_REASONS, 0)
    for p in per_day:
        for k, v in p["dropped_records"].items():
            agg[k] += v
    stats = {
        "pinned_days": len(rows),
        "samples": len(index),
        "total_values": sum(r["value_count"] for r in index),
        "total_bytes": total_bytes,
        "records_in_kept_days": sum(p["records"] for p in per_day),
        "kept_records": sum(p["kept_records"] for p in per_day),
        "dropped_records_in_kept_days": agg,
        "dropped_days": drops,
        "kept_days": per_day,
    }
    (flt_dir / "ingest_stats.json").write_text(json.dumps(stats, indent=1) + "\n")
    print(json.dumps({k: v for k, v in stats.items() if k not in ("dropped_days", "kept_days")}),
          f"dropped_days={len(drops)}")
    if not index:
        raise SystemExit("no samples emitted")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check-license"); p.add_argument("file")
    p = sub.add_parser("check-spase"); p.add_argument("file")
    p = sub.add_parser("check-query"); p.add_argument("file", type=Path); p.add_argument("recipe_dir", type=Path)
    p = sub.add_parser("md5"); p.add_argument("file"); p.add_argument("hex")
    p = sub.add_parser("validate"); p.add_argument("--file", required=True)
    p.add_argument("--day", required=True); p.add_argument("--version", required=True)
    p = sub.add_parser("build"); p.add_argument("--downloads", required=True, type=Path)
    p.add_argument("--recipe-dir", required=True, type=Path); p.add_argument("--data-root", required=True, type=Path)
    a = ap.parse_args()
    if a.cmd == "check-license":
        text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", Path(a.file).read_text(errors="replace")))
        if LICENSE_SENTENCE not in text:
            raise SystemExit("license page no longer carries the CC0 sentence for NASA-led missions")
        print("license ok: NASA-led mission data are CC0")
    elif a.cmd == "check-spase":
        text = Path(a.file).read_text(errors="replace")
        if "IMAP" not in text or "spdx.org/licenses/CC0-1.0" not in text:
            raise SystemExit("SPASE IMAP record no longer lists CC0-1.0")
        print("spase ok: IMAP record lists CC0-1.0")
    elif a.cmd == "check-query":
        check_query(a.file, a.recipe_dir)
    elif a.cmd == "md5":
        sys.exit(0 if md5_ok(a.file, a.hex) else 1)
    elif a.cmd == "validate":
        try:
            _payload, st = decode_day(Path(a.file).read_bytes(), a.day, a.version)
        except DayRejected as exc:
            print(f"{a.day}: day policy drop: {exc}")
            sys.exit(2)
        except (cdf3.CDFError, struct.error, KeyError, ValueError) as exc:
            print(f"{a.day}: INVALID: {exc}", file=sys.stderr)
            sys.exit(1)
        print(f"{a.day}: ok {st['kept_records']}/{st['records']} records kept, max {st['max']}, "
              f"drops { {k: v for k, v in st['dropped_records'].items() if v} }")
    elif a.cmd == "build":
        build(a.downloads, a.recipe_dir, a.data_root)


if __name__ == "__main__":
    main()
