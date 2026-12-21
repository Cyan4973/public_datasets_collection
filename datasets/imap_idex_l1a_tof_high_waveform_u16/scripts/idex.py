#!/usr/bin/env python3
"""IMAP IDEX L1A sci-10days -> one uint16 TOF_High waveform sample per science event.

Subcommands (pure standard library):

* ``check-license FILE``   NASA Science Data license page must carry the CC0
  sentence for NASA-led mission data.
* ``check-spase FILE``     SPASE IMAP record must name IMAP and CC0-1.0.
* ``md5 FILE HEX``         exit 0 iff MD5(FILE) == HEX (S3 single-part ETag).
* ``validate --file F --start-date D --version V``  structural + value check
  of one pinned sci-10days CDF; exit 0 = valid, 1 = invalid.
* ``build``                decode every pinned file, write one sample per kept
  event, the index and filtered/<id>/ingest_stats.json.

Decode (see README / manifest): zVariable ``TOF_High`` (CDF_INT8, [8189] per
record = per triggered event, GZIP CVVRs), the uint8 event-classification flags
``science_event_flag`` / ``pulser_flag`` / ``noise_capture_flag`` and, as index
metadata only, ``dust_hit_flag`` / ``tof_high_saturation_flag`` / ``epoch``.
A record is kept iff science_event_flag == 1, pulser_flag == 0 and
noise_capture_flag == 0. Kept waveforms must hold no FILLVAL and only values
0..1023 (10-bit ADC, VAR_NOTES); they are narrowed to uint16 unchanged and
written little-endian, 8189 values per sample, record order.
"""
from __future__ import annotations

import argparse
import datetime as dt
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

DATASET_ID = "imap_idex_l1a_tof_high_waveform_u16"
SERIES_ID = "tof_high_u16"
N_SAMPLES = 8189            # TOF waveform length (time_high_sample_rate_index)
MAX_CODE = 1023             # 10-bit ADC
INT64_FILL = -(2**63)       # TOF_High FILLVAL
WINDOW_NS = 10 * 86400 * 10**9
FLAG_VARS = ("science_event_flag", "pulser_flag", "noise_capture_flag", "dust_hit_flag",
             "tof_high_saturation_flag")
EXPECTED_GLOBALS = {
    "Logical_source": "imap_idex_l1a_sci-10days",
    "Data_type": "L1A_SCI-10DAYS>Level-1A Science Data",
    "Descriptor": "IDEX>Interstellar Dust Experiment",
    "Mission_group": "IMAP",
    "Project": "STP>Solar Terrestrial Probes",
}
RULES_OF_USE = ("All IMAP data products are publicly released and citable for use in publications. "
                "Please consult the IMAP team publications and personnel for further details on "
                "production, processing, and usage of these data.")
TOF_NOTES_KEY = "Sampled at 260 Megasamples per second, with a 10-bit resolution."
LICENSE_SENTENCE = ("Unless the data file is marked with a restrictive notice or license, data that is "
                    "provided from a NASA-led mission including observations, engineering, calibration, "
                    "and auxiliary data are licensed as Creative Commons Zero")
# TT2000 zero = 2000-01-01T11:58:55.816 UTC (Unix ns below); TAI-UTC = 37 s
# since 2017-01-01 (32 s at J2000), so TT2000 = (unix - J2000_UNIX) + 5 s.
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
    lfid = f"imap_idex_l1a_sci-10days_{day}_{version}"
    if g.get("Logical_file_id") != [lfid]:
        raise cdf3.CDFError(f"Logical_file_id {g.get('Logical_file_id')!r} != {lfid}")
    if g.get("Start_date") != [day] or g.get("Data_version") != [version[1:]]:
        raise cdf3.CDFError("Start_date / Data_version do not match the pinned file")
    if g.get("Rules_of_use") != [RULES_OF_USE]:
        raise cdf3.CDFError(f"Rules_of_use changed: {g.get('Rules_of_use')!r}")
    v = cdf.variables
    for name in ("epoch", "TOF_High") + FLAG_VARS:
        if name not in v:
            raise cdf3.CDFError(f"variable {name} missing")
    e, t = v["epoch"], v["TOF_High"]
    if e.data_type != 33 or e.dims or not e.record_varies:
        raise cdf3.CDFError("epoch is not a record-varying scalar CDF_TIME_TT2000")
    if t.data_type != 8 or t.dims != [N_SAMPLES] or not t.record_varies or t.num_elems != 1:
        raise cdf3.CDFError(f"TOF_High layout changed: type {t.data_type} dims {t.dims}")
    if t.attributes.get("FILLVAL") != INT64_FILL:
        raise cdf3.CDFError(f"TOF_High FILLVAL changed: {t.attributes.get('FILLVAL')!r}")
    if t.attributes.get("UNITS") != "dN" or TOF_NOTES_KEY not in str(t.attributes.get("VAR_NOTES", "")):
        raise cdf3.CDFError("TOF_High UNITS / VAR_NOTES (10-bit, 260 MS/s) changed")
    for name in FLAG_VARS:
        f = v[name]
        if f.data_type != 11 or f.dims or not f.record_varies:
            raise cdf3.CDFError(f"{name} is not a record-varying scalar CDF_UINT1")
    if len({v[n].max_rec for n in ("epoch", "TOF_High") + FLAG_VARS}) != 1 or e.max_rec < 0:
        raise cdf3.CDFError("record counts of epoch/TOF_High/flags differ")


def decode_file(raw: bytes, day: str, version: str) -> tuple[list[dict], dict]:
    """Return (kept events, per-file stats) or raise cdf3.CDFError.

    Each event: {"record", "epoch", "dust_hit_flag", "tof_high_saturation_flag",
    "payload" (little-endian uint16 bytes), "values" (tuple)}.
    """
    cdf = cdf3.CDF(raw)
    structural_check(cdf, day, version)
    epochs, _ = cdf.read_values("epoch")
    nrec = len(epochs)
    flags = {}
    for name in FLAG_VARS:
        vals, _ = cdf.read_values(name)
        if len(vals) != nrec:
            raise cdf3.CDFError(f"{name}: {len(vals)} values for {nrec} records")
        bad = set(vals) - {0, 1}
        if bad:
            raise cdf3.CDFError(f"{name}: values outside {{0,1}}: {sorted(bad)[:5]}")
        flags[name] = vals
    tof, tstats = cdf.read_values("TOF_High")
    if len(tof) != nrec * N_SAMPLES:
        raise cdf3.CDFError("TOF_High value count mismatch")
    mid = tt2000_midnight(day)
    st = Counter()
    events = []
    for r in range(nrec):
        sci, pul, noi = (flags[n][r] for n in FLAG_VARS[:3])
        st["records"] += 1
        st["science_flag"] += sci
        st["pulser_flag"] += pul
        st["noise_capture_flag"] += noi
        if not (sci == 1 and pul == 0 and noi == 0):
            st["not_science_event"] += 1
            continue
        if not mid <= epochs[r] < mid + WINDOW_NS:
            st["dropped_outside_window"] += 1
            continue
        w = tof[r * N_SAMPLES : (r + 1) * N_SAMPLES]
        lo, hi = min(w), max(w)
        if lo < 0 or hi > MAX_CODE:
            fill = sum(1 for x in w if x == INT64_FILL)
            raise cdf3.CDFError(f"record {r}: TOF_High outside 0..{MAX_CODE} (min {lo}, max {hi}, fill {fill})")
        if lo == hi:
            st["dropped_constant"] += 1
            continue
        events.append({
            "record": r,
            "epoch": epochs[r],
            "dust_hit_flag": flags["dust_hit_flag"][r],
            "tof_high_saturation_flag": flags["tof_high_saturation_flag"][r],
            "payload": struct.pack(f"<{N_SAMPLES}H", *w),
            "values": w,
        })
        st["kept"] += 1
    stats = {k: st[k] for k in ("records", "science_flag", "pulser_flag", "noise_capture_flag",
                                "not_science_event", "dropped_outside_window", "dropped_constant", "kept")}
    stats["tof_high_cvvr_blocks"] = tstats["cvvr_blocks"]
    return events, stats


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
    for old in out_dir.glob("*.u16"):
        old.unlink()
    index, per_file, seen_epochs, total_bytes = [], [], {}, 0
    for r in rows:
        day, version, path = r["start_date"], r["version"], r["file_path"]
        f = downloads / "files" / os.path.basename(path)
        raw = f.read_bytes()
        if len(raw) != int(r["size_bytes"]):
            raise SystemExit(f"{day}: local size {len(raw)} != pinned {r['size_bytes']}")
        events, st = decode_file(raw, day, version)
        for ev in events:
            if ev["epoch"] in seen_epochs:
                raise SystemExit(f"{day} record {ev['record']}: epoch already seen in {seen_epochs[ev['epoch']]}")
            seen_epochs[ev["epoch"]] = day
            payload, vals = ev["payload"], ev["values"]
            sample = out_dir / f"{day}_r{ev['record']:04d}.u16"
            sample.write_bytes(payload)
            cnt = Counter(vals)
            index.append({
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": sample.relative_to(data_root).as_posix(),
                "numeric_kind": "uint",
                "bit_width": 16,
                "endianness": "little",
                "element_size_bytes": 2,
                "sample_size_bytes": len(payload),
                "value_count": len(vals),
                "start_date": day,
                "source_file": path,
                "source_version": version,
                "record_index": ev["record"],
                "epoch_tt2000": ev["epoch"],
                "dust_hit_flag": ev["dust_hit_flag"],
                "tof_high_saturation_flag": ev["tof_high_saturation_flag"],
                "min": min(vals),
                "max": max(vals),
                "distinct": len(cnt),
                "count_1023": cnt[MAX_CODE],
                "mode_share": round(cnt.most_common(1)[0][1] / len(vals), 6),
                "sha256": hashlib.sha256(payload).hexdigest(),
            })
            total_bytes += len(payload)
        per_file.append({"start_date": day, "version": version, **st})
        print(f"{day} {version}: {st['records']} records, {st['science_flag']} science, "
              f"{st['pulser_flag']} pulser, {st['noise_capture_flag']} noise -> kept {st['kept']} "
              f"(outside window {st['dropped_outside_window']}, constant {st['dropped_constant']})")
    with open(idx_dir / "samples.jsonl", "w", encoding="utf-8") as fh:
        for row in index:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    stats = {
        "pinned_files": len(rows),
        "samples": len(index),
        "total_values": sum(r["value_count"] for r in index),
        "total_bytes": total_bytes,
        "samples_with_1023": sum(1 for r in index if r["count_1023"]),
        "dust_hit_samples": sum(r["dust_hit_flag"] for r in index),
        "per_file": per_file,
    }
    (flt_dir / "ingest_stats.json").write_text(json.dumps(stats, indent=1) + "\n")
    print(json.dumps({k: v for k, v in stats.items() if k != "per_file"}))
    if not index:
        raise SystemExit("no samples emitted")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check-license"); p.add_argument("file")
    p = sub.add_parser("check-spase"); p.add_argument("file")
    p = sub.add_parser("md5"); p.add_argument("file"); p.add_argument("hex")
    p = sub.add_parser("validate"); p.add_argument("--file", required=True)
    p.add_argument("--start-date", required=True); p.add_argument("--version", required=True)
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
            events, st = decode_file(Path(a.file).read_bytes(), a.start_date, a.version)
        except (cdf3.CDFError, struct.error, KeyError, ValueError) as exc:
            print(f"{a.start_date}: INVALID: {exc}", file=sys.stderr)
            sys.exit(1)
        print(f"{a.start_date}: ok {st['records']} records, {len(events)} kept science events")
    else:
        build(a.downloads, a.recipe_dir, a.data_root)


if __name__ == "__main__":
    main()
