#!/usr/bin/env python3
"""IMAP CoDICE-Lo L1B lo-counters-aggregated -> per-day float64 'sta' samples.

Subcommands (pure standard library):

* ``check-license FILE``   NASA Science Data license page must carry the CC0
  sentence for NASA-led mission data.
* ``md5 FILE HEX``         exit 0 iff MD5(FILE) == HEX (S3 single-part ETag).
* ``validate --file F --day D --version V``  exit 0 = valid file whose sample
  will be emitted; 2 = structurally valid file whose content build.sh will
  drop or refuse (reported, file kept so build/verify can decide); 1 = not a
  valid lo-counters-aggregated CDF of that day/version (magic, container,
  pinned globals, variable layout).
* ``build``                decode every pinned day, write samples, the index
  and filtered/<id>/ingest_stats.json.

Decode (see README / manifest). zVariables used, per ~4-minute record:
``sta`` CDF_DOUBLE [esa_step=128, spin_sector_pairs=6] (GZIP CVVRs),
``acquisition_time_per_esa_step`` CDF_DOUBLE [128], ``quality_flags`` and
``data_quality`` CDF_UINT1 scalars, ``epoch`` CDF_TIME_TT2000.

Policy (identical, independently written, in verify_samples.py):

* records are kept iff ``quality_flags == 0`` (no gain test, housekeeping
  present, not fill 255) and ``data_quality == 0``;
* inside kept records, values equal to the FILLVAL -1e31 are dropped (they sit
  exactly on the ESA steps whose acquisition time is also -1e31: unused steps
  of the sweep table); every other value is kept unchanged, in stored
  [epoch, esa_step, spin_sector_pair] order;
* each kept value v must be finite, >= 0, sit on a step with a valid
  acquisition time t, and reproduce bit-exactly as k / (t * 2.0) with
  k = round(2 * v * t) a non-negative integer (the SDC L1B formula
  counts.astype(float64) / (acquisition_time_per_esa_step * num_spin_sectors),
  num_spin_sectors = 2); any violation is fatal (ContentError);
* a day with fewer than 1,000 kept values is dropped (DayRejected).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import struct
import sys
from collections import Counter
from pathlib import Path

sys.dont_write_bytecode = True
REPO_ROOT = Path(__file__).resolve().parents[3]
# Shared, accepted pure-stdlib CDF v3 reader (imported, not copied).
# Appended (not prepended) so that this recipe's own modules (verify_samples,
# selftest) are never shadowed by the same-named modules of that recipe.
CDF3_DIR = REPO_ROOT / "datasets" / "cdaweb_maven_static_d6_ion_event_epoch_tt2000_i64" / "scripts"
sys.path.append(str(CDF3_DIR))
import cdf3  # noqa: E402

if Path(cdf3.__file__).resolve().parent != CDF3_DIR.resolve():
    raise SystemExit(f"cdf3 imported from unexpected location {cdf3.__file__}")

DATASET_ID = "imap_codice_l1b_lo_start_a_singles_rate_f64"
SERIES_ID = "sta_rate_f64"
VARIABLE = "sta"
N_STEPS = 128
N_PAIRS = 6
FILL = -1e31
NUM_SPIN_SECTORS = 2.0
MIN_VALUES = 1000
EXPECTED_GLOBALS = {
    "Logical_source": "imap_codice_l1b_lo-counters-aggregated",
    "Data_type": "L1B_lo-counters-aggregated>Level-1B Lo Aggregated Instrument Rates Data",
    "Mission_group": "IMAP",
    "Project": "STP>Solar Terrestrial Probes",
}
RULES_OF_USE = ("All IMAP data products are publicly released and citable for use in publications. "
                "Please consult the IMAP team publications and personnel for further details on "
                "production, processing, and usage of these data.")
LICENSE_SENTENCE = ("Unless the data file is marked with a restrictive notice or license, data that is "
                    "provided from a NASA-led mission including observations, engineering, calibration, "
                    "and auxiliary data are licensed as Creative Commons Zero")


class DayRejected(Exception):
    def __init__(self, reason: str, detail: str = ""):
        super().__init__(f"{reason}: {detail}")
        self.reason = reason


class ContentError(Exception):
    """Structurally valid file whose values break the documented L1B rate formula."""


def structural_check(cdf: cdf3.CDF, day: str, version: str) -> None:
    if cdf.container.get("whole_file_compression"):
        raise cdf3.CDFError("unexpected whole-file compression")
    if cdf.byte_order != "<" or not cdf.row_major:
        raise cdf3.CDFError(f"expected little-endian row-major CDF (encoding {cdf.encoding})")
    g = cdf.global_attributes
    for key, want in EXPECTED_GLOBALS.items():
        if g.get(key) != [want]:
            raise cdf3.CDFError(f"global {key}={g.get(key)!r}, expected {want!r}")
    lfid = f"imap_codice_l1b_lo-counters-aggregated_{day}_{version}"
    if g.get("Logical_file_id") != [lfid]:
        raise cdf3.CDFError(f"Logical_file_id {g.get('Logical_file_id')!r} != {lfid}")
    if g.get("Start_date") != [day] or g.get("Data_version") != [version[1:]]:
        raise cdf3.CDFError("Start_date / Data_version do not match the pinned file")
    if g.get("Rules_of_use") != [RULES_OF_USE]:
        raise cdf3.CDFError(f"Rules_of_use changed: {g.get('Rules_of_use')!r}")
    v = cdf.variables
    for name in ("epoch", VARIABLE, "acquisition_time_per_esa_step", "quality_flags", "data_quality"):
        if name not in v:
            raise cdf3.CDFError(f"variable {name} missing")
    e, s, t = v["epoch"], v[VARIABLE], v["acquisition_time_per_esa_step"]
    qf, dq = v["quality_flags"], v["data_quality"]
    if e.data_type != 33 or e.dims:
        raise cdf3.CDFError("epoch is not a scalar CDF_TIME_TT2000")
    if s.data_type != 45 or s.dims != [N_STEPS, N_PAIRS] or not s.record_varies:
        raise cdf3.CDFError(f"{VARIABLE} layout changed: type {s.data_type} dims {s.dims}")
    a = s.attributes
    if (a.get("DEPEND_1") != "esa_step" or a.get("DEPEND_2") != "spin_sector_pairs"
            or a.get("UNITS") != "counts/s" or a.get("FILLVAL") != FILL or a.get("CATDESC") != "Start A"):
        raise cdf3.CDFError(f"{VARIABLE} attributes changed: {a}")
    if t.data_type != 45 or t.dims != [N_STEPS] or not t.record_varies or t.attributes.get("FILLVAL") != FILL:
        raise cdf3.CDFError("acquisition_time_per_esa_step layout changed")
    for var in (qf, dq):
        if var.data_type != 11 or var.dims or not var.record_varies:
            raise cdf3.CDFError(f"{var.name} layout changed: type {var.data_type} dims {var.dims}")
    if not (e.max_rec == s.max_rec == t.max_rec == qf.max_rec == dq.max_rec) or e.max_rec < 0:
        raise cdf3.CDFError("record counts of epoch/sta/acquisition_time/quality_flags/data_quality differ")


def open_checked(raw: bytes, day: str, version: str) -> cdf3.CDF:
    cdf = cdf3.CDF(raw)
    structural_check(cdf, day, version)
    return cdf


def decode_day(raw: bytes, day: str, version: str) -> tuple[bytes, dict]:
    """Return (little-endian float64 payload, stats); raise DayRejected / ContentError / CDFError."""
    cdf = open_checked(raw, day, version)
    epochs, _ = cdf.read_values("epoch")
    nrec = len(epochs)
    if any(b <= a for a, b in zip(epochs, epochs[1:])):
        raise ContentError("epoch is not strictly increasing")
    sta, blk = cdf.read_values(VARIABLE)
    acq, _ = cdf.read_values("acquisition_time_per_esa_step")
    qf, _ = cdf.read_values("quality_flags")
    dq, _ = cdf.read_values("data_quality")
    if len(sta) != nrec * N_STEPS * N_PAIRS or len(acq) != nrec * N_STEPS or len(qf) != nrec or len(dq) != nrec:
        raise cdf3.CDFError("variable sizes do not match the record count")
    kept: list[float] = []
    flagged = fill_in_kept = values_in_kept = 0
    flag_counts: Counter = Counter()
    kmax = 0
    for r in range(nrec):
        if qf[r] != 0 or dq[r] != 0:
            flagged += 1
            flag_counts[f"qf={qf[r]},dq={dq[r]}"] += 1
            continue
        for s in range(N_STEPS):
            t = acq[r * N_STEPS + s]
            base = (r * N_STEPS + s) * N_PAIRS
            t_ok = t != FILL and math.isfinite(t) and t > 0
            for p in range(N_PAIRS):
                v = sta[base + p]
                values_in_kept += 1
                if v == FILL:
                    fill_in_kept += 1
                    continue
                if not t_ok:
                    raise ContentError(f"record {r} step {s}: value {v!r} on a step without acquisition time")
                if not (math.isfinite(v) and v >= 0.0):
                    raise ContentError(f"record {r} step {s} pair {p}: invalid rate {v!r}")
                k = round(2.0 * v * t)
                if k / (t * NUM_SPIN_SECTORS) != v:
                    raise ContentError(f"record {r} step {s} pair {p}: {v!r} is not k/(2t) for t={t!r}")
                if k > kmax:
                    kmax = k
                kept.append(v)
    n = len(kept)
    if n < MIN_VALUES:
        raise DayRejected("too_few_values", f"{n} kept values ({flagged}/{nrec} records flagged)")
    payload = struct.pack(f"<{n}d", *kept)
    stored = struct.unpack(f"<{n}d", payload)
    cnt = Counter(stored)
    mode_value, mode_count = cnt.most_common(1)[0]
    st = {
        "records": nrec,
        "records_kept": nrec - flagged,
        "records_flagged_dropped": flagged,
        "flag_combinations_dropped": dict(sorted(flag_counts.items())),
        "values_in_kept_records": values_in_kept,
        "fill_values_dropped": fill_in_kept,
        "fill_fraction": round(fill_in_kept / values_in_kept, 6) if values_in_kept else None,
        "values": n,
        "zero_count": cnt[0.0],
        "min": min(stored),
        "max": max(stored),
        "distinct": len(cnt),
        "mode_value": mode_value,
        "mode_count": mode_count,
        "max_count_k": kmax,
        "acquisition_times": sorted({t for t in acq if t != FILL}),
        "cvvr_blocks": blk["cvvr_blocks"],
        "first_epoch_tt2000": epochs[0],
        "last_epoch_tt2000": epochs[-1],
    }
    return payload, st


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


def build(downloads: Path, recipe_dir: Path, data_root: Path) -> None:
    rows = read_sources(recipe_dir)
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    idx_dir = data_root / "index" / DATASET_ID
    flt_dir = data_root / "filtered" / DATASET_ID
    for d in (out_dir, idx_dir, flt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.f64"):
        old.unlink()
    index, drops, total_bytes = [], [], 0
    acq_tables: Counter = Counter()
    for r in rows:
        day, version, path = r["day"], r["version"], r["file_path"]
        f = downloads / "days" / os.path.basename(path)
        raw = f.read_bytes()
        if len(raw) != int(r["size_bytes"]):
            raise SystemExit(f"{day}: local size {len(raw)} != pinned {r['size_bytes']}")
        try:
            payload, st = decode_day(raw, day, version)
        except DayRejected as exc:
            drops.append({"day": day, "version": version, "reason": exc.reason, "detail": str(exc)})
            print(f"{day}: dropped ({exc})")
            continue
        except ContentError as exc:
            raise SystemExit(f"{day}: content violates the documented L1B rate formula: {exc}")
        acq_tables[json.dumps(st["acquisition_times"])] += 1
        sample = out_dir / f"{day}.f64"
        sample.write_bytes(payload)
        rel = sample.relative_to(data_root).as_posix()
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "float",
            "bit_width": 64,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": len(payload),
            "value_count": st["values"],
            "day": day,
            "source_file": path,
            "source_version": version,
            "sha256": hashlib.sha256(payload).hexdigest(),
        }
        row.update({k: v for k, v in st.items() if k not in ("values", "acquisition_times")})
        index.append(row)
        total_bytes += len(payload)
        print(f"{day}: {st['values']} values, records {st['records_kept']}/{st['records']} kept, "
              f"fill {st['fill_fraction']:.4f}, distinct {st['distinct']}, max {st['max']:.2f}")
    with open(idx_dir / "samples.jsonl", "w", encoding="utf-8") as fh:
        for row in index:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    stats = {
        "pinned_days": len(rows),
        "samples": len(index),
        "total_values": sum(r["value_count"] for r in index),
        "total_bytes": total_bytes,
        "records_total": sum(r["records"] for r in index),
        "records_flagged_dropped": sum(r["records_flagged_dropped"] for r in index),
        "fill_values_dropped": sum(r["fill_values_dropped"] for r in index),
        "values_in_kept_records": sum(r["values_in_kept_records"] for r in index),
        "acquisition_time_sets": {k: v for k, v in acq_tables.items()},
        "dropped_days": drops,
    }
    (flt_dir / "ingest_stats.json").write_text(json.dumps(stats, indent=1) + "\n")
    print(json.dumps({k: v for k, v in stats.items() if k != "dropped_days"}), f"dropped={len(drops)}")
    if not index:
        raise SystemExit("no samples emitted")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check-license"); p.add_argument("file")
    p = sub.add_parser("md5"); p.add_argument("file"); p.add_argument("hex")
    p = sub.add_parser("validate"); p.add_argument("--file", required=True); p.add_argument("--day", required=True)
    p.add_argument("--version", required=True)
    p = sub.add_parser("build"); p.add_argument("--downloads", required=True, type=Path)
    p.add_argument("--recipe-dir", required=True, type=Path); p.add_argument("--data-root", required=True, type=Path)
    a = ap.parse_args()
    if a.cmd == "check-license":
        text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", Path(a.file).read_text(errors="replace")))
        if LICENSE_SENTENCE not in text:
            raise SystemExit("license page no longer carries the CC0 sentence for NASA-led missions")
        print("license ok: NASA-led mission data are CC0")
    elif a.cmd == "md5":
        sys.exit(0 if md5_ok(a.file, a.hex) else 1)
    elif a.cmd == "validate":
        raw = Path(a.file).read_bytes()
        try:
            open_checked(raw, a.day, a.version)
        except (cdf3.CDFError, struct.error, KeyError, ValueError) as exc:
            print(f"{a.day}: INVALID: {exc}", file=sys.stderr)
            sys.exit(1)
        try:
            _payload, st = decode_day(raw, a.day, a.version)
        except (DayRejected, ContentError) as exc:
            print(f"{a.day}: WARNING content check: {type(exc).__name__}: {exc}")
            sys.exit(2)
        except (cdf3.CDFError, struct.error, KeyError, ValueError) as exc:
            print(f"{a.day}: INVALID: {exc}", file=sys.stderr)
            sys.exit(1)
        print(f"{a.day}: ok {st['values']} values, {st['records_kept']}/{st['records']} records kept")
    else:
        build(a.downloads, a.recipe_dir, a.data_root)


if __name__ == "__main__":
    main()
