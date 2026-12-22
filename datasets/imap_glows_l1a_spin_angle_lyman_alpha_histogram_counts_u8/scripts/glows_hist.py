#!/usr/bin/env python3
"""IMAP GLOWS L1A histograms -> per-pointing uint8 spin-angle photon counts.

Subcommands (pure standard library):

* ``check-license FILE``   NASA Science Data license page must carry the CC0
  sentence for NASA-led mission data.
* ``check-spase FILE``     SPASE IMAP record must name IMAP and CC0-1.0.
* ``check-query FILE SOURCES``  the SDC query JSON must list every pinned
  file_path with ``released: true`` (and the same version / repointing).
* ``md5 FILE HEX``         exit 0 iff MD5(FILE) == HEX (S3 single-part ETag).
* ``validate --file F --repointing N --day D --version V``  structural +
  pointing-policy check; exit 0 = a sample will be emitted, 2 = valid file
  whose pointing the policy drops, 1 = invalid file.
* ``build``                decode every pinned pointing, write samples, the
  index and filtered/<id>/ingest_stats.json.

Decode: zVariable ``histogram`` is CDF_UINT2 [3600] per record (one record =
one onboard histogram block: photon counts of the GLOWS channeltron in 3600
spin-angle bins of 0.1 deg, accumulated over number_of_spins_per_block spins;
CATDESC 'Histogram of photon counts in scanning-circle bins', VALIDMIN 0,
VALIDMAX 255, FILLVAL 65535 = unused bin). The onboard bin counters are 8-bit:
VALIDMAX is 255, and in blocks carrying onboard flag bit 4 (is_overexposed) the
bright-source bins wrap modulo 256 (runs like 253 240 21 0 31 241 across a
bright star), so overexposed blocks are dropped.

Block policy (mirrored independently in verify_samples.py), in this order:

1. ``generated_on_ground``  is_generated_on_ground != 0;
2. ``bins_not_3600``        number_of_bins_per_histogram != 3600;
3. ``spins_not_8``          number_of_spins_per_block != 8 (e.g. the 1-spin
   blocks of the monthly HV gain test);
4. ``onboard_flag``         flags_set_onboard has any bit set other than
   bit 5 (is_direct_event_non_monotonic, a DE-only flag) and bit 6
   (is_night); i.e. PPS / time status / spin phase / spin period missing
   (bits 0-3), is_overexposed (4: 8-bit bin counters wrapped modulo 256),
   HV test (7), test pulse (8), memory error (9) or any undefined bit (10-15)
   drops the block;
5. ``event_sum_mismatch``   sum of the 3600 bins != number_of_events;
6. ``hv_off_mode``          |hv_voltage_average - M| > 8 encoded units, where M
   is the most frequent hv_voltage_average among the blocks surviving 1-5
   (ties -> smallest value); removes the HV ramp blocks around a gain test.

Fatal: a kept block holding a value > 255 (including FILLVAL 65535).

Pointing policy: no sample unless M >= 1600 (science HV setting; the
commissioning settings were 1349 and 1426), >= 200 blocks are kept, and at
most 0.1% of the kept values are 0.

The sample is the kept blocks in stored record order, each block's 3600 bins
in stored bin order, written as uint8 (values unchanged).
"""
from __future__ import annotations

import argparse
import array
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

DATASET_ID = "imap_glows_l1a_spin_angle_lyman_alpha_histogram_counts_u8"
SERIES_ID = "lyman_alpha_spin_angle_histogram_counts_u8"
NBINS = 3600
SPINS = 8
FILLVAL = 65535
KEEP_FLAG_BITS = (1 << 5) | (1 << 6)
DROP_FLAG_MASK = 0xFFFF & ~KEEP_FLAG_BITS
HV_TOL = 8
MIN_SCIENCE_HV = 1600
MIN_BLOCKS = 200
MAX_ZERO_FRACTION = 0.001
DROP_REASONS = ("generated_on_ground", "bins_not_3600", "spins_not_8", "onboard_flag", "event_sum_mismatch",
                "hv_off_mode")
SUPPORT_VARS = {  # name -> CDF data type
    "epoch": 33,
    "number_of_spins_per_block": 11,
    "number_of_bins_per_histogram": 12,
    "flags_set_onboard": 12,
    "is_generated_on_ground": 11,
    "number_of_events": 14,
    "hv_voltage_average": 14,
}
EXPECTED_GLOBALS = {
    "Logical_source": "imap_glows_l1a_hist",
    "Data_type": "L1A_hist>Level-1A histogram",
    "Mission_group": "IMAP",
    "Project": "STP>Solar Terrestrial Probes",
    "Descriptor": "GLOWS>GLObal Solar Wind Structure",
}
RULES_OF_USE = ("All IMAP data products are publicly released and citable for use in publications. "
                "Please consult the IMAP team publications and personnel for further details on "
                "production, processing, and usage of these data.")
ACKNOWLEDGEMENT = ("Users should acknowledge the sources of data used in all publications, presentations, "
                   "and reports using an appropriate DOI. Appropriate acknowledgement to institutions, "
                   "personnel, and funding agencies should be given, including acknowledging the IMAP "
                   "Mission Principal Investigator, Prof. David J. McComas of Princeton University "
                   "(Contract #80GSFC19C0027). IMAP Rules-of-the-Road for data usage can be found in the "
                   "IMAP CMAD.")
LICENSE_SENTENCE = ("Unless the data file is marked with a restrictive notice or license, data that is "
                    "provided from a NASA-led mission including observations, engineering, calibration, "
                    "and auxiliary data are licensed as Creative Commons Zero")


class PointingRejected(Exception):
    def __init__(self, reason: str, detail: str = "", stats: dict | None = None):
        super().__init__(f"{reason}: {detail}")
        self.reason = reason
        self.stats = stats or {}


def logical_file_id(repointing: str, day: str, version: str) -> str:
    return f"imap_glows_l1a_hist_{day}-repoint{repointing}_{version}"


def structural_check(cdf: cdf3.CDF, repointing: str, day: str, version: str) -> int:
    """Validate the file against the pinned layout; return the record count."""
    if cdf.container.get("whole_file_compression"):
        raise cdf3.CDFError("unexpected whole-file compression")
    if cdf.byte_order != "<" or not cdf.row_major:
        raise cdf3.CDFError(f"expected little-endian row-major CDF (encoding {cdf.encoding})")
    g = cdf.global_attributes
    for key, want in EXPECTED_GLOBALS.items():
        if g.get(key) != [want]:
            raise cdf3.CDFError(f"global {key}={g.get(key)!r}, expected {want!r}")
    lfid = logical_file_id(repointing, day, version)
    if g.get("Logical_file_id") != [lfid]:
        raise cdf3.CDFError(f"Logical_file_id {g.get('Logical_file_id')!r} != {lfid}")
    if g.get("Start_date") != [day] or g.get("Data_version") != [version[1:]] \
            or g.get("Repointing") != [f"repoint{repointing}"]:
        raise cdf3.CDFError("Start_date / Data_version / Repointing do not match the pinned file")
    if g.get("Rules_of_use") != [RULES_OF_USE]:
        raise cdf3.CDFError(f"Rules_of_use changed: {g.get('Rules_of_use')!r}")
    if g.get("Acknowledgement") != [ACKNOWLEDGEMENT]:
        raise cdf3.CDFError(f"Acknowledgement changed: {g.get('Acknowledgement')!r}")
    v = cdf.variables
    for name in ("histogram",) + tuple(SUPPORT_VARS):
        if name not in v:
            raise cdf3.CDFError(f"variable {name} missing")
    h = v["histogram"]
    if h.data_type != 12 or h.dims != [NBINS] or h.dim_varys != [-1] or not h.compressed \
            or not h.record_varies or h.num_elems != 1:
        raise cdf3.CDFError(f"histogram layout changed: type {h.data_type} dims {h.dims}")
    att = h.attributes
    if att.get("DEPEND_0") != "epoch" or att.get("DEPEND_1") != "bins" or att.get("FILLVAL") != FILLVAL \
            or att.get("VALIDMIN") != 0 or att.get("VALIDMAX") != 255:
        raise cdf3.CDFError(f"histogram DEPEND_* / FILLVAL / VALIDMIN / VALIDMAX changed: "
                            f"{ {k: att.get(k) for k in ('DEPEND_0', 'DEPEND_1', 'FILLVAL', 'VALIDMIN', 'VALIDMAX')} }")
    for name, dtype in SUPPORT_VARS.items():
        if v[name].data_type != dtype or v[name].dims or not v[name].record_varies:
            raise cdf3.CDFError(f"{name} is not a record-varying scalar of CDF type {dtype}")
        if v[name].max_rec != h.max_rec:
            raise cdf3.CDFError(f"record count of {name} differs from histogram")
    if h.max_rec < 0:
        raise cdf3.CDFError("no records")
    return h.max_rec + 1


def modal_value(values) -> int:
    cnt = Counter(values)
    top = max(cnt.values())
    return min(k for k, c in cnt.items() if c == top)


def decode_pointing(raw: bytes, repointing: str, day: str, version: str) -> tuple[bytes, dict]:
    """Return (uint8 payload, stats) or raise PointingRejected / CDFError."""
    cdf = cdf3.CDF(raw)
    nrec = structural_check(cdf, repointing, day, version)
    sup = {name: cdf.read_values(name)[0] for name in SUPPORT_VARS}
    hraw, hstats = cdf.read_records("histogram")
    hist = array.array("H")
    hist.frombytes(hraw)
    if sys.byteorder != "little":
        hist.byteswap()
    if len(hist) != nrec * NBINS:
        raise cdf3.CDFError("histogram size mismatch")
    drops = dict.fromkeys(DROP_REASONS, 0)
    stage1 = []
    for r in range(nrec):
        if sup["is_generated_on_ground"][r] != 0:
            drops["generated_on_ground"] += 1
        elif sup["number_of_bins_per_histogram"][r] != NBINS:
            drops["bins_not_3600"] += 1
        elif sup["number_of_spins_per_block"][r] != SPINS:
            drops["spins_not_8"] += 1
        elif sup["flags_set_onboard"][r] & DROP_FLAG_MASK:
            drops["onboard_flag"] += 1
        elif sum(hist[r * NBINS:(r + 1) * NBINS]) != sup["number_of_events"][r]:
            drops["event_sum_mismatch"] += 1
        else:
            stage1.append(r)
    hv = sup["hv_voltage_average"]
    mode_hv = modal_value(hv[r] for r in stage1) if stage1 else None
    kept = []
    for r in stage1:
        if abs(hv[r] - mode_hv) > HV_TOL:
            drops["hv_off_mode"] += 1
        else:
            kept.append(r)
    out = bytearray()
    for r in kept:
        blk = hist[r * NBINS:(r + 1) * NBINS]
        if max(blk) > 255:
            raise cdf3.CDFError(f"record {r}: kept histogram block holds {max(blk)} > 255")
        out += bytes(blk.tolist())   # element values (bytes(array) would copy the 2-byte buffer)
    flags_kept = Counter(sup["flags_set_onboard"][r] for r in kept)
    st = {
        "records": nrec,
        "kept_blocks": len(kept),
        "dropped_blocks": drops,
        "modal_hv_encoded": mode_hv,
        "kept_flag_words": {str(k): v for k, v in sorted(flags_kept.items())},
        "cvvr_blocks": hstats["cvvr_blocks"],
        "first_epoch_tt2000": sup["epoch"][0],
        "last_epoch_tt2000": sup["epoch"][-1],
    }
    if mode_hv is None:
        raise PointingRejected("too_few_blocks", "0 blocks pass the block policy", st)
    if mode_hv < MIN_SCIENCE_HV:
        raise PointingRejected("commissioning_hv", f"modal HV {mode_hv} < {MIN_SCIENCE_HV}", st)
    if len(kept) < MIN_BLOCKS:
        raise PointingRejected("too_few_blocks", f"{len(kept)} blocks kept", st)
    zeros = out.count(0)
    if zeros > MAX_ZERO_FRACTION * len(out):
        raise PointingRejected("zero_fraction", f"{zeros}/{len(out)} zero bins", st)
    st.update(value_stats(bytes(out)))
    return bytes(out), st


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
        if r.get("released") is not True or r.get("version") != s["version"] \
                or int(r.get("repointing", -1)) != int(s["repointing"]) or r.get("start_date") != s["start_date"]:
            raise SystemExit(f"pinned file not released / metadata changed: {r}")
        for o in rows:
            if o.get("repointing") == r["repointing"] and o.get("major_version") == r["major_version"] \
                    and o.get("descriptor") == "hist" and int(o.get("minor_version", 0)) > int(r["minor_version"]):
                newer += 1
                break
    print(f"query ok: all pinned files listed with released=true; {newer} pointing(s) have a newer minor version"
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
    index, drops, per_pointing, total_bytes = [], [], [], 0
    for r in rows:
        rp, day, version, path = r["repointing"], r["start_date"], r["version"], r["file_path"]
        f = downloads / "pointings" / os.path.basename(path)
        raw = f.read_bytes()
        if len(raw) != int(r["size_bytes"]):
            raise SystemExit(f"{rp}: local size {len(raw)} != pinned {r['size_bytes']}")
        try:
            payload, st = decode_pointing(raw, rp, day, version)
        except PointingRejected as exc:
            drops.append({"repointing": rp, "start_date": day, "version": version, "reason": exc.reason,
                          "detail": str(exc), "stats": exc.stats})
            print(f"{rp} ({day}): dropped ({exc})")
            continue
        sample = out_dir / f"{day}-repoint{rp}.u8"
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
            "bins_per_block": NBINS,
            "repointing": rp,
            "start_date": day,
            "source_file": path,
            "source_version": version,
            "sha256": hashlib.sha256(payload).hexdigest(),
        }
        row.update(st)
        index.append(row)
        per_pointing.append({"repointing": rp, "records": st["records"], "kept_blocks": st["kept_blocks"],
                             "dropped_blocks": st["dropped_blocks"]})
        total_bytes += len(payload)
        print(f"{rp} ({day}): {st['kept_blocks']}/{st['records']} blocks kept, drops "
              f"{ {k: v for k, v in st['dropped_blocks'].items() if v} }, HV {st['modal_hv_encoded']}, "
              f"min {st['min']} max {st['max']} distinct {st['distinct']} zeros {st['zero_count']} "
              f"n255 {st['count_255']}")
    with open(idx_dir / "samples.jsonl", "w", encoding="utf-8") as fh:
        for row in index:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    agg = dict.fromkeys(DROP_REASONS, 0)
    for p in per_pointing:
        for k, v in p["dropped_blocks"].items():
            agg[k] += v
    stats = {
        "pinned_pointings": len(rows),
        "samples": len(index),
        "total_values": sum(r["value_count"] for r in index),
        "total_bytes": total_bytes,
        "kept_blocks": sum(p["kept_blocks"] for p in per_pointing),
        "dropped_blocks_in_kept_pointings": agg,
        "dropped_pointings": drops,
        "kept_pointings": per_pointing,
    }
    (flt_dir / "ingest_stats.json").write_text(json.dumps(stats, indent=1) + "\n")
    print(json.dumps({k: v for k, v in stats.items() if k not in ("dropped_pointings", "kept_pointings")}),
          f"dropped_pointings={len(drops)}")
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
    p.add_argument("--repointing", required=True); p.add_argument("--day", required=True)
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
    elif a.cmd == "check-query":
        check_query(a.file, a.recipe_dir)
    elif a.cmd == "md5":
        sys.exit(0 if md5_ok(a.file, a.hex) else 1)
    elif a.cmd == "validate":
        try:
            _payload, st = decode_pointing(Path(a.file).read_bytes(), a.repointing, a.day, a.version)
        except PointingRejected as exc:
            print(f"{a.repointing}: pointing policy drop: {exc}")
            sys.exit(2)
        except (cdf3.CDFError, struct.error, KeyError, ValueError) as exc:
            print(f"{a.repointing}: INVALID: {exc}", file=sys.stderr)
            sys.exit(1)
        print(f"{a.repointing}: ok {st['kept_blocks']}/{st['records']} blocks kept, max {st['max']}")
    else:
        build(a.downloads, a.recipe_dir, a.data_root)


if __name__ == "__main__":
    main()
