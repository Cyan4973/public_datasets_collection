#!/usr/bin/env python3
"""IMAP CoDICE-Lo L1A direct events -> per-day uint8 energy_step samples.

Subcommands (pure standard library):

* ``check-license FILE``   NASA Science Data license page must carry the CC0
  sentence for NASA-led mission data.
* ``check-spase FILE``     SPASE IMAP record must name IMAP and CC0-1.0.
* ``md5 FILE HEX``         exit 0 iff MD5(FILE) == HEX (S3 single-part ETag).
* ``validate --file F --day D --version V``  structural + day-policy check;
  exit 0 = sample will be emitted, 2 = valid file whose day the policy drops,
  1 = invalid file.
* ``build``                decode every pinned day, write samples, the index
  and filtered/<id>/ingest_stats.json.

Decode (see README / manifest): zVariables ``energy_step`` (CDF_UINT1,
[priority=8, event_num=10000] per record), ``num_events`` (CDF_UINT2, [8]) and
``data_quality`` (CDF_UINT2, [8]); for every record (epoch order) and every
priority bucket 0..7, the first ``num_events`` slots are the valid events and
every later slot must be the SDC fill 255 (uint8 max). Every valid value must
fit the 7-bit onboard field (0..127). Buckets flagged suspect
(``data_quality`` != 0) are dropped as a whole. Values are kept unchanged.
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

DATASET_ID = "imap_codice_lo_direct_event_energy_step_u8"
SERIES_ID = "energy_step_u8"
VARIABLE = "energy_step"
N_PRIORITIES = 8
N_SLOTS = 10000
SLOT_FILL = 255
MAX_CODE = 127             # 7-bit energy_step field (imap_processing codice constants.py, COD_LO_PHA)
MIN_RECORDS = 342          # >= 95% of the ~360 four-minute records of a day
MAX_GAP_NS = 900 * 10**9   # no hole longer than 15 min between records
EDGE_NS = 1800 * 10**9     # first record <= 00:30 UTC, last >= 23:30 UTC
SLACK_NS = 600 * 10**9     # all records within the UTC day +- 10 min
MIN_EVENTS = 1000
EXPECTED_GLOBALS = {
    "Logical_source": "imap_codice_l1a_lo-direct-events",
    "Data_type": "L1A_lo-direct-events>Level-1A Lo Event Data",
    "Mission_group": "IMAP",
    "Project": "STP>Solar Terrestrial Probes",
}
RULES_OF_USE = ("All IMAP data products are publicly released and citable for use in publications. "
                "Please consult the IMAP team publications and personnel for further details on "
                "production, processing, and usage of these data.")
LICENSE_SENTENCE = ("Unless the data file is marked with a restrictive notice or license, data that is "
                    "provided from a NASA-led mission including observations, engineering, calibration, "
                    "and auxiliary data are licensed as Creative Commons Zero")
# Unix seconds of 2000-01-01T11:58:55.816 UTC (= TT2000 zero); TAI-UTC = 37 s
# since 2017-01-01 (32 s at J2000), so TT2000 = (unix - J2000_UNIX) + 5 s.
J2000_UNIX_NS = 946727935816000000
LEAP_EXTRA_NS = 5 * 10**9
FILL_TAIL = bytes([SLOT_FILL]) * N_SLOTS
# bytes 0..MAX_CODE: valid.translate(None, LOW_CODES) deletes them, so a
# non-empty result means some kept value is > 127 (including the 255 fill).
LOW_CODES = bytes(range(MAX_CODE + 1))


class DayRejected(Exception):
    def __init__(self, reason: str, detail: str = ""):
        super().__init__(f"{reason}: {detail}")
        self.reason = reason


def tt2000_midnight(day: str) -> int:
    d = dt.date(int(day[:4]), int(day[4:6]), int(day[6:]))
    if d < dt.date(2017, 1, 1):
        raise cdf3.CDFError("leap-second table covers 2017+ only")
    unix_ns = int((dt.datetime(d.year, d.month, d.day, tzinfo=dt.timezone.utc).timestamp())) * 10**9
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
    lfid = f"imap_codice_l1a_lo-direct-events_{day}_{version}"
    if g.get("Logical_file_id") != [lfid]:
        raise cdf3.CDFError(f"Logical_file_id {g.get('Logical_file_id')!r} != {lfid}")
    if g.get("Start_date") != [day] or g.get("Data_version") != [version[1:]]:
        raise cdf3.CDFError("Start_date / Data_version do not match the pinned file")
    if g.get("Rules_of_use") != [RULES_OF_USE]:
        raise cdf3.CDFError(f"Rules_of_use changed: {g.get('Rules_of_use')!r}")
    v = cdf.variables
    for name in ("epoch", VARIABLE, "num_events", "data_quality"):
        if name not in v:
            raise cdf3.CDFError(f"variable {name} missing")
    e, s, n, q = v["epoch"], v[VARIABLE], v["num_events"], v["data_quality"]
    if e.data_type != 33 or e.dims:
        raise cdf3.CDFError("epoch is not a scalar CDF_TIME_TT2000")
    if s.data_type != 11 or s.dims != [N_PRIORITIES, N_SLOTS] or not s.compressed or not s.record_varies:
        raise cdf3.CDFError(f"{VARIABLE} layout changed: type {s.data_type} dims {s.dims}")
    for var in (n, q):
        if var.data_type != 12 or var.dims != [N_PRIORITIES] or not var.record_varies:
            raise cdf3.CDFError(f"{var.name} layout changed: type {var.data_type} dims {var.dims}")
    if s.attributes.get("DEPEND_1") != "priority" or s.attributes.get("DEPEND_2") != "event_num":
        raise cdf3.CDFError(f"{VARIABLE} DEPEND_1/DEPEND_2 changed")
    if not (e.max_rec == s.max_rec == n.max_rec == q.max_rec) or e.max_rec < 0:
        raise cdf3.CDFError("record counts of epoch/energy_step/num_events/data_quality differ")


def decode_day(raw: bytes, day: str, version: str) -> tuple[bytes, dict]:
    """Return (uint8 payload, stats) or raise DayRejected / CDFError."""
    cdf = cdf3.CDF(raw)
    structural_check(cdf, day, version)
    epochs, _ = cdf.read_values("epoch")
    nrec = len(epochs)
    mid = tt2000_midnight(day)
    if any(b <= a for a, b in zip(epochs, epochs[1:])):
        raise DayRejected("nonmonotonic_epoch")
    if epochs[0] < mid - SLACK_NS or epochs[-1] > mid + 86400 * 10**9 + SLACK_NS:
        raise DayRejected("outside_utc_day", f"{(epochs[0]-mid)/1e9:.0f}..{(epochs[-1]-mid)/1e9:.0f} s")
    if nrec < MIN_RECORDS:
        raise DayRejected("partial_day_records", f"{nrec} records")
    if epochs[0] > mid + EDGE_NS or epochs[-1] < mid + 86400 * 10**9 - EDGE_NS:
        raise DayRejected("partial_day_span", f"{(epochs[0]-mid)/1e9:.0f}..{(epochs[-1]-mid)/1e9:.0f} s")
    gap = max(b - a for a, b in zip(epochs, epochs[1:]))
    if gap > MAX_GAP_NS:
        raise DayRejected("partial_day_gap", f"max gap {gap/1e9:.0f} s")
    counts, _ = cdf.read_values("num_events")
    quality, _ = cdf.read_values("data_quality")
    steps, stats = cdf.read_records(VARIABLE)
    if len(steps) != nrec * N_PRIORITIES * N_SLOTS or len(counts) != nrec * N_PRIORITIES:
        raise cdf3.CDFError(f"{VARIABLE} / num_events size mismatch")
    out = bytearray()
    suspect = 0
    per_priority = [0] * N_PRIORITIES
    for b in range(nrec * N_PRIORITIES):
        k = counts[b]
        if k > N_SLOTS:
            raise cdf3.CDFError(f"bucket {b}: num_events {k} > {N_SLOTS}")
        base = b * N_SLOTS
        valid = steps[base : base + k]
        if steps[base + k : base + N_SLOTS] != FILL_TAIL[k:]:
            raise cdf3.CDFError(f"bucket {b}: non-fill value after num_events={k}")
        if valid.translate(None, LOW_CODES):
            raise cdf3.CDFError(f"bucket {b}: value above {MAX_CODE} (or fill) inside num_events={k}")
        if quality[b] != 0:
            suspect += 1
            continue
        out += valid
        per_priority[b % N_PRIORITIES] += k
    n = len(out)
    if n < MIN_EVENTS:
        raise DayRejected("too_few_events", f"{n} events")
    cnt = Counter(out)
    st = {
        "records": nrec,
        "events": n,
        "suspect_buckets_dropped": suspect,
        "events_per_priority": per_priority,
        "zero_count": cnt[0],
        "min": min(cnt),
        "max": max(cnt),
        "distinct": len(cnt),
        "mode_value": cnt.most_common(1)[0][0],
        "mode_count": cnt.most_common(1)[0][1],
        "cvvr_blocks": stats["cvvr_blocks"],
        "first_epoch_tt2000": epochs[0],
        "last_epoch_tt2000": epochs[-1],
    }
    return bytes(out), st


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
    for old in out_dir.glob("*.u8"):
        old.unlink()
    index, drops, total_bytes = [], [], 0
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
            "value_count": st["events"],
            "day": day,
            "source_file": path,
            "source_version": version,
            "sha256": hashlib.sha256(payload).hexdigest(),
        }
        row.update({k: v for k, v in st.items() if k != "events"})
        index.append(row)
        total_bytes += len(payload)
        print(f"{day}: {st['events']} events, {st['records']} records, distinct {st['distinct']}, "
              f"mode {st['mode_value']} x{st['mode_count']}, suspect buckets {st['suspect_buckets_dropped']}")
    with open(idx_dir / "samples.jsonl", "w", encoding="utf-8") as fh:
        for row in index:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    stats = {
        "pinned_days": len(rows),
        "samples": len(index),
        "total_values": sum(r["value_count"] for r in index),
        "total_bytes": total_bytes,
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
            _payload, st = decode_day(Path(a.file).read_bytes(), a.day, a.version)
        except DayRejected as exc:
            print(f"{a.day}: day policy drop: {exc}")
            sys.exit(2)
        except (cdf3.CDFError, struct.error, KeyError, ValueError) as exc:
            print(f"{a.day}: INVALID: {exc}", file=sys.stderr)
            sys.exit(1)
        print(f"{a.day}: ok {st['events']} events {st['records']} records")
    else:
        build(a.downloads, a.recipe_dir, a.data_root)


if __name__ == "__main__":
    main()
