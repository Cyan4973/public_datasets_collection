#!/usr/bin/env python3
"""IMAP HIT L2 standard-intensity -> per-day float64 proton-intensity samples.

Subcommands (pure standard library):

* ``check-license FILE``   NASA Science Data license page must carry the CC0
  sentence for NASA-led mission data.
* ``check-spase FILE``     SPASE IMAP record must name IMAP and CC0-1.0.
* ``md5 FILE HEX``         exit 0 iff MD5(FILE) == HEX (S3 single-part ETag).
* ``validate --file F --day D --version V``  full structural check + decode
  of one daily file; exit 0 = valid, 1 = invalid.
* ``build``                decode every pinned day, write samples, the index
  and filtered/<id>/ingest_stats.json.

Decode (see README / manifest). The L2 product stores, per one-minute record
(epoch, CDF_TIME_TT2000), the omnidirectional differential proton intensity
``h_standard_intensity`` (CDF_DOUBLE, dims [12], DEPEND_1 = h_energy_mean,
units 1/(cm^2 s MeV/nuc sr), FILLVAL -1e31, VALIDMIN 0, VALIDMAX 1e10) in
little-endian (IBMPC) row-major encoding inside GZIP CVVRs. Policy (identical
in verify_samples.py, written independently there):

* structural problems are fatal: wrong globals / Logical_file_id / version,
  changed variable layout or attributes, epoch not strictly increasing or
  outside the UTC day +- 600 s, energy table not 12 increasing values in
  (1, 20) MeV/nuc, unequal record counts;
* a record (12 values, one minute) is VALID iff every value is finite,
  != FILLVAL, >= 0 and <= VALIDMAX, AND no zero-valued bin carries an
  elevated zero-count statistical uncertainty: for every bin j with
  h_standard_intensity[j] == 0, h_stat_uncert_plus[j] must be
  <= 1.5 x NOMINAL_ZERO_UNC[j] (the dataset-wide modal zero-count value).
  The SDC writes the zero-count uncertainty divided by the livetime, so
  non-collection minutes carry ~7.14x the nominal value and near-zero-
  livetime minutes up to ~5e4x; those minutes are not measurements.
  Invalid records are dropped whole (never substituted, clipped or
  partially kept). Zeros with nominal uncertainty are kept;
* a day with no valid record yields no sample (listed in ingest_stats.json);
  every other pinned day yields exactly one sample. A secondary guard
  (all_zero_day) would also skip a day whose kept values are all zero; with
  the livetime rule it is not expected to fire.

Primary sample: the valid records' 12 values in stored [minute, energy]
row-major order, written unchanged as little-endian IEEE-754 float64
(``struct '<d'``; the source double bits are preserved bit-for-bit).
Auxiliary sample: the TT2000 epoch (int64 ns) of every kept record.
"""
from __future__ import annotations

import argparse
import datetime as dt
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
sys.path.insert(0, str(Path(__file__).resolve().parent))
import cdf3  # noqa: E402

DATASET_ID = "imap_hit_l2_standard_intensity_proton_f64"
SERIES_ID = "h_standard_intensity_f64"
AUX_ID = "epoch_tt2000_i64"
VAR = "h_standard_intensity"
UNC = "h_stat_uncert_plus"
NBIN = 12
# Dataset-wide modal h_stat_uncert_plus over bins whose h value is exactly 0
# (the nominal full-livetime zero-count uncertainty per energy bin).
NOMINAL_ZERO_UNC = (0.024411208589715787, 0.01937677187915303, 0.019340691644726793,
                    0.048326219308826676, 0.04818737012975114, 0.03858246078917043,
                    0.038470499824246884, 0.009606485363487365, 0.004806012110981649,
                    0.0059136807459591574, 0.015136926444230397, 0.11093965908091237)
LIVETIME_FACTOR = 1.5
NOMINAL_TOL = 0.005
FILLVAL = -1e31
VALIDMAX = 1e10
UNITS = "1/(cm^2 s MeV/nuc sr)"
SLACK_NS = 600 * 10**9
EXPECTED_GLOBALS = {
    "Logical_source": "imap_hit_l2_standard-intensity",
    "Data_type": "L2_standard-intensity>Level-2 Standard Intensity",
    "Mission_group": "IMAP",
    "Project": "STP>Solar Terrestrial Probes",
}
RULES_OF_USE = ("All IMAP data products are publicly released and citable for use in publications. "
                "Please consult the IMAP team publications and personnel for further details on "
                "production, processing, and usage of these data.")
LICENSE_SENTENCE = ("Unless the data file is marked with a restrictive notice or license, data that is "
                    "provided from a NASA-led mission including observations, engineering, calibration, "
                    "and auxiliary data are licensed as Creative Commons Zero")
# Unix ns of TT2000 zero (2000-01-01T11:58:55.816 UTC); TAI-UTC = 37 s since
# 2017-01-01 (32 s at J2000), so TT2000 = (unix - J2000_UNIX) + 5 s.
J2000_UNIX_NS = 946727935816000000
LEAP_EXTRA_NS = 5 * 10**9


def tt2000_midnight(day: str) -> int:
    d = dt.date(int(day[:4]), int(day[4:6]), int(day[6:]))
    if d < dt.date(2017, 1, 1):
        raise cdf3.CDFError("leap-second table covers 2017+ only")
    unix_ns = int(dt.datetime(d.year, d.month, d.day, tzinfo=dt.timezone.utc).timestamp()) * 10**9
    return unix_ns - J2000_UNIX_NS + LEAP_EXTRA_NS


def structural_check(cdf: cdf3.CDF, day: str, version: str) -> None:
    if cdf.container.get("whole_file_compression"):
        raise cdf3.CDFError("unexpected whole-file compression")
    if cdf.byte_order != "<" or not cdf.row_major:
        raise cdf3.CDFError(f"expected little-endian row-major CDF (encoding {cdf.encoding})")
    g = cdf.global_attributes
    for key, want in EXPECTED_GLOBALS.items():
        if g.get(key) != [want]:
            raise cdf3.CDFError(f"global {key}={g.get(key)!r}, expected {want!r}")
    lfid = f"imap_hit_l2_standard-intensity_{day}_{version}"
    if g.get("Logical_file_id") != [lfid]:
        raise cdf3.CDFError(f"Logical_file_id {g.get('Logical_file_id')!r} != {lfid}")
    if g.get("Start_date") != [day] or g.get("Data_version") != [version[1:]]:
        raise cdf3.CDFError("Start_date / Data_version do not match the pinned file")
    if g.get("Rules_of_use") != [RULES_OF_USE]:
        raise cdf3.CDFError(f"Rules_of_use changed: {g.get('Rules_of_use')!r}")
    v = cdf.variables
    for name in ("epoch", VAR, UNC, "h_energy_mean", "dynamic_threshold_state"):
        if name not in v:
            raise cdf3.CDFError(f"variable {name} missing")
    e, h, em, d = v["epoch"], v[VAR], v["h_energy_mean"], v["dynamic_threshold_state"]
    if e.data_type != 33 or e.dims or not e.record_varies:
        raise cdf3.CDFError("epoch is not a record-varying scalar CDF_TIME_TT2000")
    if h.data_type != 45 or h.dims != [NBIN] or not all(h.dim_varys) or not h.record_varies or h.num_elems != 1:
        raise cdf3.CDFError(f"{VAR} layout changed: type {h.data_type} dims {h.dims}")
    a = h.attributes
    want_attrs = {"DEPEND_0": "epoch", "DEPEND_1": "h_energy_mean", "UNITS": UNITS,
                  "FILLVAL": FILLVAL, "VALIDMIN": 0.0, "VALIDMAX": VALIDMAX}
    for key, want in want_attrs.items():
        if a.get(key) != want:
            raise cdf3.CDFError(f"{VAR} attribute {key}={a.get(key)!r}, expected {want!r}")
    u = v[UNC]
    if u.data_type != 45 or u.dims != [NBIN] or not all(u.dim_varys) or not u.record_varies or u.num_elems != 1:
        raise cdf3.CDFError(f"{UNC} layout changed: type {u.data_type} dims {u.dims}")
    if u.attributes.get("DEPEND_0") != "epoch" or u.attributes.get("UNITS") != UNITS:
        raise cdf3.CDFError(f"{UNC} attributes changed")
    if em.data_type != 44 or em.dims != [NBIN] or em.record_varies or em.max_rec != 0:
        raise cdf3.CDFError("h_energy_mean layout changed")
    if d.data_type != 11 or d.dims or not d.record_varies:
        raise cdf3.CDFError("dynamic_threshold_state layout changed")
    if not (e.max_rec == h.max_rec == u.max_rec == d.max_rec) or e.max_rec < 0:
        raise cdf3.CDFError("record counts of epoch / h_standard_intensity / h_stat_uncert_plus / "
                            "dynamic_threshold_state differ")


def record_valid(vals) -> bool:
    for x in vals:
        if not math.isfinite(x) or x == FILLVAL or x < 0.0 or x > VALIDMAX:
            return False
    return True


def livetime_ok(vals, uncs) -> bool:
    """False iff some zero-valued bin carries an elevated zero-count
    uncertainty (> LIVETIME_FACTOR x nominal): a reduced-livetime or
    non-collection minute."""
    for j, x in enumerate(vals):
        if x == 0.0 and uncs[j] > LIVETIME_FACTOR * NOMINAL_ZERO_UNC[j]:
            return False
    return True


def all_zero_day(payload: bytes) -> bool:
    """Secondary guard: a day whose kept h_standard_intensity values are ALL
    exactly zero (+0.0 or -0.0) emits no sample. With the livetime rule the
    non-collection days (2026-04-03..06) have no valid record at all, so this
    guard is not expected to fire; it stays as a safety net."""
    return bool(payload) and all(x == 0.0 for x in struct.unpack(f"<{len(payload) // 8}d", payload))


def decode_day(raw: bytes, day: str, version: str) -> tuple[bytes, bytes, dict]:
    """Return (float64 LE primary payload, int64 LE epoch payload, stats).

    Raises CDFError on any structural violation. The payloads are empty when
    the day holds no valid record (the caller then emits no sample).
    """
    cdf = cdf3.CDF(raw)
    structural_check(cdf, day, version)
    epochs, _ = cdf.read_values("epoch")
    h, hstats = cdf.read_values(VAR)
    unc, _ = cdf.read_values(UNC)
    emean, _ = cdf.read_values("h_energy_mean")
    dts, _ = cdf.read_values("dynamic_threshold_state")
    nrec = len(epochs)
    if len(h) != nrec * NBIN or len(unc) != nrec * NBIN or len(dts) != nrec or len(emean) != NBIN:
        raise cdf3.CDFError("variable lengths disagree")
    if any(b <= a for a, b in zip(emean, emean[1:])) or not (1.0 < emean[0] and emean[-1] < 20.0):
        raise cdf3.CDFError(f"h_energy_mean table unexpected: {emean}")
    mid = tt2000_midnight(day)
    if any(b <= a for a, b in zip(epochs, epochs[1:])):
        raise cdf3.CDFError("epoch not strictly increasing")
    if epochs[0] < mid - SLACK_NS or epochs[-1] > mid + 86400 * 10**9 + SLACK_NS:
        raise cdf3.CDFError(f"epochs outside the UTC day: {(epochs[0]-mid)/1e9:.0f}..{(epochs[-1]-mid)/1e9:.0f} s")
    kept: list[float] = []
    kept_ep: list[int] = []
    reasons = Counter()
    zero_unc = [Counter() for _ in range(NBIN)]
    for r in range(nrec):
        rec = h[r * NBIN : (r + 1) * NBIN]
        urec = unc[r * NBIN : (r + 1) * NBIN]
        if record_valid(rec) and livetime_ok(rec, urec):
            kept.extend(rec)
            kept_ep.append(epochs[r])
            for j, x in enumerate(rec):
                if x == 0.0:
                    zero_unc[j][urec[j]] += 1
        elif record_valid(rec):
            reasons["reduced_livetime_or_noncollection"] += 1
        else:
            if any(x == FILLVAL for x in rec):
                reasons["fill"] += 1
            elif any(x != x for x in rec):
                reasons["nan"] += 1
            elif any(math.isinf(x) or x > VALIDMAX for x in rec):
                reasons["above_validmax_or_inf"] += 1
            else:
                reasons["negative"] += 1
    payload = struct.pack(f"<{len(kept)}d", *kept)
    aux = struct.pack(f"<{len(kept_ep)}q", *kept_ep)
    steps = Counter(round((b - a) / 1e9) for a, b in zip(epochs, epochs[1:]))
    st = {
        "records": nrec,
        "kept_records": len(kept_ep),
        "dropped_records": nrec - len(kept_ep),
        "drop_reasons": dict(sorted(reasons.items())),
        "values": len(kept),
        "cvvr_blocks": hstats["cvvr_blocks"],
        "epoch_step_s_top": steps.most_common(1)[0][0] if steps else None,
        "epoch_steps_not_60s": sum(v for k, v in steps.items() if k != 60),
        "first_epoch_tt2000": epochs[0],
        "last_epoch_tt2000": epochs[-1],
        "h_energy_mean": [round(x, 4) for x in emean],
        "dynamic_threshold_state_counts": {str(k): v for k, v in sorted(Counter(dts).items())},
    }
    if kept:
        # Statistics from the STORED float64 (re-read from the payload bytes).
        stored = struct.unpack(f"<{len(kept)}d", payload)
        cnt = Counter(stored)
        st.update({
            "min": min(stored),
            "max": max(stored),
            "zero_count": cnt[0.0],
            "distinct": len(cnt),
            "top_value_share": round(cnt.most_common(1)[0][1] / len(stored), 6),
        })
    st["_zero_unc"] = zero_unc  # internal: per-bin zero-count uncertainty histogram of kept records
    return payload, aux, st


def check_nominal(zero_unc) -> list[float]:
    """Modal zero-count h_stat_uncert_plus per bin over KEPT records must
    match NOMINAL_ZERO_UNC within NOMINAL_TOL; returns the modal values."""
    modes = []
    for j in range(NBIN):
        if not zero_unc[j]:
            raise SystemExit(f"nominal guard: no kept zero-count bin {j}")
        m = zero_unc[j].most_common(1)[0][0]
        if abs(m / NOMINAL_ZERO_UNC[j] - 1.0) > NOMINAL_TOL:
            raise SystemExit(f"nominal guard: bin {j} modal zero-count uncertainty {m!r} != pinned "
                             f"{NOMINAL_ZERO_UNC[j]!r} (> {NOMINAL_TOL:.1%})")
        modes.append(m)
    return modes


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
    aux_dir = data_root / "samples" / DATASET_ID / AUX_ID
    idx_dir = data_root / "index" / DATASET_ID
    flt_dir = data_root / "filtered" / DATASET_ID
    for d in (out_dir, aux_dir, idx_dir, flt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for old in list(out_dir.glob("*.f64")) + list(aux_dir.glob("*.i64")):
        old.unlink()
    index, total_bytes, aux_bytes = [], 0, 0
    per_day, empty_days, zero_days = [], [], []
    zero_unc_all = [Counter() for _ in range(NBIN)]
    livetime_drops = {}
    for r in rows:
        day, version, path = r["day"], r["version"], r["file_path"]
        f = downloads / "days" / os.path.basename(path)
        raw = f.read_bytes()
        if len(raw) != int(r["size_bytes"]):
            raise SystemExit(f"{day}: local size {len(raw)} != pinned {r['size_bytes']}")
        try:
            payload, aux, st = decode_day(raw, day, version)
        except (cdf3.CDFError, struct.error, KeyError, ValueError) as exc:
            raise SystemExit(f"{day}: decode failed: {exc}")
        for j, c in enumerate(st.pop("_zero_unc")):
            zero_unc_all[j].update(c)
        if st["drop_reasons"].get("reduced_livetime_or_noncollection"):
            livetime_drops[day] = st["drop_reasons"]["reduced_livetime_or_noncollection"]
        if not payload:
            empty_days.append(day)
            print(f"{day}: no valid record ({st['records']} records, reasons {st['drop_reasons']}); no sample")
            continue
        if all_zero_day(payload):
            zero_days.append(day)
            print(f"{day}: all {st['values']} kept values are exactly 0 (instrument non-collection day); no sample")
            continue
        sample = out_dir / f"{day}.f64"
        sample.write_bytes(payload)
        aux_sample = aux_dir / f"{day}.i64"
        aux_sample.write_bytes(aux)
        common = {"dataset_id": DATASET_ID, "endianness": "little", "day": day,
                  "source_file": path, "source_version": version}
        row = dict(common, series_id=SERIES_ID, sample_path=sample.relative_to(data_root).as_posix(),
                   numeric_kind="float", bit_width=64, float_format="ieee754", element_size_bytes=8,
                   sample_size_bytes=len(payload), value_count=st["values"],
                   sha256=hashlib.sha256(payload).hexdigest())
        row.update({k: v for k, v in st.items() if k != "values"})
        index.append(row)
        index.append(dict(common, series_id=AUX_ID, sample_path=aux_sample.relative_to(data_root).as_posix(),
                          numeric_kind="int", bit_width=64, element_size_bytes=8,
                          sample_size_bytes=len(aux), value_count=len(aux) // 8,
                          sha256=hashlib.sha256(aux).hexdigest()))
        total_bytes += len(payload)
        aux_bytes += len(aux)
        per_day.append({"day": day, "values": st["values"], "dropped_records": st["dropped_records"],
                        "max": st["max"], "zero_share": round(st["zero_count"] / st["values"], 4),
                        "distinct": st["distinct"], "top_value_share": st["top_value_share"],
                        "dts_nonzero_records": sum(v for k, v in st["dynamic_threshold_state_counts"].items()
                                                   if k != "0")})
        print(f"{day}: {st['values']} values ({st['dropped_records']} dropped records) max {st['max']:.6g} "
              f"zeros {st['zero_count']} distinct {st['distinct']} dts {st['dynamic_threshold_state_counts']}")
    with open(idx_dir / "samples.jsonl", "w", encoding="utf-8") as fh:
        for row in index:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    n = len(per_day)
    modes = check_nominal(zero_unc_all)
    tables = Counter(tuple(row["h_energy_mean"]) for row in index if row["series_id"] == SERIES_ID)
    stats = {
        "pinned_days": len(rows),
        "samples": n,
        "days_without_valid_record": empty_days,
        "days_all_zero_no_sample": zero_days,
        "primary_total_values": total_bytes // 8,
        "primary_total_bytes": total_bytes,
        "aux_total_bytes": aux_bytes,
        "dropped_records_total": sum(d["dropped_records"] for d in per_day),
        "reduced_livetime_or_noncollection_drops_total": sum(livetime_drops.values()),
        "reduced_livetime_or_noncollection_drops_by_day": livetime_drops,
        "modal_zero_count_unc_plus_kept": modes,
        "days_max_gt_1": sum(1 for d in per_day if d["max"] > 1),
        "days_max_gt_10": sum(1 for d in per_day if d["max"] > 10),
        "days_below_1000_values": sum(1 for d in per_day if d["values"] < 1000),
        "days_below_17280_values": sum(1 for d in per_day if d["values"] < 17280),
        "days_top_value_share_ge_0.8": sum(1 for d in per_day if d["top_value_share"] >= 0.8),
        "days_with_nonzero_dynamic_threshold_state": sum(1 for d in per_day if d["dts_nonzero_records"]),
        "energy_tables": [{"h_energy_mean": list(k), "days": v} for k, v in tables.most_common()],
        "per_day": per_day,
    }
    (flt_dir / "ingest_stats.json").write_text(json.dumps(stats, indent=1) + "\n")
    print(json.dumps({k: v for k, v in stats.items() if k != "per_day"}))
    if n + len(empty_days) + len(zero_days) != len(rows) or n == 0:
        raise SystemExit("pinned days and emitted samples do not reconcile")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check-license"); p.add_argument("file")
    p = sub.add_parser("check-spase"); p.add_argument("file")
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
    elif a.cmd == "check-spase":
        text = Path(a.file).read_text(errors="replace")
        if "IMAP" not in text or "spdx.org/licenses/CC0-1.0" not in text:
            raise SystemExit("SPASE IMAP record no longer lists CC0-1.0")
        print("spase ok: IMAP record lists CC0-1.0")
    elif a.cmd == "md5":
        sys.exit(0 if md5_ok(a.file, a.hex) else 1)
    elif a.cmd == "validate":
        try:
            _payload, _aux, st = decode_day(Path(a.file).read_bytes(), a.day, a.version)
            st.pop("_zero_unc")
        except (cdf3.CDFError, struct.error, KeyError, ValueError) as exc:
            print(f"{a.day}: INVALID: {exc}", file=sys.stderr)
            sys.exit(1)
        print(f"{a.day}: ok {st['records']} records, {st['kept_records']} kept "
              f"(drops {st['drop_reasons']}), {st['values']} values, max {st.get('max')}, "
              f"zeros {st.get('zero_count')}, distinct {st.get('distinct')}")
    else:
        build(a.downloads, a.recipe_dir, a.data_root)


if __name__ == "__main__":
    main()
